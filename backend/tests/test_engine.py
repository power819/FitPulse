from pydantic import BaseModel

from app.orchestrator.context import (
    ChatTurnRequest,
    InMemorySessionStore,
    ToolContext,
)
from app.orchestrator.engine import AgentEngine
from app.orchestrator.llm import (
    LLMStreamEnd,
    LLMTextDelta,
    LLMToolUse,
    LLMUsage,
    NullLLMClient,
)
from app.tools.dispatcher import ToolDispatcher
from app.tools.registry import ToolEntry, ToolRegistry, build_default_registry
from app.tools.router import IntentRouter
from app.tools.safety import EMERGENCY_NOTE
from app.tools.schemas import ExerciseInfo


class ScriptedLLM:
    def __init__(self, rounds):
        self.rounds = list(rounds)
        self.calls = 0

    @property
    def available(self) -> bool:
        return True

    async def stream_turn(self, *, system, messages, tools):
        script = (
            self.rounds[self.calls]
            if self.calls < len(self.rounds)
            else [LLMStreamEnd()]
        )
        self.calls += 1
        for event in script:
            yield event


class BoomLLM:
    @property
    def available(self) -> bool:
        return True

    async def stream_turn(self, *, system, messages, tools):
        raise AssertionError("LLM must not be called")
        yield  # pragma: no cover


def _engine(registry: ToolRegistry, llm, sessions=None) -> AgentEngine:
    return AgentEngine(
        registry=registry,
        dispatcher=ToolDispatcher(registry),
        router=IntentRouter(),
        llm=llm,
        sessions=sessions or InMemorySessionStore(),
    )


def _request(message: str, images=None) -> ChatTurnRequest:
    return ChatTurnRequest(
        message=message,
        session_id="sess_test",
        user_id="u1",
        images=images or [],
    )


async def _collect(engine: AgentEngine, request: ChatTurnRequest):
    return [event async for event in engine.handle_turn(request)]


async def test_prefetch_then_llm_streams_text_and_card():
    llm = ScriptedLLM(
        [
            [
                LLMTextDelta("根据知识库，"),
                LLMTextDelta("深蹲要注意膝盖与脚尖同向。"),
                LLMStreamEnd(stop_reason="end_turn", usage=LLMUsage(12, 6)),
            ]
        ]
    )
    events = await _collect(_engine(build_default_registry(), llm), _request("深蹲怎么做"))
    types = [event["type"] for event in events]

    assert types[0] == "thinking"
    assert "tool_call" in types
    assert "card" in types
    assert "done" in types
    assert "error" not in types

    card_event = next(event for event in events if event["type"] == "card")
    assert card_event["card_type"] == "exercise"
    assert card_event["payload"]["name"] == "自重深蹲"

    done_event = events[-1]
    assert done_event["type"] == "done"
    assert done_event["usage"]["output_tokens"] == 6


async def test_missing_slots_ask_once_without_calling_llm():
    events = await _collect(
        _engine(build_default_registry(), BoomLLM()),
        _request("给我一个训练计划"),
    )
    types = [event["type"] for event in events]
    assert "tool_call" not in types
    assert types[-1] == "done"
    text_events = [event for event in events if event["type"] == "text"]
    assert text_events and "训练水平" in text_events[-1]["content"]


async def test_llm_unavailable_falls_back_to_tool_result():
    events = await _collect(
        _engine(build_default_registry(), NullLLMClient()),
        _request("深蹲怎么做"),
    )
    text_events = [event for event in events if event["type"] == "text"]
    assert text_events
    assert "自重深蹲" in "".join(event["content"] for event in text_events)
    assert events[-1]["type"] == "done"


async def test_emergency_note_is_first_text():
    events = await _collect(
        _engine(build_default_registry(), BoomLLM()),
        _request("深蹲时胸痛怎么办"),
    )
    text_events = [event for event in events if event["type"] == "text"]
    assert text_events[0]["content"] == EMERGENCY_NOTE


class NameInput(BaseModel):
    name: str


def _exercise_info() -> ExerciseInfo:
    return ExerciseInfo(
        exercise_id="EX-001",
        name="自重深蹲",
        matched_by="alias",
        category="legs",
        difficulty="beginner",
        target_muscles=["股四头肌"],
        instructions="保持膝盖与脚尖同向",
        source="知识库",
    )


async def test_llm_repeated_tool_call_reuses_prefetch_result():
    calls = 0

    async def handler(args, ctx: ToolContext):
        nonlocal calls
        calls += 1
        return _exercise_info()

    registry = ToolRegistry()
    registry.register(
        ToolEntry(
            name="query_exercise",
            description="query",
            input_model=NameInput,
            output_model=ExerciseInfo,
            handler=handler,
            timeout_s=1.0,
        )
    )
    llm = ScriptedLLM(
        [
            [
                LLMToolUse("call_llm_1", "query_exercise", {"name": "深蹲"}),
                LLMStreamEnd(stop_reason="tool_use", usage=LLMUsage(10, 5)),
            ],
            [
                LLMTextDelta("已根据工具结果回答。"),
                LLMStreamEnd(stop_reason="end_turn", usage=LLMUsage(20, 8)),
            ],
        ]
    )
    events = await _collect(_engine(registry, llm), _request("深蹲怎么做"))
    assert calls == 1
    assert any(
        event["type"] == "tool_call" and event["status"] == "succeeded"
        for event in events
    )
    assert events[-1]["type"] == "done"


async def test_plan_prefetch_emits_plan_card():
    llm = ScriptedLLM(
        [[LLMTextDelta("这是你的计划。"), LLMStreamEnd(usage=LLMUsage(9, 4))]]
    )
    events = await _collect(
        _engine(build_default_registry(), llm),
        _request("新手增肌，每周3天训练计划"),
    )
    cards = [event for event in events if event["type"] == "card"]
    assert cards and cards[0]["card_type"] == "plan"
    assert len(cards[0]["payload"]["days"]) == 3
