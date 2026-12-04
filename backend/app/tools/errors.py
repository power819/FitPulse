"""
Tool runtime errors and outcomes.
Issue #16 (林祺皓) — 工具调用 / 流程编排
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class ErrorCode:
    """Error codes from design doc appendix A."""

    INVALID_ARGS = "INVALID_ARGS"
    TOOL_NOT_FOUND = "TOOL_NOT_FOUND"
    TOOL_TIMEOUT = "TOOL_TIMEOUT"
    TOOL_UNAVAILABLE = "TOOL_UNAVAILABLE"
    EXERCISE_NOT_FOUND = "EXERCISE_NOT_FOUND"
    AMBIGUOUS_EXERCISE = "AMBIGUOUS_EXERCISE"
    KNOWLEDGE_INSUFFICIENT = "KNOWLEDGE_INSUFFICIENT"
    IMAGE_UNREADABLE = "IMAGE_UNREADABLE"
    IMAGE_TOO_LARGE = "IMAGE_TOO_LARGE"
    IMAGE_NOT_RECOGNIZED = "IMAGE_NOT_RECOGNIZED"
    IMAGE_URL_NOT_ALLOWED = "IMAGE_URL_NOT_ALLOWED"
    VISION_ANALYSIS_FAILED = "VISION_ANALYSIS_FAILED"
    PLAN_VALIDATION_FAILED = "PLAN_VALIDATION_FAILED"
    PLAN_CONSTRAINT_UNSATISFIABLE = "PLAN_CONSTRAINT_UNSATISFIABLE"
    TOOL_ROUND_LIMIT = "TOOL_ROUND_LIMIT"
    DB_WRITE_FAILED = "DB_WRITE_FAILED"
    RATE_LIMITED = "RATE_LIMITED"
    LLM_UNAVAILABLE = "LLM_UNAVAILABLE"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class ToolFailure(Exception):
    """Raised by a tool handler to produce a structured error envelope."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        retryable: bool = False,
        suggestions: list[str] | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.suggestions = suggestions
        self.details = details


@dataclass
class ToolOutcome:
    """Optional return wrapper so a handler can attach execution metadata."""

    data: Any
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolCallRequest:
    """A single tool invocation requested by prefetch or the LLM."""

    call_id: str
    name: str
    args: dict[str, Any]
    source: str = "llm"  # "prefetch" | "llm"
    round_no: int = 0


@dataclass
class ToolCallRecord:
    """Persisted tool-call log entry (maps to the ``tool_calls`` table)."""

    call_id: str
    tool_name: str
    args: dict[str, Any]
    result: dict[str, Any] | None
    status: str
    latency_ms: int
    error_code: str | None = None
    trace_id: str = ""
    round_no: int = 0
    source: str = "llm"
