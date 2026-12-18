"""Flux wire and turn handling. Synthetic audio, no API calls or OS input."""

import asyncio
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from opendive.config import Config
from opendive.live import LiveAgent, make_backend
from opendive.live.deepgram import CHUNK_BYTES, FluxBackend, request_text
from opendive.providers.base import ProviderError
from opendive.server.session import LiveStartError, Session
from opendive.types import Frame


class Socket:
    def __init__(self):
        self.incoming = asyncio.Queue()
        self.sent = []
        self.closed = False
        self.incoming.put_nowait(json.dumps({"type": "Connected"}))

    async def send(self, data):
        self.sent.append(data)

    async def recv(self):
        return await self.incoming.get()

    async def close(self):
        self.closed = True

    async def __aiter__(self):
        while (msg := await self.recv()) is not None:
            yield msg

    def turn(self, event, transcript, index=0):
        self.incoming.put_nowait(
            json.dumps(dict(type="TurnInfo", event=event, transcript=transcript, turn_index=index))
        )


def mock_connection(monkeypatch, socket):
    async def connect(url, **kwargs):
        parts = urlsplit(url)
        assert (parts.scheme, parts.netloc, parts.path) == ("wss", "api.deepgram.com", "/v2/listen")
        query = parse_qs(parts.query)
        # Names it is told to expect, each one a parameter of its own (a comma list is read as one name).
        assert query.pop("keyterm")[:3] == ["OpenDive", "Claude", "Claude Desktop"]
        assert query == dict(
            model=["flux-general-en"],
            encoding=["linear16"],
            sample_rate=["24000"],
            eot_threshold=["0.8"],  # a pause for thought is not the end of the sentence
            eager_eot_threshold=["0.5"],
        )
        assert kwargs["additional_headers"] == {"Authorization": "Token mock-key"}
        return socket

    monkeypatch.setattr("opendive.live.deepgram.connect", connect)
    monkeypatch.setenv("DEEPGRAM_API_KEY", "mock-key")


def test_missing_key_and_unsupported_models(monkeypatch):
    monkeypatch.delenv("DEEPGRAM_API_KEY", raising=False)
    with pytest.raises(ProviderError, match="DEEPGRAM_API_KEY"):
        make_backend("deepgram:", Config())
    with pytest.raises(ProviderError, match="flux-general"):
        FluxBackend("nova-3", "mock-key")
    assert FluxBackend("flux-general-multi", "mock-key").wants_frames is False


def test_any_sentence_is_a_request_and_a_leading_name_is_dropped():
    assert request_text("Click the button") == "Click the button"
    assert request_text("I told OpenDive to search") == "I told OpenDive to search"
    assert request_text("Stop the timer") == "Stop the timer"
    assert request_text("Hey, Open Dive, open Mail.") == "open Mail."
    assert request_text("Hey. Open, dive, what time is it?") == "what time is it?"
    assert request_text("Open-dive, show me.") == "show me."
    assert request_text("OpenDive: stop the timer") == "stop the timer"
    assert (
        request_text("Open, dive into the folder.") == "Open, dive into the folder."
    )  # split by a comma only after "hey"
    assert request_text("Stop!") == "Stop!"
    for nothing in ("", "Um.", "Okay, yeah.", "OpenDive.", "Hey OpenDive, um"):
        assert not request_text(nothing)


def test_caption_marks_a_turn_with_nothing_to_hand_over():
    backend = FluxBackend("flux-general-en", "mock")
    for i, (text, request) in enumerate(
        (("open Mail", "open Mail"), ("Um, okay.", ""), ("Hey Open Dive, open Mail", "open Mail"))
    ):
        turn = dict(turn_index=i, transcript=text)
        partial = backend.turn_events(dict(turn, event="Update"))
        assert next(e for e in partial if e.kind == "transcript_in").addressed is None
        events = backend.turn_events(dict(turn, event="EndOfTurn"))
        assert next(e for e in events if e.kind == "transcript_in").addressed is bool(request)
        assert [e.text for e in events if e.kind == "request"] == ([request] if request else [])


