"""
Domain types. These mirror the SQLite schema exactly — a shape here that drifts
from schema.sql is a bug, so keep them side by side when changing either one.

Rows come back from the db layer as plain dicts (sqlite3 gives no typed rows),
so the TypedDicts below document those shapes rather than wrapping them.
"""

from __future__ import annotations

from typing import Final, Literal, TypedDict

RoleType = Literal["feature", "bugfix", "mixed"]
TaskTier = Literal["small", "medium", "large"]
Confidence = Literal["high", "medium", "low"]
UploadStatus = Literal["received", "scored", "failed"]
StageName = Literal["narrative", "merge", "decisions", "episode"]
DecisionKind = Literal["genuine", "passive"]
ViewerRole = Literal["admin", "leadership", "coach"]
ChallengeKind = Literal["registration", "authentication"]
AxisKey = Literal["efficiency", "direction", "code_quality", "user_focus", "planning"]

ROLE_TYPES: Final[tuple[RoleType, ...]] = ("feature", "bugfix", "mixed")
TASK_TIERS: Final[tuple[TaskTier, ...]] = ("small", "medium", "large")
AXIS_KEYS: Final[tuple[AxisKey, ...]] = (
    "efficiency",
    "direction",
    "code_quality",
    "user_focus",
    "planning",
)

# Weights behind overall_score. Stated here and in the scoring prompt.
AXIS_WEIGHTS: Final[dict[AxisKey, float]] = {
    "direction": 0.25,
    "code_quality": 0.25,
    "planning": 0.20,
    "efficiency": 0.15,
    "user_focus": 0.15,
}


# ---------------------------------------------------------------- auth/session


class AuthUser(TypedDict):
    id: int
    email: str
    displayName: str
    viewerRole: ViewerRole


# ------------------------------------------------------ scoring pipeline shapes


class CoachingNote(TypedDict, total=False):
    point: str
    why_it_matters: str
    next_time: str


class NarrativeOutput(TypedDict, total=False):
    task_summary: str
    human_actions: list[dict]
    assistant_actions: list[dict]
    observations: list[str]
    inferred_work_type: str
    evidence_quality: Confidence
    # Present only on stage-2 merged records.
    span_notes: str


class ClassifiedDecision(TypedDict):
    kind: DecisionKind
    category: str
    summary: str
    evidence: str


class DecisionsOutput(TypedDict):
    decisions: list[ClassifiedDecision]
    genuine_count: int
    passive_count: int


class ScoreInput(TypedDict):
    """Exactly what the `scores` table stores.

    The scoring pipeline produces more than this (reasoning, standards verdicts),
    so the db layer asks only for the columns it writes — that is what lets the
    seed script reuse it.
    """

    efficiency: float
    direction: float
    code_quality: float
    user_focus: float
    planning: float
    overall_score: float
    confidence: Confidence
    coaching_notes: list[CoachingNote]


class EpisodeMeta(TypedDict, total=False):
    """What the pipeline needs to know about the episode it is scoring."""

    roleType: RoleType
    projectName: str
    taskTier: TaskTier
    developerName: str


class CollectedSession(TypedDict, total=False):
    transcript: str
    git: dict
    sessionDate: str


class StageResult(TypedDict):
    output: object
    usage: dict | None
    model: str
