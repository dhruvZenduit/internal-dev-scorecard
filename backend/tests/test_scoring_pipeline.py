"""
The four-stage pipeline, unchanged by the provider abstraction.

The provider is stubbed, so this asserts the pipeline's own behaviour: which
stages run, in what order, and what each one is given.
"""

from __future__ import annotations

from typing import Any

import pytest

from app.models import AXIS_WEIGHTS
from app.services import scoring
from app.services.llm.provider import ProviderResult

NARRATIVE = {
    "task_summary": "Fixed the upload dedupe.",
    "human_actions": [],
    "assistant_actions": [],
    "observations": [],
    "inferred_work_type": "bugfix",
    "evidence_quality": "high",
}
DECISIONS = {"decisions": [], "genuine_count": 0, "passive_count": 0}
EPISODE = {"overall_score": 7.0, "confidence": "medium"}

BY_STAGE: dict[str, Any] = {
    "narrative": NARRATIVE,
    "merge": {**NARRATIVE, "span_notes": "carried across two sessions"},
    "decisions": DECISIONS,
    "episode": EPISODE,
}


@pytest.fixture
def stub_provider(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Record every stage call and answer it with the shape that stage expects."""
    calls: list[dict[str, Any]] = []

    def fake(*, system: str, user: str, schema: dict, stage: str) -> ProviderResult:
        calls.append({"stage": stage, "system": system, "user": user})
        return ProviderResult(output=BY_STAGE[stage], usage=None, model="stub-model")

    monkeypatch.setattr(scoring, "generate_structured", fake)
    return calls


META = {
    "roleType": "bugfix",
    "projectName": "DevScope",
    "taskTier": "small",
    "developerName": "Test Developer",
}


def test_single_session_skips_the_merge_stage(stub_provider: list[dict[str, Any]]) -> None:
    seen: list[str] = []
    result = scoring.score_episode(
        meta=META,  # type: ignore[arg-type]
        sessions=[{"transcript": "one session", "git": {}}],
        on_stage=lambda stage, _res: seen.append(stage),
    )

    assert [c["stage"] for c in stub_provider] == ["narrative", "decisions", "episode"]
    assert seen == ["narrative", "decisions", "episode"]
    assert result.episode == EPISODE


def test_multiple_sessions_run_the_merge_stage(stub_provider: list[dict[str, Any]]) -> None:
    result = scoring.score_episode(
        meta=META,  # type: ignore[arg-type]
        sessions=[
            {"transcript": "first session", "git": {}},
            {"transcript": "second session", "git": {}},
        ],
    )

    assert [c["stage"] for c in stub_provider] == [
        "narrative",
        "narrative",
        "merge",
        "decisions",
        "episode",
    ]
    assert result.narrative["span_notes"] == "carried across two sessions"


def test_decision_stage_reads_the_raw_transcripts(stub_provider: list[dict[str, Any]]) -> None:
    """Stage 3 works from the transcript, not the narrative summary — passive
    agreement is exactly what a summary smooths away."""
    scoring.score_episode(
        meta=META,  # type: ignore[arg-type]
        sessions=[
            {"transcript": "looks good ship it", "git": {}},
            {"transcript": "second session", "git": {}},
        ],
    )

    decisions_call = next(c for c in stub_provider if c["stage"] == "decisions")
    assert "looks good ship it" in decisions_call["user"]
    assert "second session" in decisions_call["user"]


def test_architecture_standards_reach_the_scoring_stage(
    stub_provider: list[dict[str, Any]],
) -> None:
    from app.services.prompts import architecture_standards

    scoring.score_episode(
        meta=META,  # type: ignore[arg-type]
        sessions=[{"transcript": "one session", "git": {}}],
    )

    episode_call = next(c for c in stub_provider if c["stage"] == "episode")
    assert architecture_standards()[:80] in episode_call["system"]


def test_stage_results_carry_the_model_for_the_audit_trail(
    stub_provider: list[dict[str, Any]],
) -> None:
    seen: list[Any] = []
    scoring.score_episode(
        meta=META,  # type: ignore[arg-type]
        sessions=[{"transcript": "one session", "git": {}}],
        on_stage=lambda _stage, res: seen.append(res),
    )
    assert all(res.model == "stub-model" for res in seen)


def test_no_sessions_is_a_clean_failure(stub_provider: list[dict[str, Any]]) -> None:
    with pytest.raises(scoring.ScoringError) as err:
        scoring.score_episode(meta=META, sessions=[])  # type: ignore[arg-type]
    assert err.value.code == "BAD_OUTPUT"


def test_scoring_weights_are_unchanged() -> None:
    """The PRD's weighting. A silent change here would make every score before
    and after it incomparable."""
    assert AXIS_WEIGHTS == {
        "direction": 0.25,
        "code_quality": 0.25,
        "planning": 0.20,
        "efficiency": 0.15,
        "user_focus": 0.15,
    }
    assert round(sum(AXIS_WEIGHTS.values()), 6) == 1.0
