"""Head start: the early planner reply is used only for an identical request."""

import asyncio
from io import BytesIO

import pytest
from PIL import Image

from freefall.brain.head_start import HeadStart, HeadStartProvider, request_key, spoken_words
from freefall.config import Config
from freefall.live.agent import LiveAgent
from freefall.live.base import LiveEvent
from freefall.providers.base import Message, ProviderError
from freefall.server.session import Session
from freefall.types import Frame

MSGS = [Message("system", "S"), Message("user", "Task: a\nTasks:\n#0 [active] a")]


def jpeg(color="white"):
    b = BytesIO()
    Image.new("RGB", (64, 40), color).save(b, "JPEG")
    return b.getvalue()


def frame(color="white", seq=1):
    return Frame(jpeg(color), 64, 40, 0.0, seq=seq)


class Planner:
    """Counts requests; the reply waits for `go` after its first line."""

    name = "test:planner"
    supports_images = True
    supports_audio_in = False
    coordinate_space = "pixels"

    def __init__(self, fail=0):
        self.requests, self.closed, self.fail = [], 0, fail
        self.go = asyncio.Event()

    async def stream(self, messages, *, images=(), tools=(), max_tokens=800):
        self.requests.append((messages, list(images)))
        try:
            if len(self.requests) <= self.fail:
                raise ProviderError("down")
            yield "click 10 10\n"
            await self.go.wait()
            yield 'done "ok"\n'
        finally:
            self.closed += 1


async def read(p, messages=MSGS, images=(), max_tokens=800):
    return "".join([c async for c in p.stream(messages, images=images, max_tokens=max_tokens)])


def test_an_identical_request_uses_the_early_reply():
    async def go():
        p = Planner()
        head = HeadStart(p, "a", MSGS, [frame()], 800)
        await asyncio.sleep(0)
        p.go.set()
        wrapped = HeadStartProvider(p, head)
        real = [MSGS[0], Message("user", "Task: a\nTasks:\n#17 [active] a")]  # only the task number differs
        assert await read(wrapped, real, [frame()]) == 'click 10 10\ndone "ok"\n'
        assert wrapped.hit is True and len(p.requests) == 1
        await read(wrapped, real, [frame()])  # later turns are ordinary requests
        assert len(p.requests) == 2

    asyncio.run(go())


@pytest.mark.parametrize(
    "messages, images, max_tokens",
    [
        ([MSGS[0], Message("user", "Task: b\nTasks:\n#0 [active] b")], [frame()], 800),
        (MSGS, [frame("black")], 800),
        (MSGS, [frame()], 400),
    ],
)
def test_any_difference_drops_the_early_reply(messages, images, max_tokens):
    async def go():
        p = Planner()
        head = HeadStart(p, "a", MSGS, [frame()], 800)
        await asyncio.sleep(0)
        p.go.set()
        wrapped = HeadStartProvider(p, head)
        assert await read(wrapped, messages, images, max_tokens) == 'click 10 10\ndone "ok"\n'
        assert wrapped.hit is False and len(p.requests) == 2

    asyncio.run(go())


def test_a_failed_or_dropped_head_start_falls_back_to_a_normal_request():
    async def go():
        for dropped in (False, True):
            p = Planner(fail=0 if dropped else 1)
            head = HeadStart(p, "a", MSGS, [], 800)
            await asyncio.sleep(0)
            if dropped:
                head.drop()
            await asyncio.sleep(0)
            p.go.set()
            wrapped = HeadStartProvider(p, head)
            assert await read(wrapped) == 'click 10 10\ndone "ok"\n'
            assert wrapped.hit is False and len(p.requests) == 2 and p.closed == 2

    asyncio.run(go())


def test_stopping_the_reader_stops_the_early_request():
    async def go():
        p = Planner()
        wrapped = HeadStartProvider(p, HeadStart(p, "a", MSGS, [], 800))
        stream = wrapped.stream(MSGS)
        assert await anext(stream) == "click 10 10\n"
        await stream.aclose()
        await asyncio.sleep(0.01)
        assert p.closed == 1

    asyncio.run(go())


def test_request_key_ignores_only_the_active_tasks_number():
    other = [MSGS[0], Message("user", MSGS[1].content + "\n#3 [queued] b")]
    assert request_key(MSGS, [], 1) != request_key(other, [], 1)
    assert spoken_words("Open the  Calculator, please!") == "open the calculator please"


# ----------------------------------------------------------------- in a session
class Voice:
    name, model, max_fps, audio_rate, prefers_crops = "chatgpt-live:default", "", 1.0, 24000, False
    wants_frames, hands_over = False, True

    def __init__(self):
        self.q, self.notes, self.results = asyncio.Queue(), [], []

    async def connect(self, system, tools): ...
    async def close(self): ...

    async def send_text(self, text):
        self.notes.append(text)

    async def send_tool_result(self, call_id, name, result):
        self.results.append(result)

    async def events(self):
        while True:
            yield await self.q.get()

    def say(self, *words, final=None):
        self.q.put_nowait(LiveEvent("activity", active=True))
        for w in words:
            self.q.put_nowait(LiveEvent("transcript_in", text=w))
        if final is not None:
            self.q.put_nowait(LiveEvent("transcript_in", text=final, final=True))

    def hand_over(self, text, call="h1"):
        self.q.put_nowait(LiveEvent("tool_call", call_id=call, name="task", args={"op": "request", "text": text}))


