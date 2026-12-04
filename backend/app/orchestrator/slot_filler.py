"""
Slot filling — collect required arguments from profile + message.
Issue #16 (林祺皓) — 工具调用 / 流程编排
"""
from __future__ import annotations

import re
from typing import Any

from app.orchestrator.context import UserProfile
from app.tools.router import (
    INTENT_EXERCISE,
    INTENT_PLAN,
    INTENT_POSTURE,
    INTENT_PROGRESS,
)

_LEVEL_MAP = (
    ("零基础", "beginner"),
    ("新手", "beginner"),
    ("初学者", "beginner"),
    ("入门", "beginner"),
    ("中级", "intermediate"),
    ("有基础", "intermediate"),
    ("进阶", "intermediate"),
    ("高级", "advanced"),
    ("老手", "advanced"),
)

_GOAL_MAP = (
    ("减脂", "lose_fat"),
    ("减肥", "lose_fat"),
    ("瘦", "lose_fat"),
    ("增肌", "build_muscle"),
    ("长肌肉", "build_muscle"),
    ("体态", "improve_posture"),
    ("驼背", "improve_posture"),
    ("圆肩", "improve_posture"),
    ("塑形", "general"),
    ("保持", "general"),
    ("健康", "general"),
)

_DB_GOAL_TO_PLAN_GOAL = {
    "lose_weight": "lose_fat",
    "build_muscle": "build_muscle",
    "stay_fit": "general",
}

_EQUIPMENT_MAP = (
    ("弹力带", "resistance_band"),
    ("哑铃", "dumbbell"),
    ("瑜伽垫", "yoga_mat"),
    ("单杠", "pull_up_bar"),
    ("引体", "pull_up_bar"),
    ("杠铃", "barbell"),
    ("壶铃", "kettlebell"),
    ("卧推凳", "bench"),
    ("训练凳", "bench"),
    ("器械", "machine"),
)

_FOCUS_MAP = (
    ("胸", "chest"),
    ("背", "back"),
    ("腿", "legs"),
    ("臀", "legs"),
    ("肩", "shoulders"),
    ("手臂", "arms"),
    ("胳膊", "arms"),
    ("核心", "core"),
    ("腹", "core"),
    ("全身", "full_body"),
)

_CN_NUMBERS = {
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
}

_EXERCISE_SUFFIXES = (
    "的动作要领",
    "的标准动作",
    "的常见错误",
    "有什么常见错误",
    "怎么做",
    "怎么练",
    "练哪里",
    "练哪块",
    "怎么用",
    "要领",
    "注意事项",
)

_EXERCISE_PREFIXES = (
    "我想知道",
    "我想问",
    "请问",
    "帮我查",
    "帮我查一下",
    "查一下",
    "介绍一下",
    "说说",
)


