import asyncio

from pydantic import BaseModel, ConfigDict

from app.orchestrator.context import ToolContext
from app.tools.dispatcher import ToolDispatcher
from app.tools.errors import ErrorCode, ToolCallRequest, ToolFailure
from app.tools.registry import ToolEntry, ToolRegistry


class EchoInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    count: int = 1
    image_url: str | None = None


async def _no_sleep(_: float) -> None:
    return None


def _context(user: str = "u1") -> ToolContext:
    return ToolContext(user_id=user, session_id="s1", trace_id="tr_test")


def _registry(handler, **overrides) -> ToolRegistry:
    registry = ToolRegistry()
    options = {
        "name": "echo",
        "description": "echo",
        "input_model": EchoInput,
        "output_model": None,
        "handler": handler,
        "timeout_s": 1.0,
        "max_retries": 0,
        "cache_ttl_s": 0,
    }
    options.update(overrides)
    registry.register(ToolEntry(**options))
    return registry


def _call(args=None, name="echo", call_id="call_1") -> ToolCallRequest:
    return ToolCallRequest(call_id=call_id, name=name, args=args or {"text": "hi"})


async def test_invalid_args_are_rejected_without_execution():
    called = 0

    async def handler(args, ctx):
        nonlocal called
        called += 1
        return {"echo": args.text}

    dispatcher = ToolDispatcher(_registry(handler), sleep=_no_sleep)
    envelope = await dispatcher.execute(_call({"text": "hi", "extra": True}), _context())
    assert envelope.ok is False
    assert envelope.error is not None
    assert envelope.error.code == ErrorCode.INVALID_ARGS
    assert called == 0


async def test_unknown_tool_returns_tool_not_found():
    dispatcher = ToolDispatcher(_registry(lambda a, c: None), sleep=_no_sleep)
    envelope = await dispatcher.execute(_call(name="nope"), _context())
    assert envelope.ok is False
    assert envelope.error.code == ErrorCode.TOOL_NOT_FOUND


async def test_retryable_failure_is_retried():
    attempts = 0

    async def handler(args, ctx):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise ToolFailure(ErrorCode.TOOL_UNAVAILABLE, "busy", retryable=True)
        return {"echo": args.text}

    dispatcher = ToolDispatcher(
        _registry(handler, max_retries=1), sleep=_no_sleep
    )
    envelope = await dispatcher.execute(_call(), _context())
    assert envelope.ok is True
    assert envelope.data["echo"] == "hi"
    assert attempts == 2


async def test_timeout_is_reported():
    async def handler(args, ctx):
        await asyncio.sleep(0.05)
        return {"echo": "late"}

    dispatcher = ToolDispatcher(
        _registry(handler, timeout_s=0.01), sleep=_no_sleep
    )
    envelope = await dispatcher.execute(_call(), _context())
    assert envelope.ok is False
    assert envelope.error.code == ErrorCode.TOOL_TIMEOUT


async def test_same_turn_dedupe_executes_once():
    called = 0

    async def handler(args, ctx):
        nonlocal called
        called += 1
        return {"echo": args.text}

    dispatcher = ToolDispatcher(_registry(handler), sleep=_no_sleep)
    ctx = _context()
    first = await dispatcher.execute(_call(), ctx)
    second = await dispatcher.execute(_call(call_id="call_2"), ctx)
    assert first.ok and second.ok
    assert first.data == second.data
    assert called == 1


async def test_cache_hit_across_turns():
    called = 0

    async def handler(args, ctx):
        nonlocal called
        called += 1
        return {"echo": args.text}

    now = [0.0]
    dispatcher = ToolDispatcher(
        _registry(handler, cache_ttl_s=60),
        clock=lambda: now[0],
        sleep=_no_sleep,
    )
    first = await dispatcher.execute(_call(), _context())
    second = await dispatcher.execute(_call(), _context())
    assert first.ok and second.ok
    assert first.meta.cached is False
    assert second.meta.cached is True
    assert called == 1


async def test_result_truncation():
    async def handler(args, ctx):
        return {
            "instructions": "x" * 10000,
            "common_errors": [{"error": "e", "harm": "h", "fix": "f"}] * 5,
            "image_urls": ["u"] * 5,
        }

    dispatcher = ToolDispatcher(
        _registry(handler, name="query_exercise"), sleep=_no_sleep
    )
    envelope = await dispatcher.execute(_call(name="query_exercise"), _context())
    assert envelope.ok is True
    assert envelope.meta.truncated is True
    assert len(envelope.data["instructions"]) == 4000
    assert len(envelope.data["common_errors"]) == 3
    assert len(envelope.data["image_urls"]) == 2


async def test_signed_url_is_sanitized_in_logs():
    async def handler(args, ctx):
        return {"echo": args.text}

    dispatcher = ToolDispatcher(_registry(handler), sleep=_no_sleep)
    ctx = _context()
    call = _call(
        {"text": "hi"},
    )
    call.args["image_url"] = "https://localhost/a.jpg?signature=secret"
    await dispatcher.execute(call, ctx)
    assert ctx.records[-1].args["image_url"] == "https://localhost/a.jpg"


async def test_execute_many_preserves_order():
    async def handler(args, ctx):
        await asyncio.sleep(0.01 if args.text == "a" else 0)
        return {"echo": args.text}

    dispatcher = ToolDispatcher(_registry(handler), sleep=_no_sleep)
    calls = [
        _call({"text": "a"}, call_id="1"),
        _call({"text": "b"}, call_id="2"),
    ]
    envelopes = await dispatcher.execute_many(calls, _context())
    assert [envelope.data["echo"] for envelope in envelopes] == ["a", "b"]
