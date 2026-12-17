"""Head start: ask the planner before the request is confirmed.

With the WebRTC voice session the user's words arrive while they speak, but the
voice model confirms the request (hands it over) some time after the last word.
`HeadStart` sends the planner request as soon as the words settle and keeps the
reply. When the task then starts, `HeadStartProvider` gives the brain that reply
only if the brain's own first request is the same one: same words, same
screenshot, same app state. Otherwise the early reply is dropped and the
request goes out as usual.

Nothing here acts or shows anything. The reply is text until the brain asks for
it, and from there it takes the normal path: line parser, safety gate, mode.
What a wrong guess costs is one planner request (usage, and one screenshot sent
to the planner's provider).
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Sequence
from typing import Any

from ..providers.base import Message, ProviderError
from ..types import Frame, ToolSpec

# "#12 [active] title" in the task list: the number is not known before the task
# exists and says nothing about what to do.
_ACTIVE_TASK = re.compile(r"^#\d+ (?=\[active\] )", re.M)


def spoken_words(text: str) -> str:
    """The words alone, so case and punctuation do not make a request differ."""
    return " ".join(re.findall(r"\w+", text.casefold()))


def request_key(messages: Sequence[Message], images: Sequence[Frame], max_tokens: int) -> tuple:
    return (
        tuple((m.role, _ACTIVE_TASK.sub("# ", m.content)) for m in messages),
        tuple(f.jpeg for f in images),
        max_tokens,
    )


class HeadStart:
    """One planner request in flight, its reply kept until it is used or dropped."""

    def __init__(self, provider: Any, task: str, messages: list[Message], images: list[Frame], max_tokens: int):
        self.provider = provider
        self.task = task
        self.key = request_key(messages, images, max_tokens)
        self.error: Exception | None = None
        self._chunks: list[str] = []
        self._more = asyncio.Event()
        self._job = asyncio.create_task(self._read(messages, images, max_tokens))

    async def _read(self, messages: list[Message], images: list[Frame], max_tokens: int) -> None:
        try:
            async for chunk in self.provider.stream(messages, images=images, max_tokens=max_tokens):
                self._chunks.append(chunk)
                self._more.set()
        except asyncio.CancelledError:
            self.error = ProviderError("the early request was dropped")  # never half a reply
            raise
        except Exception as exc:
            self.error = exc
        finally:
            self._more.set()

    async def chunks(self) -> AsyncIterator[str]:
        """The reply from its start, then the rest as it arrives."""
        i = 0
        try:
            while True:
                while i < len(self._chunks):
                    i += 1
                    yield self._chunks[i - 1]
                if self._job.done():
                    if self.error is not None:
                        raise self.error
                    return
                self._more.clear()
                if i == len(self._chunks) and not self._job.done():
                    await self._more.wait()
        finally:
            self.drop()

    def drop(self) -> None:
        self._job.cancel()


class HeadStartProvider:
    """A planner provider whose first request may already be answered."""

    def __init__(self, provider: Any, head: HeadStart):
        self._provider = provider
        self._head: HeadStart | None = head
        self._used: Any = None  # the early request's provider: its clocks are the ones that count
        self.hit: bool | None = None  # None until the first request

    def __getattr__(self, name: str) -> Any:
        return getattr(self._provider, name)

    @property
    def timing(self) -> Any:
        return getattr(self._used or self._provider, "timing", None)

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        head, self._head, self._used = self._head, None, None
        if head is not None:
            self.hit = not tools and head.error is None and head.key == request_key(messages, images, max_tokens)
            if self.hit:
                self._used = head.provider
                started = False
                try:
                    async for chunk in head.chunks():
                        started = True
                        yield chunk
                    return
                except Exception:
                    if started:  # lines may have run: the brain decides, as for any provider
                        raise
                self.hit, self._used = False, None
            head.drop()
        async for chunk in self._provider.stream(messages, images=images, tools=tools, max_tokens=max_tokens):
            yield chunk
