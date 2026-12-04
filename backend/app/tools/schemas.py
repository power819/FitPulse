"""
Tool contracts (Pydantic v2 single source of truth)
Issue #16 (林祺皓) — 工具调用 / 流程编排

This module mirrors ``docs/contributions/tool-schemas.json``.  The machine
readable file is the contract published to the team; the models here are the
implementation used by the registry, dispatcher and tests.  A CI contract test
(``backend/tests/contracts/test_tool_schema_parity.py``) keeps them aligned.

The ``input_schema`` exposed to the LLM is generated from these models with
``model_json_schema()`` so there is no hand-written second copy.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

# ============================================================
# Shared enums
# ============================================================
ExerciseCategory = Literal[
    "chest", "back", "legs", "shoulders", "arms", "core", "full_body"
]
Difficulty = Literal["beginner", "intermediate", "advanced"]
Equipment = Literal[
    "bodyweight",
    "yoga_mat",
    "resistance_band",
    "dumbbell",
    "barbell",
    "kettlebell",
    "pull_up_bar",
    "bench",
    "machine",
    "other",
]
FocusArea = Literal[
    "chest", "back", "legs", "shoulders", "arms", "core", "full_body"
]
PlanGoal = Literal["lose_fat", "build_muscle", "improve_posture", "general"]
Symptom = Literal[
    "pain", "numbness", "dizziness", "joint_noise", "swelling", "none"
]
Severity = Literal["mild", "moderate", "severe"]
KnowledgeModule = Literal["standard_action", "muscle_activation", "error_harm"]
MatchMethod = Literal["exact", "alias", "fuzzy"]
SplitStrategy = Literal[
    "full_body_x3", "upper_lower_x2", "push_pull_legs_5", "ppl_x2", "custom"
]
RepsUnit = Literal["reps", "seconds"]
QueryField = Literal[
    "instructions",
    "target_muscles",
    "synergists",
    "common_errors",
    "image_urls",
    "breathing",
    "tempo",
    "source",
]


class ContractModel(BaseModel):
    """Base class: unknown fields are rejected instead of silently ignored."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ============================================================
# Tool result envelope
# ============================================================
class ToolError(ContractModel):
    """Structured error returned by a tool. ``message`` is user facing."""

    code: str
    message: str
    retryable: bool
    suggestions: list[str] | None = None
    details: dict[str, Any] | None = None


class ToolMeta(ContractModel):
    """Execution metadata used for observability and truncation flags."""

    latency_ms: int = Field(ge=0)
    cached: bool = False
    retrieved_chunks: int | None = Field(default=None, ge=0)
    truncated: bool = False
    trace_id: str | None = None


DataT = TypeVar("DataT")


class ToolEnvelope(ContractModel, Generic[DataT]):
    """Uniform ``{ok, tool, data, error, meta}`` envelope."""

    ok: bool
    tool: str
    data: DataT | None = None
    error: ToolError | None = None
    meta: ToolMeta

    @model_validator(mode="after")
    def _check_invariants(self) -> ToolEnvelope[DataT]:
        if self.ok and (self.data is None or self.error is not None):
            raise ValueError("ok=true requires data != null and error == null")
        if not self.ok and (self.data is not None or self.error is None):
            raise ValueError("ok=false requires data == null and error != null")
        return self

    def for_llm(self) -> dict[str, Any]:
        """Payload injected into the LLM context; internal details stripped."""
        payload = self.model_dump(mode="json", exclude_none=True)
        if payload.get("error"):
            payload["error"].pop("details", None)
        return payload


# ============================================================
# Tool 1: query_exercise
# ============================================================
class QueryExerciseInput(ContractModel):
    name: str = Field(
        min_length=1,
        max_length=50,
        description="动作名称或常见别名，如“深蹲”“哑铃卧推”“平板支撑”。",
    )
    fields: list[QueryField] | None = Field(
        default=None,
        description="需要返回的字段子集；省略时返回全部字段。",
    )
    fuzzy: bool = Field(
        default=True,
        description="名称未精确命中时是否启用别名/模糊检索。",
    )

    @field_validator("fields")
    @classmethod
    def _dedupe_fields(cls, value: list[QueryField] | None) -> list[QueryField] | None:
        if value is None:
            return None
        return list(dict.fromkeys(value))


class CommonError(ContractModel):
    error: str = Field(description="错误表现")
    harm: str = Field(description="潜在危害")
    fix: str = Field(description="纠正方法")


class ExerciseInfo(ContractModel):
    """Action card data: exercises table + RAG standard-action knowledge."""

    exercise_id: str
    name: str
    matched_by: MatchMethod = "exact"
    category: ExerciseCategory
    difficulty: Difficulty
    equipment_needed: str | None = None
    target_muscles: list[str] = Field(min_length=1)
    synergists: list[str] = Field(default_factory=list)
    instructions: str = Field(description="Markdown 格式的标准动作要领。")
    breathing: str | None = None
    tempo: str | None = None
    common_errors: list[CommonError] = Field(default_factory=list)
    image_urls: list[str] = Field(default_factory=list)
    source: str | None = Field(default=None, description="知识出处，前端需展示。")


