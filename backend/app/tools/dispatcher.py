"""
Tool dispatcher — validation, timeout, retry, cache, dedupe and logging.
Issue #16 (林祺皓) — 工具调用 / 流程编排

Design doc §5.9.  Every call returns a uniform
``{ok, tool, data, error, meta}`` envelope; handlers raise ``ToolFailure`` for
expected errors and are never allowed to leak stack traces to the LLM.
"""
from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from pydantic import BaseModel, ValidationError

from app.orchestrator.context import ToolContext
from app.tools.errors import (
    ErrorCode,
    ToolCallRecord,
    ToolCallRequest,
    ToolFailure,
    ToolOutcome,
)
from app.tools.registry import ToolEntry, ToolRegistry
from app.tools.schemas import ToolEnvelope, ToolError, ToolMeta

_MAX_RESULT_BYTES = 8 * 1024
_CACHE_LIMIT = 500


class _TTLCache:
    def __init__(self, limit: int = _CACHE_LIMIT) -> None:
        self._store: dict[str, tuple[float, dict[str, Any]]] = {}
        self.limit = limit

    def get(self, key: str, now: float) -> dict[str, Any] | None:
        item = self._store.get(key)
        if item is None:
            return None
        expires_at, value = item
        if expires_at <= now:
            self._store.pop(key, None)
            return None
        return value

    def set(self, key: str, value: dict[str, Any], ttl: int, now: float) -> None:
        if ttl <= 0:
            return
        if len(self._store) >= self.limit:
            oldest = min(self._store, key=lambda item: self._store[item][0])
            self._store.pop(oldest, None)
        self._store[key] = (now + ttl, value)


