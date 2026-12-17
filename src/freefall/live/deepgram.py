"""Deepgram: Flux (v2) and Nova-3 (v1). Only mono microphone samples go to Deepgram.

Flux detects turns itself and is the quicker of the two for English. It does
not hear Chinese: `flux-general-multi` served v1.0 (10 languages) and refused a
`zh` language hint. Nova-3 with `language=multi` writes down Mandarin, English
and both in one sentence, so it is the backend for anyone who mixes languages.

Flux supplies the full transcript at each update and distinguishes a possible
end of speech from a confirmed one. Every finished sentence that has words in
it goes to the planner, which is told it may not be a request at all
(brain/prompt.py, SPOKEN_HINT). Saying "Hey Sayfall" first is allowed, not needed.

Flux only writes down what it hears. The planner reads each sentence together
with the ones before it (server/session.py, conversation_hint).
"""

from __future__ import annotations

import asyncio
import json
import re
import ssl
import time
from collections.abc import AsyncIterator, Sequence
from urllib.parse import urlencode

import certifi
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from ..audio.utterance import is_stop
from ..brain.head_start import spoken_words
from ..config import Config
from ..providers.base import ProviderError
from ..types import Frame, ToolSpec
from .base import LiveEvent, resample_pcm16

RATE = 24000
CHUNK_BYTES = RATE * 2 * 80 // 1000
# How sure Flux must be that the speaker has finished. At its default (0.7) a
# pause for thought ended the turn: "On the right side," went to the planner as
# one request and "there's a game." as the next. Measured with spoken test
# sentences (macOS `say`, 4 runs each, Sonnet 5.5 planning, head start on),
# from the end of speech to the first command:
#   0.70  1.9 s   "Um, can you, (pause) open the calculator..." split at "Can you?"
#   0.75  1.9 s   kept whole
#   0.80  2.0 s   kept whole
#   0.85  2.8 s   kept whole (Deepgram's value for pipelines that call tools)
# 0.80 keeps a margin over the split without the wait 0.85 adds on a sentence
# spoken straight through. The early guess stays at 0.5, so the head start
# (brain/head_start.py) still begins at the first pause.
EOT_THRESHOLD = 0.8
EAGER_EOT_THRESHOLD = 0.5
# Names Flux is told to expect (keyterm prompting). Without them "close Chrome"
# came back as "close the room" and "Claude Desktop" as "clawed desktop".
# Deepgram's guide: proper nouns in their own spelling, 20 to 50 terms.
KEYTERMS = (
    "Sayfall",
    "Claude",
    "Claude Desktop",
    "Claude Code",
    "ChatGPT",
    "Codex",
    "Chrome",
    "Safari",
    "Firefox",
    "Finder",
    "Spotlight",
    "Terminal",
    "Xcode",
    "VS Code",
    "Cursor",
    "GitHub",
    "YouTube",
    "Gmail",
    "Google Docs",
    "Slack",
    "Discord",
    "Notion",
    "Figma",
    "Spotify",
    "Zoom",
    "WhatsApp",
    "System Settings",
)
# The name, when a sentence starts with it, is not part of the request. Allow
# punctuation between the words, and phonetic variants only after "hey", so a
# sentence that begins "safe fall ..." keeps its words.
ADDRESS = re.compile(
    r"^(?:say[\s,.-]*fall|hey[\s,.:!?–—-]+(?:say[\s,.-]*f(?:all|ull)|safe[\s,.-]*fall))\b[\s,.:;!?–—-]*",
    re.I,
)


# Sounds people make while thinking. Alone they are not worth a planner request.
FILLER = frozenset(
    "um uh er hmm hm mm mhm oh ah okay ok yeah yes no right so well like and 嗯 啊 呃 哦 噢 额 那个 这个 就是".split()
)


def request_text(text: str) -> str:
    """What to hand to the planner: the sentence without a leading name, or ""
    when there is nothing in it to act on."""
    if is_stop(text):
        return text
    match = ADDRESS.match(text)
    request = text[match.end() :].strip() if match else text.strip()
    words = spoken_words(request).split()
    return request if words and not FILLER.issuperset(words) else ""


