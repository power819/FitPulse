"""
Exercise catalog — read-only view over FitPulse-KnowledgeBase.

The production path reads exercises from MySQL / RAG (Issue #6, #7).  Until
those services are wired, the orchestration tools use this catalog as a
deterministic fallback so the agent can be developed and demoed without the
database.  The fallback is read-only and never invents data: every field comes
from the knowledge base manifest / markdown maintained by #3 and #4.
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from difflib import get_close_matches
from pathlib import Path

_DIFFICULTY_MAP = {
    "入门": "beginner",
    "初级": "beginner",
    "新手": "beginner",
    "进阶": "intermediate",
    "中级": "intermediate",
    "高级": "advanced",
}

_CATEGORY_BY_PATTERN = {
    "squat": "legs",
    "hinge": "legs",
    "lunge": "legs",
    "horizontal_push": "chest",
    "vertical_push": "shoulders",
    "horizontal_pull": "back",
    "vertical_pull": "back",
    "core_anti_extension": "core",
    "core_anti_rotation": "core",
    "core_flexion": "core",
    "cardio": "full_body",
}

_CATEGORY_KEYWORDS = (
    ("下肢", "legs"),
    ("腿", "legs"),
    ("臀", "legs"),
    ("上肢推力", "chest"),
    ("胸", "chest"),
    ("上肢拉力", "back"),
    ("背", "back"),
    ("肩", "shoulders"),
    ("臂", "arms"),
    ("核心", "core"),
    ("腹", "core"),
    ("心肺", "full_body"),
    ("全身", "full_body"),
)

_EQUIPMENT_KEYWORDS = (
    ("无器械", "bodyweight"),
    ("自重", "bodyweight"),
    ("哑铃", "dumbbell"),
    ("弹力带", "resistance_band"),
    ("瑜伽垫", "yoga_mat"),
    ("杠铃", "barbell"),
    ("壶铃", "kettlebell"),
    ("单杠", "pull_up_bar"),
    ("引体", "pull_up_bar"),
    ("凳", "bench"),
    ("椅", "bench"),
    ("器械", "machine"),
)

_REPS_RANGE = re.compile(r"(\d+)\s*[–—\-~～至]\s*(\d+)\s*([次秒]?)")
_REPS_SINGLE = re.compile(r"(\d+)\s*([次秒])")


def _normalize(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).lower().strip()
    return re.sub(r"[\s\-_·，。、,.()（）]", "", value)


def _map_difficulty(value: str) -> str:
    return _DIFFICULTY_MAP.get(value, "beginner")


def _map_category(entry: dict) -> str:
    pattern = str(entry.get("movement_pattern", ""))
    if pattern in _CATEGORY_BY_PATTERN:
        return _CATEGORY_BY_PATTERN[pattern]
    category = str(entry.get("category", ""))
    for keyword, mapped in _CATEGORY_KEYWORDS:
        if keyword in category:
            return mapped
    return "full_body"


def map_equipment(items: Iterable[str]) -> list[str]:
    """Map Chinese knowledge-base equipment names to contract enum values."""
    mapped: list[str] = []
    for raw in items:
        text = str(raw)
        for keyword, value in _EQUIPMENT_KEYWORDS:
            if keyword in text:
                mapped.append(value)
                break
        else:
            if text.strip() in {"", "无"}:
                mapped.append("bodyweight")
            else:
                mapped.append("other")
    if not mapped:
        mapped.append("bodyweight")
    # A stable, deduplicated list keeps plan validation deterministic.
    return list(dict.fromkeys(mapped))


def _parse_reps(raw: str) -> tuple[int, int, str]:
    text = str(raw or "")
    unit = "seconds" if "秒" in text else "reps"
    match = _REPS_RANGE.search(text)
    if match:
        low, high = int(match.group(1)), int(match.group(2))
        if "秒" in text or match.group(3) == "秒":
            unit = "seconds"
        return low, high, unit
    match = _REPS_SINGLE.search(text)
    if match:
        value = int(match.group(1))
        if match.group(2) == "秒":
            unit = "seconds"
        return value, value, unit
    return 8, 12, "reps"


@dataclass(frozen=True)
class CatalogExercise:
    exercise_id: str
    slug: str
    name: str
    aliases: tuple[str, ...]
    category: str
    movement_pattern: str
    difficulty: str
    equipment: tuple[str, ...]
    primary_muscles: tuple[str, ...]
    secondary_muscles: tuple[str, ...]
    default_sets: int
    reps_low: int
    reps_high: int
    reps_unit: str
    default_rest_seconds: int
    file: str
    image: str
    source_ids: tuple[str, ...]
    tags: tuple[str, ...] = field(default_factory=tuple)

    @property
    def source(self) -> str:
        ids = "、".join(self.source_ids) if self.source_ids else "未标注"
        return f"FitPulse 知识库 {self.exercise_id}（{ids}，见 FitPulse-KnowledgeBase/SOURCES.md）"


@dataclass(frozen=True)
class ResolveResult:
    exercise: CatalogExercise | None
    matched_by: str | None
    candidates: list[CatalogExercise]


class ExerciseCatalog:
    """In-memory catalog loaded from ``FitPulse-KnowledgeBase``."""

    def __init__(self, entries: list[CatalogExercise], base_path: Path | None = None):
        self.entries = entries
        self.base_path = base_path
        self._by_id = {entry.exercise_id: entry for entry in entries}
        self._detail_cache: dict[str, dict] = {}

    # --- construction -------------------------------------------------
    @classmethod
    def from_knowledge_base(cls, base_path: Path) -> ExerciseCatalog:
        manifest_path = base_path / "manifest.json"
        if not manifest_path.exists():
            return cls([], base_path)
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        entries: list[CatalogExercise] = []
        for item in manifest.get("entries", []):
            low, high, unit = _parse_reps(item.get("default_reps", ""))
            entries.append(
                CatalogExercise(
                    exercise_id=str(item.get("id", "")),
                    slug=str(item.get("slug", "")),
                    name=str(item.get("name", "")),
                    aliases=tuple(item.get("aliases", [])),
                    category=_map_category(item),
                    movement_pattern=str(item.get("movement_pattern", "")),
                    difficulty=_map_difficulty(str(item.get("difficulty", ""))),
                    equipment=tuple(map_equipment(item.get("equipment", []))),
                    primary_muscles=tuple(item.get("primary_muscles", [])),
                    secondary_muscles=tuple(item.get("secondary_muscles", [])),
                    default_sets=int(item.get("default_sets", 2)),
                    reps_low=low,
                    reps_high=high,
                    reps_unit=unit,
                    default_rest_seconds=int(item.get("default_rest_seconds", 60)),
                    file=str(item.get("file", "")),
                    image=str(item.get("image", "")),
                    source_ids=tuple(item.get("source_ids", [])),
                    tags=tuple(item.get("tags", [])),
                )
            )
        return cls(entries, base_path)

    # --- lookup -------------------------------------------------------
    def get(self, exercise_id: str) -> CatalogExercise | None:
        return self._by_id.get(exercise_id)

    def all(self) -> list[CatalogExercise]:
        return list(self.entries)

    def resolve(self, raw_name: str, fuzzy: bool = True) -> ResolveResult:
        key = _normalize(raw_name)
        if not key:
            return ResolveResult(None, None, [])

        by_name = [e for e in self.entries if _normalize(e.name) == key]
        if by_name:
            return ResolveResult(by_name[0], "exact", [])

        by_alias = [
            e for e in self.entries if any(_normalize(a) == key for a in e.aliases)
        ]
        if by_alias:
            return ResolveResult(by_alias[0], "alias", [])

        if not fuzzy:
            return ResolveResult(None, None, [])

        contains = [
            e
            for e in self.entries
            if key in _normalize(e.name)
            or _normalize(e.name) in key
            or any(key in _normalize(a) for a in e.aliases)
        ]
        if len(contains) == 1:
            return ResolveResult(contains[0], "fuzzy", [])
        if len(contains) > 1:
            return ResolveResult(None, None, contains[:5])
        return ResolveResult(None, None, [])

    def suggestions(self, raw_name: str, limit: int = 3) -> list[str]:
        corpus: dict[str, str] = {}
        for entry in self.entries:
            corpus[_normalize(entry.name)] = entry.name
            for alias in entry.aliases:
                corpus[_normalize(alias)] = entry.name
        matches = get_close_matches(_normalize(raw_name), list(corpus), n=limit, cutoff=0.4)
        names: list[str] = []
        for match in matches:
            name = corpus[match]
            if name not in names:
                names.append(name)
        return names[:limit]

    def select(
        self,
        *,
        equipment: Iterable[str],
        level: str,
        patterns: Iterable[str] | None = None,
        categories: Iterable[str] | None = None,
        exclude: Iterable[str] = (),
        limit: int = 5,
    ) -> list[CatalogExercise]:
        """Pick exercises compatible with the user's equipment and level."""
        allowed_equipment = set(equipment)
        allowed_levels = _compatible_levels(level)
        pattern_set = set(patterns or ())
        category_set = set(categories or ())
        excluded = set(exclude)

        pool: list[CatalogExercise] = []
        for entry in self.entries:
            if entry.exercise_id in excluded:
                continue
            if entry.difficulty not in allowed_levels:
                continue
            if not set(entry.equipment).issubset(allowed_equipment):
                continue
            if pattern_set and entry.movement_pattern not in pattern_set:
                continue
            if category_set and entry.category not in category_set:
                continue
            pool.append(entry)
        return pool[:limit]

    # --- detail parsing ----------------------------------------------
    def detail(self, entry: CatalogExercise) -> dict:
        """Extract instructions / breathing / common errors from markdown."""
        if entry.exercise_id in self._detail_cache:
            return self._detail_cache[entry.exercise_id]

        detail = {
            "instructions": "",
            "breathing": None,
            "tempo": None,
            "common_errors": [],
        }
        if self.base_path is not None and entry.file:
            path = self.base_path / entry.file
            if path.exists():
                text = path.read_text(encoding="utf-8")
                standard = _extract_section(text, "标准动作")
                alignment = _extract_section(text, "关键对齐要点")
                parts = [p for p in (standard, alignment) if p]
                detail["instructions"] = "\n\n".join(parts).strip()
                breathing = _extract_section(text, "呼吸")
                detail["breathing"] = breathing.strip() if breathing else None
                detail["tempo"] = _extract_tempo(text)
                detail["common_errors"] = _extract_error_table(text)

        if not detail["instructions"]:
            detail["instructions"] = (
                f"{entry.name}：请参考知识库条目 {entry.file or entry.exercise_id}。"
            )
        self._detail_cache[entry.exercise_id] = detail
        return detail