# ============================================================
# Tool 2: generate_plan
# ============================================================
class GeneratePlanInput(ContractModel):
    level: Difficulty = Field(description="用户健身水平。")
    goal: PlanGoal = Field(description="训练目标。")
    equipment: list[Equipment] = Field(
        default_factory=lambda: ["bodyweight"],
        description="可用器械；空数组视为仅自重。",
    )
    weekly_days: int = Field(ge=1, le=7, description="每周可训练天数。")
    session_minutes: int = Field(
        default=30, ge=15, le=120, description="单次训练时长（分钟）。"
    )
    focus: list[FocusArea] | None = Field(
        default=None, description="优先训练部位；省略时按目标自动分配。"
    )
    constraints: str | None = Field(
        default=None,
        max_length=500,
        description="额外约束，如宿舍安静、膝盖旧伤、无卧推凳等。",
    )
    start_date: date | None = Field(
        default=None, description="计划开始日期（YYYY-MM-DD）；省略时取服务器当天。"
    )
    week_number: int = Field(
        default=1, ge=1, le=52, description="自用户开始训练起的周序号。"
    )

    @field_validator("equipment")
    @classmethod
    def _dedupe_equipment(cls, value: list[Equipment]) -> list[Equipment]:
        return list(dict.fromkeys(value)) or ["bodyweight"]

    @field_validator("focus")
    @classmethod
    def _dedupe_focus(cls, value: list[FocusArea] | None) -> list[FocusArea] | None:
        if value is None:
            return None
        return list(dict.fromkeys(value)) or None


class PlanExercise(ContractModel):
    exercise_id: str
    name: str
    sets: int = Field(ge=1, le=10)
    reps: int = Field(ge=1, le=300)
    reps_unit: RepsUnit = "reps"
    rest_seconds: int = Field(ge=0, le=300)
    notes: str | None = None
    sort_order: int = Field(ge=0)


class PlanSegment(ContractModel):
    minutes: int = Field(default=0, ge=0, le=30)
    items: list[str] = Field(default_factory=list)


class PlanDay(ContractModel):
    day_index: int = Field(ge=1, le=7, description="星期几，1=周一。")
    focus_area: str
    estimated_minutes: int = Field(ge=5, le=180)
    warmup: PlanSegment | None = None
    exercises: list[PlanExercise] = Field(min_length=1, max_length=8)
    cooldown: PlanSegment | None = None
    rationale: str | None = None


class TrainingPlan(ContractModel):
    plan_id: str
    week_number: int = Field(ge=1)
    start_date: date
    end_date: date
    split_strategy: SplitStrategy
    days: list[PlanDay] = Field(min_length=1, max_length=7)
    explanation: str
    assumptions: list[str] = Field(default_factory=list)
    safety_notes: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_dates(self) -> TrainingPlan:
        if self.end_date < self.start_date:
            raise ValueError("end_date must not be earlier than start_date")
        return self


# ============================================================
# Tool 3: correct_posture
# ============================================================
class CorrectPostureInput(ContractModel):
    image_url: str = Field(
        description="用户上传图片的 MinIO 短期签名 URL。"
    )
    description: str | None = Field(
        default=None, max_length=1000, description="用户补充的文字描述。"
    )
    exercise_hint: str | None = Field(
        default=None, max_length=50, description="用户自述的动作名称。"
    )
    concern: str | None = Field(
        default=None, max_length=200, description="用户最关心的问题。"
    )
    reported_symptoms: list[Symptom] = Field(
        default_factory=lambda: ["none"],
        description="编排层安全预检得到的症状信号。",
    )

    @field_validator("reported_symptoms")
    @classmethod
    def _dedupe_symptoms(cls, value: list[Symptom]) -> list[Symptom]:
        deduped = list(dict.fromkeys(value))
        return deduped or ["none"]


class CorrectionIssue(ContractModel):
    body_part: str
    problem_description: str
    correction_advice: str
    reference_image_url: str | None = None
    severity: Severity
    matched_chunk_ids: list[str] = Field(default_factory=list)


class CorrectionReference(ContractModel):
    chunk_id: str
    module: KnowledgeModule
    source: str


class CorrectionReport(ContractModel):
    correction_id: str
    detected_exercise: str
    detection_confidence: float = Field(ge=0, le=1)
    overall_assessment: str
    issues: list[CorrectionIssue] = Field(max_length=6)
    safety_note: str | None
    is_emergency: bool
    references: list[CorrectionReference]
    limitations: list[str]


# ============================================================
# Tool descriptions (exposed to the LLM; must match tool-schemas.json)
# ============================================================
QUERY_EXERCISE_DESCRIPTION = (
    "查询健身动作的标准要领、目标肌群、协同肌群、配图、常见错误与知识出处。"
    "当用户询问某个动作怎么做、练哪里、注意事项、常见错误，或需要动作替代方案时调用。"
    "只读，不修改任何数据。"
)

GENERATE_PLAN_DESCRIPTION = (
    "根据用户健身水平、目标、可用器械、每周训练天数和单次时长，生成结构化周训练计划"
    "（含每个动作的组数、次数、休息时间）。当用户要求制定训练计划、周计划或询问今天练什么时调用。"
    "本工具只生成计划，不落库；落库由编排层调用计划服务完成。"
)

CORRECT_POSTURE_DESCRIPTION = (
    "分析用户上传的动作照片，识别动作类型与姿势偏差，结合知识库给出问题定位、纠正建议、"
    "参考配图与安全提示。当用户上传训练照片，或询问动作是否标准、哪里不对、练完酸痛时调用。"
    "输入图片必须是系统 MinIO 签名地址，不接受任意外部 URL。"
)
