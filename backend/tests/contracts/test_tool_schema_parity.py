"""
Contract parity: ``docs/contributions/tool-schemas.json`` ↔ Pydantic models.

Design doc §4.6 / acceptance checklist: the published JSON contract and the
code-level models must not drift.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.tools.registry import build_default_registry
from app.tools.schemas import (
    CorrectionReport,
    ExerciseInfo,
    PlanDay,
    PlanExercise,
    ToolEnvelope,
    TrainingPlan,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
CONTRACT_PATH = REPO_ROOT / "docs" / "contributions" / "tool-schemas.json"


def _contract() -> dict[str, Any]:
    return json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))


def _inline_refs(node: Any, defs: dict[str, Any], seen: frozenset[str]) -> Any:
    """Inline local ``$ref`` so model schemas and the JSON contract compare."""
    if isinstance(node, dict):
        if "$ref" in node:
            name = node["$ref"].rsplit("/", 1)[-1]
            if name in seen or name not in defs:
                return {"type": "object"}
            return _inline_refs(defs[name], defs, seen | {name})
        return {key: _inline_refs(value, defs, seen) for key, value in node.items()}
    if isinstance(node, list):
        return [_inline_refs(item, defs, seen) for item in node]
    return node


def _resolve(schema: dict[str, Any]) -> dict[str, Any]:
    return _inline_refs(schema, schema.get("$defs", {}), frozenset())


def _types(schema: dict[str, Any]) -> set[str]:
    if "type" in schema:
        value = schema["type"]
        return set(value) if isinstance(value, list) else {value}
    if "anyOf" in schema:
        result: set[str] = set()
        for part in schema["anyOf"]:
            result |= _types(part)
        return result
    return set()


def _enum(schema: dict[str, Any]) -> list[str]:
    return sorted(str(value) for value in schema.get("enum", []))


def _effective(schema: dict[str, Any]) -> dict[str, Any]:
    """Collapse ``anyOf [X, null]`` to ``X`` for structural comparison."""
    if "anyOf" in schema:
        branches = [branch for branch in schema["anyOf"] if _types(branch) != {"null"}]
        if len(branches) == 1:
            return branches[0]
    return schema


def _assert_properties(expected: dict[str, Any], actual: dict[str, Any], path: str) -> None:
    expected_props = expected.get("properties", {})
    actual_props = actual.get("properties", {})
    assert set(expected_props) == set(actual_props), f"{path} properties differ"

    expected_required = set(expected.get("required", []))
    actual_required = set(actual.get("required", []))
    assert expected_required == actual_required, f"{path} required differ"

    for name, expected_prop in expected_props.items():
        actual_prop = actual_props[name]
        expected_types = _types(expected_prop)
        actual_types = _types(actual_prop)
        if name not in expected_required:
            expected_types.discard("null")
            actual_types.discard("null")
        assert expected_types == actual_types, f"{path}.{name} types differ"

        assert _enum(expected_prop) == _enum(actual_prop), f"{path}.{name} enum differs"

        expected_effective = _effective(expected_prop)
        actual_effective = _effective(actual_prop)

        if "items" in expected_effective:
            expected_items = expected_effective["items"]
            actual_items = actual_effective["items"]
            assert _types(expected_items) == _types(actual_items), (
                f"{path}.{name} item types differ"
            )
            assert _enum(expected_items) == _enum(actual_items), (
                f"{path}.{name} item enum differs"
            )
            if "properties" in expected_items:
                _assert_properties(expected_items, actual_items, f"{path}.{name}[]")

        if "properties" in expected_effective:
            _assert_properties(
                expected_effective, actual_effective, f"{path}.{name}"
            )

    assert expected.get("additionalProperties", True) is False
    assert actual.get("additionalProperties", True) is False


def _model_schema(model: Any) -> dict[str, Any]:
    return _resolve(model.model_json_schema())


def test_contract_file_is_valid_json():
    contract = _contract()
    assert contract["version"] == "1.0.0"
    assert len(contract["tools"]) == 3
    for tool in contract["tools"]:
        assert tool["input_schema"]["type"] == "object"


def test_tool_names_and_descriptions_match_models():
    registry = build_default_registry()
    contract_tools = {tool["name"]: tool for tool in _contract()["tools"]}
    assert set(registry.names()) == set(contract_tools)
    for entry in registry.entries():
        assert entry.description == contract_tools[entry.name]["description"]


def test_input_schemas_match_pydantic_models():
    registry = build_default_registry()
    generated = {tool["name"]: tool for tool in registry.anthropic_tools()}
    contract = _contract()
    for tool in contract["tools"]:
        assert generated[tool["name"]]["input_schema"]["type"] == "object"
        _assert_properties(
            _resolve(tool["input_schema"]),
            generated[tool["name"]]["input_schema"],
            tool["name"],
        )


def test_output_data_models_match_contract_defs():
    defs = _contract()["$defs"]
    pairs = [
        ("exercise_info", ExerciseInfo),
        ("plan_day", PlanDay),
        ("plan_exercise", PlanExercise),
        ("training_plan", TrainingPlan),
        ("correction_report", CorrectionReport),
    ]
    for name, model in pairs:
        expected = _inline_refs(defs[name], defs, frozenset({name}))
        _assert_properties(expected, _model_schema(model), name)


def test_envelope_shape_is_uniform():
    schema = ToolEnvelope.model_json_schema()
    assert set(schema["properties"]) == {"ok", "tool", "data", "error", "meta"}
    assert set(schema["required"]) == {"ok", "tool", "meta"}
    assert schema["additionalProperties"] is False
