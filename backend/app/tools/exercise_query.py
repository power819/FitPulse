"""
Tool: ``query_exercise`` — exercise lookup.
Issue #16 (林祺皓) — 工具调用 / 流程编排

Data path: MySQL ``exercises`` + RAG ``standard_action`` chunks.  Until Issue
#6/#7 land, ``ExerciseCatalog`` provides a deterministic read-only fallback.
"""
from __future__ import annotations

import os

from app.orchestrator.context import ToolContext
from app.tools.catalog import CatalogExercise, ExerciseCatalog, get_catalog
from app.tools.errors import ErrorCode, ToolFailure, ToolOutcome
from app.tools.schemas import (
    QUERY_EXERCISE_DESCRIPTION,
    CommonError,
    ExerciseInfo,
    QueryExerciseInput,
)

TOOL_NAME = "query_exercise"
DESCRIPTION = QUERY_EXERCISE_DESCRIPTION

_DEFAULT_BY_FIELD = {
    "instructions": "",
    "target_muscles": [],
    "synergists": [],
    "common_errors": [],
    "image_urls": [],
    "breathing": None,
    "tempo": None,
    "source": None,
}


async def handle(args: QueryExerciseInput, ctx: ToolContext) -> ToolOutcome:
    catalog = _catalog(ctx)
    resolved = catalog.resolve(args.name, fuzzy=args.fuzzy)

    if resolved.exercise is None:
        if resolved.candidates:
            names = [entry.name for entry in resolved.candidates]
            raise ToolFailure(
                ErrorCode.AMBIGUOUS_EXERCISE,
                "找到了多个可能的动作，请确认你指的是哪一个。",
                suggestions=names,
                details={"candidates": names},
            )
        suggestions = catalog.suggestions(args.name)
        raise ToolFailure(
            ErrorCode.EXERCISE_NOT_FOUND,
            "知识库暂未收录该动作。",
            suggestions=suggestions,
            details={"query": args.name},
        )

    entry = resolved.exercise
    detail = catalog.detail(entry)
    retrieved_chunks = _search_chunks(ctx, args.name)

    info = ExerciseInfo(
        exercise_id=entry.exercise_id,
        name=entry.name,
        matched_by=resolved.matched_by or "exact",
        category=entry.category if _valid_category(entry.category) else "full_body",
        difficulty=_valid_difficulty(entry.difficulty),
        equipment_needed=_equipment_label(entry),
        target_muscles=list(entry.primary_muscles) or ["未标注"],
        synergists=list(entry.secondary_muscles),
        instructions=detail.get("instructions") or "知识库暂无该动作的详细要领。",
        breathing=detail.get("breathing"),
        tempo=detail.get("tempo"),
        common_errors=[CommonError(**item) for item in detail.get("common_errors", [])],
        image_urls=_image_urls(entry),
        source=entry.source,
    )

    if args.fields is not None:
        info = _project_fields(info, set(args.fields))

    return ToolOutcome(data=info, meta={"retrieved_chunks": retrieved_chunks})


def _catalog(ctx: ToolContext) -> ExerciseCatalog:
    if isinstance(ctx.catalog, ExerciseCatalog):
        return ctx.catalog
    return get_catalog()


def _search_chunks(ctx: ToolContext, query: str) -> int:
    if ctx.rag is None:
        return 0
    try:
        chunks = ctx.rag.search(query, module="standard_action", top_k=5, threshold=0.6)
    except Exception:  # noqa: BLE001 - RAG outage must not break a basic lookup
        return 0
    return len(chunks or [])


def _equipment_label(entry: CatalogExercise) -> str | None:
    labels = {
        "bodyweight": "无（自重）",
        "yoga_mat": "瑜伽垫",
        "resistance_band": "弹力带",
        "dumbbell": "哑铃",
        "barbell": "杠铃",
        "kettlebell": "壶铃",
        "pull_up_bar": "单杠",
        "bench": "训练凳",
        "machine": "固定器械",
        "other": "其他",
    }
    names = [labels.get(item, item) for item in entry.equipment]
    return "、".join(names) if names else None


def _image_urls(entry: CatalogExercise) -> list[str]:
    base = os.getenv("FITPULSE_ASSET_BASE_URL", "").rstrip("/")
    if not base or not entry.image:
        return []
    return [f"{base}/{entry.image.lstrip('./')}"]


def _project_fields(info: ExerciseInfo, allowed: set[str]) -> ExerciseInfo:
    data = info.model_dump()
    for field_name, default in _DEFAULT_BY_FIELD.items():
        if field_name not in allowed:
            data[field_name] = default
    return ExerciseInfo.model_validate(data)


def _valid_category(value: str) -> bool:
    return value in {
        "chest",
        "back",
        "legs",
        "shoulders",
        "arms",
        "core",
        "full_body",
    }


def _valid_difficulty(value: str) -> str:
    return value if value in {"beginner", "intermediate", "advanced"} else "beginner"
