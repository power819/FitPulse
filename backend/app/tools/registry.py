"""
Tool registry — the only place that knows the executable tool set.
Issue #16 (林祺皓) — 工具调用 / 流程编排

``input_schema`` exposed to the LLM is generated from the Pydantic models, so
the prompt, the validator and the published ``tool-schemas.json`` share one
source of truth.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel

from app.orchestrator.context import ToolContext
from app.tools import exercise_query, plan_generator, posture_corrector
from app.tools.errors import ErrorCode, ToolFailure
from app.tools.schemas import (
    CorrectionReport,
    CorrectPostureInput,
    ExerciseInfo,
    GeneratePlanInput,
    QueryExerciseInput,
    TrainingPlan,
)

SCHEMA_VERSION = "1.0.0"

Handler = Callable[[Any, ToolContext], Awaitable[Any]]


@dataclass(frozen=True)
class ToolEntry:
    name: str
    description: str
    input_model: type[BaseModel]
    output_model: type[BaseModel] | None
    handler: Handler
    side_effects: Literal["read", "write"] = "read"
    timeout_s: float = 10.0
    max_retries: int = 0
    cache_ttl_s: int = 0
    concurrency_safe: bool = True
    requires_user_confirmation: bool = False
    user_scoped: bool = False
    image_url_allowlist: tuple[str, ...] = ()


class ToolRegistry:
    def __init__(self) -> None:
        self._entries: dict[str, ToolEntry] = {}

    def register(self, entry: ToolEntry) -> None:
        if entry.name in self._entries:
            raise ValueError(f"duplicate tool name: {entry.name}")
        self._entries[entry.name] = entry

    def get(self, name: str) -> ToolEntry:
        entry = self._entries.get(name)
        if entry is None:
            raise ToolFailure(
                ErrorCode.TOOL_NOT_FOUND,
                "请求的工具不存在。",
                details={"tool": name},
            )
        return entry

    def has(self, name: str) -> bool:
        return name in self._entries

    def entries(self) -> list[ToolEntry]:
        return list(self._entries.values())

    def names(self) -> list[str]:
        return list(self._entries)

    def anthropic_tools(self) -> list[dict[str, Any]]:
        """Tool definitions for the Anthropic Messages API ``tools`` param."""
        return [
            {
                "name": entry.name,
                "description": entry.description,
                "input_schema": _public_schema(entry.input_model),
            }
            for entry in self._entries.values()
        ]

    def export_schemas(self) -> dict[str, Any]:
        """Serializable view used by the contract parity test / docs."""
        return {
            "version": SCHEMA_VERSION,
            "tools": [
                {
                    "name": entry.name,
                    "description": entry.description,
                    "input_schema": _public_schema(entry.input_model),
                    "execution": {
                        "handler": f"{entry.handler.__module__}.{entry.handler.__name__}",
                        "side_effects": entry.side_effects,
                        "timeout_ms": int(entry.timeout_s * 1000),
                        "max_retries": entry.max_retries,
                        "cache_ttl_seconds": entry.cache_ttl_s,
                        "concurrency_safe": entry.concurrency_safe,
                        "requires_user_confirmation": entry.requires_user_confirmation,
                    },
                }
                for entry in self._entries.values()
            ],
        }


def _public_schema(model: type[BaseModel]) -> dict[str, Any]:
    schema = model.model_json_schema()
    return _strip_titles(schema)


def _strip_titles(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: _strip_titles(item)
            for key, item in value.items()
            if key not in {"title"}
        }
    if isinstance(value, list):
        return [_strip_titles(item) for item in value]
    return value


def build_default_registry() -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(
        ToolEntry(
            name=exercise_query.TOOL_NAME,
            description=exercise_query.DESCRIPTION,
            input_model=QueryExerciseInput,
            output_model=ExerciseInfo,
            handler=exercise_query.handle,
            side_effects="read",
            timeout_s=8.0,
            max_retries=2,
            cache_ttl_s=600,
            concurrency_safe=True,
            user_scoped=False,
        )
    )
    registry.register(
        ToolEntry(
            name=plan_generator.TOOL_NAME,
            description=plan_generator.DESCRIPTION,
            input_model=GeneratePlanInput,
            output_model=TrainingPlan,
            handler=plan_generator.handle,
            side_effects="read",
            timeout_s=20.0,
            max_retries=1,
            cache_ttl_s=0,
            concurrency_safe=True,
            user_scoped=True,
        )
    )
    registry.register(
        ToolEntry(
            name=posture_corrector.TOOL_NAME,
            description=posture_corrector.DESCRIPTION,
            input_model=CorrectPostureInput,
            output_model=CorrectionReport,
            handler=posture_corrector.handle,
            side_effects="read",
            timeout_s=45.0,
            max_retries=0,
            cache_ttl_s=0,
            concurrency_safe=True,
            user_scoped=True,
            image_url_allowlist=("minio://fitpulse-uploads/*",),
        )
    )
    return registry


__all__ = [
    "SCHEMA_VERSION",
    "Handler",
    "ToolEntry",
    "ToolRegistry",
    "build_default_registry",
]
