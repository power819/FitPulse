"""
Tool: ``generate_plan`` — structured weekly training plan.
Issue #16 (林祺皓) — 工具调用 / 流程编排

The exercise split and set/rep scheme are produced by a deterministic rule
engine (design doc §4.3.2–4.3.3), not by the LLM.  The LLM only explains the
plan.  Every result passes V1–V8 validation before it leaves the tool.
"""
from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import date, timedelta

from app.orchestrator.context import ToolContext
from app.tools.catalog import CatalogExercise, ExerciseCatalog, get_catalog
from app.tools.errors import ErrorCode, ToolFailure
from app.tools.schemas import (
    GENERATE_PLAN_DESCRIPTION,
    GeneratePlanInput,
    PlanDay,
    PlanExercise,
    PlanSegment,
    TrainingPlan,
)

TOOL_NAME = "generate_plan"
DESCRIPTION = GENERATE_PLAN_DESCRIPTION

_SPLITS: dict[int, tuple[str, tuple[str, ...]]] = {
    1: ("custom", ("全身",)),
    2: ("upper_lower_x2", ("上肢", "下肢")),
    3: ("full_body_x3", ("全身", "全身", "全身")),
    4: ("upper_lower_x2", ("上肢", "下肢", "上肢", "下肢")),
    5: ("push_pull_legs_5", ("推", "拉", "腿", "上肢", "下肢")),
    6: ("ppl_x2", ("推", "拉", "腿", "推", "拉", "腿")),
    7: ("custom", ("推", "拉", "腿", "上肢", "下肢", "恢复", "恢复")),
}

_FOCUS_PATTERNS: dict[str, tuple[str, ...] | None] = {
    "上肢": ("horizontal_push", "vertical_push", "horizontal_pull", "vertical_pull"),
    "下肢": ("squat", "hinge", "lunge"),
    "推": ("horizontal_push", "vertical_push"),
    "拉": ("horizontal_pull", "vertical_pull"),
    "腿": ("squat", "hinge", "lunge"),
    "全身": None,
    "恢复": ("core_anti_extension", "core_anti_rotation", "hinge"),
}

_FOCUS_LABEL = {
    "上肢": "上肢（推 + 拉）",
    "下肢": "下肢（蹲 + 髋 + 单腿）",
    "推": "推力（胸 + 肩 + 肱三头肌）",
    "拉": "拉力（背 + 肱二头肌）",
    "腿": "腿部（蹲 + 髋）",
    "全身": "全身（胸 + 背 + 腿 + 核心）",
    "恢复": "主动恢复（低强度核心与活动度）",
}

# (sets, rest_seconds) candidates ordered from low to high volume.
_TUNING = ((2, 45), (3, 60), (3, 75), (3, 90), (4, 75), (4, 90), (5, 90))

_WARMUP_ITEMS = ["原地踏步 2 分钟", "肩绕环 10 次", "髋关节绕环 10 次"]
_COOLDOWN_ITEMS = ["目标肌群静态拉伸 各 20 秒", "腹式呼吸 1 分钟"]
_SAFETY_NOTES = [
    "训练中出现关节刺痛、头晕、胸闷或明显肿胀时立即停止，并视情况就医。",
    "新手先保证动作质量，不要自行增加负重或硬撑次数。",
    "每组之间保持正常呼吸，避免长时间憋气。",
]


@dataclass(frozen=True)
class _ValidationIssue:
    code: str
    detail: str


async def handle(args: GeneratePlanInput, ctx: ToolContext) -> TrainingPlan:
    catalog = _catalog(ctx)
    plan = build_plan(args, catalog)
    issues = validate_plan(plan, args, catalog)
    if issues:
        detail = "; ".join(f"{issue.code}: {issue.detail}" for issue in issues)
        raise ToolFailure(
            ErrorCode.PLAN_VALIDATION_FAILED,
            "训练计划未通过校验，请调整条件后重试。",
            details={"issues": [issue.__dict__ for issue in issues], "summary": detail},
        )
    return plan


