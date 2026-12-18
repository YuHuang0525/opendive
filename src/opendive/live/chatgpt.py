"""Live voice on the user's ChatGPT plan, over WebRTC, through their Codex CLI.

`chatgpt-live:` opens a realtime voice session with `codex app-server`
(`thread/realtime/start`, marked experimental by Codex). Codex signs in by
itself; OpenDive never sees the credentials and needs no API key.

    mic ── Opus/WebRTC ──> voice model ── transcript, word by word ──> head start
                               │
                               └─ hands a request over ──> task "request" -> planner

The voice model only hears and speaks. This route has no way to send it the
screen, so it never acts and never sees a frame: it hands requests over as text
and OpenDive's planner, which does get the screenshot, carries them out through
the same safety gate as a typed task.

The voice model sometimes answers a request itself ("that makes fourteen")
instead of handing it over, whatever its instructions say. A reply to the user
with no hand-over is therefore read as a missed one, and OpenDive hands over the
user's own words (`_hand_over_missed`). That also catches chat the model merely
answers politely, so the planner is told the words may not be a request at all
(brain/prompt.py, SPOKEN_HINT) and then does nothing.

Codex also starts a turn of its own model for every request the voice model
hands over. OpenDive does the work instead, so that turn is stopped at once; its
thread is read-only, never approves anything and has no tools.
"""

from __future__ import annotations

import array
import asyncio
import fractions
import re
import time
from collections.abc import AsyncIterator, Sequence
from pathlib import Path
from typing import Any

from ..brain.head_start import spoken_words
from ..providers.base import ProviderError
from ..providers.chatgpt import SIGN_IN_HINT, INSTALL_HINT, find_codex, launch_argv, ownership_issue, shared_client
from ..types import Frame, ToolSpec
from .base import LiveEvent

RATE = 24000  # PCM16 mono both ways, as the OpenDive clients send and play it
FRAME_S = 0.02
FRAME_BYTES = int(RATE * FRAME_S) * 2
# Mic audio waiting to be sent. Beyond this the oldest is dropped: late speech
# is worse than a lost syllable, and a stalled link must not grow the buffer.
MAX_BACKLOG_BYTES = FRAME_BYTES * 25
CONNECT_TIMEOUT_S = 20.0
QUIET_LEVEL = 60  # |sample| under this is the silence the model sends between replies
CONTEXT_BYTES = 480  # Codex splits longer context into 500-byte pieces
# How long a hand-over may follow the start of the spoken reply before it counts as missed.
MISSED_AFTER_S = 0.4
# Replied to without being a request. Anything shorter than three words is left
# to the voice model too.
_SMALL_TALK = re.compile(r"(hi|hello|hey|thanks|thank you|okay|ok|great|good (morning|afternoon|evening|night)|bye)\b")
# Sounds that only show it is listening ("Mm-hmm" to a story told to someone
# else). They are not an answer, so they never count as a missed hand-over.
_LISTENING = {
    "mm",
    "hmm",
    "hm",
    "mhm",
    "mmhmm",
    "uh",
    "huh",
    "ah",
    "oh",
    "yeah",
    "yes",
    "right",
    "okay",
    "ok",
    "i",
    "see",
}
INSTALL_WEBRTC = "WebRTC voice needs the `webrtc` extra: uv pip install -e '.[webrtc]'"

VOICE_PROMPT = """You are the voice of OpenDive, an assistant that uses the user's computer for them. You only listen and pass requests on. You cannot see the screen. OpenDive's planner sees it and does all the work.

- Hand over EVERY request and question, at once, in the user's own words, complete. This includes ones you could answer yourself: never calculate, look up, explain or answer anything yourself, because the user wants it done on their computer.
- Do not add steps, guesses or details the user did not say. Resolve "it" or "that" only from what was said earlier in this conversation.
- The user corrects, changes or stops something: hand that over at once too.
- Do not hand over greetings or thanks. Speech that is not meant for you (the user talks to someone else, or just tells a story): do not hand it over and say nothing at all.
- Say at most three words when you hand something over, such as "On it". Never claim something is done until an OpenDive note says so.

Example. User: "Use the calculator to add two and two." You hand over "Use the calculator to add two and two" and say "On it". You never say "four"."""


def _clip(text: str, limit: int = CONTEXT_BYTES) -> str:
    return text.encode()[:limit].decode(errors="ignore")


