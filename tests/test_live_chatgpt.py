"""`chatgpt-live:`: voice over WebRTC through the user's Codex CLI.

Codex is an in-memory stand-in: no real Codex, no model, no network. The WebRTC
test connects two real peers on this computer.
"""

import array
import asyncio
import math

import pytest

from opendive.config import Config
from opendive.live import make_backend
from opendive.live import chatgpt as live
from opendive.providers import chatgpt
from opendive.providers.base import ProviderError


class Peer:
    def __init__(self):
        self.opened, self.lost = asyncio.Event(), asyncio.Event()
        self.audio, self.remote, self.closed, self.on_audio = b"", None, False, None

    async def offer(self):
        return "OFFER"

    async def answer(self, sdp):
        self.remote = sdp
        self.opened.set()

    def send_audio(self, pcm):
        self.audio += pcm

    async def close(self):
        self.closed = True


class Codex(chatgpt.Transport):
    """The app-server end: answers requests, and `push` sends notifications."""

    def __init__(self, account="chatgpt", on_start="sdp"):
        self.out: asyncio.Queue = asyncio.Queue()
        self.sent, self.account, self.on_start = [], account, on_start

    async def send(self, msg):
        self.sent.append(msg)
        method, rid = msg.get("method"), msg.get("id")
        if rid is None or method is None:
            return
        result = {
            "account/read": {"account": {"type": self.account}},
            "mcpServerStatus/list": {"data": [], "nextCursor": None},
            "thread/start": {"thread": {"id": "T"}},
        }.get(method, {})
        self.out.put_nowait({"id": rid, "result": result})
        if method == "thread/realtime/start":
            if self.on_start == "sdp":
                self.push("thread/realtime/sdp", sdp="ANSWER")
            elif self.on_start == "error":
                self.push("thread/realtime/error", message="not available on this plan")

    def push(self, method, **params):
        self.out.put_nowait({"method": method, "params": {"threadId": "T", **params}})

    def calls(self, method):
        return [m["params"] for m in self.sent if m.get("method") == method]

    async def recv(self):
        return await self.out.get()

    async def close(self):
        self.out.put_nowait(None)


def run(scenario, connect=True, **kw):
    async def go():
        codex, peers = Codex(**kw), []

        def peer():
            peers.append(Peer())
            return peers[-1]

        b = live.ChatGPTLiveBackend(
            argv=["codex", "app-server"], transport_factory=lambda argv, cwd: codex, peer_factory=peer
        )
        try:
            if connect:
                await b.connect("", ())
            return await asyncio.wait_for(scenario(b, codex, peers), 5)
        finally:
            await b.close()
            await chatgpt.close_all()

    return asyncio.run(go())


async def take(b, n):
    out = []
    async for ev in b.events():
        out.append(ev)
        if len(out) == n:
            return out


def test_session_is_locked_down_and_tells_codex_nothing_extra():
    async def scenario(b, codex, peers):
        thread, start = codex.calls("thread/start")[0], codex.calls("thread/realtime/start")[0]
        assert (thread["sandbox"], thread["approvalPolicy"]) == ("read-only", "never")
        assert thread["ephemeral"] is True and thread["dynamicTools"] == []
        assert start["transport"] == {"type": "webrtc", "sdp": "OFFER"} and start["version"] == "v3"
        assert start["includeStartupContext"] is False and start["clientManagedHandoffs"] is True
        assert peers[0].remote == "ANSWER"

    run(scenario)


def test_words_and_requests_become_live_events():
    async def scenario(b, codex, peers):
        say = "thread/realtime/transcript/"
        codex.push(say + "delta", role="user", delta="Work out")
        codex.push(say + "delta", role="user", delta=" it")
        item = {"type": "handoff_request", "handoff_id": "h1", "input_transcript": "Work out it"}
        codex.push("thread/realtime/itemAdded", item=item)
        codex.push(say + "done", role="user", text="Work out it")
        codex.push(say + "delta", role="assistant", delta="On it")
        codex.push(say + "delta", role="user", delta="Wait")  # the user talks over the reply
        evs = await take(b, 9)
        assert [e.kind for e in evs] == [
            "activity",
            "transcript_in",
            "transcript_in",
            "tool_call",
            "transcript_in",
            "activity",
            "transcript_out",
            "interrupted",
            "activity",
        ]
        assert (evs[3].name, evs[3].call_id, evs[3].args) == ("task", "h1", {"op": "request", "text": "Work out it"})
        assert evs[4].final and evs[4].text == "Work out it"

    run(scenario)