def _compatible_levels(level: str) -> set[str]:
    if level == "beginner":
        return {"beginner"}
    if level == "intermediate":
        return {"beginner", "intermediate"}
    return {"beginner", "intermediate", "advanced"}


def _extract_section(markdown: str, title: str) -> str | None:
    match = re.search(rf"^##\s+{re.escape(title)}\s*$", markdown, re.MULTILINE)
    if not match:
        return None
    start = match.end()
    next_heading = re.search(r"^##\s+", markdown[start:], re.MULTILINE)
    end = start + next_heading.start() if next_heading else len(markdown)
    return markdown[start:end].strip()


def _extract_tempo(markdown: str) -> str | None:
    match = re.search(r"新手节奏[:：]\s*(.+)", markdown)
    return match.group(1).strip() if match else None


def _extract_error_table(markdown: str) -> list[dict]:
    section = _extract_section(markdown, "常见错误与纠正")
    if not section:
        return []
    rows: list[list[str]] = []
    for line in section.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|")]
        if not cells or set("".join(cells)) <= {"-", ":", " "}:
            continue
        rows.append(cells)
    if len(rows) <= 1:
        return []
    header, body = rows[0], rows[1:]
    errors: list[dict] = []
    for cells in body:
        if len(cells) < 3:
            continue
        error = _clean_markdown(cells[0])
        if not error:
            continue
        errors.append(
            {
                "error": error,
                "harm": _clean_markdown(" ".join(cells[1:-1])) or header[1],
                "fix": _clean_markdown(cells[-1]),
            }
        )
    return errors


def _clean_markdown(value: str) -> str:
    return value.replace("**", "").replace("`", "").strip()


def resolve_knowledge_base_path() -> Path | None:
    """Locate the knowledge base in dev, Docker and test environments."""
    candidates: list[Path] = []
    env_path = os.getenv("KNOWLEDGE_BASE_PATH", "")
    if env_path:
        candidates.append(Path(env_path))
    candidates.extend(
        [
            Path("KnowledgeBase"),
            Path("FitPulse-KnowledgeBase"),
            Path("../FitPulse-KnowledgeBase"),
            Path(__file__).resolve().parents[3] / "FitPulse-KnowledgeBase",
        ]
    )
    for candidate in candidates:
        if (candidate / "manifest.json").exists():
            return candidate.resolve()
    return None


_default_catalog: ExerciseCatalog | None = None


def get_catalog() -> ExerciseCatalog:
    """Return the process-wide fallback catalog (lazily loaded)."""
    global _default_catalog
    if _default_catalog is None:
        path = resolve_knowledge_base_path()
        _default_catalog = (
            ExerciseCatalog.from_knowledge_base(path) if path else ExerciseCatalog([])
        )
    return _default_catalog
