"""
The 4-stage scoring pipeline.

Runs server-side only — the API key never leaves this process, which is why the
collector uploads instead of scoring.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from typing import Any, Final, Literal, NamedTuple, TypeVar

import anthropic

from app.config import config
from app.models import (
    CollectedSession,
    DecisionsOutput,
    EpisodeMeta,
    NarrativeOutput,
    RoleType,
    StageName,
)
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

ScoringErrorCode = Literal["NO_API_KEY", "INPUT_TOO_LARGE", "REFUSAL", "BAD_OUTPUT"]

T = TypeVar("T")


class ScoringError(Exception):
    """Raised for conditions the operator can act on, carrying a stable code."""

    def __init__(self, message: str, code: ScoringErrorCode) -> None:
        super().__init__(message)
        self.message = message
        self.code = code


class StageResult(NamedTuple):
    output: Any
    usage: dict[str, int | None] | None
    model: str


_client: anthropic.Anthropic | None = None


def _get_client() -> anthropic.Anthropic:
    global _client
    if not config.anthropic_api_key:
        raise ScoringError(
            "ANTHROPIC_API_KEY is not set. The scoring engine cannot run. Set it in backend/.env.",
            "NO_API_KEY",
        )
    if _client is None:
        _client = anthropic.Anthropic(api_key=config.anthropic_api_key)
    return _client


# Server-side refusal fallbacks are enabled by default (see README). If the
# account or SDK rejects the beta, we drop it once and stay dropped.
_use_fallbacks = True

# Claude Opus 5 has a 1M-token context. Guard on a character estimate rather
# than truncating a transcript silently — a truncated audit is a wrong audit.
CHAR_BUDGET: Final = 3_200_000  # ~900k tokens at ~3.5 chars/token


def _assert_fits(label: str, text: str) -> None:
    if len(text) > CHAR_BUDGET:
        raise ScoringError(
            f"{label} is {len(text):,} characters, which exceeds the safe context budget "
            f"({CHAR_BUDGET:,}). Re-run the collector with a narrower --since window or a "
            "single session id rather than accepting a truncated audit.",
            "INPUT_TOO_LARGE",
        )


def _extract_json(message: Any) -> Any:
    text = "".join(block.text for block in message.content if block.type == "text").strip()

    if not text:
        raise ScoringError("Model returned no text content.", "BAD_OUTPUT")

    try:
        return json.loads(text)
    except ValueError:
        # Structured outputs should make this unreachable; salvage the outer object
        # rather than losing a whole scoring run to a stray wrapper.
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            return json.loads(text[start : end + 1])
        raise ScoringError(f"Model response was not JSON: {text[:200]}", "BAD_OUTPUT") from None


def _is_beta_rejection(err: Exception) -> bool:
    status = getattr(err, "status_code", None)
    return status == 400 and bool(re.search(r"beta|fallback", str(err), re.IGNORECASE))


def _usage_of(message: Any) -> dict[str, int | None] | None:
    usage = getattr(message, "usage", None)
    if usage is None:
        return None
    return {
        "input_tokens": getattr(usage, "input_tokens", None),
        "output_tokens": getattr(usage, "output_tokens", None),
    }


def _call_claude(*, system: str, user: str, schema: JsonSchema, stage: StageName) -> StageResult:
    global _use_fallbacks

    client = _get_client()
    _assert_fits(f'Stage "{stage}" input', system + user)

    base: dict[str, Any] = {
        "model": config.model,
        "max_tokens": 32000,
        "system": system,
        "messages": [{"role": "user", "content": user}],
        "thinking": {"type": "adaptive"},
        "output_config": {
            "effort": config.effort,
            "format": {"type": "json_schema", "schema": schema},
        },
    }

    def attempt(with_fallbacks: bool) -> Any:
        params = dict(base)
        if with_fallbacks:
            params["betas"] = ["server-side-fallback-2026-07-01"]
            params["fallbacks"] = "default"
        with client.beta.messages.stream(**params) as stream:
            return stream.get_final_message()

    try:
        message = attempt(_use_fallbacks)
    except anthropic.APIStatusError as err:
        if not _use_fallbacks or not _is_beta_rejection(err):
            raise
        _use_fallbacks = False
        message = attempt(False)

    if message.stop_reason == "refusal":
        category = getattr(message.stop_details, "category", None) or "unknown"
        raise ScoringError(
            f'Scoring stage "{stage}" was declined by the safety classifier ({category}).',
            "REFUSAL",
        )

    return StageResult(
        output=_extract_json(message),
        usage=_usage_of(message),
        model=message.model,
    )


def run_narrative(*, session: EpisodeMeta, transcript: str, git: object) -> StageResult:
    """Stage 1 — one call per raw session."""
    prompt = narrative_prompt(session=session, transcript=transcript, git=git)
    return _call_claude(
        system=prompt.system, user=prompt.user, schema=NARRATIVE_SCHEMA, stage="narrative"
    )


def run_merge(
    *, narratives: list[NarrativeOutput], role_type: RoleType, project_name: str
) -> StageResult:
    """Stage 2 — only when the episode spans more than one session."""
    prompt = merge_prompt(narratives=narratives, role_type=role_type, project_name=project_name)
    return _call_claude(system=prompt.system, user=prompt.user, schema=MERGE_SCHEMA, stage="merge")


def run_decisions(*, transcript: str, role_type: RoleType) -> StageResult:
    """Stage 3 — decision classification over the raw transcript."""
    prompt = decisions_prompt(transcript=transcript, role_type=role_type)
    return _call_claude(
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
    return _call_claude(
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
