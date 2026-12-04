"""
Tool: ``correct_posture`` — photo based posture analysis.
Issue #16 (林祺皓) — 工具调用 / 流程编排

Pipeline (design doc §4.4.2):
URL allow-list → Claude Vision → dual RAG retrieval → deviation matching →
safety judgement → CorrectionReport.
"""
from __future__ import annotations

import uuid
from typing import Any

from app.config import settings
from app.orchestrator.context import ToolContext
from app.tools.catalog import get_catalog
from app.tools.errors import ErrorCode, ToolFailure
from app.tools.safety import (
    merge_symptoms,
    safety_note_for,
    scan_symptoms,
    validate_image_url,
)
from app.tools.schemas import (
    CORRECT_POSTURE_DESCRIPTION,
    CorrectionIssue,
    CorrectionReference,
    CorrectionReport,
    CorrectPostureInput,
)
from app.tools.vision import get_vision_client

TOOL_NAME = "correct_posture"
DESCRIPTION = CORRECT_POSTURE_DESCRIPTION

_BODY_PARTS = ("膝", "腰", "背", "肩", "髋", "踝", "肘", "腕", "颈", "核心", "骨盆")

_LIMITATIONS = [
    "基于单张二维照片，无法判断负重、下蹲深度与关节稳定性。",
    "拍摄角度会影响判断，建议正侧面各拍一张后再评估。",
]


async def handle(args: CorrectPostureInput, ctx: ToolContext) -> CorrectionReport:
    validate_image_url(args.image_url, settings.IMAGE_URL_ALLOWED_HOSTS)

    text = " ".join(part for part in (args.description, args.concern) if part)
    scan = scan_symptoms(text)
    reported = merge_symptoms(args.reported_symptoms, scan.symptoms)
    safety_level = _safety_level(scan.level, reported)

    vision = ctx.vision or get_vision_client()
    payload = await vision.analyze(
        args.image_url,
        description=args.description,
        exercise_hint=args.exercise_hint,
        concern=args.concern,
    )

    confidence = _confidence(payload.get("confidence"))
    if confidence < 0.5:
        raise ToolFailure(
            ErrorCode.IMAGE_NOT_RECOGNIZED,
            "未能识别出明确动作，请上传全身侧面、光线充足的照片。",
            suggestions=["深蹲侧面照", "俯卧撑侧面照", "平板支撑侧面照"],
            details={"confidence": confidence},
        )

    exercise_name = str(payload.get("detected_exercise") or args.exercise_hint or "该动作")
    observations = _observations(payload)
    findings_text = " ".join(item.get("finding", "") for item in observations)

    standard_chunks = _rag_search(ctx, f"{exercise_name} 标准动作", "standard_action")
    error_chunks = _rag_search(ctx, f"{exercise_name} {findings_text} 常见错误", "error_harm")
    chunks = [*standard_chunks, *error_chunks]

    common_errors = _common_errors(ctx, exercise_name)
    issues = [
        _build_issue(item, common_errors, chunks, is_emergency=safety_level == "emergency")
        for item in observations[:6]
    ]

    references = _references(chunks)
    limitations = list(_LIMITATIONS)
    if not chunks:
        limitations.append("知识库暂未覆盖该动作的细节，以下纠正建议为通用建议。")
    if payload.get("mock"):
        limitations.insert(0, "开发模式：视觉分析为模拟数据，不能作为真实姿势评估依据。")

    if issues:
        assessment = (
            f"识别为「{exercise_name}」，检查到 {len(issues)} 处需要关注的姿势问题。"
        )
    else:
        assessment = f"识别为「{exercise_name}」，照片中未观察到明显姿势偏差。"

    return CorrectionReport(
        correction_id=f"co_{uuid.uuid4().hex[:10]}",
        detected_exercise=exercise_name,
        detection_confidence=confidence,
        overall_assessment=assessment,
        issues=issues,
        safety_note=safety_note_for(safety_level),
        is_emergency=safety_level == "emergency",
        references=references,
        limitations=limitations,
    )


