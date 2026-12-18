"""A standing instruction in a voice session runs on until the user says stop.

Seen live: "when he replies, you do it in the game" got one short task of a few
steps, which ended while the user was still waiting for it to carry on.
"""

import asyncio
import json

from opendive.brain.prompt import KEEP_GOING_HINT, KEEPING_ON, KEEPING_ON_ZH
from opendive.providers.fake import FakeProvider

from brain_host import as_brain_host
from test_confirm_unanswered import Voice
from test_elements import client
from test_server import send


async def run(monkeypatch, replies, task, voice=True):
    """The task's last update, what was said aloud, the planner's requests and how many commands ran."""
    planner = FakeProvider(script=replies)
    requests = []
    stream = planner.stream

    async def recording(messages, **kw):
        requests.append(messages[-1].content)
        async for chunk in stream(messages, **kw):
            yield chunk

    planner.stream = recording
    monkeypatch.setattr("opendive.server.session.get_provider", lambda *_: planner)
    as_brain_host(monkeypatch, "macos")
    said, ran = [], 0
    async with client(decider="local") as (ws, s):
        if voice:
            s.live = Voice()
        await send(ws, "input.text.append", text=task)
        try:
            async with asyncio.timeout(20):
                while True:
                    event = json.loads(await ws.recv())
                    kind, data = event["type"], event["data"]
                    if kind == "computer.commands":
                        for c in data["cmds"]:
                            ran += 1
                            await send(
                                ws, "computer.command.results", results=[dict(cmd_id=c["cmd_id"], at=1, ok=True)]
                            )
                    elif kind == "say":
                        said.append(data["text"])
                    elif kind == "task.updated" and data.get("state") in ("done", "failed", "stopped", "cancelled"):
                        return data, said, requests, ran
        finally:
            s.live = None


LOOP = (
    ['note "keep going: act on each reply"\nwait 10\n']
    + ['say "He replied."\n', "wait 10\n"] * 6
    + ['done "told to stop"\n']
)


def test_a_declared_standing_instruction_runs_past_the_usual_turns(monkeypatch):
    update, said, requests, ran = asyncio.run(run(monkeypatch, LOOP, "When he replies, do what he says."))
    assert update["state"] == "done" and len(requests) == len(LOOP)  # 14 turns: the usual limit is 6 or 10
    # The user is told once, by the app, and a progress report does not end the task.
    assert said[0] == KEEPING_ON and said.count(KEEPING_ON) == 1 and said.count("He replied.") == 6
    assert KEEP_GOING_HINT in requests[0] and "of 60." in requests[-1]


def test_the_notice_is_in_chinese_for_a_request_in_chinese(monkeypatch):
    update, said, _, _ = asyncio.run(run(monkeypatch, LOOP[:1] + LOOP[-1:], "他回复了你就去操作"))
    assert update["state"] == "done" and said == [KEEPING_ON_ZH]


def test_without_the_declaration_a_task_ends_at_the_usual_limit(monkeypatch):
    update, said, requests, _ = asyncio.run(run(monkeypatch, ["wait 10\n"] * 30, "Close the window."))
    assert update["state"] != "done" and len(requests) <= 10 and KEEPING_ON not in said


def test_only_a_voice_session_can_keep_going(monkeypatch):
    # Typed, there is no open microphone to hear "stop": the note is just a note.
    update, said, requests, _ = asyncio.run(run(monkeypatch, LOOP, "When he replies, do what he says.", voice=False))
    assert KEEPING_ON not in said and len(requests) <= 10 and KEEP_GOING_HINT not in requests[0]