def fill_slots(
    intent: str,
    message: str,
    images: list[str] | None,
    profile: UserProfile | None,
    session_slots: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Merge persisted slots, profile defaults and this message's signals."""
    slots: dict[str, Any] = dict(session_slots or {})
    if profile is not None:
        slots.setdefault("level", profile.level or "beginner")
        slots.setdefault(
            "goal", _DB_GOAL_TO_PLAN_GOAL.get(profile.goal, "general")
        )
        if profile.equipment:
            slots.setdefault("equipment", _merge_equipment(profile.equipment))
        slots.setdefault("weekly_days", profile.weekly_days or 3)
        slots.setdefault("session_minutes", profile.session_minutes or 30)
        if profile.injury_history:
            slots.setdefault("constraints", profile.injury_history[:500])

    text = message or ""
    image_list = images or []

    if intent == INTENT_EXERCISE:
        name = extract_exercise_name(text) or slots.get("last_exercise")
        if name:
            slots["name"] = name
    elif intent == INTENT_PLAN:
        level = _match_map(text, _LEVEL_MAP)
        if level:
            slots["level"] = level
        goal = _match_map(text, _GOAL_MAP)
        if goal:
            slots["goal"] = goal
        days = _extract_weekly_days(text)
        if days:
            slots["weekly_days"] = days
        minutes = _extract_session_minutes(text)
        if minutes:
            slots["session_minutes"] = minutes
        equipment = _extract_equipment(text)
        if equipment:
            slots["equipment"] = equipment
        else:
            slots.setdefault("equipment", ["bodyweight"])
        focus = _extract_focus(text)
        if focus:
            slots["focus"] = focus
        constraints = _extract_constraints(text)
        if constraints:
            slots["constraints"] = constraints
    elif intent == INTENT_POSTURE:
        if image_list:
            slots["image_url"] = image_list[0]
        slots["description"] = text[:1000] if text else None
        hint = extract_exercise_name(text) or slots.get("last_exercise")
        if hint:
            slots["exercise_hint"] = hint
        if "？" in text or "?" in text or "是不是" in text or "有没有" in text:
            slots["concern"] = text[:200]
    elif intent == INTENT_PROGRESS:
        slots.setdefault("days", 7)

    return slots


def required_missing(intent: str, slots: dict[str, Any]) -> list[str]:
    """Return required slots that still have no usable value."""
    if intent == INTENT_EXERCISE:
        required = ["name"]
    elif intent == INTENT_PLAN:
        required = ["level", "goal", "weekly_days"]
    elif intent == INTENT_POSTURE:
        required = ["image_url"]
    else:
        required = []
    return [key for key in required if slots.get(key) in (None, "", [], {})]


def clarification_for(intent: str, missing: list[str]) -> str:
    """One message that asks for all missing slots at once (design §5.3.2)."""
    if intent == INTENT_EXERCISE:
        return "你想了解哪个动作？可以告诉我动作名称，例如「深蹲」「俯卧撑」「平板支撑」。"
    if intent == INTENT_PLAN:
        parts = []
        if "level" in missing:
            parts.append("训练水平（新手/中级/高级）")
        if "goal" in missing:
            parts.append("目标（减脂/增肌/体态改善）")
        if "weekly_days" in missing:
            parts.append("每周能练几天")
        return "为了给你安排计划，我需要知道：" + "、".join(parts) + "。可以一次告诉我。"
    if intent == INTENT_POSTURE:
        return "请先上传一张训练动作照片，最好包含全身侧面、光线充足，我才能帮你分析姿势。"
    return "可以再具体说说你的需求吗？"


def extract_exercise_name(message: str) -> str | None:
    text = (message or "").strip()
    for prefix in _EXERCISE_PREFIXES:
        if text.startswith(prefix):
            text = text[len(prefix):].strip()
            break
    for suffix in _EXERCISE_SUFFIXES:
        index = text.find(suffix)
        if index >= 0:
            candidate = text[:index].strip(" ，,。？?！!：:")
            if candidate and len(candidate) <= 25:
                return candidate
    # "深蹲" 这类只给动作名的输入
    if 1 < len(text) <= 12 and not re.search(r"[，,。？?！!]", text):
        return text
    return None


def _match_map(text: str, mapping: tuple[tuple[str, str], ...]) -> str | None:
    for keyword, value in mapping:
        if keyword in text:
            return value
    return None


def _extract_weekly_days(text: str) -> int | None:
    # 兼容多种说法：每周3天 / 一周3次 / 一周练3天 / 每周练三次 / 3天 / 三天 / 3次
    match = re.search(
        r"(?:每周|一周|每星期|一星期)?\s*[练去健身锻炼]?\s*([1-7一二两三四五六七])\s*[天次日]",
        text,
    )
    if not match:
        return None
    value = match.group(1)
    return int(value) if value.isdigit() else _CN_NUMBERS.get(value)


def _extract_session_minutes(text: str) -> int | None:
    match = re.search(r"(?:每次|一次|单次)?\s*(\d{2,3})\s*分钟", text)
    if not match:
        return None
    minutes = int(match.group(1))
    return minutes if 15 <= minutes <= 120 else None


def _extract_equipment(text: str) -> list[str] | None:
    found: list[str] = []
    for keyword, value in _EQUIPMENT_MAP:
        if keyword in text and value not in found:
            found.append(value)
    if not found:
        return None
    return _merge_equipment(found)


def _merge_equipment(equipment: list[str]) -> list[str]:
    merged = list(dict.fromkeys(["bodyweight", *equipment]))
    return merged


def _extract_focus(text: str) -> list[str] | None:
    found: list[str] = []
    for keyword, value in _FOCUS_MAP:
        if keyword in text and value not in found:
            found.append(value)
    return found or None


def _extract_constraints(text: str) -> str | None:
    triggers = ("不能", "不要", "宿舍", "伤", "痛", "受限", "安静", "没时间", "只有")
    if any(trigger in text for trigger in triggers):
        return text[:500]
    return None