def session_test(monkeypatch, tmp_path, scenario, **cfg):
    async def go():
        planner = Planner()
        monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
        s = Session(Config(provider="chatgpt:", decider="local", grounder="", data_dir=str(tmp_path), **cfg))
        s.ring.push(Frame(jpeg(), 64, 40, s.clock.now()))
        voice = Voice()
        s.live = LiveAgent(s, voice, None, None)
        await s.live.start()
        try:
            await asyncio.wait_for(scenario(s, voice, planner), 10)
        finally:
            await s.close()

    asyncio.run(go())


async def until(check):
    while not check():
        await asyncio.sleep(0.01)


def test_the_planner_starts_before_the_request_is_handed_over(monkeypatch, tmp_path):
    async def scenario(s, voice, planner):
        voice.say("Work out", " twelve", " times seven")
        await until(lambda: planner.requests)
        assert s.job is None and s.tasks.active() is None and not s.turn_busy()  # nothing has started
        planner.go.set()
        voice.hand_over("Work out twelve times seven.")
        await until(lambda: s.job is not None and s.job.done())
        assert len(planner.requests) == 1
        assert voice.results == [voice.results[0]] and voice.results[0]["ok"]
        await until(lambda: voice.notes)
        assert "done" in voice.notes[0]

    session_test(monkeypatch, tmp_path, scenario)


def test_a_different_request_is_planned_on_its_own(monkeypatch, tmp_path):
    async def scenario(s, voice, planner):
        voice.say("Work out", " that sum")
        await until(lambda: planner.requests)
        planner.go.set()
        voice.hand_over("Work out twelve times seven")
        await until(lambda: s.job is not None and s.job.done())
        assert len(planner.requests) == 2
        assert "Task: Work out twelve times seven" in planner.requests[1][0][1].content

    session_test(monkeypatch, tmp_path, scenario)


def test_speech_that_is_never_handed_over_starts_nothing(monkeypatch, tmp_path):
    async def scenario(s, voice, planner):
        voice.say("I had a lovely", " lunch today", final="I had a lovely lunch today")
        await until(lambda: planner.requests)
        await s.live_stop()
        await asyncio.sleep(0.01)
        assert s.job is None and s.tasks.list() == [] and planner.closed == 1

    session_test(monkeypatch, tmp_path, scenario)


def test_head_start_can_be_turned_off_and_is_capped(monkeypatch, tmp_path):
    async def off(s, voice, planner):
        voice.say("Work out", " twelve times seven", final="Work out twelve times seven")
        await asyncio.sleep(0.6)
        assert not planner.requests

    async def capped(s, voice, planner):
        voice.q.put_nowait(LiveEvent("activity", active=True))
        for text in ("one two", "one two three", "one two three four", "one two three four five"):
            voice.q.put_nowait(LiveEvent("transcript_in", text=text, final=True))
            await asyncio.sleep(0.05)
        assert len(planner.requests) == 2

    session_test(monkeypatch, tmp_path, off, head_start=False)
    session_test(monkeypatch, tmp_path, capped)


def test_saying_stop_stops_without_waiting_for_the_voice_model(monkeypatch, tmp_path):
    async def scenario(s, voice, planner):
        voice.hand_over("Work out twelve times seven")
        await until(lambda: planner.requests and s.turn_busy())
        voice.say("Stop")
        await until(lambda: not s.turn_busy())
        assert s.job.cancelled() and len(planner.requests) == 1

    session_test(monkeypatch, tmp_path, scenario)


def test_a_correction_replaces_the_running_request(monkeypatch, tmp_path):
    async def scenario(s, voice, planner):
        voice.hand_over("Work out twelve times seven", "h1")
        await until(lambda: planner.requests and s.turn_busy())
        first = s.job
        voice.hand_over("No, work out twelve times eight instead", "h2")
        await until(lambda: s.job is not first and s.turn_busy())
        assert first.cancelled()
        assert s.tasks.active().title == "No, work out twelve times eight instead"

    session_test(monkeypatch, tmp_path, scenario)


def test_other_words_leave_the_running_request_running(monkeypatch, tmp_path):
    async def scenario(s, voice, planner):
        voice.hand_over("Work out twelve times seven", "h1")
        await until(lambda: planner.requests and s.turn_busy())
        first = s.job
        voice.hand_over("And then close the calculator", "h2")
        await until(lambda: any("told_planner" in x for x in s.live.trace))
        assert s.job is first and not first.done()
        assert s.tasks.active().title == "Work out twelve times seven"

    session_test(monkeypatch, tmp_path, scenario)


def test_the_planner_is_told_that_overheard_words_may_not_be_a_request(monkeypatch, tmp_path):
    async def scenario(s, voice, planner):
        async def stream(messages, *, images=(), tools=(), max_tokens=800):
            planner.requests.append((messages, list(images)))
            yield 'done "not a request"\n'

        planner.stream = stream
        voice.hand_over("I really loved that movie we saw")
        await until(lambda: s.job is not None and s.job.done())
        assert "may not be meant for you" in planner.requests[0][0][1].content
        await asyncio.sleep(0.05)
        assert voice.notes == []  # nothing to announce

    session_test(monkeypatch, tmp_path, scenario)
