"""
Plan Routes — rule-based weekly training plan generation & management.

Issue #7 (徐心铭).  The generator selects exercises from the knowledge-base
catalog (see ``app.models.seed``) and follows the split rules agreed in the
system design document:

    3 days → full body ×3      4 days → upper/lower ×2
    5 days → push/pull/legs + upper/lower
    6 days → push/pull/legs ×2 7 days → PPL ×2 + active recovery
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.models.database import get_db
from app.models.models import PlanDay, PlanExercise, TrainingPlan, User
from app.models.schemas import PlanDayOut, PlanGenerateRequest, PlanOut
from app.models.seed import load_catalog
from app.routes.utils import (
    current_user,
    get_plan_or_404,
    plan_day_to_dict,
    plan_to_dict,
)

router = APIRouter()

LEVEL_RANK = {"beginner": 0, "intermediate": 1, "advanced": 2}
GOAL_SETS_BONUS = {"build_muscle": 1, "lose_weight": 0, "stay_fit": 0}

# The knowledge base uses fine-grained movement patterns; plan templates use
# coarse groups such as "push" / "pull" / "core".
PATTERN_GROUPS = {
    "squat": {"squat", "wall_sit"},
    "hinge": {"hinge"},
    "lunge": {"lunge"},
    "push": {"horizontal_push", "vertical_push"},
    "pull": {"horizontal_pull", "vertical_pull"},
    "core": {"core_anti_extension", "core_anti_rotation", "core_flexion"},
    "cardio": {"cardio"},
}


def _matches_pattern(item: dict[str, Any], pattern: str) -> bool:
    patterns = PATTERN_GROUPS.get(pattern, {pattern})
    return item.get("movement_pattern") in patterns


def _split_templates(weekly_days: int) -> list[tuple[str, list[str]]]:
    """Return (focus label, movement patterns) for each training day."""
    weekly_days = max(1, min(weekly_days, 7))
    full = ("全身", ["squat", "hinge", "push", "pull", "core"])
    upper = ("上肢（胸/背/肩）", ["push", "pull", "core"])
    lower = ("下肢（臀腿）", ["squat", "hinge", "lunge", "core"])
    push = ("推（胸/肩/三头）", ["push", "core"])
    pull = ("拉（背/二头）", ["pull", "core"])
    legs = ("腿（臀腿）", ["squat", "hinge", "lunge"])
    recovery = ("主动恢复（有氧+核心）", ["cardio", "core"])

    if weekly_days <= 3:
        return [full] * weekly_days
    if weekly_days == 4:
        return [upper, lower, upper, lower]
    if weekly_days == 5:
        return [push, pull, legs, upper, lower]
    if weekly_days == 6:
        return [push, pull, legs, push, pull, legs]
    return [push, pull, legs, push, pull, legs, recovery]


ESSENTIAL_EQUIPMENT = ("哑铃", "dumbbell", "弹力带", "resistance band", "壶铃", "kettlebell", "杠铃", "barbell")


def _equipment_allowed(required: list[str], owned: list[str]) -> bool:
    """
    Check whether the user owns the *essential* equipment an exercise needs.

    Furniture such as a chair or bench is assumed to be available at home, so
    only weights/bands are enforced.
    """
    owned_text = " ".join(owned).lower()
    for item in required:
        text = str(item).strip().lower()
        if text in ("", "无", "无器械", "bodyweight"):
            continue
        if not any(key in text for key in ESSENTIAL_EQUIPMENT):
            continue
        if any(key in owned_text for key in ESSENTIAL_EQUIPMENT if key in text):
            continue
        return False
    return True


def _select_exercises(
    catalog: list[dict[str, Any]],
    patterns: list[str],
    level: str,
    equipment: list[str],
    limit: int = 4,
) -> list[dict[str, Any]]:
    allowed = [
        item for item in catalog if _equipment_allowed(item["equipment"], equipment)
    ]
    max_rank = LEVEL_RANK.get(level, 0)
    preferred = [
        item for item in allowed if LEVEL_RANK.get(item["difficulty"], 0) <= max_rank
    ]
    pool = preferred + [item for item in allowed if item not in preferred]

    picked: list[dict[str, Any]] = []
    for pattern in patterns:
        for item in pool:
            if _matches_pattern(item, pattern) and item not in picked:
                picked.append(item)
                break

    if len(picked) < 3:
        for item in pool:
            if item not in picked:
                picked.append(item)
            if len(picked) >= limit:
                break

    return picked[:limit]


def _parse_generate_request(
    payload: PlanGenerateRequest | None, user: User
) -> tuple[str, str, int, list[str]]:
    payload = payload or PlanGenerateRequest()
    goal = payload.goal or user.goal
    level = payload.level or user.level
    weekly_days = payload.weekly_days or user.weekly_days or 3
    equipment = payload.equipment if payload.equipment is not None else list(user.equipment or [])
    return goal, level, weekly_days, equipment


def _build_plan(
    db: Session,
    user: User,
    goal: str,
    level: str,
    weekly_days: int,
    equipment: list[str],
    week_start: date,
) -> dict[str, Any]:
    """按给定参数生成/重建某一周的计划，返回 plan_to_dict。"""
    catalog = load_catalog()
    if not catalog:
        raise HTTPException(
            status_code=503,
            detail="知识库未就绪，暂时无法生成训练计划（请检查 FitPulse-KnowledgeBase）",
        )

    plan = (
        db.query(TrainingPlan)
        .filter(TrainingPlan.user_id == user.id, TrainingPlan.week_start == week_start)
        .first()
    )
    if plan is None:
        plan = TrainingPlan(user_id=user.id, week_start=week_start, status="active")
        db.add(plan)
        db.flush()
    else:
        plan.status = "active"
        for day in list(plan.plan_days):
            db.delete(day)
        db.flush()

    # Only one active plan per user.
    db.query(TrainingPlan).filter(
        TrainingPlan.user_id == user.id,
        TrainingPlan.id != plan.id,
        TrainingPlan.status == "active",
    ).update({"status": "abandoned"})

    bonus_sets = GOAL_SETS_BONUS.get(goal, 0)
    for day_index, (focus, patterns) in enumerate(
        _split_templates(weekly_days), start=1
    ):
        chosen = _select_exercises(
            catalog,
            patterns,
            level,
            equipment,
            limit=min(5, max(3, len(patterns))),
        )
        if not chosen:
            raise HTTPException(
                status_code=503,
                detail="知识库中没有匹配当前器械/水平的动作，无法生成计划",
            )
        day = PlanDay(
            plan_id=plan.id,
            day_index=day_index,
            focus=focus,
            estimated_minutes=max(20, 10 + 6 * len(chosen)),
            is_completed=False,
        )
        db.add(day)
        db.flush()
        for sort_order, item in enumerate(chosen):
            db.add(
                PlanExercise(
                    day_id=day.id,
                    exercise_id=item["id"],
                    sets=max(1, int(item["sets"]) + bonus_sets),
                    reps=max(1, int(item["reps"])),
                    rest_seconds=max(0, int(item["rest_seconds"])),
                    sort_order=sort_order,
                )
            )

    db.commit()
    db.expire_all()
    return plan_to_dict(db.get(TrainingPlan, plan.id))


def _monday_of(offset_weeks: int) -> date:
    """本周一 + offset_weeks 周（0=本周，-1=上周，1=下周）。"""
    monday = date.today() - timedelta(days=date.today().weekday())
    return monday + timedelta(weeks=offset_weeks)


@router.post("/plan/generate", response_model=PlanOut)
def generate_plan(
    payload: PlanGenerateRequest | None = None,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """生成（或重建）当前周的个性化训练计划。"""
    goal, level, weekly_days, equipment = _parse_generate_request(payload, user)
    return _build_plan(db, user, goal, level, weekly_days, equipment, _monday_of(0))


@router.get("/plan/{plan_id}", response_model=PlanOut)
def get_plan(
    plan_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """获取训练计划详情（含训练日与动作）。

    兼容前端按周别名取计划：``current`` / ``last`` / ``next``；
    该周计划不存在时自动生成（与 /plan/generate 一致）。
    """
    if plan_id in ("current", "last", "next"):
        offset = {"current": 0, "last": -1, "next": 1}[plan_id]
        week_start = _monday_of(offset)
        plan = (
            db.query(TrainingPlan)
            .filter(TrainingPlan.user_id == user.id, TrainingPlan.week_start == week_start)
            .first()
        )
        if plan is None:
            goal, level, weekly_days, equipment = _parse_generate_request(None, user)
            return _build_plan(db, user, goal, level, weekly_days, equipment, week_start)
        return plan_to_dict(plan)
    return plan_to_dict(get_plan_or_404(db, plan_id, user))


@router.patch("/plan/{plan_id}/day/{day_index}/toggle", response_model=PlanDayOut)
def toggle_day(
    plan_id: str,
    day_index: int,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """标记 / 取消某个训练日完成；全部完成时计划转为 completed。"""
    plan = get_plan_or_404(db, plan_id, user)
    day = next((item for item in plan.plan_days if item.day_index == day_index), None)
    if day is None:
        raise HTTPException(status_code=404, detail="训练日不存在")

    day.is_completed = not day.is_completed
    if all(item.is_completed for item in plan.plan_days):
        plan.status = "completed"
    elif plan.status == "completed":
        plan.status = "active"

    db.commit()
    db.refresh(day)
    return plan_day_to_dict(day)