def build_plan(args: GeneratePlanInput, catalog: ExerciseCatalog) -> TrainingPlan:
    split_strategy, focuses = _SPLITS[args.weekly_days]
    start = args.start_date or date.today()
    days: list[PlanDay] = []

    for index, focus in enumerate(focuses, start=1):
        days.append(_build_day(args, catalog, focus, index))

    return TrainingPlan(
        plan_id=f"pl_{uuid.uuid4().hex[:10]}",
        week_number=args.week_number,
        start_date=start,
        end_date=start + timedelta(days=6),
        split_strategy=split_strategy,  # type: ignore[arg-type]
        days=days,
        explanation=_explain(args, split_strategy, days),
        assumptions=_assumptions(args),
        safety_notes=list(_SAFETY_NOTES),
    )


def _build_day(
    args: GeneratePlanInput, catalog: ExerciseCatalog, focus: str, day_index: int
) -> PlanDay:
    recovery = focus == "恢复"
    count = 3 if recovery else _exercise_count(args.session_minutes)
    pool = _select_pool(args, catalog, focus)
    if not pool:
        raise ToolFailure(
            ErrorCode.PLAN_CONSTRAINT_UNSATISFIABLE,
            "当前器械和水平条件下没有足够的动作可选，请放宽器械或时长限制。",
            details={
                "equipment": args.equipment,
                "level": args.level,
                "focus": focus,
            },
        )

    chosen = _rotate(pool, day_index, min(count, len(pool)))
    tuning = _pick_tuning(args, chosen, recovery)
    exercises = [
        _build_exercise(entry, index + 1, sets, rest, args)
        for index, (entry, (sets, rest)) in enumerate(zip(chosen, tuning))
    ]
    warmup_minutes = 3 if recovery else 5
    cooldown_minutes = 3 if recovery else 5
    estimated = _estimate_minutes(exercises, warmup_minutes, cooldown_minutes)

    return PlanDay(
        day_index=day_index,
        focus_area=_FOCUS_LABEL[focus],
        estimated_minutes=estimated,
        warmup=PlanSegment(minutes=warmup_minutes, items=list(_WARMUP_ITEMS)),
        exercises=exercises,
        cooldown=PlanSegment(minutes=cooldown_minutes, items=list(_COOLDOWN_ITEMS)),
        rationale=_rationale(args, focus, recovery),
    )


def _select_pool(
    args: GeneratePlanInput, catalog: ExerciseCatalog, focus: str
) -> list[CatalogExercise]:
    equipment = list(dict.fromkeys(["bodyweight", *args.equipment]))
    patterns = _FOCUS_PATTERNS.get(focus)
    pool = catalog.select(
        equipment=equipment,
        level=args.level,
        patterns=patterns,
        limit=50,
    )
    if not pool:
        pool = catalog.select(equipment=equipment, level=args.level, limit=50)

    preferred = set(args.focus or [])
    if preferred:
        pool.sort(key=lambda entry: (0 if entry.category in preferred else 1, entry.exercise_id))
    else:
        pool.sort(key=lambda entry: entry.exercise_id)
    return pool


def _rotate(
    pool: list[CatalogExercise], day_index: int, count: int
) -> list[CatalogExercise]:
    if count >= len(pool):
        return pool[:count]
    offset = ((day_index - 1) * count) % len(pool)
    return [pool[(offset + step) % len(pool)] for step in range(count)]


def _pick_tuning(
    args: GeneratePlanInput,
    chosen: list[CatalogExercise],
    recovery: bool,
) -> list[tuple[int, int]]:
    """Choose sets/rest so the day's duration lands within ±20% of budget."""
    if recovery:
        return [(2, 30)] * len(chosen)

    session = args.session_minutes
    goal_shift = -15 if args.goal == "lose_fat" else 15 if args.goal == "build_muscle" else 0
    best: tuple[int, int] = _TUNING[0]
    best_gap = math.inf
    best_estimate = 0

    for sets, rest in _TUNING:
        adjusted_rest = max(30, min(120, rest + goal_shift))
        exercises = [
            _placeholder(entry, index, sets, adjusted_rest)
            for index, entry in enumerate(chosen)
        ]
        estimate = _estimate_minutes(exercises, 5, 5)
        gap = abs(estimate - session)
        if gap < best_gap:
            best_gap = gap
            best = (sets, adjusted_rest)
            best_estimate = estimate
        if gap / session <= 0.15:
            break

    if best_estimate == 0:
        best = (3, 60)
    return [best] * len(chosen)


