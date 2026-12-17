"""Deepgram Flux v2. Only mono microphone samples go to Deepgram.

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
FILLER = frozenset("um uh er hmm hm mm mhm oh ah okay ok yeah yes no right so well like and".split())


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


def create(model: str, config: Config, **kw) -> FluxBackend:
    return FluxBackend(model or "flux-general-en", config.api_key("deepgram"))