def make_mic_track() -> Any:
    """An aiortc audio track fed with PCM16 chunks; silence when there is none."""
    from aiortc import MediaStreamTrack
    from aiortc.mediastreams import MediaStreamError
    from av import AudioFrame

    class MicTrack(MediaStreamTrack):
        kind = "audio"

        def __init__(self) -> None:
            super().__init__()
            self._buf = bytearray()
            self._n = 0
            self._start: float | None = None
            self.dropped_bytes = 0

        def feed(self, pcm: bytes) -> None:
            self._buf += pcm[: len(pcm) // 2 * 2]
            extra = len(self._buf) - MAX_BACKLOG_BYTES
            if extra > 0:
                del self._buf[:extra]
                self.dropped_bytes += extra

        async def recv(self) -> Any:
            if self.readyState != "live":
                raise MediaStreamError
            now = time.perf_counter()
            if self._start is None:
                self._start = now
            wait = self._start + self._n * FRAME_S - now
            if wait > 0:
                await asyncio.sleep(wait)
            elif wait < -1:  # the event loop stalled: go on from now instead of sending a burst
                self._start = now - self._n * FRAME_S
            pcm = bytes(self._buf[:FRAME_BYTES])
            del self._buf[:FRAME_BYTES]
            samples = FRAME_BYTES // 2
            frame = AudioFrame(format="s16", layout="mono", samples=samples)
            frame.planes[0].update(pcm.ljust(FRAME_BYTES, b"\0"))
            frame.sample_rate = RATE
            frame.pts = self._n * samples
            frame.time_base = fractions.Fraction(1, RATE)
            self._n += 1
            return frame

    return MicTrack()


class WebRTCPeer:
    """The media side: one audio track each way plus the events channel Codex
    asks for in the offer. OpenDive reads events from the app-server, not here."""

    def __init__(self) -> None:
        try:
            from aiortc import RTCConfiguration, RTCPeerConnection
        except ImportError as exc:
            raise ProviderError(INSTALL_WEBRTC) from exc
        # No STUN server: the far side is a public address, so the local
        # candidates are enough, and no third party learns this one's address.
        self.pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.mic = make_mic_track()
        self.pc.addTrack(self.mic)
        self.opened = asyncio.Event()
        self.lost = asyncio.Event()
        self._channel = self.pc.createDataChannel("oai-events")
        self._channel.on("open", self.opened.set)
        self.pc.on("connectionstatechange", self._state)
        self.pc.on("track", self._track)
        self.on_audio: Any = None  # called with PCM16 mono at RATE
        self._pumps: set[asyncio.Task] = set()

    def _state(self) -> None:
        if self.pc.connectionState in ("failed", "closed"):
            self.lost.set()

    def _track(self, track: Any) -> None:
        task = asyncio.ensure_future(self._speaker(track))
        self._pumps.add(task)
        task.add_done_callback(self._pumps.discard)

    async def _speaker(self, track: Any) -> None:
        from aiortc.mediastreams import MediaStreamError
        from av import AudioResampler

        resampler = AudioResampler(format="s16", layout="mono", rate=RATE)
        try:
            while True:
                for out in resampler.resample(await track.recv()):
                    if self.on_audio is not None:
                        self.on_audio(bytes(out.planes[0])[: out.samples * 2])
        except MediaStreamError:
            pass

    async def offer(self) -> str:
        await self.pc.setLocalDescription(await self.pc.createOffer())
        return self.pc.localDescription.sdp

    async def answer(self, sdp: str) -> None:
        from aiortc import RTCSessionDescription

        await self.pc.setRemoteDescription(RTCSessionDescription(sdp, "answer"))

    def send_audio(self, pcm: bytes) -> None:
        self.mic.feed(pcm)

    async def close(self) -> None:
        for task in list(self._pumps):
            task.cancel()
        await self.pc.close()


class ChatGPTLiveBackend:
    """One realtime voice session. Events come from the Codex app-server."""

    vendor = "chatgpt-live"
    max_fps = 1.0
    audio_rate = RATE
    prefers_crops = False
    wants_frames = False  # the voice model cannot take images on this route
    hands_over = True  # requests arrive as text: LiveAgent may give the planner a head start

    def __init__(
        self,
        model: str = "",
        *,
        codex_bin: str | None = None,
        workdir: str | None = None,
        argv: list[str] | None = None,
        transport_factory: Any = None,
        peer_factory: Any = WebRTCPeer,
        silence_ms: int = 0,  # the voice model decides when the user has finished
    ):
        self.model = "" if model in ("", "default") else model
        self.name = f"{self.vendor}:{self.model or 'default'}"
        self.codex_bin = codex_bin
        self.workdir = workdir
        self._argv = argv
        self._transport_factory = transport_factory
        self._peer_factory = peer_factory
        self._client: Any = None
        self._peer: Any = None
        self._thread = ""
        self._inbox: asyncio.Queue | None = None
        self._events: asyncio.Queue[LiveEvent] = asyncio.Queue()
        self._reader: asyncio.Task | None = None
        self._background: set[asyncio.Task] = set()
        self._user_speaking = False
        self._agent_speaking = False
        self._words = ""  # what the user said in this turn
        self._reply = ""  # what the voice model has said since then
        self._turn = 0  # counts the user's turns
        self._handed_over: str | None = None  # the words handed over for this turn
        self._last_sound = -1e9
        self._answer: asyncio.Future | None = None
        self._closing = False

    # ---------------------------------------------------------------- lifecycle
    def _launch(self) -> list[str]:
        if self._argv is None:
            if not self.codex_bin:
                raise ProviderError(ownership_issue() or INSTALL_HINT)
            self._argv = launch_argv(self.codex_bin)
        return self._argv

    async def connect(self, system: str, tools: Sequence[ToolSpec]) -> None:
        # `system` and `tools` describe acting with tools on a screen the model
        # sees; this model does neither (VOICE_PROMPT).
        self._peer = self._peer_factory()
        self._peer.on_audio = self._speaker_audio
        argv = await asyncio.to_thread(self._launch)
        if self.workdir:
            Path(self.workdir).mkdir(mode=0o700, parents=True, exist_ok=True)
        # The planner's app-server when it is `chatgpt:` too: one process, already warm.
        self._client = await shared_client(argv, self.workdir, self._transport_factory)
        if (self._client.account or {}).get("type") != "chatgpt":
            raise ProviderError(f"WebRTC voice needs Codex signed in with ChatGPT. {SIGN_IN_HINT}")
        params: dict[str, Any] = {
            "baseInstructions": "Reply with nothing. Another program does the work.",
            "sandbox": "read-only",
            "approvalPolicy": "never",
            "ephemeral": True,
            "dynamicTools": [],
            "config": {"web_search": "disabled"},
            "serviceName": "opendive",
        }
        if self.workdir:
            params["cwd"] = self.workdir
        started = await self._client.request("thread/start", params)
        self._thread = str(((started or {}).get("thread") or {}).get("id") or "")
        if not self._thread:
            raise ProviderError("Codex thread/start returned no thread id")
        self._inbox = self._client.subscribe(self._thread)
        self._answer = asyncio.get_running_loop().create_future()
        self._reader = asyncio.create_task(self._read())
        start: dict[str, Any] = {
            "threadId": self._thread,
            "version": "v3",
            "outputModality": "audio",
            "includeStartupContext": False,  # nothing about the user's Codex projects
            "clientManagedHandoffs": True,
            "prompt": VOICE_PROMPT,
            "transport": {"type": "webrtc", "sdp": await self._peer.offer()},
        }
        if self.model:
            start["model"] = self.model
        try:
            async with asyncio.timeout(CONNECT_TIMEOUT_S):
                await self._client.request("thread/realtime/start", start)
                await self._peer.answer(await self._answer)
                await self._peer.opened.wait()
        except TimeoutError as exc:
            raise ProviderError(
                f"the WebRTC voice session did not connect in {CONNECT_TIMEOUT_S:.0f} s (a firewall or VPN that "
                "blocks UDP stops it)"
            ) from exc
        self._spawn(self._watch_link())

    async def close(self) -> None:
        if self._closing:
            return
        self._closing = True
        client, peer, reader = self._client, self._peer, self._reader
        for task in (reader, *self._background):
            if task is not None and task is not asyncio.current_task():
                task.cancel()
        if client is not None and self._thread:
            client.unsubscribe(self._thread)
            if not client.closed:
                try:
                    await client.request("thread/realtime/stop", {"threadId": self._thread}, timeout=3)
                except ProviderError:
                    pass  # already ended, or Codex is gone: closing the link below ends it too
        if peer is not None:
            await peer.close()

    def _spawn(self, coro: Any) -> None:
        task = asyncio.ensure_future(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _watch_link(self) -> None:
        await self._peer.lost.wait()
        self._end("the voice connection was lost")

    def _end(self, why: str) -> None:
        self._events.put_nowait(LiveEvent("error", text=why))
        self._events.put_nowait(LiveEvent("closed"))

    # -------------------------------------------------------------------- input
    async def send_audio(self, pcm: bytes, rate: int) -> None:
        from .base import resample_pcm16

        self._peer.send_audio(resample_pcm16(pcm, rate, RATE))

    async def send_frame(self, frame: Frame, note: str = "") -> bool:
        return False

    async def send_text(self, text: str) -> None:
        """A note from OpenDive, such as how a task ended."""
        await self._client.request(
            "thread/realtime/appendText",
            {"threadId": self._thread, "role": "developer", "text": _clip(text)},
            timeout=10,
        )

    async def send_tool_result(self, call_id: str, name: str, result: dict) -> None:
        # A started task needs no answer (a note follows when it ends).
        if not result.get("ok", True):
            await self.send_text(f"[OpenDive note] That did not start: {result.get('error', 'unknown error')}")

    # ------------------------------------------------------------------- output
    def _speaker_audio(self, pcm: bytes) -> None:
        samples = array.array("h", pcm)
        now = time.monotonic()
        if samples and max(max(samples), -min(samples)) > QUIET_LEVEL:
            self._last_sound = now
        if now - self._last_sound < 0.3:  # the track never pauses: skip the silence between replies
            self._events.put_nowait(LiveEvent("audio_out", audio=pcm))

    async def events(self) -> AsyncIterator[LiveEvent]:
        while True:
            ev = await self._events.get()
            yield ev
            if ev.kind == "closed":
                return

    async def _read(self) -> None:
        assert self._inbox is not None
        while (msg := await self._inbox.get()) is not None:
            if "id" in msg:  # Codex asks for a tool or an approval: this thread has none
                await self._client.reply(msg, error={"code": -32601, "message": "not supported by OpenDive"})
                continue
            params = msg.get("params")
            self._notification(str(msg.get("method") or ""), params if isinstance(params, dict) else {})
        self._fail("the Codex CLI stopped")

    def _fail(self, why: str) -> None:
        if self._answer is not None and not self._answer.done():
            self._answer.set_exception(ProviderError(f"the WebRTC voice session did not start: {why}"))
        elif not self._closing:
            self._end(why)

    def _notification(self, method: str, p: dict) -> None:
        put = self._events.put_nowait
        if method == "thread/realtime/sdp":
            if self._answer is not None and not self._answer.done():
                self._answer.set_result(str(p.get("sdp") or ""))
        elif method == "thread/realtime/transcript/delta":
            text = str(p.get("delta") or "")
            if p.get("role") == "user":
                if not self._user_speaking:
                    self._user_speaking = True
                    self._turn += 1
                    self._words, self._reply, self._handed_over = "", "", None
                    if self._agent_speaking:
                        self._agent_speaking = False
                        put(LiveEvent("interrupted"))
                    put(LiveEvent("activity", active=True))
                self._words += text
                put(LiveEvent("transcript_in", text=text))
            elif p.get("role") == "assistant":
                if not self._agent_speaking and self._handed_over is None:
                    self._spawn(self._hand_over_missed(self._turn))
                self._agent_speaking = True
                self._reply += text
                put(LiveEvent("transcript_out", text=text))
        elif method == "thread/realtime/transcript/done":
            if p.get("role") == "user":
                self._user_speaking = False
                put(LiveEvent("transcript_in", text=str(p.get("text") or ""), final=True))
                put(LiveEvent("activity", active=False))
            elif p.get("role") == "assistant":
                self._agent_speaking = False
                self._check_missed(self._turn)  # a reply that began with "Okay," is complete now
                put(LiveEvent("turn_complete"))
        elif method == "thread/realtime/itemAdded":
            item = p.get("item")
            if isinstance(item, dict) and item.get("type") == "handoff_request":
                text = str(item.get("input_transcript") or "").strip()
                call = str(item.get("handoff_id") or item.get("item_id") or "")
                if text:
                    self._hand_over(text, call)
        elif method == "turn/started":
            turn = str((p.get("turn") or {}).get("id") or "")
            if turn:
                self._spawn(self._stop_turn(turn))
        elif method == "thread/realtime/error":
            self._fail(str(p.get("message") or "unknown error")[:200])
        elif method == "thread/realtime/closed":
            self._fail(f"the voice session ended ({str(p.get('reason') or 'closed')[:80]})")

    def _hand_over(self, text: str, call: str) -> None:
        if self._handed_over is not None and self._handed_over == spoken_words(text):
            return  # a late hand-over of words that already went out: never start it twice
        self._handed_over = spoken_words(text)
        args = {"op": "request", "text": text}
        self._events.put_nowait(LiveEvent("tool_call", call_id=call, name="task", args=args))

    async def _hand_over_missed(self, turn: int) -> None:
        await asyncio.sleep(MISSED_AFTER_S)
        self._check_missed(turn)

    def _check_missed(self, turn: int) -> None:
        text = self._words.strip()
        words = spoken_words(text)
        if turn != self._turn or self._handed_over is not None:
            return
        if len(words.split()) < 3 or _SMALL_TALK.match(words):
            return
        if set(spoken_words(self._reply).split()) <= _LISTENING:
            return
        self._hand_over(text, f"missed-{turn}")

    async def _stop_turn(self, turn: str) -> None:
        try:
            await self._client.request("turn/interrupt", {"threadId": self._thread, "turnId": turn}, timeout=5)
        except ProviderError:
            pass  # it ended by itself


def create(model: str, config: Any, **kw: Any) -> ChatGPTLiveBackend:
    data_dir = Path(getattr(config, "data_dir", "") or Path.home() / ".opendive").expanduser()
    return ChatGPTLiveBackend(
        model,
        codex_bin=find_codex(config),
        workdir=str(data_dir / "chatgpt-workdir"),
        **kw,
    )
