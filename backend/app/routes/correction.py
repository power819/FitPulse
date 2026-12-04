"""
Correction Routes — photo upload and posture analysis.

Issue #7 (徐心铭) + #9 (林祺皓).

The route owns validation, storage, persistence and history.  Analysis is
delegated to the agent tool ``correct_posture`` (#9); until that tool is wired
to Claude Vision the route falls back to a rule-based demo report so the
endpoint stays usable end-to-end.

Photos are written to ``backend/uploads`` and served from ``/uploads``; the
MinIO switch lives behind the same helper, so deployment can switch without
changing the API contract.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.models.database import SessionLocal, get_db
from app.models.models import CorrectionIssue, PostureCorrection, User
from app.models.schemas import CorrectionHistoryOut, CorrectionOut
from app.routes.utils import correction_to_dict, current_user

logger = logging.getLogger(__name__)
router = APIRouter()


def _sse(event: dict[str, Any]) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
ALLOWED_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
UPLOAD_DIR = Path(__file__).resolve().parents[2] / "uploads"

PAIN_KEYWORDS = ("疼", "痛", "酸", "受伤", "拉伤", "不适", "不舒服", "麻木", "弹响", "肿")
ISSUE_RULES = (
    (("塌腰", "腰酸", "腰"), "腰部", "疑似塌腰 / 核心未收紧", "收紧腹部与臀部，保持头—背—髋一条直线。"),
    (("膝内扣", "膝盖内", "内扣", "膝盖"), "膝盖", "疑似膝内扣 / 膝盖未对齐脚尖", "膝盖沿脚尖方向移动，避免向内夹。"),
    (("耸肩", "肩"), "肩部", "疑似耸肩 / 肩胛未下沉", "下沉肩胛，避免斜方肌代偿。"),
    (("手肘", "肘"), "手肘", "疑似手肘外展过大", "手肘与躯干夹角控制在约 45°。"),
)


def _infer_exercise(text: str) -> str:
    for name in ("深蹲", "俯卧撑", "平板支撑", "臀桥", "弓步", "卷腹", "划船", "硬拉", "推举"):
        if name in text:
            return name
    return ""


def _save_upload(upload: UploadFile, data: bytes) -> str:
    suffix = Path(upload.filename or "").suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        suffix = ".jpg"
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid4().hex}{suffix}"
    (UPLOAD_DIR / filename).write_bytes(data)
    # TODO(#1/#6): switch to MinIO once bucket policy is configured; the URL
    # returned here is what the API contract exposes either way.
    return f"/api/uploads/{filename}"


def _try_agent_tool(photo_url: str, exercise_name: str) -> dict[str, Any] | None:
    """Invoke #9's correct_posture tool and parse a structured result if any."""
    try:
        from app.tools.tools import correct_posture

        result = correct_posture.invoke(
            {"photo_url": photo_url, "exercise_name": exercise_name or None}
        )
    except Exception as exc:  # tool not implemented / langchain unavailable
        logger.debug("correct_posture tool unavailable: %s", exc)
        return None

    if isinstance(result, dict):
        return result
    if isinstance(result, str):
        try:
            parsed = json.loads(result)
        except (TypeError, json.JSONDecodeError):
            return None
        return parsed if isinstance(parsed, dict) else None
    return None


def _demo_analysis(description: str, exercise_name: str) -> dict[str, Any]:
    """Rule-based fallback so the endpoint works before Claude Vision lands."""
    text = f"{description} {exercise_name}"
    issues = [
        {"body_part": body_part, "severity": "moderate", "problem": problem, "correction": fix}
        for keywords, body_part, problem, fix in ISSUE_RULES
        if any(keyword in text for keyword in keywords)
    ]
    if not issues:
        overall = "视觉模型未启用：已收到动作照片，但本次仅基于文字描述分析，未识别出明确风险点；建议按标准动作要领逐项自查。"
    else:
        overall = "视觉模型未启用：已收到动作照片，本次仅基于文字描述给出初步自查建议。"
    safety_note = ""
    if any(keyword in text for keyword in PAIN_KEYWORDS):
        safety_note = "你描述中出现了疼痛/不适信号：请立即停止训练并咨询医生，不要带痛训练。"
    return {
        "overall_assessment": overall,
        "safety_note": safety_note,
        "issues": issues,
        "detected_exercise": exercise_name or _infer_exercise(description),
    }