def _placeholder(entry: CatalogExercise, index: int, sets: int, rest: int) -> PlanExercise:
    reps = _reps_for(entry, "general")
    return PlanExercise(
        exercise_id=entry.exercise_id,
        name=entry.name,
        sets=sets,
        reps=reps,
        reps_unit=entry.reps_unit,  # type: ignore[arg-type]
        rest_seconds=rest,
        sort_order=index,
    )


def _build_exercise(
    entry: CatalogExercise,
    sort_order: int,
    sets: int,
    rest_seconds: int,
    args: GeneratePlanInput,
) -> PlanExercise:
    reps = _reps_for(entry, args.goal)
    notes = "保持动作可控与呼吸顺畅"
    if entry.reps_unit == "seconds":
        notes = f"保持 {reps} 秒，腰背中立"
    if args.level == "beginner":
        notes += "；新手可先做降阶版本"
    if args.constraints and any(term in args.constraints for term in ("膝", "腰", "伤")):
        notes += "；如有旧伤或不适立即停止"
    return PlanExercise(
        exercise_id=entry.exercise_id,
        name=entry.name,
        sets=sets,
        reps=reps,
        reps_unit=entry.reps_unit,  # type: ignore[arg-type]
        rest_seconds=rest_seconds,
        notes=notes,
        sort_order=sort_order,
    )


def _reps_for(entry: CatalogExercise, goal: str) -> int:
    if entry.reps_unit == "seconds":
        low = max(15, entry.reps_low)
        high = max(low, min(120, entry.reps_high))
        return high if goal == "improve_posture" else low
    base = round((entry.reps_low + entry.reps_high) / 2)
    if goal == "lose_fat":
        base += 3
    elif goal == "build_muscle":
        base -= 1
    return max(5, min(30, base))


def _exercise_count(session_minutes: int) -> int:
    if session_minutes <= 20:
        return 3
    if session_minutes <= 30:
        return 4
    return 5


def _estimate_minutes(
    exercises: list[PlanExercise], warmup: int, cooldown: int
) -> int:
    seconds = (warmup + cooldown) * 60
    for exercise in exercises:
        if exercise.reps_unit == "seconds":
            per_set = exercise.reps + exercise.rest_seconds
        else:
            per_set = exercise.reps * 3 + exercise.rest_seconds
        seconds += exercise.sets * per_set + 15
    return max(5, round(seconds / 60))


def _rationale(args: GeneratePlanInput, focus: str, recovery: bool) -> str:
    if recovery:
        return "主动恢复日只安排低强度核心与活动度练习，促进恢复，不追求力竭。"
    if args.level == "beginner":
        return "新手以建立动作模式和关节控制为主，优先自重动作，避免大重量复合动作。"
    if args.goal == "build_muscle":
        return "以中等次数、充分休息保证每个动作的质量与训练容量。"
    if args.goal == "lose_fat":
        return "以偏多次数、缩短休息提升训练密度，兼顾心肺与肌耐力。"
    return f"{focus}日按动作模式均衡安排，兼顾力量与稳定性。"


def _assumptions(args: GeneratePlanInput) -> list[str]:
    notes: list[str] = []
    if args.equipment == ["bodyweight"]:
        notes.append("未提供器械信息，按仅自重安排。")
    if args.session_minutes == 30:
        notes.append("未提供单次时长，按每次 30 分钟安排。")
    if not args.focus:
        notes.append("未指定重点部位，按训练目标自动分配。")
    if args.start_date is None:
        notes.append("未指定开始日期，计划从今天开始。")
    if args.week_number == 1:
        notes.append("按第 1 周安排，后续可根据完成情况调整容量。")
    if args.session_minutes > 60:
        notes.append(
            "单次时长超过 60 分钟时，主体训练按约 60 分钟安排，"
            "其余时间可做低强度有氧与拉伸。"
        )
    return notes


