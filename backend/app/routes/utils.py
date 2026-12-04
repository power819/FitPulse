"""
Shared route helpers: current-user resolution and ORM → dict serialisers.
"""
from __future__ import annotations

from typing import Any

from fastapi import Depends, Header, HTTPException
from sqlalchemy.orm import Session

from app.models.database import get_db
from app.models.models import (
    AgentSession,
    Exercise,
    PlanDay,
    PlanExercise,
    PostureCorrection,
    TrainingPlan,
    User,
)
from app.models.seed import DEMO_USER_ID, ensure_demo_user


def current_user(
    db: Session = Depends(get_db),
    x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> User:
    """
    Resolve the acting user.

    Authentication (#8) is not part of the 10-endpoint contract yet, so the API
    serves the seeded demo user.  ``X-User-Id`` lets tests and the future
    frontend switch users without a login flow.
    """
    user_id = x_user_id or DEMO_USER_ID
    user = db.get(User, user_id)
    if user is None:
        if x_user_id:
            raise HTTPException(status_code=404, detail="用户不存在")
        user = ensure_demo_user(db)
    return user


def _as_list(value: Any) -> list:
    return list(value) if isinstance(value, (list, tuple)) else []


def user_to_dict(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "nickname": user.nickname,
        "avatar_url": user.avatar_url or "",
        "level": user.level,
        "goal": user.goal,
        "equipment": _as_list(user.equipment),
        "weekly_days": user.weekly_days,
        "created_at": user.created_at,
        "updated_at": user.updated_at,
    }


def exercise_to_dict(exercise: Exercise) -> dict[str, Any]:
    return {
        "id": exercise.id,
        "name": exercise.name,
        "module": exercise.module,
        "target_muscles": _as_list(exercise.target_muscles),
        "difficulty": exercise.difficulty,
        "equipment_needed": _as_list(exercise.equipment_needed),
        "description": exercise.description or "",
        "form_cues": exercise.form_cues or "",
        "breathing": exercise.breathing or "",
        "common_errors": exercise.common_errors or "",
        "image_urls": _as_list(exercise.image_urls),
        "video_url": exercise.video_url or "",
        "tags": _as_list(exercise.tags),
        "created_at": exercise.created_at,
    }


def plan_exercise_to_dict(plan_exercise: PlanExercise) -> dict[str, Any]:
    exercise_name = plan_exercise.exercise.name if plan_exercise.exercise else ""
    return {
        "id": plan_exercise.id,
        "exercise_id": plan_exercise.exercise_id,
        "exercise_name": exercise_name,
        "name": exercise_name,  # 兼容前端 dataSource（读 name 字段）
        "sets": plan_exercise.sets,
        "reps": plan_exercise.reps,
        "rest_seconds": plan_exercise.rest_seconds,
        "sort_order": plan_exercise.sort_order,
    }


def plan_day_to_dict(day: PlanDay) -> dict[str, Any]:
    exercises = sorted(day.exercises, key=lambda item: item.sort_order)
    return {
        "id": day.id,
        "day_index": day.day_index,
        "focus": day.focus or "",
        "estimated_minutes": day.estimated_minutes,
        "is_completed": bool(day.is_completed),
        "exercises": [plan_exercise_to_dict(item) for item in exercises],
    }


def plan_to_dict(plan: TrainingPlan) -> dict[str, Any]:
    days = sorted(plan.plan_days, key=lambda item: item.day_index)
    return {
        "id": plan.id,
        "user_id": plan.user_id,
        "week_start": plan.week_start,
        "status": plan.status,
        "created_at": plan.created_at,
        "days": [plan_day_to_dict(day) for day in days],
    }


def correction_to_dict(correction: PostureCorrection) -> dict[str, Any]:
    return {
        "id": correction.id,
        "user_id": correction.user_id,
        "photo_url": correction.photo_url,
        "overall_assessment": correction.overall_assessment or "",
        "safety_note": correction.safety_note or "",
        "created_at": correction.created_at,
        "issues": [
            {
                "id": issue.id,
                "body_part": issue.body_part,
                "severity": issue.severity,
                "problem": issue.problem,
                "correction": issue.correction,
            }
            for issue in correction.issues
        ],
    }


def get_session_or_404(db: Session, session_id: str, user: User) -> AgentSession:
    session = db.get(AgentSession, session_id)
    if session is None or session.user_id != user.id:
        raise HTTPException(status_code=404, detail="会话不存在")
    return session


def get_plan_or_404(db: Session, plan_id: str, user: User) -> TrainingPlan:
    plan = db.get(TrainingPlan, plan_id)
    if plan is None or plan.user_id != user.id:
        raise HTTPException(status_code=404, detail="训练计划不存在")
    return plan


def get_correction_or_404(db: Session, correction_id: str, user: User) -> PostureCorrection:
    correction = db.get(PostureCorrection, correction_id)
    if correction is None or correction.user_id != user.id:
        raise HTTPException(status_code=404, detail="纠错记录不存在")
    return correction
