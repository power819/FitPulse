import pytest

from app.orchestrator.context import ToolContext
from app.tools.catalog import get_catalog
from app.tools.errors import ErrorCode, ToolFailure
from app.tools.exercise_query import handle
from app.tools.schemas import QueryExerciseInput


def _context() -> ToolContext:
    return ToolContext(
        user_id="u1",
        session_id="s1",
        trace_id="trQuery",
        catalog=get_catalog(),
    )


async def test_alias_lookup_returns_full_card():
    outcome = await handle(QueryExerciseInput(name="深蹲"), _context())
    info = outcome.data
    assert info.name == "自重深蹲"
    assert info.matched_by == "alias"
    assert info.category == "legs"
    assert info.target_muscles
    assert "起始位" in info.instructions
    assert info.common_errors
    assert info.source


async def test_exact_name_lookup():
    outcome = await handle(
        QueryExerciseInput(name="前臂平板支撑"), _context()
    )
    assert outcome.data.matched_by == "exact"
    assert outcome.data.name == "前臂平板支撑"


async def test_fuzzy_lookup():
    outcome = await handle(QueryExerciseInput(name="平板"), _context())
    assert outcome.data.name == "前臂平板支撑"
    assert outcome.data.matched_by == "fuzzy"


async def test_not_found_returns_suggestions():
    with pytest.raises(ToolFailure) as exc:
        await handle(QueryExerciseInput(name="泽奇深蹲"), _context())
    assert exc.value.code == ErrorCode.EXERCISE_NOT_FOUND


async def test_field_projection():
    outcome = await handle(
        QueryExerciseInput(name="深蹲", fields=["target_muscles"]), _context()
    )
    info = outcome.data
    assert info.target_muscles
    assert info.instructions == ""
    assert info.source is None
    assert info.common_errors == []


async def test_fuzzy_disabled():
    with pytest.raises(ToolFailure) as exc:
        await handle(
            QueryExerciseInput(name="支撑", fuzzy=False), _context()
        )
    assert exc.value.code == ErrorCode.EXERCISE_NOT_FOUND