HEARD = "thread/realtime/transcript/delta"


def handed(text, call="h1"):
    return {"type": "handoff_request", "handoff_id": call, "input_transcript": text}


async def requests_after(b, codex, *said, late=None):
    for role, text in said:
        codex.push(HEARD, role=role, delta=text)
    await asyncio.sleep(live.MISSED_AFTER_S + 0.1)
    if late:
        codex.push("thread/realtime/itemAdded", item=late)
        await asyncio.sleep(0.05)
    return [e.args["text"] for e in list(b._events._queue) if e.kind == "tool_call"]


def test_a_request_the_voice_model_answers_itself_is_handed_over_anyway(monkeypatch):
    monkeypatch.setattr(live, "MISSED_AFTER_S", 0.05)
    said = [("user", "Use the calculator"), ("user", " to add nine and five."), ("assistant", "That makes fourteen.")]
    words = "Use the calculator to add nine and five."

    async def scenario(b, codex, peers):
        # The voice model's own hand-over, arriving late, is the same request: not a second one.
        assert await requests_after(b, codex, *said, late=handed(words.upper())) == [words]

    run(scenario)


@pytest.mark.parametrize("words", ["Thank you so much", "Good morning OpenDive", "Nice one"])
def test_small_talk_is_not_handed_over(monkeypatch, words):
    monkeypatch.setattr(live, "MISSED_AFTER_S", 0.05)

    async def scenario(b, codex, peers):
        assert await requests_after(b, codex, ("user", words), ("assistant", "Sure")) == []

    run(scenario)


@pytest.mark.parametrize("reply", [None, "Mm-hmm.", " Mhm.", "Oh, I see."])
def test_a_story_told_to_someone_else_is_not_handed_over(monkeypatch, reply):
    monkeypatch.setattr(live, "MISSED_AFTER_S", 0.05)
    said = [("user", "So then I told my sister about lunch")] + ([("assistant", reply)] if reply else [])

    async def scenario(b, codex, peers):
        assert await requests_after(b, codex, *said) == []

    run(scenario)


def test_a_reply_that_starts_slowly_is_judged_when_it_is_complete(monkeypatch):
    monkeypatch.setattr(live, "MISSED_AFTER_S", 0.05)

    async def scenario(b, codex, peers):
        assert await requests_after(b, codex, ("user", "Add nine and five"), ("assistant", "Okay,")) == []
        codex.push(HEARD, role="assistant", delta=" fourteen.")
        codex.push("thread/realtime/transcript/done", role="assistant", text="Okay, fourteen.")
        await asyncio.sleep(0.05)
        assert [e.args["text"] for e in list(b._events._queue) if e.kind == "tool_call"] == ["Add nine and five"]

    run(scenario)


def test_codex_never_works_on_the_request_itself():
    async def scenario(b, codex, peers):
        codex.push("turn/started", turn={"id": "U"})
        codex.out.put_nowait({"id": 99, "method": "item/tool/call", "params": {"threadId": "T", "tool": "x"}})
        while not (codex.calls("turn/interrupt") and any(m.get("id") == 99 for m in codex.sent)):
            await asyncio.sleep(0.01)
        assert codex.calls("turn/interrupt") == [{"threadId": "T", "turnId": "U"}]
        assert next(m for m in codex.sent if m.get("id") == 99)["error"]["code"] == -32601

    run(scenario)


