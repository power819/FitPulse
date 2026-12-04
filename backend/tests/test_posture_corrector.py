import pytest

from app.orchestrator.context import ToolContext
from app.tools.catalog import get_catalog
from app.tools.errors import ErrorCode, ToolFailure
from app.tools.posture_corrector import handle
from app.tools.schemas import CorrectPostureInput


class FakeVision:
    def __init__(self, payload):
        self.payload = payload

    async def analyze(self, image_url, description=None, exercise_hint=None, concern=None):
        return self.payload


class FakeRag:
    def search(self, query, module=None, top_k=5, threshold=0.6):
        return [
            {
                "chunk_id": f"chunk-{module}",
                "module": module,
                "content": "腰部保持中立，膝盖对齐脚尖",
                "source": "运动解剖学",
                "score": 0.9,
            }
        ]


def _context(vision, rag=None) -> ToolContext:
    return ToolContext(
        user_id="u1",
        session_id="s1",
        trace_id="trPosture",
        catalog=get_catalog(),
        vision=vision,
        rag=rag,
    )


_VISION_PAYLOAD = {
    "detected_exercise": "深蹲",
    "confidence": 0.86,
    "view_angle": "side",
    "visible_joints": ["hip", "knee", "spine"],
    "observations": [
        {"body_part": "膝盖", "finding": "下蹲时膝盖轻度内扣"},
        {"body_part": "腰部", "finding": "最低点腰部略微屈曲"},
    ],
    "image_quality": "good",
}


async def test_normal_report_has_issues_and_references():
    report = await handle(
        CorrectPostureInput(
            image_url="https://localhost/uploads/a.jpg",
            exercise_hint="深蹲",
        ),
        _context(FakeVision(_VISION_PAYLOAD), FakeRag()),
    )
    assert report.detected_exercise == "深蹲"
    assert report.issues
    assert report.references
    assert report.is_emergency is False
    assert report.safety_note is None
    assert report.limitations


async def test_emergency_symptom_sets_safety_note():
    report = await handle(
        CorrectPostureInput(
            image_url="https://localhost/uploads/a.jpg",
            description="做深蹲的时候胸痛",
            reported_symptoms=["pain"],
        ),
        _context(FakeVision(_VISION_PAYLOAD), FakeRag()),
    )
    assert report.is_emergency is True
    assert report.safety_note
    assert "停止训练" in report.safety_note


async def test_low_confidence_is_not_recognized():
    payload = dict(_VISION_PAYLOAD, confidence=0.3, observations=[])
    with pytest.raises(ToolFailure) as exc:
        await handle(
            CorrectPostureInput(image_url="https://localhost/uploads/a.jpg"),
            _context(FakeVision(payload)),
        )
    assert exc.value.code == ErrorCode.IMAGE_NOT_RECOGNIZED


async def test_external_url_is_rejected():
    with pytest.raises(ToolFailure) as exc:
        await handle(
            CorrectPostureInput(image_url="https://evil.example.com/a.jpg"),
            _context(FakeVision(_VISION_PAYLOAD)),
        )
    assert exc.value.code == ErrorCode.IMAGE_URL_NOT_ALLOWED