async def _analyze(
    photo_url: str, description: str, exercise_name: str, base_url: str
) -> dict[str, Any]:
    """优先用视觉模型（百炼 qwen-vl）分析；不可用时回退规则。"""
    try:
        from app.tools.vision import get_vision_client

        vision = get_vision_client()
        absolute_url = photo_url
        if photo_url.startswith("/"):
            absolute_url = base_url + photo_url

        payload = await vision.analyze(
            absolute_url,
            description=description or None,
            exercise_hint=exercise_name or None,
        )
        if not isinstance(payload, dict) or payload.get("mock"):
            return _demo_analysis(description, exercise_name)

        try:
            confidence = float(payload.get("confidence", 0.0))
        except (TypeError, ValueError):
            confidence = 0.0
        if confidence < 0.5:
            return {
                "overall_assessment": "未能从照片中识别出明确的训练动作，请上传全身侧面、光线充足的动作照片后重试。",
                "safety_note": "",
                "issues": [],
                "detected_exercise": "",
                "vision": True,
            }

        detected = str(
            payload.get("detected_exercise")
            or exercise_name
            or _infer_exercise(description)
            or "该动作"
        )
        issues: list[dict[str, Any]] = []
        for obs in payload.get("observations") or []:
            if not isinstance(obs, dict):
                continue
            body_part = str(obs.get("body_part", "")).strip() or "全身"
            finding = str(obs.get("finding", "")).strip()
            if not finding:
                continue
            issues.append(
                {
                    "body_part": body_part,
                    "severity": "moderate",
                    "problem": finding,
                    "correction": f"对照标准动作调整{body_part}位置，降低幅度与速度，保持核心收紧。",
                }
            )

        if issues:
            overall = f"识别为「{detected}」，检查到 {len(issues)} 处需要关注的姿势问题。"
        else:
            overall = f"识别为「{detected}」，照片中未观察到明显姿势偏差。"

        safety_note = ""
        if any(k in f"{description}" for k in PAIN_KEYWORDS):
            safety_note = "你描述中出现了疼痛/不适信号：请立即停止训练并咨询医生，不要带痛训练。"

        return {
            "overall_assessment": overall,
            "safety_note": safety_note,
            "issues": issues,
            "detected_exercise": detected,
            "vision": True,
        }
    except Exception:
        logger.exception(
            "视觉分析失败，回退文字规则（检查 VISION_API_KEY 是否有效、"
            "VISION_MODEL 是否为 qwen3-vl-plus、是否已开通视觉模型权限）"
        )
        result = _demo_analysis(description, exercise_name)
        result["vision"] = False
        return result


@router.post("/uploads")
async def upload_image(file: UploadFile = File(...)) -> dict[str, Any]:
    """上传图片，返回可用 URL（前端 uploadImage 契约）。"""
    content_type = file.content_type or ""
    if content_type and not content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="仅支持 JPG/PNG/WebP 图片")
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="上传文件为空")
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="图片大小不能超过 10MB")
    return {"url": _save_upload(file, data)}