class FluxBackend:
    vendor = "deepgram"
    audio_rate = RATE
    max_fps = 0.0
    wants_frames = False
    hands_over = True
    detects_turns = True
    silent = True  # it only transcribes: the planner has to answer questions itself
    prefers_crops = False

    def __init__(self, model: str, key: str | None):
        if not key:
            raise ProviderError("Save DEEPGRAM_API_KEY in Settings > Models to use Deepgram Live")
        if model not in ("flux-general-en", "flux-general-multi"):
            raise ProviderError("Deepgram Live needs flux-general-en or flux-general-multi")
        self.model = model
        self.name = f"deepgram:{model}"
        self._key = key
        self._ws = None
        self._audio = bytearray()
        self._turn = -1
        self._ended = False
        self._last_text = ""

    async def connect(self, system: str, tools: Sequence[ToolSpec]) -> None:
        query = urlencode(
            [
                ("model", self.model),
                ("encoding", "linear16"),
                ("sample_rate", RATE),
                ("eot_threshold", EOT_THRESHOLD),
                ("eager_eot_threshold", EAGER_EOT_THRESHOLD),
                *(("keyterm", term) for term in KEYTERMS),
            ]
        )
        try:
            self._ws = await connect(
                f"wss://api.deepgram.com/v2/listen?{query}",
                additional_headers={"Authorization": f"Token {self._key}"},
                ssl=ssl.create_default_context(cafile=certifi.where()),
                open_timeout=10,
                close_timeout=2,
            )
            async with asyncio.timeout(10):
                hello = json.loads(await self._ws.recv())
            if not isinstance(hello, dict) or hello.get("type") != "Connected":
                raise ProviderError("Deepgram did not acknowledge the Flux session")
        except InvalidStatus as exc:
            raise ProviderError(
                f"Deepgram refused Live (HTTP {exc.response.status_code}). Check the key and credits."
            ) from None
        except Exception:
            await self.close()
            raise ProviderError("Could not start Deepgram Flux. Check the network and API key.") from None

    async def send_audio(self, pcm: bytes, rate: int) -> None:
        ws = self._ws
        if ws is None:
            return
        self._audio.extend(resample_pcm16(pcm, rate, RATE))
        while len(self._audio) >= CHUNK_BYTES:
            try:
                await ws.send(bytes(self._audio[:CHUNK_BYTES]))
            except ConnectionClosed:
                return  # events() reports the disconnect and stops Live
            del self._audio[:CHUNK_BYTES]

    async def send_frame(self, frame: Frame, note: str = "") -> bool:
        return False

    async def send_text(self, text: str) -> None:
        pass  # transcription only

    async def send_tool_result(self, call_id: str, name: str, result: dict) -> None:
        pass

    def turn_events(self, msg: dict) -> list[LiveEvent]:
        index, event = msg.get("turn_index"), msg.get("event")
        if type(index) is not int or index < 0 or index < self._turn or (index == self._turn and self._ended):
            return []
        text = msg.get("transcript", "")
        if not isinstance(text, str):
            raise ProviderError("Invalid Flux transcript")
        text = text.strip()
        events = []
        if index != self._turn:
            self._turn, self._ended, self._last_text = index, False, ""
            events.extend([LiveEvent("discard_draft"), LiveEvent("activity", active=True)])
        if event == "TurnResumed":
            events.append(LiveEvent("discard_draft"))
        final = event == "EndOfTurn"
        request = request_text(text) if final or event == "EagerEndOfTurn" else ""
        if final or (text and text != self._last_text):
            events.append(
                LiveEvent(
                    "transcript_in", text=text, final=final, replace=True, addressed=bool(request) if final else None
                )
            )
            self._last_text = text
        if event == "EagerEndOfTurn" or final:
            if final:
                self._ended = True
                events.append(LiveEvent("activity", active=False))
                events.append(LiveEvent("request" if request else "discard_draft", text=request))
            elif request and not is_stop(request):
                events.append(LiveEvent("draft", text=request))
        return events

    async def events(self) -> AsyncIterator[LiveEvent]:
        try:
            async for raw in self._ws:
                msg = json.loads(raw)
                if not isinstance(msg, dict) or msg.get("type") == "Error":
                    raise ProviderError("Flux stream error")
                if msg.get("type") == "TurnInfo":
                    for event in self.turn_events(msg):
                        yield event
        except (ConnectionClosed, ValueError, ProviderError):
            yield LiveEvent("error", text="Deepgram Flux stream interrupted")
        yield LiveEvent("closed")

    async def close(self) -> None:
        ws, self._ws = self._ws, None
        self._audio.clear()
        if ws is not None:
            await ws.close()


# Nova-3 has no turn detection of its own. `endpointing` marks a pause
# (`speech_final`), which is only a guess that the speaker has finished and
# starts the planner's head start; `utterance_end_ms` (1000 is the least
# Deepgram allows) confirms it after that long without a word.
NOVA_ENDPOINTING_MS = 300
NOVA_UTTERANCE_END_MS = 1000
# If the confirmation never comes after a pause, the sentence is handed over anyway.
NOVA_GIVE_UP_S = 2.5


