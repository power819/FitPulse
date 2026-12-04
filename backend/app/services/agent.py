"""
Agent Orchestration Service
Issue #16 (林祺皓) — 工具调用 / 流程编排

Thin service wrapper around :class:`AgentEngine`.  The engine owns intent
routing, slot filling, tool dispatch, the Claude tool loop and SSE events; the
prompt engineer (Issue #5) owns the wording in ``orchestrator/prompts.py``.
"""
from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from app.orchestrator.context import ChatTurnRequest, UserProfile
from app.orchestrator.engine import AgentEngine, build_engine


class AgentOrchestrator:
    """Core agent orchestration engine."""

    def __init__(self, engine: AgentEngine | None = None) -> None:
        self.engine = engine or build_engine()

    async def process_message(
        self,
        message: str,
        session_id: str,
        has_image: bool = False,
        *,
        images: list[str] | None = None,
        user_id: str = "anonymous",
        confirm: bool = False,
        profile: UserProfile | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Yield SSE events for one user turn."""
        image_list = list(images or [])
        if has_image and not image_list:
            # Legacy callers only send a boolean; the tool cannot run without
            # a signed URL, so the engine will ask the user to upload one.
            image_list = []
        request = ChatTurnRequest(
            message=message,
            session_id=session_id,
            user_id=user_id,
            images=image_list,
            confirm=confirm,
            profile=profile,
        )
        async for event in self.engine.handle_turn(request):
            yield event


# Singleton
agent = AgentOrchestrator()