def _safety_level(scan_level: str, reported: list[str]) -> str:
    if scan_level == "emergency":
        return "emergency"
    symptoms = {item for item in reported if item != "none"}
    if scan_level == "danger" or symptoms:
        return "danger"
    return scan_level


def _confidence(value: Any) -> float:
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, confidence))


def _observations(payload: dict) -> list[dict[str, str]]:
    raw = payload.get("observations")
    if not isinstance(raw, list):
        return []
    result: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        body_part = str(item.get("body_part", "")).strip()
        finding = str(item.get("finding", "")).strip()
        if body_part or finding:
            result.append({"body_part": body_part or "全身", "finding": finding})
    return result


def _rag_search(ctx: ToolContext, query: str, module: str) -> list[dict]:
    if ctx.rag is None:
        return []
    try:
        return list(ctx.rag.search(query, module=module, top_k=5, threshold=0.6) or [])
    except Exception:  # noqa: BLE001 - RAG outage degrades to generic advice
        return []


def _common_errors(ctx: ToolContext, exercise_name: str) -> list[dict]:
    catalog = ctx.catalog if ctx.catalog is not None else get_catalog()
    try:
        resolved = catalog.resolve(exercise_name, fuzzy=True)
        if resolved.exercise is None:
            return []
        return list(catalog.detail(resolved.exercise).get("common_errors", []))
    except Exception:  # noqa: BLE001 - catalog lookup is best effort
        return []


def _build_issue(
    observation: dict[str, str],
    common_errors: list[dict],
    chunks: list[dict],
    *,
    is_emergency: bool,
) -> CorrectionIssue:
    body_part = observation["body_part"]
    finding = observation["finding"]
    matched = _match_common_error(body_part, finding, common_errors)

    if matched:
        advice = matched["fix"]
        problem = f"{finding}（常见问题：{matched['error']}）"
    else:
        advice = (
            f"先降低动作幅度与速度，保持{body_part}稳定；"
            "对照标准动作逐步调整，必要时使用降阶版本。"
        )
        problem = finding or f"{body_part}姿势需要调整"

    severity = _severity(finding, is_emergency)
    matched_chunks = [
        str(chunk.get("chunk_id"))
        for chunk in chunks
        if chunk.get("chunk_id") and _mentions(chunk, body_part)
    ]
    return CorrectionIssue(
        body_part=body_part,
        problem_description=problem,
        correction_advice=advice,
        reference_image_url=None,
        severity=severity,  # type: ignore[arg-type]
        matched_chunk_ids=matched_chunks[:3],
    )


def _match_common_error(
    body_part: str, finding: str, common_errors: list[dict]
) -> dict | None:
    text = f"{body_part} {finding}"
    for error in common_errors:
        haystack = f"{error.get('error', '')} {error.get('harm', '')}"
        if error.get("error") and error["error"] in text:
            return error
        if any(part in text and part in haystack for part in _BODY_PARTS):
            return error
    return None


def _severity(finding: str, is_emergency: bool) -> str:
    if is_emergency:
        return "severe"
    if any(term in finding for term in ("明显", "严重", "大幅", "塌腰", "内扣")):
        return "severe"
    if any(term in finding for term in ("轻", "略", "稍", "可能")):
        return "mild"
    return "moderate"


def _mentions(chunk: dict, body_part: str) -> bool:
    content = str(chunk.get("content", ""))
    return bool(body_part) and (body_part in content or any(p in content for p in _BODY_PARTS))


def _references(chunks: list[dict]) -> list[CorrectionReference]:
    references: list[CorrectionReference] = []
    seen: set[str] = set()
    for chunk in chunks:
        chunk_id = str(chunk.get("chunk_id") or "").strip()
        if not chunk_id or chunk_id in seen:
            continue
        module = str(chunk.get("module") or "standard_action")
        if module not in {"standard_action", "muscle_activation", "error_harm"}:
            module = "standard_action"
        references.append(
            CorrectionReference(
                chunk_id=chunk_id,
                module=module,  # type: ignore[arg-type]
                source=str(chunk.get("source") or "FitPulse 知识库"),
            )
        )
        seen.add(chunk_id)
        if len(references) >= 5:
            break
    return references