class NovaBackend(FluxBackend):
    """`deepgram:nova-3` detects the language as it goes (55 of them);
    `deepgram:nova-3:en+zh` tells it which to expect, which it hears better."""

    def __init__(self, model: str, key: str | None, hints: Sequence[str] = ()):
        if not key:
            raise ProviderError("Save DEEPGRAM_API_KEY in Settings > Models to use Deepgram Live")
        if model != "nova-3" or not all(re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z]{2,4})?", h) for h in hints):
            raise ProviderError("Deepgram Live needs nova-3, optionally with languages, as in nova-3:en+zh")
        self.model = model
        self.hints = tuple(hints)
        self.name = f"deepgram:{model}" + (":" + "+".join(hints) if hints else "")
        self._key = key
        self._ws = None
        self._audio = bytearray()
        self._reset()
        self._last_text = ""

    def _reset(self) -> None:
        self._open = False  # words were heard and not handed over yet
        self._finals: list[str] = []  # finished pieces of this utterance
        self._interim = ""  # the piece still being heard
        self._guessed = False  # a draft is out for the words so far
        self._paused_t: float | None = None  # the last pause with nothing heard since

    async def connect(self, system: str, tools: Sequence[ToolSpec]) -> None:
        query = urlencode(
            [
                ("model", self.model),
                ("language", "multi"),
                *(("language_hint", h) for h in self.hints),
                ("encoding", "linear16"),
                ("sample_rate", RATE),
                ("interim_results", "true"),  # required for utterance_end_ms
                ("endpointing", NOVA_ENDPOINTING_MS),
                ("utterance_end_ms", NOVA_UTTERANCE_END_MS),
                ("smart_format", "true"),
                # Without them "Claude Desktop" came back as "Cloud Desktop".
                *(("keyterm", term) for term in KEYTERMS),
            ]
        )
        try:
            self._ws = await connect(
                f"wss://api.deepgram.com/v1/listen?{query}",
                additional_headers={"Authorization": f"Token {self._key}"},
                ssl=ssl.create_default_context(cafile=certifi.where()),
                open_timeout=10,
                close_timeout=2,
            )
        except InvalidStatus as exc:
            raise ProviderError(
                f"Deepgram refused Live (HTTP {exc.response.status_code}). Check the key and credits."
            ) from None
        except Exception:
            await self.close()
            raise ProviderError("Could not start Deepgram Nova. Check the network and API key.") from None

    def _text(self) -> str:
        return " ".join(part for part in (*self._finals, self._interim) if part).strip()

    def _hand_over(self) -> list[LiveEvent]:
        text = self._text()
        request = request_text(text)
        self._reset()
        self._last_text = ""
        return [
            LiveEvent("transcript_in", text=text, final=True, replace=True, addressed=bool(request)),
            LiveEvent("activity", active=False),
            LiveEvent("request" if request else "discard_draft", text=request),
        ]

    def result_events(self, msg: dict, now: float | None = None) -> list[LiveEvent]:
        """One `Results` or `UtteranceEnd` message as the events Flux turns give."""
        now = time.monotonic() if now is None else now
        if msg.get("type") == "UtteranceEnd":
            # -1: nothing new since the last one. Words still arriving: the gap
            # was inside the sentence, and handing over now would cut it in two.
            if msg.get("last_word_end") == -1 or not self._open or self._interim:
                return []
            return self._hand_over()
        alternatives = (msg.get("channel") or {}).get("alternatives") or [{}]
        text = alternatives[0].get("transcript", "")
        if not isinstance(text, str):
            raise ProviderError("Invalid Nova transcript")
        text = text.strip()
        if not text:
            if self._open and self._paused_t is not None and now - self._paused_t > NOVA_GIVE_UP_S:
                return self._hand_over()
            return []
        events = []
        if not self._open:
            self._open = True
            events.extend([LiveEvent("discard_draft"), LiveEvent("activity", active=True)])
        elif self._guessed:
            events.append(LiveEvent("discard_draft"))  # the speaker went on after the pause
        self._guessed, self._paused_t = False, None
        if msg.get("is_final"):
            self._finals.append(text)
            self._interim = ""
        else:
            self._interim = text
        full = self._text()
        if full != self._last_text:
            events.append(LiveEvent("transcript_in", text=full, final=False, replace=True, addressed=None))
            self._last_text = full
        if msg.get("speech_final"):
            if is_stop(full):
                return events + self._hand_over()  # "stop" never waits for a confirmation
            self._paused_t = now
            if request := request_text(full):
                events.append(LiveEvent("draft", text=request))
                self._guessed = True
        return events

    async def events(self) -> AsyncIterator[LiveEvent]:
        try:
            async for raw in self._ws:
                msg = json.loads(raw)
                if not isinstance(msg, dict) or msg.get("type") == "Error":
                    raise ProviderError("Nova stream error")
                if msg.get("type") in ("Results", "UtteranceEnd"):
                    for event in self.result_events(msg):
                        yield event
        except (ConnectionClosed, ValueError, ProviderError):
            yield LiveEvent("error", text="Deepgram stream interrupted")
        yield LiveEvent("closed")


def create(model: str, config: Config, **kw) -> FluxBackend:
    if model.startswith("nova"):
        name, _, hints = model.partition(":")
        return NovaBackend(name, config.api_key("deepgram"), [h for h in hints.split("+") if h])
    return FluxBackend(model or "flux-general-en", config.api_key("deepgram"))