def test_live_disallowed_or_local_voice_never_connects(monkeypatch, tmp_path):
    async def run():
        ws = Socket()
        mock_connection(monkeypatch, ws)
        s = Session(Config(data_dir=str(tmp_path)))
        try:
            s.owner = False
            with pytest.raises(LiveStartError, match="not allowed"):
                await s.live_start("deepgram:flux-general-en")
            s.owner = True
            s.cfg.stt = "parakeet:v3"
            with pytest.raises(ValueError, match="voice stays on this Mac"):
                await s.live_start("deepgram:flux-general-en")
            assert s.live is None and ws.incoming.qsize() == 1
        finally:
            await s.close()

    asyncio.run(run())


def test_binary_audio_only_and_no_final_on_disconnect(monkeypatch):
    async def run():
        ws = Socket()
        mock_connection(monkeypatch, ws)
        backend = make_backend("deepgram:", Config(), silence_ms=300)
        await backend.connect("private prompt", [])
        pcm = bytes(CHUNK_BYTES // 2)
        await backend.send_audio(pcm, 24000)
        assert not ws.sent
        await backend.send_audio(pcm, 24000)
        assert not await backend.send_frame(Frame(b"private", 1, 1, 0))
        await backend.send_text("private note")
        await backend.send_tool_result("a", "task", {"private": True})
        assert ws.sent == [pcm * 2]
        ws.turn("EagerEndOfTurn", "OpenDive, open mail")
        ws.incoming.put_nowait(None)
        kinds = [e.kind async for e in backend.events()]
        assert kinds[-1] == "closed" and "draft" in kinds and "request" not in kinds
        await backend.close()
        assert ws.closed

    asyncio.run(run())


def test_connection_error_does_not_expose_response(monkeypatch):
    async def run():
        ws = Socket()
        mock_connection(monkeypatch, ws)
        ws.incoming.get_nowait()
        ws.incoming.put_nowait('{"type":"Error","description":"private"}')
        with pytest.raises(ProviderError) as exc:
            await make_backend("deepgram:", Config()).connect("", [])
        assert "private" not in str(exc.value) and ws.closed

    asyncio.run(run())


async def until(condition):
    async with asyncio.timeout(3):
        while not condition():
            await asyncio.sleep(0.005)


def test_flux_through_session(monkeypatch, tmp_path):
    from io import BytesIO

    from PIL import Image

    class Planner:
        name = "anthropic:claude-sonnet-5-5"
        supports_images = True
        supports_audio_in = False
        coordinate_space = "pixels"

        def __init__(self):
            self.requests = []
            self.aborted = False

        async def stream(self, messages, *, images=(), tools=(), max_tokens=800):
            assert images
            self.requests.append(messages[-1].content)
            if len(self.requests) == 1:
                try:
                    await asyncio.Event().wait()
                finally:
                    self.aborted = True
            yield 'say "This is a blank window."\ndone "ok"\n'

    async def run():
        ws, planner = Socket(), Planner()
        mock_connection(monkeypatch, ws)
        monkeypatch.setenv("ANTHROPIC_API_KEY", "mock-planner")
        monkeypatch.setattr("opendive.server.session.get_provider", lambda *_: planner)
        cfg = Config(
            provider=planner.name, live_provider="deepgram:", decider="local", grounder="", data_dir=str(tmp_path)
        )
        s = Session(cfg)
        events = []

        async def collect(kind, **data):
            events.append((kind, data))

        s.emit = collect
        img = BytesIO()
        Image.new("RGB", (64, 40), "white").save(img, "JPEG")
        s.ring.push(Frame(img.getvalue(), 64, 40, s.clock.now()))
        try:
            await s.live_start()
            agent = s.live
            assert isinstance(agent, LiveAgent)
            ws.turn("EndOfTurn", "Um, okay.")
            ws.turn("Update", "OpenDive, where", 1)
            ws.turn("Update", "OpenDive, what is this", 1)
            await until(lambda: agent.user_text == "OpenDive, what is this")
            assert not planner.requests and s.job is None
            ws.turn("EagerEndOfTurn", "OpenDive, what is this", 1)
            await until(lambda: len(planner.requests) == 1)
            assert s.job is None
            ws.turn("TurnResumed", "OpenDive, what is this window", 1)
            await until(lambda: planner.aborted)
            assert s.head is None and s.job is None
            ws.turn("EagerEndOfTurn", "OpenDive, what is this window?", 1)
            await until(lambda: len(planner.requests) == 2)
            assert s.job is None and "Task: what is this window?" in planner.requests[-1]
            assert "short direct reply" in planner.requests[-1] and "may not be meant for you" in planner.requests[-1]
            assert not any(kind == "say" for kind, _ in events)
            ws.turn("EndOfTurn", "OpenDive, what is this window?", 1)
            await until(lambda: s.job is not None and s.job.done())
            assert s.job_provider.hit and len(planner.requests) == 2
            assert [data["text"] for kind, data in events if kind == "say"] == ["This is a blank window."]
            assert [data["addressed"] for kind, data in events if kind == "live.transcript" and data["final"]] == [
                False,
                True,
            ]
            ws.turn("EndOfTurn", "OpenDive, another click", 1)
            ws.turn("EndOfTurn", "OpenDive, earlier click", 0)
            ws.turn("EndOfTurn", "Stop!", 2)
            await until(lambda: s.fresh_after is not None and not s.stopping and agent.user_text == "Stop!")
            assert len(planner.requests) == 2 and len(s.tasks.list()) == 1
            assert not agent.metrics.errors
            # Its own spoken reply, heard by the open microphone, is never a request.
            agent.speak = True
            ws.turn("EndOfTurn", "This is a blank window.", 3)
            await until(lambda: agent.user_text == "This is a blank window." and "own_voice" in agent.trace[-1])
            assert len(planner.requests) == 2 and len(s.tasks.list()) == 1
            # A plain sentence with no name starts a task.
            ws.turn("EndOfTurn", "What is this window?", 4)
            await until(lambda: len(s.tasks.list()) == 2)
            assert s.tasks.list()[-1].title == "What is this window?"
            ws.incoming.put_nowait(None)
            await until(lambda: s.live is None and ws.closed)
        finally:
            await s.close()

    asyncio.run(run())


def test_each_sentence_is_read_with_the_ones_before(monkeypatch, tmp_path):
    """Flux only transcribes, so nothing else carries the conversation: the
    planner gets the earlier sentences, what it answered and how each ended."""
    from io import BytesIO

    from PIL import Image

    class Planner:
        name = "anthropic:claude-sonnet-5-5"
        supports_images = True
        supports_audio_in = False
        coordinate_space = "pixels"

        def __init__(self):
            self.requests = []

        async def stream(self, messages, *, images=(), tools=(), max_tokens=800):
            self.requests.append(messages[-1].content)
            if len(self.requests) == 1:
                await asyncio.Event().wait()  # still working when the user speaks again
            yield 'say "Which window?"\ndone "asked which window"\n'

    async def run():
        ws, planner = Socket(), Planner()
        mock_connection(monkeypatch, ws)
        monkeypatch.setenv("ANTHROPIC_API_KEY", "mock-planner")
        monkeypatch.setattr("opendive.server.session.get_provider", lambda *_: planner)
        cfg = Config(
            provider=planner.name,
            live_provider="deepgram:",
            decider="local",
            grounder="",
            data_dir=str(tmp_path),
            head_start=False,
        )
        s = Session(cfg)

        async def collect(kind, **data):
            pass

        s.emit = collect
        img = BytesIO()
        Image.new("RGB", (64, 40), "white").save(img, "JPEG")
        s.ring.push(Frame(img.getvalue(), 64, 40, s.clock.now()))
        try:
            await s.live_start()
            ws.turn("EndOfTurn", "Close the window for me.", 0)
            await until(lambda: len(planner.requests) == 1)
            assert "CONVERSATION SO FAR" not in planner.requests[0]  # nothing was said before it
            ws.turn("EndOfTurn", "No, on the right side,", 1)
            await until(lambda: len(s.conversation) == 2)
            s.ring.push(Frame(img.getvalue(), 64, 40, s.clock.now()))  # a screen from after the stop
            await until(lambda: len(planner.requests) == 2 and s.job.done())
            first = "- Heard: 'Close the window for me.'; result: cut short by the words that came next"
            assert first in planner.requests[1] and "Task: No, on the right side," in planner.requests[1]
            assert "Heard: 'No, on the right side,'" not in planner.requests[1]  # not part of its own past
            ws.turn("EndOfTurn", "the game.", 2)
            await until(lambda: len(planner.requests) == 3 and s.job.done())
            second = "- Heard: 'No, on the right side,'; you said: 'Which window?'; result: asked which window"
            assert f"{first}\n{second}\n<<<END CONVERSATION>>>" in planner.requests[2]
            # Memory was never set: the conversation does not wait for it, and it ends with Live.
            assert not s.memory and len(s.conversation) == 3
            # Live can stay on for hours. A task cut short a while ago is not picked up again,
            # and what was said long ago is not this conversation.
            from opendive.server.session import CONVERSATION_TTL_S, CUT_SHORT_TTL_S, conversation_hint

            assert "result: cut short" in conversation_hint(s.conversation, s.conversation[0].at + CUT_SHORT_TTL_S)
            later = conversation_hint(s.conversation, s.conversation[0].at + CUT_SHORT_TTL_S + 1)
            assert "'Close the window for me.'; result: stopped before it finished" in later
            real = s.clock.now
            s.clock.now = lambda: real() + CONVERSATION_TTL_S + 1
            s.brain(planning=True)
            assert not s.conversation
            s.clock.now = real
            await s.live_stop()
            assert not s.conversation
        finally:
            await s.close()

    asyncio.run(run())


def test_words_heard_mid_task_go_to_the_planner_that_is_working(monkeypatch, tmp_path):
    """A new sentence used to stop whatever was running. Most are the rest of
    the request or not meant for OpenDive: the task goes on and reads them at
    its next step. If it ends first, they start as a request of their own."""
    from io import BytesIO

    from PIL import Image

    class Planner:
        name = "anthropic:claude-sonnet-5-5"
        supports_images = True
        supports_audio_in = False
        coordinate_space = "pixels"

        def __init__(self):
            self.requests = []
            self.gates = [asyncio.Event(), asyncio.Event()]

        async def stream(self, messages, *, images=(), tools=(), max_tokens=800):
            self.requests.append(messages[-1].content)
            n = len(self.requests)
            if n <= 2:
                await self.gates[n - 1].wait()
            yield [
                'note "the window is open"\n',
                'say "Closed."\ndone "closed the left one"\n',
                'done "pressed seven"\n',
            ][n - 1]

    async def run():
        ws, planner = Socket(), Planner()
        mock_connection(monkeypatch, ws)
        monkeypatch.setenv("ANTHROPIC_API_KEY", "mock-planner")
        monkeypatch.setattr("opendive.server.session.get_provider", lambda *_: planner)
        cfg = Config(
            provider=planner.name,
            live_provider="deepgram:",
            decider="local",
            grounder="",
            data_dir=str(tmp_path),
            head_start=False,
        )
        s = Session(cfg)

        async def collect(kind, **data):
            pass

        s.emit = collect
        img = BytesIO()
        Image.new("RGB", (64, 40), "white").save(img, "JPEG")
        s.ring.push(Frame(img.getvalue(), 64, 40, s.clock.now()))
        try:
            await s.live_start()
            told = lambda: [x["told_planner"] for x in s.live.trace if "told_planner" in x]  # noqa: E731
            ws.turn("EndOfTurn", "Close the window.", 0)
            await until(lambda: len(planner.requests) == 1)
            ws.turn("EndOfTurn", "The left one.", 1)
            await until(lambda: told() == ["The left one."])
            assert len(s.tasks.list()) == 1 and not s.job.done()  # still the same task, still running
            planner.gates[0].set()
            await until(lambda: len(planner.requests) == 2)
            assert "The user spoke while you were working: 'The left one.'" in planner.requests[1]
            # Heard during its last step: nothing is left to read it, so it runs next.
            ws.turn("EndOfTurn", "And press seven.", 2)
            await until(lambda: len(told()) == 2)
            planner.gates[1].set()
            await until(lambda: len(planner.requests) == 3 and s.job.done())
            assert [t.title for t in s.tasks.list()] == ["Close the window.", "And press seven."]
            assert "Task: And press seven." in planner.requests[2]
            assert [(t.heard, t.result) for t in s.conversation] == [
                ("Close the window.", "closed the left one"),
                ("The left one.", "heard while you were working on the line above"),
                ("And press seven.", "pressed seven"),
            ]
            assert s.conversation[0].said == ["Closed."]  # said after the other words had joined the conversation
        finally:
            await s.close()

    asyncio.run(run())


def test_only_a_correction_stops_the_task_at_once():
    from opendive.live.agent import corrects

    for text in (
        "No, the other one.",
        "Yeah. No. Go back.",
        "Uh, wait.",
        "Don't send it.",
        "Actually, open Safari.",
        "不是这个",
    ):
        assert corrects(text), text
    for text in ("Yep.", "The left one.", "And press seven.", "Now click reply in thread.", "Open the notes app."):
        assert not corrects(text), text
    # Chinese by the whole word: "otherwise" and "but" begin with the character for "no".
    for text in ("不是,现在去问他", "不对,是左边那个", "别点那个", "等一下", "算了"):
        assert corrects(text), text
    for text in ("不然你给他发文字", "不过先等他回复", "不知道他回了没有", "等他回复了你再操作"):
        assert not corrects(text), text


# ------------------------------------------------------------------ Nova-3
def nova(*hints):
    from opendive.live.deepgram import NovaBackend

    return NovaBackend("nova-3", "mock-key", hints)


def results(text, final=False, pause=False):
    return dict(type="Results", is_final=final, speech_final=pause, channel=dict(alternatives=[dict(transcript=text)]))


def kinds(events):
    return [(e.kind, e.text) if e.kind in ("draft", "request", "transcript_in") else e.kind for e in events]


def test_nova_is_chosen_by_name_and_takes_languages(monkeypatch):
    from opendive.live.deepgram import NovaBackend

    monkeypatch.setenv("DEEPGRAM_API_KEY", "mock-key")
    backend = make_backend("deepgram:nova-3:en+zh", Config())
    assert isinstance(backend, NovaBackend) and backend.hints == ("en", "zh")
    assert backend.name == "deepgram:nova-3:en+zh" and backend.silent and backend.hands_over
    assert make_backend("deepgram:nova-3", Config()).hints == ()
    for bad in ("deepgram:nova-3:en&keyterm=x", "deepgram:nova-2"):
        with pytest.raises(ProviderError):
            make_backend(bad, Config())

    seen = {}

    async def connect(url, **kwargs):
        seen.update(url=urlsplit(url), headers=kwargs["additional_headers"])
        return Socket()

    monkeypatch.setattr("opendive.live.deepgram.connect", connect)
    asyncio.run(backend.connect("", ()))
    query = parse_qs(seen["url"].query)
    assert seen["url"].path == "/v1/listen" and seen["headers"] == {"Authorization": "Token mock-key"}
    assert query["language"] == ["multi"] and query["language_hint"] == ["en", "zh"]
    # Words only count as a finished sentence after a second without one, which needs interim results.
    assert query["utterance_end_ms"] == ["1000"] and query["interim_results"] == ["true"]
    assert "Claude Desktop" in query["keyterm"]


def test_nova_hands_a_sentence_over_whole_after_its_pauses():
    b = nova("en", "zh")
    assert kinds(b.result_events(results("Can you"))) == ["discard_draft", "activity", ("transcript_in", "Can you")]
    # A pause is only a guess that the speaker has finished: a draft, for the head start.
    assert kinds(b.result_events(results("Can you", final=True, pause=True), now=10.0)) == [("draft", "Can you")]
    assert b.result_events(results(""), now=10.5) == []
    # More words: the guess is withdrawn and the sentence goes on.
    assert kinds(b.result_events(results("open the"))) == ["discard_draft", ("transcript_in", "Can you open the")]
    # A gap reported while words are still arriving does not cut the sentence in two.
    assert b.result_events(dict(type="UtteranceEnd", last_word_end=2.1)) == []
    done = "Can you open the 声音 settings"
    assert kinds(b.result_events(results("open the 声音 settings", final=True, pause=True), now=12.0)) == [
        ("transcript_in", done),
        ("draft", done),
    ]
    assert b.result_events(dict(type="UtteranceEnd", last_word_end=-1)) == []  # nothing new: ignored
    ended = b.result_events(dict(type="UtteranceEnd", last_word_end=4.0))
    assert kinds(ended) == [("transcript_in", done), "activity", ("request", done)]
    assert ended[0].final and ended[0].addressed
    assert b.result_events(dict(type="UtteranceEnd", last_word_end=4.0)) == []  # already handed over


def test_nova_stop_filler_and_a_confirmation_that_never_comes():
    b = nova()
    # "Stop" does not wait a second to be confirmed.
    assert kinds(b.result_events(results("Stop.", final=True, pause=True)))[-1] == ("request", "Stop.")
    # A sound with nothing to act on starts nothing, and does not stick to the next sentence.
    b.result_events(results("嗯", final=True, pause=True), now=1.0)
    assert kinds(b.result_events(dict(type="UtteranceEnd", last_word_end=1.0)))[-1] == "discard_draft"
    assert kinds(b.result_events(results("打开设置")))[-1] == ("transcript_in", "打开设置")
    b.result_events(results("打开设置", final=True, pause=True), now=5.0)
    assert b.result_events(results(""), now=6.0) == []
    assert kinds(b.result_events(results(""), now=7.6))[-1] == ("request", "打开设置")


def test_a_reply_in_chinese_heard_back_is_still_an_echo():
    from opendive.live.agent import _units

    assert _units("打开 Chrome 设置") == ["打", "开", "chrome", "设", "置"]


def test_a_correction_redirects_a_standing_task_without_restarting_it(monkeypatch, tmp_path):
    """Seen live: a task that was to keep going was replaced each time the user
    spoke, three times in a minute, and started over from nothing each time."""
    from io import BytesIO

    from PIL import Image

    class Planner:
        name = "anthropic:claude-sonnet-5-5"
        supports_images = True
        supports_audio_in = False
        coordinate_space = "pixels"
        thinking = False

        def __init__(self):
            self.requests = []
            self.gate = asyncio.Event()

        async def stream(self, messages, *, images=(), tools=(), max_tokens=800):
            self.requests.append(messages[-1].content)
            n = len(self.requests)
            if n == 2:
                await self.gate.wait()
            yield ['note "keep going: play with Claude"\n', 'note "looking"\n', 'done "asked him"\n'][min(n, 3) - 1]

    async def run():
        ws, planner = Socket(), Planner()
        mock_connection(monkeypatch, ws)
        monkeypatch.setenv("ANTHROPIC_API_KEY", "mock-planner")
        monkeypatch.setattr("opendive.server.session.get_provider", lambda *_: planner)
        cfg = Config(
            provider=planner.name,
            live_provider="deepgram:",
            decider="local",
            grounder="",
            data_dir=str(tmp_path),
            head_start=False,
        )
        s = Session(cfg)

        async def collect(kind, **data):
            pass

        s.emit = collect
        img = BytesIO()
        Image.new("RGB", (64, 40), "white").save(img, "JPEG")
        s.ring.push(Frame(img.getvalue(), 64, 40, s.clock.now()))
        try:
            await s.live_start()
            ws.turn("EndOfTurn", "跟 Claude 一起合作", 0)
            await until(lambda: len(planner.requests) == 2)
            first = s.job
            # Declared: it thinks before each step again, for the decisions it now makes alone.
            assert s.planning.standing and planner.thinking is True
            ws.turn("EndOfTurn", "不是,现在去问他怎么操作", 1)
            await until(lambda: any("told_planner" in x for x in s.live.trace))
            assert s.job is first and not first.done() and len(s.tasks.list()) == 1
            assert s.planning.interrupted.is_set()  # the reply under way is dropped, not carried out
            planner.gate.set()
            await until(lambda: len(planner.requests) == 3 and s.job.done())
            assert "The user spoke while you were working: '不是,现在去问他怎么操作'" in planner.requests[2]
            assert [t.title for t in s.tasks.list()] == ["跟 Claude 一起合作"]
        finally:
            await s.close()

    asyncio.run(run())
