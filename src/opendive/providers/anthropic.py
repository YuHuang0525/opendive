"""Anthropic Messages API (streaming SSE) over httpx."""

from __future__ import annotations

import re
from typing import Any, AsyncIterator, Sequence

from ._http import sse_json
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec

API_VERSION = "2023-06-01"

# Claude 4.6 and later think before they answer, and some of them cannot be told
# not to. Thinking counts against max_tokens, so the brain's small limit (meant
# for a few command lines) could run out before the first line. This leaves room;
# only what is written is billed.
THINKING_ROOM = 8000
_VERSION = re.compile(r"claude-(opus|sonnet|haiku|fable|mythos)-(\d{1,2})(?:-(\d{1,2}))?(?!\d)")


def takes_effort(model: str) -> bool:
    """Whether `output_config.effort` may be sent. Older models refuse it; a
    model this cannot place gets the plain request every model accepts."""
    m = _VERSION.match(model)
    if m is None:
        return False
    version = (int(m[2]), int(m[3] or 0))
    return version >= ((4, 5) if m[1] == "opus" else (4, 6))


def skips_thinking(model: str, effort: str) -> bool:
    """Whether thinking can be switched off for `model`. Sonnet 5.5 refuses
    `disabled` and takes `between_tools` in its place, at effort high or below."""
    return model.startswith("claude-sonnet-5-5") and effort not in ("xhigh", "max")


def build_payload(
    model: str,
    messages: list[Message],
    images: Sequence[Frame],
    max_tokens: int,
    effort: str = "",
    thinking: bool = True,
) -> dict:
    system = "\n\n".join(m.content for m in messages if m.role == "system")
    convo: list[dict] = []
    for m in messages:
        if m.role == "system":
            continue
        convo.append({"role": m.role, "content": [{"type": "text", "text": m.content}]})
    if images:
        if not convo or convo[-1]["role"] != "user":
            convo.append({"role": "user", "content": []})
        blocks = [
            {"type": "image", "source": {"type": "base64", "media_type": f.mime, "data": f.b64()}} for f in images
        ]
        # Images before the text of the last user turn, as Anthropic recommends.
        convo[-1]["content"] = blocks + convo[-1]["content"]
    payload: dict[str, Any] = {"model": model, "max_tokens": max_tokens, "messages": convo, "stream": True}
    if takes_effort(model):
        payload["max_tokens"] = max(max_tokens, THINKING_ROOM)
        if effort:
            payload["output_config"] = {"effort": effort}
    if not thinking and skips_thinking(model, effort):
        payload["thinking"] = {"type": "between_tools"}
    if system:
        # The same on every turn of a task, unlike the screenshot after it: read
        # from the cache, it costs less and the reply starts sooner.
        payload["system"] = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
    return payload


def check_stop(delta: Any) -> None:
    """Raise when the reply did not end by itself. Its last line may be half a
    command, and half of `scroll 0 50` is `scroll 0 5`: that must never run."""
    if not isinstance(delta, dict):
        return
    reason = delta.get("stop_reason")
    if reason == "refusal":
        details = delta.get("stop_details")
        category = details.get("category") if isinstance(details, dict) else None
        why = f" ({category})" if isinstance(category, str) and category.isidentifier() else ""
        raise ProviderError(f"Claude declined this request{why}. Try asking in other words, or pick another model")
    if reason in ("max_tokens", "model_context_window_exceeded"):
        raise ProviderError("Claude's reply was cut off at its length limit, so the rest of the step was not run")


class AnthropicProvider:
    supports_images = True
    supports_audio_in = False

    def __init__(self, model: str, api_key: str | None, base_url: str, effort: str = "", thinking: bool = True):
        self.model = model
        self.effort = effort
        self.thinking = thinking
        self.name = f"anthropic:{model}"
        self._key = api_key
        self.base_url = base_url
        self.timing = StreamTiming()

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        if not self._key:
            raise ProviderError("no Anthropic API key (set ANTHROPIC_API_KEY)")
        self.timing = StreamTiming()
        headers = {"x-api-key": self._key, "anthropic-version": API_VERSION, "content-type": "application/json"}
        payload = build_payload(self.model, messages, images, max_tokens, self.effort, self.thinking)
        async for ev in sse_json(
            f"{self.base_url}/messages", headers=headers, payload=payload, timing=self.timing, base_url=self.base_url
        ):
            kind = ev.get("type")
            if kind == "content_block_delta":
                delta = ev.get("delta")
                if not isinstance(delta, dict):
                    raise ProviderError("Anthropic sent an invalid content block delta")
                if delta.get("type") != "text_delta":
                    continue
                text = delta.get("text")
                if not isinstance(text, str):
                    raise ProviderError("Anthropic sent an invalid content block delta")
                if text:
                    self.timing.mark_token()
                    yield text
            elif kind == "message_start":
                usage = ev.get("message", {}).get("usage", {})
                # input_tokens leaves out what the cache wrote or served.
                parts = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
                counts = [usage[k] for k in parts if isinstance(usage.get(k), int)]
                self.timing.input_tokens = sum(counts) if counts else None
            elif kind == "message_delta":
                self.timing.output_tokens = ev.get("usage", {}).get("output_tokens")
                check_stop(ev.get("delta"))
            elif kind == "error":
                raise ProviderError(f"Anthropic error: {ev.get('error', {}).get('type', 'unknown')}")
            elif kind == "message_stop":
                self.timing.mark_done()
                return
        raise ProviderError("Anthropic stream ended before message_stop")


def create(model: str, config) -> AnthropicProvider:
    effort = getattr(config, "claude_effort", "low")
    thinking = getattr(config, "claude_thinking", False)
    return AnthropicProvider(model, config.api_key("anthropic"), config.base_url("anthropic"), effort, thinking)