@router.post("/correction")
async def analyze_posture(
    request: Request,
    file: UploadFile | None = File(default=None),
    image: UploadFile | None = File(default=None),
    photo_url: str = Form(default=""),
    description: str = Form(default=""),
    exercise_name: str = Form(default=""),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> StreamingResponse:
    """上传动作照片 → 流式返回姿态纠正报告（SSE，与前端 dataSource 契约一致）。"""
    upload = file or image
    if upload is None and not photo_url.strip():
        raise HTTPException(status_code=400, detail="请上传动作照片（字段名 file 或 image，或 photo_url）")

    if upload is not None:
        content_type = upload.content_type or ""
        if content_type and not content_type.startswith("image/"):
            raise HTTPException(status_code=400, detail="仅支持 JPG/PNG/WebP 图片")
        data = await upload.read()
        if not data:
            raise HTTPException(status_code=400, detail="上传文件为空")
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="图片大小不能超过 10MB")
        photo_url = _save_upload(upload, data)

    user_id = user.id
    desc = description.strip()
    ex = exercise_name.strip()
    # 反代（Railway）后 request.base_url 给的是内网 http，且可能协议异常；直接用 Host 头
    # + x-forwarded-proto 拼对外绝对地址，末尾不带斜杠，避免视觉下载图片时协议被剥掉。
    scheme = (request.headers.get("x-forwarded-proto") or "https").split(",")[0].strip()
    host = request.headers.get("host") or request.url.hostname or ""
    base_url = f"{scheme}://{host}"

    async def event_stream():
        yield _sse({"type": "thinking", "content": "正在识别动作与拍摄角度…"})
        yield _sse({"type": "tool_call", "tool": "analyze_posture", "label": "比对图片与知识库姿态要点", "status": "running"})

        analysis = await _analyze(photo_url, desc, ex, base_url)

        yield _sse({"type": "tool_call", "tool": "analyze_posture", "label": "比对知识库姿态要点", "status": "done"})

        with SessionLocal() as session:
            correction = PostureCorrection(
                user_id=user_id,
                photo_url=photo_url,
                overall_assessment=str(analysis.get("overall_assessment", "")),
                safety_note=str(analysis.get("safety_note") or ""),
            )
            session.add(correction)
            session.flush()
            for issue in analysis.get("issues") or []:
                if not isinstance(issue, dict) or not issue.get("body_part"):
                    continue
                severity = issue.get("severity")
                if severity not in ("mild", "moderate", "severe"):
                    severity = "moderate"
                session.add(
                    CorrectionIssue(
                        correction_id=correction.id,
                        body_part=str(issue.get("body_part"))[:50],
                        severity=severity,
                        problem=str(issue.get("problem", "")),
                        correction=str(issue.get("correction", "")),
                    )
                )
            session.commit()
            session.refresh(correction)
            report = correction_to_dict(correction)
            report["exercise_name"] = (
                ex or _infer_exercise(desc) or str(analysis.get("detected_exercise", "") or "")
            )

        overall = str(analysis.get("overall_assessment", "") or "")
        if overall:
            yield _sse({"type": "text", "content": overall})
        yield _sse({"type": "correction", "data": report})
        yield _sse({"type": "done"})

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.get("/correction/history", response_model=CorrectionHistoryOut)
def correction_history(
    page: int = Query(default=1, ge=1),
    size: int = Query(default=10, ge=1, le=50),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """分页返回当前用户的纠错历史（按时间倒序）。"""
    query = db.query(PostureCorrection).filter(PostureCorrection.user_id == user.id)
    total = query.count()
    rows = (
        query.order_by(PostureCorrection.created_at.desc())
        .offset((page - 1) * size)
        .limit(size)
        .all()
    )
    items = [correction_to_dict(row) for row in rows]
    return {
        "history": items,
        "items": items,  # 兼容前端 dataSource（读 items 字段）
        "total": total,
        "page": page,
        "page_size": size,
    }


@router.get("/correction/{correction_id}", response_model=CorrectionOut)
def get_correction(
    correction_id: str,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """获取单条纠错记录详情。"""
    correction = db.get(PostureCorrection, correction_id)
    if correction is None or correction.user_id != user.id:
        raise HTTPException(status_code=404, detail="纠错记录不存在")
    return correction_to_dict(correction)
