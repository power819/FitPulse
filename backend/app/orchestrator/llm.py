"""
LLM abstraction for the Agent loop.
Issue #16 (林祺皓) — 工具调用 / 流程编排

The engine only depends on ``stream_turn`` so tests can inject a fake model and
the Anthropic SDK stays an implementation detail.
"""
from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.config import settings


class LLMUnavailable(Exception):
    """Raised when no model can be reached; the engine degrades gracefully."""


@dataclass(frozen=True)
class LLMTextDelta:
    text: str


@dataclass(frozen=True)
class LLMToolUse:
    call_id: str
    name: str
    args: dict[str, Any]


@dataclass
class LLMUsage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True)
class LLMStreamEnd:
    stop_reason: str | None = None
    usage: LLMUsage = field(default_factory=LLMUsage)


class LLMClient(Protocol):
    @property
    def available(self) -> bool: ...

    def stream_turn(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> AsyncIterator[Any]: ...


class AnthropicLLMClient:
    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        max_tokens: int = 2048,
        temperature: float = 0.3,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.max_tokens = max_tokens
        self.temperature = temperature

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    async def stream_turn(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> AsyncIterator[Any]:
        if not self.api_key:
            raise LLMUnavailable("ANTHROPIC_API_KEY is not configured")

        try:
            from anthropic import AsyncAnthropic

            client = AsyncAnthropic(api_key=self.api_key)
            async with client.messages.stream(
                model=self.model,
                max_tokens=self.max_tokens,
                temperature=self.temperature,
                system=system,
                messages=messages,
                tools=tools,
            ) as stream:
                usage = LLMUsage()
                stop_reason: str | None = None
                tool_buffers: dict[int, dict[str, Any]] = {}

                async for event in stream:
                    event_type = getattr(event, "type", "")
                    if event_type == "message_start":
                        usage.input_tokens = _int_attr(
                            getattr(event.message, "usage", None), "input_tokens"
                        )
                    elif event_type == "content_block_start":
                        block = getattr(event, "content_block", None)
                        if getattr(block, "type", "") == "tool_use":
                            tool_buffers[event.index] = {
                                "call_id": getattr(block, "id", ""),
                                "name": getattr(block, "name", ""),
                                "json": "",
                            }
                    elif event_type == "content_block_delta":
                        delta = getattr(event, "delta", None)
                        delta_type = getattr(delta, "type", "")
                        if delta_type == "text_delta":
                            yield LLMTextDelta(getattr(delta, "text", ""))
                        elif delta_type == "input_json_delta":
                            buffer = tool_buffers.get(event.index)
                            if buffer is not None:
                                buffer["json"] += getattr(delta, "partial_json", "")
                    elif event_type == "content_block_stop":
                        buffer = tool_buffers.pop(event.index, None)
                        if buffer is not None:
                            yield LLMToolUse(
                                call_id=buffer["call_id"],
                                name=buffer["name"],
                                args=_parse_args(buffer["json"]),
                            )
                    elif event_type == "message_delta":
                        usage.output_tokens = max(
                            usage.output_tokens,
                            _int_attr(getattr(event, "usage", None), "output_tokens"),
                        )
                        delta = getattr(event, "delta", None)
                        stop_reason = getattr(delta, "stop_reason", stop_reason)
                    elif event_type == "message_stop":
                        yield LLMStreamEnd(stop_reason=stop_reason, usage=usage)
        except LLMUnavailable:
            raise
        except Exception as exc:
            raise LLMUnavailable(str(exc)) from exc


class NullLLMClient:
    """Used when no API key is configured; the engine returns a fallback reply."""

    @property
    def available(self) -> bool:
        return False

    async def stream_turn(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> AsyncIterator[Any]:
        raise LLMUnavailable("LLM client is not configured")
        yield  # pragma: no cover - keeps this an async generator


def build_llm_client() -> LLMClient:
    if settings.ANTHROPIC_API_KEY:
        return AnthropicLLMClient(
            api_key=settings.ANTHROPIC_API_KEY,
            model=settings.ANTHROPIC_MODEL,
            max_tokens=settings.ANTHROPIC_MAX_TOKENS,
        )
    return NullLLMClient()


def _int_attr(obj: object, name: str) -> int:
    value = getattr(obj, name, 0)
    return int(value) if isinstance(value, (int, float)) else 0


def _parse_args(raw: str) -> dict[str, Any]:
    if not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}
