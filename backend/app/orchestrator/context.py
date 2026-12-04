"""
Conversation / turn context and session state.
Issue #16 (林祺皓) — 工具调用 / 流程编排
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.tools.errors import ToolCallRecord
from app.tools.schemas import ToolEnvelope


class RagSearchProtocol(Protocol):
    def search(
        self,
        query: str,
        module: str | None = None,
        top_k: int = 5,
        threshold: float = 0.6,
    ) -> list[dict]: ...


class CatalogProtocol(Protocol):
    def resolve(self, raw_name: str, fuzzy: bool = True) -> Any: ...

    def get(self, exercise_id: str) -> Any: ...

    def detail(self, entry: Any) -> dict: ...


class VisionProtocol(Protocol):
    async def analyze(
        self,
        image_url: str,
        description: str | None = None,
        exercise_hint: str | None = None,
        concern: str | None = None,
    ) -> dict: ...


@dataclass
class UserProfile:
    """Subset of the ``users`` table used for slot prefilling."""

    user_id: str
    nickname: str = ""
    level: str = "beginner"
    goal: str = "stay_fit"  # DB enum: lose_weight / build_muscle / stay_fit
    equipment: list[str] = field(default_factory=lambda: ["bodyweight"])
    weekly_days: int = 3
    session_minutes: int = 30
    constraints: str | None = None
    injury_history: str | None = None


@dataclass
class SessionState:
    """``agent_sessions.context`` persisted between turns."""

    session_id: str
    user_id: str
    slots: dict[str, Any] = field(default_factory=dict)
    pending_action: dict[str, Any] | None = None
    summary: str = ""
    history: list[dict[str, str]] = field(default_factory=list)
    last_exercise: str | None = None
    last_correction_id: str | None = None
    turn_count: int = 0
    updated_at: float = field(default_factory=time.monotonic)

    def add_history(
        self, role: str, content: str, keep: int = 8, intent: str | None = None
    ) -> None:
        entry: dict[str, str] = {"role": role, "content": content}
        if intent:
            entry["intent"] = intent
        self.history.append(entry)
        if len(self.history) > keep:
            self.history = self.history[-keep:]

    def touch(self) -> None:
        self.turn_count += 1
        self.updated_at = time.monotonic()


class InMemorySessionStore:
    """Development session store; swapped for MySQL in Issue #7."""

    def __init__(self, ttl_seconds: int = 3600) -> None:
        self._sessions: dict[str, SessionState] = {}
        self.ttl_seconds = ttl_seconds

    def get(self, session_id: str, user_id: str) -> SessionState:
        state = self._sessions.get(session_id)
        if state is None or time.monotonic() - state.updated_at > self.ttl_seconds:
            state = SessionState(session_id=session_id, user_id=user_id)
            self._sessions[session_id] = state
        return state

    def save(self, state: SessionState) -> None:
        state.touch()
        self._sessions[state.session_id] = state


@dataclass
class ChatTurnRequest:
    message: str
    session_id: str
    user_id: str
    images: list[str] = field(default_factory=list)
    confirm: bool = False
    profile: UserProfile | None = None


@dataclass
class ToolContext:
    """Everything a tool handler may need for one call."""

    user_id: str
    session_id: str
    trace_id: str
    profile: UserProfile | None = None
    rag: RagSearchProtocol | None = None
    catalog: CatalogProtocol | None = None
    vision: VisionProtocol | None = None
    confirmed: bool = False
    round_no: int = 0
    dedup: dict[str, ToolEnvelope] = field(default_factory=dict)
    records: list[ToolCallRecord] = field(default_factory=list)
    attributes: dict[str, Any] = field(default_factory=dict)


@dataclass
class TurnContext:
    """Per-turn orchestration state shared by router, dispatcher and engine."""

    request: ChatTurnRequest
    session: SessionState
    trace_id: str
    tool_context: ToolContext
    intent: str = "chitchat"
    confidence: float = 0.5
    routing_method: str = "fallback"
    slots: dict[str, Any] = field(default_factory=dict)
    prefetched: list[ToolEnvelope] = field(default_factory=list)
    cards: list[dict[str, Any]] = field(default_factory=list)
    emergency: bool = False
    text_parts: list[str] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)

    @property
    def history(self) -> list[dict[str, str]]:
        return self.session.history

    @property
    def tool_records(self) -> list[ToolCallRecord]:
        return self.tool_context.records
