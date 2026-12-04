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

import httpx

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


def _anthropic_messages_to_openai(
    system: str, messages: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """把 engine 传入的 Anthropic 风格 messages（content 为 block 数组）转成 OpenAI 风格。"""
    result: list[dict[str, Any]] = []
    if system:
        result.append({"role": "system", "content": system})

    for msg in messages:
        role = msg.get("role")
        content = msg.get("content")
        if role == "assistant":
            text_parts: list[str] = []
            tool_calls: list[dict[str, Any]] = []
            if isinstance(content, list):
                for block in content:
                    block_type = block.get("type")
                    if block_type == "text":
                        text_parts.append(block.get("text", ""))
                    elif block_type == "tool_use":
                        tool_calls.append(
                            {
                                "id": block.get("id", ""),
                                "type": "function",
                                "function": {
                                    "name": block.get("name", ""),
                                    "arguments": json.dumps(
                                        block.get("input", {}), ensure_ascii=False
                                    ),
                                },
                            }
                        )
            elif isinstance(content, str):
                text_parts.append(content)
            entry: dict[str, Any] = {
                "role": "assistant",
                "content": "".join(text_parts) or "",
            }
            if tool_calls:
                entry["tool_calls"] = tool_calls
            result.append(entry)
        elif role == "user":
            if isinstance(content, list):
                text_parts: list[str] = []
                tool_results: list[dict[str, Any]] = []
                for block in content:
                    block_type = block.get("type")
                    if block_type == "text":
                        text_parts.append(block.get("text", ""))
                    elif block_type == "tool_result":
                        tool_results.append(
                            {
                                "role": "tool",
                                "tool_call_id": block.get("tool_use_id", ""),
                                "content": block.get("content", ""),
                            }
                        )
                if text_parts:
                    result.append({"role": "user", "content": "".join(text_parts)})
                result.extend(tool_results)
            else:
                result.append({"role": "user", "content": content or ""})
    return result


def _anthropic_tools_to_openai(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把 Anthropic 风格 tools（name/description/input_schema）转成 OpenAI function calling 格式。"""
    return [
        {
            "type": "function",
            "function": {
                "name": tool.get("name", ""),
                "description": tool.get("description", ""),
                "parameters": tool.get("input_schema", {}),
            },
        }
        for tool in (tools or [])
    ]


class OpenAICompatibleLLMClient:
    """OpenAI 兼容 /chat/completions 客户端（阿里云百炼 DeepSeek / 各类中转站）。

    与 AnthropicLLMClient 一样实现 ``stream_turn`` 并产出中立事件，engine 无感知。
    """

    def __init__(
        self,
        api_key: str,
        model: str,
        *,
        api_base: str = "https://dashscope.aliyuncs.com/compatible-mode/v1",
        max_tokens: int = 2048,
        temperature: float = 0.3,
        timeout: float = 120.0,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.api_base = api_base.rstrip("/")
        self.max_tokens = max_tokens
        self.temperature = temperature
        self.timeout = timeout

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
            raise LLMUnavailable("LLM_API_KEY is not configured")

        openai_messages = _anthropic_messages_to_openai(system, messages)
        openai_tools = _anthropic_tools_to_openai(tools)
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": openai_messages,
            "max_tokens": self.max_tokens,
            "temperature": self.temperature,
            "stream": True,
        }
        if openai_tools:
            payload["tools"] = openai_tools

        headers = {"Authorization": f"Bearer {self.api_key}"}
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                async with client.stream(
                    "POST",
                    f"{self.api_base}/chat/completions",
                    json=payload,
                    headers=headers,
                ) as resp:
                    if resp.status_code != 200:
                        body = (await resp.aread()).decode("utf-8", "replace")
                        raise LLMUnavailable(f"LLM HTTP {resp.status_code}: {body[:300]}")
                    usage = LLMUsage()
                    stop_reason: str | None = None
                    tool_buffers: dict[int, dict[str, str]] = {}

                    async for line in resp.aiter_lines():
                        if not line or not line.startswith("data:"):
                            continue
                        data = line[len("data:"):].strip()
                        if data == "[DONE]":
                            break
                        try:
                            obj = json.loads(data)
                        except json.JSONDecodeError:
                            continue
                        u = obj.get("usage") or {}
                        if u.get("prompt_tokens") is not None:
                            usage.input_tokens = int(u["prompt_tokens"])
                        if u.get("completion_tokens") is not None:
                            usage.output_tokens = int(u["completion_tokens"])
                        choices = obj.get("choices") or []
                        if not choices:
                            continue
                        choice = choices[0]
                        delta = choice.get("delta") or {}
                        finish = choice.get("finish_reason")
                        content = delta.get("content")
                        if content:
                            yield LLMTextDelta(content)
                        for tc in delta.get("tool_calls") or []:
                            idx = int(tc.get("index", 0))
                            buf = tool_buffers.setdefault(
                                idx, {"id": "", "name": "", "args": ""}
                            )
                            if tc.get("id"):
                                buf["id"] = tc["id"]
                            fn = tc.get("function") or {}
                            if fn.get("name"):
                                buf["name"] = fn["name"]
                            if fn.get("arguments"):
                                buf["args"] += fn["arguments"]
                        if finish:
                            stop_reason = finish

                    for idx in sorted(tool_buffers):
                        buf = tool_buffers[idx]
                        if buf["name"]:
                            yield LLMToolUse(
                                call_id=buf["id"] or f"call_{idx}",
                                name=buf["name"],
                                args=_parse_args(buf["args"]),
                            )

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
    provider = (settings.LLM_PROVIDER or "anthropic").lower()
    if provider in ("openai", "openai_compatible", "dashscope", "deepseek"):
        return OpenAICompatibleLLMClient(
            api_key=settings.LLM_API_KEY or settings.ANTHROPIC_API_KEY,
            model=settings.LLM_MODEL,
            api_base=settings.LLM_API_BASE,
            max_tokens=settings.LLM_MAX_TOKENS,
        )
    if settings.ANTHROPIC_API_KEY:
        return AnthropicLLMClient(
            api_key=settings.ANTHROPIC_API_KEY,
            model=settings.ANTHROPIC_MODEL,
            max_tokens=settings.ANTHROPIC_MAX_TOKENS,
        )
    if settings.LLM_API_KEY:  # 兜底：配了 OpenAI key 但未切 provider
        return OpenAICompatibleLLMClient(
            api_key=settings.LLM_API_KEY,
            model=settings.LLM_MODEL,
            api_base=settings.LLM_API_BASE,
            max_tokens=settings.LLM_MAX_TOKENS,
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
