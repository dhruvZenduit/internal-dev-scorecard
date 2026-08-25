"""
The 4-stage scoring pipeline.

Runs server-side only — no credential and no transcript leaves this process,
which is why the collector uploads instead of scoring.

Which model answers is not this file's concern: every stage goes through the
provider abstraction in `app.services.llm`, so the pipeline reads the same
whether the answer came from the Claude API or from Ollama on the host.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from typing import Any, Final, NamedTuple

from app.config import config
from app.models import (
    CollectedSession,
    DecisionsOutput,
    EpisodeMeta,
    NarrativeOutput,
    RoleType,
    StageName,
)
from app.services.errors import ScoringError, ScoringErrorCode
from app.services.llm import ProviderResult, generate_structured
from app.services.prompts import (
    DECISIONS_SCHEMA,
    EPISODE_SCHEMA,
    MERGE_SCHEMA,
    NARRATIVE_SCHEMA,
    JsonSchema,
    decisions_prompt,
    episode_prompt,
    merge_prompt,
    narrative_prompt,
)

log: Final = logging.getLogger("devscope.scoring")

# Re-exported: callers have always imported the scoring failure type from here,
# and it now lives in `errors` so providers can raise it without a cycle.
__all__ = [
    "ScoredEpisode",
    "ScoringError",
    "ScoringErrorCode",
    "StageResult",
    "run_decisions",
    "run_episode",
    "run_merge",
    "run_narrative",
    "score_episode",
]

# What a stage returns is the provider's result, unchanged.
StageResult = ProviderResult


def _call_model(*, system: str, user: str, schema: JsonSchema, stage: StageName) -> StageResult:
    """One stage against the configured provider, timed for the log.

    The log line carries the stage, the provider, the model and the duration —
    enough to debug a slow or failing run, and nothing from the transcript.
    """
    started = time.monotonic()
    try:
        result = generate_structured(system=system, user=user, schema=schema, stage=stage)
    except ScoringError as err:
        log.warning(
            "stage=%s provider=%s duration=%.1fs result=failed code=%s",
            stage,
            config.llm_provider,
            time.monotonic() - started,
            err.code,
        )
        raise
    log.info(
        "stage=%s provider=%s model=%s duration=%.1fs result=validation_success",
        stage,
        config.llm_provider,
        result.model,
        time.monotonic() - started,
    )
    return result


def run_narrative(*, session: EpisodeMeta, transcript: str, git: object) -> StageResult:
    """Stage 1 — one call per raw session."""
    prompt = narrative_prompt(session=session, transcript=transcript, git=git)
    return _call_model(
        system=prompt.system, user=prompt.user, schema=NARRATIVE_SCHEMA, stage="narrative"
    )


def run_merge(
    *, narratives: list[NarrativeOutput], role_type: RoleType, project_name: str
) -> StageResult:
    """Stage 2 — only when the episode spans more than one session."""
    prompt = merge_prompt(narratives=narratives, role_type=role_type, project_name=project_name)
    return _call_model(system=prompt.system, user=prompt.user, schema=MERGE_SCHEMA, stage="merge")


def run_decisions(*, transcript: str, role_type: RoleType) -> StageResult:
    """Stage 3 — decision classification over the raw transcript."""
    prompt = decisions_prompt(transcript=transcript, role_type=role_type)
    return _call_model(
        system=prompt.system, user=prompt.user, schema=DECISIONS_SCHEMA, stage="decisions"
    )


def run_episode(
    *,
    narrative: NarrativeOutput,
    decisions: DecisionsOutput,
    session: EpisodeMeta,
    git: object,
) -> StageResult:
    """Stage 4 — the only stage that emits scores or coaching notes."""
    prompt = episode_prompt(narrative=narrative, decisions=decisions, session=session, git=git)
    return _call_model(
        system=prompt.system, user=prompt.user, schema=EPISODE_SCHEMA, stage="episode"
    )


class ScoredEpisode(NamedTuple):
    narrative: NarrativeOutput
    decisions: DecisionsOutput
    episode: dict[str, Any]


StageObserver = Callable[[StageName, StageResult], None]


def score_episode(
    *,
    meta: EpisodeMeta,
    sessions: Sequence[CollectedSession],
    on_stage: StageObserver | None = None,
) -> ScoredEpisode:
    """Full pipeline for one upload.

    More than one entry in `sessions` means the developer's work spanned sessions
    and stage 2 runs.
    """
    narratives: list[NarrativeOutput] = []
    for s in sessions:
        res = run_narrative(
            session=meta, transcript=s.get("transcript", ""), git=s.get("git") or {}
        )
        narratives.append(res.output)
        if on_stage:
            on_stage("narrative", res)

    if not narratives:
        raise ScoringError("No sessions to score.", "BAD_OUTPUT")
    narrative = narratives[0]

    if len(narratives) > 1:
        merged = run_merge(
            narratives=narratives,
            role_type=meta["roleType"],
            project_name=meta["projectName"],
        )
        narrative = merged.output
        if on_stage:
            on_stage("merge", merged)

    # Stage 3 reads the raw transcripts, not the narrative — passive agreement is
    # exactly the kind of detail a summary smooths away.
    combined_transcript = "\n\n--- NEXT SESSION ---\n\n".join(
        s.get("transcript", "") for s in sessions
    )
    decisions = run_decisions(transcript=combined_transcript, role_type=meta["roleType"])
    if on_stage:
        on_stage("decisions", decisions)

    episode = run_episode(
        narrative=narrative,
        decisions=decisions.output,
        session=meta,
        git=[s.get("git") or {} for s in sessions],
    )
    if on_stage:
        on_stage("episode", episode)

    return ScoredEpisode(
        narrative=narrative,
        decisions=decisions.output,
        episode=episode.output,
    )
