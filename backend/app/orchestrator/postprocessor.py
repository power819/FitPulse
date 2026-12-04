"""
Response post-processing and deterministic fallbacks.
Issue #16 (林祺皓) — 工具调用 / 流程编排
"""
from __future__ import annotations

from app.orchestrator.context import TurnContext
from app.tools.safety import EMERGENCY_NOTE

_FALLBACK_NOTICE = (
    "以下为通用建议，本次未使用知识库或图片分析结果。"
)


def finalize(text: str, ctx: TurnContext) -> str:
    """Ensure safety notes win over model prose (design doc §5.11–5.12)."""
    cleaned = (text or "").strip()
    if ctx.emergency and not cleaned.startswith("⚠️"):
        cleaned = EMERGENCY_NOTE + ("\n\n" + cleaned if cleaned else "")
    return cleaned


def fallback_text(ctx: TurnContext) -> str:
    """Build a deterministic answer when the LLM is unavailable."""
    parts: list[str] = []
    if ctx.emergency:
        parts.append(EMERGENCY_NOTE)

    for envelope in ctx.prefetched:
        data = envelope.data or {}
        if envelope.ok and envelope.tool == "query_exercise":
            parts.append(_exercise_fallback(data))
        elif envelope.ok and envelope.tool == "generate_plan":
            parts.append(_plan_fallback(data))
        elif envelope.ok and envelope.tool == "correct_posture":
            parts.append(_correction_fallback(data))
        elif envelope.error is not None:
            parts.append(envelope.error.message)

    if not parts:
        parts.append("智能教练暂时繁忙，请稍后再试。")

    if any(not envelope.ok for envelope in ctx.prefetched):
        parts.append(_FALLBACK_NOTICE)
    return "\n\n".join(part for part in parts if part)


def _exercise_fallback(data: dict) -> str:
    muscles = "、".join(data.get("target_muscles", []))
    lines = [f"## {data.get('name', '动作')}"]
    if muscles:
        lines.append(f"**目标肌群**：{muscles}")
    instructions = str(data.get("instructions", "")).strip()
    if instructions:
        lines.append(instructions)
    errors = data.get("common_errors") or []
    if errors:
        lines.append("**常见错误**：")
        lines.extend(
            f"- {item.get('error', '')}：{item.get('fix', '')}" for item in errors[:3]
        )
    if data.get("source"):
        lines.append(f"*出处：{data['source']}*")
    return "\n".join(lines)


def _plan_fallback(data: dict) -> str:
    lines = [f"## 本周训练计划（{len(data.get('days', []))} 天）"]
    for day in data.get("days", []):
        names = "、".join(exercise.get("name", "") for exercise in day.get("exercises", []))
        lines.append(
            f"- 第 {day.get('day_index')} 天 · {day.get('focus_area')}：{names}"
        )
    if data.get("explanation"):
        lines.append(str(data["explanation"])[:1200])
    for note in (data.get("safety_notes") or [])[:2]:
        lines.append(f"> {note}")
    return "\n".join(lines)


def _correction_fallback(data: dict) -> str:
    lines = [f"## 动作分析：{data.get('detected_exercise', '')}"]
    if data.get("safety_note"):
        lines.insert(0, f"⚠️ {data['safety_note']}")
    lines.append(str(data.get("overall_assessment", "")))
    for issue in (data.get("issues") or [])[:5]:
        lines.append(
            f"- **{issue.get('body_part', '')}**（{issue.get('severity', '')}）："
            f"{issue.get('problem_description', '')} —— {issue.get('correction_advice', '')}"
        )
    for limitation in (data.get("limitations") or [])[:2]:
        lines.append(f"*{limitation}*")
    return "\n".join(line for line in lines if line)
