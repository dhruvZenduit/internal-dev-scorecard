"""
The schema check, exercised against the real scoring schemas.

If these pass but a stage still fails in production, the schema outgrew the
supported subset — that is the moment to reach for `jsonschema`.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.services.llm.validate import SchemaError, validate
from app.services.prompts import DECISIONS_SCHEMA, EPISODE_SCHEMA, NARRATIVE_SCHEMA

NARRATIVE: dict[str, Any] = {
    "task_summary": "Migrated the collector to Python.",
    "human_actions": [{"action": "Chose stdlib only", "evidence": "no pip install"}],
    "assistant_actions": [{"action": "Wrote the parser", "supervised": True}],
    "observations": ["Ran the dry-run before uploading."],
    "inferred_work_type": "feature",
    "evidence_quality": "high",
}

EPISODE: dict[str, Any] = {
    "efficiency": 7,
    "direction": 7.5,
    "code_quality": 8,
    "user_focus": 6,
    "planning": 7,
    "overall_score": 7.2,
    "confidence": "medium",
    "axis_reasoning": {
        "efficiency": "…",
        "direction": "…",
        "code_quality": "…",
        "user_focus": "…",
        "planning": "…",
    },
    "coaching_notes": [{"point": "…", "why_it_matters": "…", "next_time": "…"}],
    "standards_adherence": [{"standard": "…", "verdict": "followed", "evidence": "…"}],
}


def test_valid_narrative_passes() -> None:
    validate(NARRATIVE, NARRATIVE_SCHEMA)


def test_valid_episode_passes() -> None:
    validate(EPISODE, EPISODE_SCHEMA)


def test_missing_required_property_fails() -> None:
    payload = {k: v for k, v in NARRATIVE.items() if k != "evidence_quality"}
    with pytest.raises(SchemaError, match="evidence_quality"):
        validate(payload, NARRATIVE_SCHEMA)


def test_unexpected_property_fails() -> None:
    with pytest.raises(SchemaError, match="unexpected properties"):
        validate({**NARRATIVE, "vibes": "good"}, NARRATIVE_SCHEMA)


def test_value_outside_the_enum_fails() -> None:
    with pytest.raises(SchemaError, match="evidence_quality"):
        validate({**NARRATIVE, "evidence_quality": "excellent"}, NARRATIVE_SCHEMA)


def test_score_above_the_maximum_fails() -> None:
    with pytest.raises(SchemaError, match="above the maximum"):
        validate({**EPISODE, "overall_score": 11}, EPISODE_SCHEMA)


def test_score_below_the_minimum_fails() -> None:
    with pytest.raises(SchemaError, match="below the minimum"):
        validate({**EPISODE, "planning": 0}, EPISODE_SCHEMA)


def test_wrong_type_fails() -> None:
    with pytest.raises(SchemaError, match="expected number"):
        validate({**EPISODE, "efficiency": "seven"}, EPISODE_SCHEMA)


def test_boolean_is_not_a_number() -> None:
    with pytest.raises(SchemaError, match="boolean"):
        validate({**EPISODE, "efficiency": True}, EPISODE_SCHEMA)


def test_nested_array_item_is_checked() -> None:
    payload = {**NARRATIVE, "human_actions": [{"action": "did a thing"}]}
    with pytest.raises(SchemaError, match=r"human_actions\[0\]"):
        validate(payload, NARRATIVE_SCHEMA)


def test_nested_object_is_checked() -> None:
    payload = {**EPISODE, "axis_reasoning": {**EPISODE["axis_reasoning"], "planning": 3}}
    with pytest.raises(SchemaError, match="axis_reasoning.planning"):
        validate(payload, EPISODE_SCHEMA)


def test_decisions_counts_must_be_integers() -> None:
    payload = {"decisions": [], "genuine_count": "two", "passive_count": 0}
    with pytest.raises(SchemaError, match="expected integer"):
        validate(payload, DECISIONS_SCHEMA)


def test_decision_kind_enum_is_enforced() -> None:
    payload = {
        "decisions": [{"kind": "maybe", "category": "other", "summary": "…", "evidence": "…"}],
        "genuine_count": 0,
        "passive_count": 0,
    }
    with pytest.raises(SchemaError, match=r"decisions\[0\].kind"):
        validate(payload, DECISIONS_SCHEMA)
