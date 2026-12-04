"""
Intent Router — classify a user turn before tool dispatch.
Issue #16 (林祺皓) — 工具调用 / 流程编排

Priority (design doc §5.3.1):
1. Image upload            → posture_correction (confidence 1.0)
2. Strong keyword match    → specific intent      (confidence 0.9)
3. Weak keyword / history  → specific intent      (confidence 0.7)
4. LLM classifier          → model confidence
5. Fallback                → chitchat             (confidence 0.5)
"""
from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

INTENT_POSTURE = "posture_correction"
INTENT_PLAN = "plan_generation"
INTENT_EXERCISE = "exercise_query"
INTENT_PROGRESS = "progress_query"
INTENT_PROFILE = "profile_update"
INTENT_CHITCHAT = "chitchat"

INTENT_TO_TOOL = {
    INTENT_POSTURE: "correct_posture",
    INTENT_PLAN: "generate_plan",
    INTENT_EXERCISE: "query_exercise",
}

STRONG_KEYWORDS: dict[str, tuple[str, ...]] = {
    INTENT_POSTURE: (
        "纠姿",
        "纠正姿势",
        "动作标准吗",
        "姿势对吗",
        "帮我看看动作",
        "看看我的动作",
        "上传照片",
        "上传图片",
        "拍照",
    ),
    INTENT_PLAN: (
        "训练计划",
        "周计划",
        "给我个计划",
        "给我一个计划",
        "帮我安排",
        "怎么安排",
        "今天练什么",
        "这周练什么",
        "一周练",
        "生成计划",
        "制定计划",
        "定制计划",
        "生成训练计划",
        "制定训练计划",
    ),
    INTENT_EXERCISE: (
        "怎么做",
        "怎么练",
        "标准动作",
        "动作要领",
        "练哪里",
        "练哪块",
        "常见错误",
        "注意事项",
        "替代动作",
        "有没有别的动作",
    ),
    INTENT_PROGRESS: ("训练进度", "我的进度", "打卡记录", "练了多久", "坚持了几天"),
    INTENT_PROFILE: ("修改资料", "更新资料", "我的档案", "修改档案", "改一下资料"),
}

WEAK_KEYWORDS: dict[str, tuple[str, ...]] = {
    INTENT_POSTURE: ("姿势", "酸", "疼", "痛", "不舒服", "关节"),
    INTENT_PLAN: ("计划", "安排", "练什么", "每周", "增肌", "减脂", "塑形"),
    INTENT_EXERCISE: ("动作", "怎么用", "练法", "要领"),
    INTENT_PROGRESS: ("进度", "统计", "打卡"),
    INTENT_PROFILE: ("资料", "档案", "目标"),
}

VALID_INTENTS = set(STRONG_KEYWORDS) | {INTENT_CHITCHAT}

# Classifier signature: (message, history) -> (intent, confidence) or None.
IntentClassifier = Callable[
    [str, list[dict[str, str]]], Awaitable[tuple[str, float] | None] | tuple[str, float] | None
]


@dataclass(frozen=True)
class IntentResult:
    intent: str
    confidence: float
    method: str  # image | strong_keyword | weak_keyword | history | llm | fallback

    @property
    def tool_name(self) -> str | None:
        return INTENT_TO_TOOL.get(self.intent)

    @property
    def should_prefetch(self) -> bool:
        return self.confidence >= 0.85 and self.intent in INTENT_TO_TOOL


class IntentRouter:
    def __init__(self, classifier: IntentClassifier | None = None) -> None:
        self.classifier = classifier

    async def classify(
        self,
        message: str,
        images: list[str] | None = None,
        history: list[dict[str, str]] | None = None,
    ) -> IntentResult:
        if images:
            return IntentResult(INTENT_POSTURE, 1.0, "image")

        text = (message or "").strip()
        if not text:
            return IntentResult(INTENT_CHITCHAT, 0.5, "fallback")

        for intent, keywords in STRONG_KEYWORDS.items():
            if any(keyword in text for keyword in keywords):
                return IntentResult(intent, 0.9, "strong_keyword")

        weak_scores = {
            intent: sum(1 for keyword in keywords if keyword in text)
            for intent, keywords in WEAK_KEYWORDS.items()
        }
        best_intent = max(weak_scores, key=lambda key: weak_scores[key])
        if weak_scores[best_intent] > 0:
            return IntentResult(best_intent, 0.7, "weak_keyword")

        if history:
            last_intent = _last_user_intent(history)
            if last_intent:
                return IntentResult(last_intent, 0.65, "history")

        if self.classifier is not None:
            result = self.classifier(text, history or [])
            if inspect.isawaitable(result):
                result = await result
            if result:
                intent, confidence = result
                if intent in VALID_INTENTS:
                    return IntentResult(intent, float(confidence), "llm")

        return IntentResult(INTENT_CHITCHAT, 0.5, "fallback")


def _last_user_intent(history: list[dict[str, str]]) -> str | None:
    for entry in reversed(history):
        intent = entry.get("intent") if isinstance(entry, dict) else None
        if intent in VALID_INTENTS and intent != INTENT_CHITCHAT:
            return intent
    return None


def route_intent(message: str, has_image: bool = False) -> tuple[str, str]:
    """Backward-compatible synchronous helper.

    Returns ``(tool_name_or_intent, routing_method)``.  New code should use
    :class:`IntentRouter` so that confidence and history are available.
    """
    if has_image:
        return "correct_posture", "image"
    text = message or ""
    for intent, keywords in STRONG_KEYWORDS.items():
        if any(keyword in text for keyword in keywords):
            return INTENT_TO_TOOL.get(intent, intent), "keyword"
    for intent, keywords in WEAK_KEYWORDS.items():
        if any(keyword in text for keyword in keywords):
            return INTENT_TO_TOOL.get(intent, intent), "keyword"
    return INTENT_CHITCHAT, "llm_fallback"


def get_tool_for_intent(tool_name: str, tools: dict[str, Any]) -> Any:
    return tools.get(tool_name)