def test_no_frame_is_ever_sent_and_notes_are_short():
    async def scenario(b, codex, peers):
        assert await b.send_frame(None) is False
        await b.send_tool_result("h1", "task", {"ok": True})
        assert not codex.calls("thread/realtime/appendText")
        await b.send_tool_result("h1", "task", {"ok": False, "error": "é" * 900})
        note = codex.calls("thread/realtime/appendText")[0]
        assert note["role"] == "developer" and len(note["text"].encode()) <= live.CONTEXT_BYTES

    run(scenario)


def test_silence_between_replies_is_not_played():
    async def scenario(b, codex, peers):
        quiet, loud = bytes(960), array.array("h", [4000] * 480).tobytes()
        peers[0].on_audio(quiet)
        assert b._events.empty()
        peers[0].on_audio(loud)
        peers[0].on_audio(quiet)  # the tail of a word is kept
        assert [e.audio for e in await take(b, 2)] == [loud, quiet]

    run(scenario)


@pytest.mark.parametrize("how", ["closed", "link", "codex"])
def test_losing_the_session_ends_live_mode_with_a_reason(how):
    async def scenario(b, codex, peers):
        if how == "closed":
            codex.push("thread/realtime/closed", reason="expired")
        elif how == "link":
            peers[0].lost.set()
        else:
            await codex.close()
        error, closed = await take(b, 2)
        assert error.kind == "error" and error.text and closed.kind == "closed"

    run(scenario)


@pytest.mark.parametrize(
    "kw, says",
    [(dict(account="apiKey"), "signed in with ChatGPT"), (dict(on_start="error"), "not available on this plan")],
)
def test_a_session_that_cannot_start_says_why_and_cleans_up(kw, says):
    async def scenario(b, codex, peers):
        with pytest.raises(ProviderError, match=says):
            await b.connect("", ())
        await b.close()
        assert peers[0].closed

    run(scenario, connect=False, **kw)


def test_a_blocked_network_times_out(monkeypatch):
    monkeypatch.setattr(live, "CONNECT_TIMEOUT_S", 0.05)

    async def scenario(b, codex, peers):
        with pytest.raises(ProviderError, match="firewall or VPN"):
            await b.connect("", ())

    run(scenario, connect=False, on_start="nothing")


def test_the_spec_selects_this_backend():
    b = make_backend("chatgpt-live:", Config(codex_bin="/nonexistent/codex"), silence_ms=300)
    assert b.name == "chatgpt-live:default" and b.hands_over and not b.wants_frames


def test_audio_crosses_a_real_webrtc_connection():
    pytest.importorskip("aiortc")
    from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription

    async def go():
        here, far = live.WebRTCPeer(), RTCPeerConnection(RTCConfiguration(iceServers=[]))
        heard, labels = [], []
        here.on_audio = heard.append
        far.on("datachannel", lambda ch: labels.append(ch.label))
        far.on("track", lambda track: far.addTrack(track))  # send back what arrives
        tone = array.array("h", [int(12000 * math.sin(2 * math.pi * 440 * i / live.RATE)) for i in range(live.RATE)])
        try:
            await far.setRemoteDescription(RTCSessionDescription(await here.offer(), "offer"))
            await far.setLocalDescription(await far.createAnswer())
            await here.answer(far.localDescription.sdp)
            await asyncio.wait_for(here.opened.wait(), 10)
            for i in range(60):
                here.send_audio(tone[i * 480 % 24000 :][:480].tobytes())
                await asyncio.sleep(0.02)
            loud = [p for p in heard if max(array.array("h", p), default=0) > 4000]
            assert len(loud) > 15 and labels == ["oai-events"]
        finally:
            await here.close()
            await far.close()

    asyncio.run(go())


def test_late_mic_audio_is_dropped_not_queued():
    pytest.importorskip("aiortc")

    async def go():
        mic = live.make_mic_track()
        mic.feed(b"\1\0" * 24000)
        assert mic.dropped_bytes == 48000 - live.MAX_BACKLOG_BYTES
        frame = await mic.recv()
        assert (frame.sample_rate, frame.samples) == (24000, 480)

    asyncio.run(go())
