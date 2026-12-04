"""
Safety pre-checks shared by the router, engine and posture tool.
Issue #16 (林祺皓) — 工具调用 / 流程编排
"""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit

from app.tools.errors import ErrorCode, ToolFailure

EMERGENCY_TERMS = (
    "胸痛",
    "呼吸困难",
    "无法承重",
    "不能承重",
    "明显畸形",
    "大量肿胀",
)

DANGER_TERMS = (
    "疼",
    "痛",
    "刺痛",
    "麻木",
    "头晕",
    "眩晕",
    "胸闷",
    "肿胀",
    "关节响",
    "卡住",
    "打软腿",
)

MILD_TERMS = ("酸", "紧", "累", "僵硬")

_SYMPTOM_MAP = (
    ("疼", "pain"),
    ("痛", "pain"),
    ("麻木", "numbness"),
    ("头晕", "dizziness"),
    ("眩晕", "dizziness"),
    ("响", "joint_noise"),
    ("肿", "swelling"),
)

EMERGENCY_NOTE = (
    "⚠️ 你描述的症状可能需要专业评估。请立即停止训练，避免负重和大幅度活动；"
    "如果出现胸痛、呼吸困难、明显肿胀或无法承重，请尽快就医。"
    "以下内容仅供参考，不能替代医生诊断。"
)

DANGER_NOTE = (
    "你提到疼痛或不适：若为刺痛、麻木、持续加重或伴随肿胀，请立即停止训练并就医；"
    "肌肉酸胀通常 24–48 小时缓解。"
)

GENERAL_NOTE = (
    "肌肉酸胀和关节疼痛不是一回事：酸胀通常是训练后的正常反应，"
    "关节刺痛、麻木或活动受限则应停止动作并咨询专业人士。"
)


@dataclass(frozen=True)
class SymptomScan:
    level: str  # "emergency" | "danger" | "general" | "none"
    symptoms: tuple[str, ...]
    matched_terms: tuple[str, ...]

    @property
    def is_emergency(self) -> bool:
        return self.level == "emergency"

    @property
    def needs_safety_note(self) -> bool:
        return self.level in {"emergency", "danger", "general"}


def scan_symptoms(text: str | None) -> SymptomScan:
    """Deterministically scan free text for pain / emergency signals."""
    if not text:
        return SymptomScan("none", (), ())

    emergency = tuple(term for term in EMERGENCY_TERMS if term in text)
    if emergency:
        return SymptomScan("emergency", _to_symptoms(text), emergency)

    danger = tuple(term for term in DANGER_TERMS if term in text)
    if danger:
        return SymptomScan("danger", _to_symptoms(text), danger)

    mild = tuple(term for term in MILD_TERMS if term in text)
    if mild:
        return SymptomScan("general", _to_symptoms(text), mild)

    return SymptomScan("none", (), ())


def _to_symptoms(text: str) -> tuple[str, ...]:
    symptoms: list[str] = []
    for keyword, symptom in _SYMPTOM_MAP:
        if keyword in text and symptom not in symptoms:
            symptoms.append(symptom)
    return tuple(symptoms or ["pain"])


def merge_symptoms(*groups: object) -> list[str]:
    """Merge ``reported_symptoms`` inputs into a deduplicated enum list."""
    merged: list[str] = []
    for group in groups:
        if not group:
            continue
        values = group if isinstance(group, (list, tuple, set)) else [group]
        for value in values:
            if isinstance(value, str) and value and value not in merged:
                merged.append(value)
    if not merged or merged == ["none"]:
        return ["none"]
    return [value for value in merged if value != "none"]


def safety_note_for(level: str) -> str | None:
    if level == "emergency":
        return EMERGENCY_NOTE
    if level == "danger":
        return DANGER_NOTE
    if level == "general":
        return GENERAL_NOTE
    return None


def validate_image_url(url: str, allowed_hosts: list[str]) -> str:
    """Reject arbitrary URLs (SSRF protection) before vision analysis."""
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https", "minio"}:
        raise ToolFailure(
            ErrorCode.INVALID_ARGS,
            "图片地址格式不受支持，请重新上传。",
            details={"reason": "unsupported_scheme", "scheme": parsed.scheme},
        )
    host = parsed.hostname or ""
    if parsed.scheme == "minio":
        host = parsed.netloc or host
    if not host or not any(host == allowed or host.endswith("." + allowed) for allowed in allowed_hosts):
        raise ToolFailure(
            ErrorCode.IMAGE_URL_NOT_ALLOWED,
            "图片地址不在允许的存储域内，请通过应用重新上传。",
            details={"reason": "host_not_allowed", "host": host},
        )
    return url