class ToolDispatcher:
    def __init__(
        self,
        registry: ToolRegistry,
        *,
        cache: _TTLCache | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        backoff_base: float = 0.5,
    ) -> None:
        self.registry = registry
        self.cache = cache or _TTLCache()
        self.clock = clock
        self.sleep = sleep
        self.backoff_base = backoff_base

    async def execute(
        self, call: ToolCallRequest, ctx: ToolContext
    ) -> ToolEnvelope:
        started = self.clock()
        try:
            entry = self.registry.get(call.name)
        except ToolFailure as failure:
            envelope = self._error_envelope(
                call, failure, started, ctx, ToolMeta(latency_ms=0, trace_id=ctx.trace_id)
            )
            self._record(call, ctx, envelope, call.args, started)
            return envelope

        try:
            args = entry.input_model.model_validate(call.args)
        except ValidationError as exc:
            failure = ToolFailure(
                ErrorCode.INVALID_ARGS,
                "工具参数不合法。",
                suggestions=["请按工具 Schema 重新调用"],
                details={"errors": _validation_errors(exc)},
            )
            envelope = self._error_envelope(call, failure, started, ctx, None)
            self._record(call, ctx, envelope, call.args, started)
            return envelope

        validated_args = args.model_dump(mode="json", exclude_none=True)
        dedupe_key = _cache_key(entry, validated_args, ctx)
        cached_envelope = ctx.dedup.get(dedupe_key)
        if cached_envelope is not None:
            return cached_envelope.model_copy(deep=True)

        now = self.clock()
        cache_hit = self.cache.get(dedupe_key, now) if entry.cache_ttl_s else None
        if cache_hit is not None:
            envelope = ToolEnvelope(
                ok=True,
                tool=entry.name,
                data=cache_hit,
                error=None,
                meta=ToolMeta(
                    latency_ms=0,
                    cached=True,
                    trace_id=ctx.trace_id,
                ),
            )
            ctx.dedup[dedupe_key] = envelope
            self._record(call, ctx, envelope, validated_args, started, cache_hit=True)
            return envelope

        envelope = await self._execute_with_retries(entry, args, call, ctx, started)
        ctx.dedup[dedupe_key] = envelope
        if envelope.ok and entry.cache_ttl_s:
            self.cache.set(dedupe_key, envelope.data or {}, entry.cache_ttl_s, self.clock())
        self._record(call, ctx, envelope, validated_args, started)
        return envelope

    async def execute_many(
        self,
        calls: list[ToolCallRequest],
        ctx: ToolContext,
        *,
        concurrency: int = 3,
    ) -> list[ToolEnvelope]:
        """Run independent reads concurrently while preserving result order."""
        if len(calls) <= 1:
            return [await self.execute(call, ctx) for call in calls]

        safe = all(
            self.registry.has(call.name)
            and self.registry.get(call.name).concurrency_safe
            and self.registry.get(call.name).side_effects == "read"
            for call in calls
        )
        if not safe:
            return [await self.execute(call, ctx) for call in calls]

        semaphore = asyncio.Semaphore(concurrency)

        async def run(call: ToolCallRequest) -> ToolEnvelope:
            async with semaphore:
                return await self.execute(call, ctx)

        return list(await asyncio.gather(*(run(call) for call in calls)))

    async def _execute_with_retries(
        self,
        entry: ToolEntry,
        args: BaseModel,
        call: ToolCallRequest,
        ctx: ToolContext,
        started: float,
    ) -> ToolEnvelope:
        last_meta = ToolMeta(latency_ms=0, trace_id=ctx.trace_id)
        for attempt in range(entry.max_retries + 1):
            try:
                async with asyncio.timeout(entry.timeout_s):
                    raw = await entry.handler(args, ctx)
                data, meta_extra = _normalize_outcome(raw, entry)
                truncated = False
                data, truncated = _truncate(entry.name, data)
                envelope = ToolEnvelope(
                    ok=True,
                    tool=entry.name,
                    data=data,
                    error=None,
                    meta=ToolMeta(
                        latency_ms=self._elapsed_ms(started),
                        cached=False,
                        retrieved_chunks=meta_extra.get("retrieved_chunks"),
                        truncated=truncated,
                        trace_id=ctx.trace_id,
                    ),
                )
                return envelope
            except ToolFailure as failure:
                last_meta = ToolMeta(
                    latency_ms=self._elapsed_ms(started), trace_id=ctx.trace_id
                )
                if failure.retryable and attempt < entry.max_retries:
                    await self.sleep(self._backoff(attempt))
                    continue
                return self._error_envelope(call, failure, started, ctx, last_meta)
            except TimeoutError:
                failure = ToolFailure(
                    ErrorCode.TOOL_TIMEOUT,
                    "工具执行超时，请稍后再试。",
                    retryable=True,
                )
                last_meta = ToolMeta(
                    latency_ms=self._elapsed_ms(started), trace_id=ctx.trace_id
                )
                if attempt < entry.max_retries:
                    await self.sleep(self._backoff(attempt))
                    continue
                return self._error_envelope(call, failure, started, ctx, last_meta)
            except Exception as exc:  # noqa: BLE001 - tool boundary must not crash the turn
                failure = ToolFailure(
                    ErrorCode.INTERNAL_ERROR,
                    "工具执行出现异常，请稍后再试。",
                    retryable=False,
                    details={"type": type(exc).__name__},
                )
                return self._error_envelope(call, failure, started, ctx, last_meta)
        return self._error_envelope(
            call,
            ToolFailure(ErrorCode.INTERNAL_ERROR, "工具执行失败。"),
            started,
            ctx,
            last_meta,
        )

    def _error_envelope(
        self,
        call: ToolCallRequest,
        failure: ToolFailure,
        started: float,
        ctx: ToolContext,
        meta: ToolMeta | None,
    ) -> ToolEnvelope:
        return ToolEnvelope(
            ok=False,
            tool=call.name,
            data=None,
            error=ToolError(
                code=failure.code,
                message=failure.message,
                retryable=failure.retryable,
                suggestions=failure.suggestions,
                details=failure.details,
            ),
            meta=meta or ToolMeta(latency_ms=self._elapsed_ms(started), trace_id=ctx.trace_id),
        )

    def _record(
        self,
        call: ToolCallRequest,
        ctx: ToolContext,
        envelope: ToolEnvelope,
        args: dict[str, Any],
        started: float,
        *,
        cache_hit: bool = False,
    ) -> None:
        error = envelope.error
        ctx.records.append(
            ToolCallRecord(
                call_id=call.call_id,
                tool_name=call.name,
                args=_sanitize(args),
                result=envelope.for_llm(),
                status="succeeded" if envelope.ok else "failed",
                latency_ms=self._elapsed_ms(started),
                error_code=error.code if error else None,
                trace_id=ctx.trace_id,
                round_no=call.round_no,
                source=call.source,
            )
        )
        if cache_hit:
            ctx.records[-1].status = "cached"

    def _elapsed_ms(self, started: float) -> int:
        return max(0, int((self.clock() - started) * 1000))

    def _backoff(self, attempt: int) -> float:
        return self.backoff_base * (2**attempt)


