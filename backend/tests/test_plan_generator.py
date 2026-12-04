from datetime import date, timedelta

import pytest

from app.orchestrator.context import ToolContext
from app.tools.catalog import CatalogExercise, ExerciseCatalog, get_catalog
from app.tools.errors import ErrorCode, ToolFailure
from app.tools.plan_generator import build_plan, handle, validate_plan
from app.tools.schemas import GeneratePlanInput


@pytest.fixture(scope="module")
def catalog() -> ExerciseCatalog:
    return get_catalog()


def _context(catalog: ExerciseCatalog) -> ToolContext:
    return ToolContext(
        user_id="u1", session_id="s1", trace_id="trPlan", catalog=catalog
    )


@pytest.mark.parametrize("days", [1, 2, 3, 4, 5, 6, 7])
def test_each_day_count_generates_a_valid_plan(catalog, days):
    args = GeneratePlanInput(
        level="beginner",
        goal="build_muscle",
        weekly_days=days,
        equipment=["bodyweight", "dumbbell", "resistance_band"],
    )
    plan = build_plan(args, catalog)
    assert len(plan.days) == days
    assert plan.end_date == plan.start_date + timedelta(days=6)
    assert validate_plan(plan, args, catalog) == []


@pytest.mark.parametrize("minutes", [20, 30, 45, 60])
def test_duration_is_close_to_budget(catalog, minutes):
    args = GeneratePlanInput(
        level="intermediate",
        goal="general",
        weekly_days=3,
        session_minutes=minutes,
        equipment=["bodyweight"],
    )
    plan = build_plan(args, catalog)
    for day in plan.days:
        deviation = abs(day.estimated_minutes - minutes) / minutes
        assert deviation <= 0.2, (day.day_index, day.estimated_minutes, minutes)


def test_equipment_is_never_exceeded(catalog):
    args = GeneratePlanInput(
        level="beginner",
        goal="lose_fat",
        weekly_days=4,
        equipment=["bodyweight"],
    )
    plan = build_plan(args, catalog)
    for day in plan.days:
        for exercise in day.exercises:
            entry = catalog.get(exercise.exercise_id)
            assert set(entry.equipment).issubset({"bodyweight", "other"})


def test_recovery_days_are_low_volume(catalog):
    args = GeneratePlanInput(
        level="intermediate",
        goal="general",
        weekly_days=7,
        equipment=["bodyweight"],
    )
    plan = build_plan(args, catalog)
    recovery = [day for day in plan.days if "恢复" in day.focus_area]
    assert len(recovery) == 2
    assert all(day.estimated_minutes < 30 for day in recovery)


def test_start_date_is_respected(catalog):
    start = date(2026, 12, 7)
    args = GeneratePlanInput(
        level="beginner",
        goal="general",
        weekly_days=2,
        start_date=start,
        equipment=["bodyweight"],
    )
    plan = build_plan(args, catalog)
    assert plan.start_date == start
    assert plan.end_date == start + timedelta(days=6)


async def test_empty_catalog_is_unsatisfiable():
    args = GeneratePlanInput(
        level="beginner",
        goal="general",
        weekly_days=3,
        equipment=["bodyweight"],
    )
    with pytest.raises(ToolFailure) as exc:
        await handle(args, _context(ExerciseCatalog([])))
    assert exc.value.code == ErrorCode.PLAN_CONSTRAINT_UNSATISFIABLE


def test_beginner_barbell_exercise_fails_v7():
    barbell = CatalogExercise(
        exercise_id="EX-BAR",
        slug="barbell-squat",
        name="杠铃深蹲",
        aliases=(),
        category="legs",
        movement_pattern="squat",
        difficulty="beginner",
        equipment=("barbell",),
        primary_muscles=("股四头肌",),
        secondary_muscles=(),
        default_sets=3,
        reps_low=8,
        reps_high=12,
        reps_unit="reps",
        default_rest_seconds=90,
        file="",
        image="",
        source_ids=(),
    )
    catalog = ExerciseCatalog([barbell])
    args = GeneratePlanInput(
        level="beginner",
        goal="build_muscle",
        weekly_days=1,
        equipment=["bodyweight", "barbell"],
    )
    plan = build_plan(args, catalog)
    issues = validate_plan(plan, args, catalog)
    assert any(issue.code == "V7" for issue in issues)
