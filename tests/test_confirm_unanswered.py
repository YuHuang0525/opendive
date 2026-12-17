"""A confirmation nobody answers, in a voice conversation.

Seen live: "Now click reply in a thread." with no safety-checker key. The
offline checker reads "reply" as sending, so the click asks first; the pill
waits a few seconds and takes silence as no. The task then ended with "command
failed or denied" and the user never learned an answer was wanted.
"""

import asyncio
import json

from freefall.providers.fake import FakeProvider
from freefall.server.dispatch import NEEDS_OK, NO_OK

from brain_host import as_brain_host
from test_elements import client
from test_server import send


class Voice:
    """A Live session whose backend only transcribes (live/deepgram.py)."""

    class backend:
        silent = True
        hands_over = True

    def cancel_tools(self):
        return []

    async def close(self):
        pass


async def unanswered(monkeypatch, voice):
    planner = FakeProvider(script=['click 30 30\ndone "clicked"\n'])
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: planner)
    as_brain_host(monkeypatch, "macos")
    seen = []
    async with client(decider="local") as (ws, s):
        if voice:
            s.live = Voice()
        await send(ws, "input.text.append", text="Now click reply in a thread.")
        async with asyncio.timeout(5):
            while True:
                event = json.loads(await ws.recv())
                kind, data = event["type"], event["data"]
                seen.append((kind, data))
                if kind == "computer.commands":
                    raise AssertionError("the click ran without an answer")
                if kind == "confirm.request":
                    await send(ws, "confirm.reply", confirm_id=data["confirm_id"], approved=False)
                elif kind == "task.updated" and data.get("state") in ("done", "failed", "stopped", "cancelled"):
                    s.live = None
                    return seen


def test_an_unanswered_confirmation_says_what_was_missing(monkeypatch):
    seen = asyncio.run(unanswered(monkeypatch, voice=False))
    kinds = [kind for kind, _ in seen]
    assert "confirm.request" in kinds and "say" not in kinds  # typed: the pill is on the screen they look at
    assert [data["message"] for kind, data in seen if kind == "error"] == [f"Task stopped: {NO_OK}"]


def test_a_voice_conversation_hears_that_an_answer_is_wanted(monkeypatch):
    seen = asyncio.run(unanswered(monkeypatch, voice=True))
    kinds = [kind for kind, _ in seen]
    assert [data["text"] for kind, data in seen if kind == "say"] == [NEEDS_OK]
    assert kinds.index("say") < kinds.index("confirm.request")
    assert [data["message"] for kind, data in seen if kind == "error"] == [f"Task stopped: {NO_OK}"]
