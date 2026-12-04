"""
Chat Routes — AI coach conversation with Server-Sent Events (SSE).

Issue #7 (徐心铭) + #9 (林祺皓).  This module owns transport, session
persistence and message storage; the agent loop itself lives in
``app.services.agent``.
"""
from __future__ import annotations

import json
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.models.database import SessionLocal, get_db
from app.models.models import AgentSession, Message, ToolCall, User
from app.models.schemas import ChatRequest
from app.orchestrator.engine import profile_from_dict
from app.routes.utils import current_user, user_to_dict
from app.services.agent import agent

router = APIRouter()
logger = logging.getLogger(__name__)


def _sse(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False)}\n\n"


def _persist_assistant(
    session_id: str,
    content: str,
    tool_events: list[dict[str, Any]],
    failed: bool,
) -> None:
    """Store the assistant reply and its tool-call trace after streaming."""
    if not content and not tool_events and not failed:
        return
    with SessionLocal() as db:
        message = Message(
            session_id=session_id,
            role="assistant",
            content=content,
            meta={"failed": failed} if failed else {},
        )
        db.add(message)
        db.flush()
        for event in tool_events:
            db.add(
                ToolCall(
                    message_id=message.id,
                    tool_name=str(event.get("tool", ""))[:100],
                    args=event.get("args"),
                    result=event.get("result"),
                )
            )
        db.commit()


@router.post("/chat")
async def chat(
    payload: ChatRequest,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """
    发送消息，以 SSE 流返回 Agent 回复。

    ``session_id`` 为空时自动创建会话；流的第一条事件会回传 ``session_id``。
    """
    session_id = (payload.session_id or "").strip()
    session = db.get(AgentSession, session_id) if session_id else None
    if session is not None and session.user_id != user.id:
        raise HTTPException(status_code=404, detail="会话不存在")
    if session is None:
        # 前端可能传本地生成的临时 session_id（或为空）→ 自动创建新会话
        session = AgentSession(user_id=user.id, task_type="chat", context={})
        db.add(session)
        db.flush()
        session_id = session.id

    db.add(Message(session_id=session_id, role="user", content=payload.message, meta={}))
    db.commit()

    profile = profile_from_dict(user_to_dict(user))

    async def event_stream():
        collected_text: list[str] = []
        tool_events: list[dict[str, Any]] = []
        failed = False

        yield _sse({"type": "session", "session_id": session_id})
        try:
            async for event in agent.process_message(
                payload.message, session_id, user_id=user.id, profile=profile
            ):
                if not isinstance(event, dict):
                    event = {"type": "token", "content": str(event)}
                event_type = event.get("type")
                if event_type in ("token", "text"):
                    collected_text.append(str(event.get("content", "")))
                elif event_type == "tool_call":
                    tool_events.append(event)
                yield _sse(event)
        except Exception:  # pragma: no cover - depends on LLM availability
            failed = True
            yield _sse(
                {
                    "type": "error",
                    "content": "智能教练暂时不可用，请稍后重试",
                }
            )
        finally:
            try:
                _persist_assistant(
                    session_id, "".join(collected_text), tool_events, failed
                )
            except Exception:  # pragma: no cover - persistence must not break the stream
                logger.exception("Failed to persist assistant message")

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