def _explain(
    args: GeneratePlanInput, split_strategy: str, days: list[PlanDay]
) -> str:
    lines = [
        "## 本周思路",
        f"- 训练水平：{args.level}；目标：{args.goal}；每周 {args.weekly_days} 天。",
        f"- 分化方式：{split_strategy}；每次约 {args.session_minutes} 分钟。",
        "",
        "## 每日安排",
    ]
    for day in days:
        names = "、".join(exercise.name for exercise in day.exercises)
        lines.append(f"- 第 {day.day_index} 天（{day.focus_area}）：{names}")
    lines.extend(
        [
            "",
            "## 执行提醒",
            "- 每个动作先做 1 组轻量热身，再进入正式组。",
            "- 组间休息按计划执行；动作变形时优先降次数，而不是硬撑。",
        ]
    )
    return "\n".join(lines)


# ============================================================
# Validation V1–V8 (design doc §4.3.3)
# ============================================================
def validate_plan(
    plan: TrainingPlan,
    args: GeneratePlanInput,
    catalog: ExerciseCatalog,
) -> list[_ValidationIssue]:
    issues: list[_ValidationIssue] = []

    # V1: day count
    if len(plan.days) != args.weekly_days:
        issues.append(
            _ValidationIssue("V1", f"days={len(plan.days)} expected={args.weekly_days}")
        )

    allowed_equipment = set(args.equipment) | {"bodyweight"}
    for day in plan.days:
        # V2: equipment subset
        for exercise in day.exercises:
            entry = catalog.get(exercise.exercise_id)
            if entry is None:
                issues.append(
                    _ValidationIssue("V2", f"unknown exercise {exercise.exercise_id}")
                )
                continue
            if not set(entry.equipment).issubset(allowed_equipment):
                issues.append(
                    _ValidationIssue(
                        "V2",
                        f"{exercise.name} needs {sorted(entry.equipment)}",
                    )
                )

        # V3: duration budget (recovery days are intentionally shorter; the
        # rule engine caps the main block at ~60 minutes, see assumptions).
        if "恢复" not in day.focus_area:
            budget = min(args.session_minutes, 60)
            deviation = abs(day.estimated_minutes - budget) / budget
            if deviation > 0.2:
                issues.append(
                    _ValidationIssue(
                        "V3",
                        f"day {day.day_index} estimated={day.estimated_minutes} "
                        f"budget={budget}",
                    )
                )

        # V4: warmup / body / cooldown
        if day.warmup is None or day.cooldown is None:
            issues.append(_ValidationIssue("V4", f"day {day.day_index} missing warmup/cooldown"))
        body_count = len(day.exercises)
        if not 3 <= body_count <= 5:
            issues.append(
                _ValidationIssue("V4", f"day {day.day_index} body exercises={body_count}")
            )

        # V5: no duplicate exercise in a day
        ids = [exercise.exercise_id for exercise in day.exercises]
        if len(ids) != len(set(ids)):
            issues.append(_ValidationIssue("V5", f"day {day.day_index} has duplicates"))

        # V6: set/rep/rest ranges
        for exercise in day.exercises:
            if not 2 <= exercise.sets <= 5:
                issues.append(
                    _ValidationIssue("V6", f"{exercise.name} sets={exercise.sets}")
                )
            if exercise.reps_unit == "seconds":
                if not 15 <= exercise.reps <= 120:
                    issues.append(
                        _ValidationIssue("V6", f"{exercise.name} seconds={exercise.reps}")
                    )
            elif not 5 <= exercise.reps <= 30:
                issues.append(
                    _ValidationIssue("V6", f"{exercise.name} reps={exercise.reps}")
                )
            if not 30 <= exercise.rest_seconds <= 120:
                issues.append(
                    _ValidationIssue("V6", f"{exercise.name} rest={exercise.rest_seconds}")
                )

        # V7: beginners must not get barbell compounds
        if args.level == "beginner":
            for exercise in day.exercises:
                entry = catalog.get(exercise.exercise_id)
                if entry is not None and "barbell" in entry.equipment:
                    issues.append(
                        _ValidationIssue("V7", f"beginner barbell exercise {exercise.name}")
                    )

    # V8: consecutive 7 days
    if (plan.end_date - plan.start_date) != timedelta(days=6):
        issues.append(_ValidationIssue("V8", "plan window is not 7 consecutive days"))

    return issues


def _catalog(ctx: ToolContext) -> ExerciseCatalog:
    if isinstance(ctx.catalog, ExerciseCatalog):
        return ctx.catalog
    return get_catalog()