def _normalize_outcome(raw: Any, entry: ToolEntry) -> tuple[dict[str, Any], dict[str, Any]]:
    if isinstance(raw, ToolOutcome):
        data, meta_extra = raw.data, dict(raw.meta)
    else:
        data, meta_extra = raw, {}
    if isinstance(data, BaseModel):
        data = data.model_dump(mode="json", exclude_none=False)
    if not isinstance(data, dict):
        raise ToolFailure(
            ErrorCode.INTERNAL_ERROR,
            "工具返回格式异常。",
            details={"type": type(data).__name__},
        )
    if entry.output_model is not None:
        validated = entry.output_model.model_validate(data)
        data = validated.model_dump(mode="json", exclude_none=False)
    return data, meta_extra


def _truncate(tool_name: str, data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    if _json_size(data) <= _MAX_RESULT_BYTES:
        return data, False

    truncated = False
    if tool_name == "query_exercise":
        if len(str(data.get("instructions", ""))) > 4000:
            data["instructions"] = str(data["instructions"])[:4000]
            truncated = True
        if len(data.get("common_errors", [])) > 3:
            data["common_errors"] = data["common_errors"][:3]
            truncated = True
        if len(data.get("image_urls", [])) > 2:
            data["image_urls"] = data["image_urls"][:2]
            truncated = True
    elif tool_name == "generate_plan":
        if len(str(data.get("explanation", ""))) > 3000:
            data["explanation"] = str(data["explanation"])[:3000]
            truncated = True
    elif tool_name == "correct_posture":
        for issue in data.get("issues", []):
            if issue.get("reference_image_url"):
                issue["reference_image_url"] = None
                truncated = True
        if len(data.get("references", [])) > 5:
            data["references"] = data["references"][:5]
            truncated = True
    return data, truncated or _json_size(data) > _MAX_RESULT_BYTES


def _json_size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))


def _cache_key(entry: ToolEntry, args: dict[str, Any], ctx: ToolContext) -> str:
    payload = json.dumps(args, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if entry.user_scoped:
        return f"{entry.name}:{ctx.user_id}:{payload}"
    return f"{entry.name}:{payload}"


def _sanitize(value: dict[str, Any]) -> dict[str, Any]:
    def clean(item: Any, key: str = "") -> Any:
        if isinstance(item, dict):
            return {inner_key: clean(inner, inner_key) for inner_key, inner in item.items()}
        if isinstance(item, list):
            return [clean(inner, key) for inner in item]
        if isinstance(item, str) and "url" in key.lower():
            parts = urlsplit(item)
            return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
        return item

    sanitized: dict[str, Any] = {}
    for key, item in value.items():
        sanitized[key] = clean(item, key)
    return sanitized


def _validation_errors(exc: ValidationError) -> list[dict[str, Any]]:
    return [
        {
            "path": ".".join(str(part) for part in error.get("loc", ())),
            "message": error.get("msg", ""),
            "type": error.get("type", ""),
        }
        for error in exc.errors()
    ]
