"""
SSE event protocol (design doc §5.10).
Issue #16 (林祺皓) — 工具调用 / 流程编排
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

EVENT_THINKING = "thinking"
EVENT_TOOL_CALL = "tool_call"
EVENT_TOOL_RESULT = "tool_result"
EVENT_TEXT = "text"
EVENT_CARD = "card"
EVENT_ERROR = "error"
EVENT_DONE = "done"

STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"


def thinking(content: str) -> dict[str, Any]:
    return {"type": EVENT_THINKING, "content": content}


def tool_call(
    call_id: str,
    tool: str,
    status: str,
    *,
    args_summary: str | None = None,
    summary: str | None = None,
) -> dict[str, Any]:
    event: dict[str, Any] = {
        "type": EVENT_TOOL_CALL,
        "call_id": call_id,
        "tool": tool,
        "status": status,
    }
    if args_summary:
        event["args_summary"] = args_summary
    if summary:
        event["summary"] = summary
    return event


def tool_result(call_id: str, ok: bool, summary: str | None = None) -> dict[str, Any]:
    event: dict[str, Any] = {"type": EVENT_TOOL_RESULT, "call_id": call_id, "ok": ok}
    if summary:
        event["summary"] = summary
    return event


def text(content: str) -> dict[str, Any]:
    return {"type": EVENT_TEXT, "content": content}


def card(card_type: str, payload: dict[str, Any]) -> dict[str, Any]:
    return {"type": EVENT_CARD, "card_type": card_type, "payload": payload}


def error(code: str, message: str, retryable: bool = False) -> dict[str, Any]:
    return {
        "type": EVENT_ERROR,
        "code": code,
        "message": message,
        "retryable": retryable,
    }


def done(message_id: str, usage: dict[str, int] | None = None) -> dict[str, Any]:
    return {
        "type": EVENT_DONE,
        "message_id": message_id,
        "usage": usage or {"input_tokens": 0, "output_tokens": 0},
    }


def summary_for(tool_name: str, ok: bool, data: dict[str, Any] | None) -> str:
    """Human readable tool summary; never exposes internal arguments."""
    if not ok or not data:
        return "工具执行失败"
    if tool_name == "query_exercise":
        return f"已找到动作：{data.get('name', '')}"
    if tool_name == "generate_plan":
        return f"已生成 {len(data.get('days', []))} 天训练计划"
    if tool_name == "correct_posture":
        return f"已分析动作：{data.get('detected_exercise', '')}"
    return "工具执行完成"


def args_summary(tool_name: str, args: dict[str, Any]) -> str:
    if tool_name == "query_exercise":
        return f"动作：{args.get('name', '')}"
    if tool_name == "generate_plan":
        parts = [
            str(args.get("level", "")),
            str(args.get("goal", "")),
            f"每周{args.get('weekly_days', '?')}天",
        ]
        return " / ".join(part for part in parts if part)
    if tool_name == "correct_posture":
        return "分析上传的照片"
    return ""


def card_payloads(
    tool_name: str, data: dict[str, Any] | None
) -> Iterable[dict[str, Any]]:
    if not data:
        return []
    card_type = {
        "query_exercise": "exercise",
        "generate_plan": "plan",
        "correct_posture": "correction",
    }.get(tool_name)
    if card_type is None:
        return []
    return [card(card_type, data)]
