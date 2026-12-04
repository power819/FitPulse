"""
LangChain adapter for the FitPulse tool registry.
Issue #16 (林祺皓) — 工具调用 / 流程编排

The canonical contract lives in ``app/tools/schemas.py`` / ``registry.py``.
This module only exposes the same handlers as LangChain ``StructuredTool``
instances so an agent built with LangChain can reuse them; the orchestration
engine calls the registry directly.
"""
from __future__ import annotations

import json
from typing import Any

from app.orchestrator.context import ToolContext
from app.tools.dispatcher import ToolDispatcher
from app.tools.errors import ToolCallRequest
from app.tools.registry import ToolRegistry, build_default_registry


def create_langchain_tools(
    registry: ToolRegistry | None = None,
    *,
    user_id: str = "anonymous",
    session_id: str = "langchain",
):
    """Build ``StructuredTool`` objects from the shared registry.

    Imported lazily so the backend can run without LangChain installed
    (the Anthropic engine is the primary path).
    """
    from langchain_core.tools import StructuredTool

    registry = registry or build_default_registry()
    dispatcher = ToolDispatcher(registry)
    tools = []

    for entry in registry.entries():
        def make_handler(current_entry):
            async def _handler(**kwargs) -> str:
                ctx = ToolContext(
                    user_id=user_id,
                    session_id=session_id,
                    trace_id="tr_langchain",
                )
                envelope = await dispatcher.execute(
                    ToolCallRequest(
                        call_id=f"lc_{current_entry.name}",
                        name=current_entry.name,
                        args=kwargs,
                        source="llm",
                    ),
                    ctx,
                )
                return json.dumps(envelope.for_llm(), ensure_ascii=False)

            return _handler

        tools.append(
            StructuredTool.from_function(
                coroutine=make_handler(entry),
                name=entry.name,
                description=entry.description,
                args_schema=entry.input_model,
            )
        )
    return tools


# Knowledge modules each tool depends on (used by the RAG integration, #6).
TOOL_RAG_DEPS: dict[str, list[str]] = {
    "query_exercise": ["standard_action"],
    "generate_plan": ["standard_action", "muscle_activation"],
    "correct_posture": ["standard_action", "error_harm"],
}


def get_tool_context(**overrides: Any) -> ToolContext:
    """Convenience factory for scripts and tests."""
    return ToolContext(
        user_id=overrides.pop("user_id", "anonymous"),
        session_id=overrides.pop("session_id", "script"),
        trace_id=overrides.pop("trace_id", "tr_script"),
        **overrides,
    )
