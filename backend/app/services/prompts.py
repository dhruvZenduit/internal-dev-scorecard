"""
The scoring prompts and their JSON schemas.

The wording here is the scoring contract: change it and every score before and
after the change stops being comparable. Treat edits the way you would treat a
schema migration.
"""

from __future__ import annotations

import json
from typing import Any, Final, NamedTuple

from app.config import BACKEND_ROOT
from app.models import DecisionsOutput, EpisodeMeta, NarrativeOutput, RoleType

JsonSchema = dict[str, Any]

STANDARDS_PATH: Final = BACKEND_ROOT / "standards" / "architecture-standards.md"


class PromptPair(NamedTuple):
    """A system + user pair ready to hand to the Messages API."""

    system: str
    user: str


_standards_cache: str | None = None


def architecture_standards() -> str:
    """Architecture standards, read once per process.

    They are a plain markdown file, not code, so they can be edited (by Andre,
    per PRD Phase 3) without a deploy.
    """
    global _standards_cache
    if _standards_cache is None:
        try:
            _standards_cache = STANDARDS_PATH.read_text(encoding="utf-8").strip()
        except OSError:
            _standards_cache = (
                "(No architecture standards file found — score structural quality "
                "generically and lower confidence.)"
            )
    return _standards_cache


def _pretty(value: object) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False, default=str)


# ---------------------------------------------------------------- shared rules

EVIDENCE_RULES: Final = """
EVIDENCE RULES (non-negotiable):
- Every claim you make must be traceable to a specific quoted fragment of the transcript or diff. If you cannot quote it, do not claim it.
- No flattery, no encouragement, no hedged praise. You are not writing feedback for the developer to read; you are writing an accurate record.
- Absence of evidence is not evidence of quality. If the transcript does not show the developer reviewing the code, do not write that they reviewed it.
- Never infer skill from tone. Confident phrasing, long prompts, and polite acknowledgements are not signals.
- Describe what the human did and what the assistant did as separate things. Work the assistant performed autonomously is not the developer's work, though choosing to let it run unsupervised IS a developer decision worth recording."""

ROLE_RULES: Final = """
ROLE-AWARE EXPECTATIONS (apply the row matching role_type):
- feature: planning is expected to be visible and substantial. Expect an explicit plan, scoped steps, or a design discussion before large edits. Absent planning on a large feature is a real deficiency.
- bugfix: light planning is normal and correct. A tight reproduce -> locate -> minimal-fix -> verify loop scores WELL on Planning even with no plan document. Penalise only the absence of reproduction/verification, never the absence of ceremony.
- mixed: judge each episode by what the work actually was, using the row above that matches the task. State in your reasoning which row you applied.
Task size also moderates expectations: a small task with a short session is not "inefficient" for being short, and a large task with no checkpoints is not "focused" for being uninterrupted."""

CALIBRATION: Final = """
CALIBRATION (anti-inflation, applies to every axis):
- 1-3: actively harmful practice. Shipped unverified changes, ignored a caught problem, let the assistant rewrite things it was not asked to touch.
- 4-6: below expectation but not harmful. Passive acceptance, no verification, repeated re-prompting with no change of approach.
- 7: THE DEFAULT FOR SOLID, UNREMARKABLE WORK. A competent session with no notable failure and no notable insight is a 7. Most sessions are 7s. Do not treat 7 as a criticism.
- 8: clearly above the bar on that axis, with a specific quotable moment proving it.
- 9-10: exceptional and rare. Requires an explicit example a senior engineer would point at in review. Fewer than 1 in 20 sessions earn a 9 on any axis.
- Score each axis independently. A strong Direction score must NOT lift Code Quality. If four axes are 8 and you are about to give the fifth an 8 without separate evidence, that is halo inflation — re-read the evidence for that axis alone.
- Axis scores are not averaged into overall_score by you unless the weighting says so; follow the overall_score instruction exactly."""


# -------------------------------------------------------------------- schemas

NARRATIVE_SCHEMA: Final[JsonSchema] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "task_summary",
        "human_actions",
        "assistant_actions",
        "observations",
        "inferred_work_type",
        "evidence_quality",
    ],
    "properties": {
        "task_summary": {
            "type": "string",
            "description": "What the session was actually trying to accomplish, in one or two sentences.",
        },
        "human_actions": {
            "type": "array",
            "description": "What the developer themselves did or decided.",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["action", "evidence"],
                "properties": {
                    "action": {"type": "string"},
                    "evidence": {
                        "type": "string",
                        "description": "Short quoted fragment from the transcript.",
                    },
                },
            },
        },
        "assistant_actions": {
            "type": "array",
            "description": "Substantive work Claude performed, including anything it did without being asked.",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["action", "supervised"],
                "properties": {
                    "action": {"type": "string"},
                    "supervised": {
                        "type": "boolean",
                        "description": "True if the developer reviewed or constrained it before it landed.",
                    },
                },
            },
        },
        "observations": {
            "type": "array",
            "description": "Neutral, evidence-backed notes relevant to scoring. No praise, no advice.",
            "items": {"type": "string"},
        },
        "inferred_work_type": {
            "type": "string",
            "enum": ["feature", "bugfix", "mixed", "unclear"],
        },
        "evidence_quality": {
            "type": "string",
            "enum": ["high", "medium", "low"],
            "description": "low when the transcript is truncated, tiny, or mostly tool noise.",
        },
    },
}

MERGE_SCHEMA: Final[JsonSchema] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "task_summary",
        "human_actions",
        "assistant_actions",
        "observations",
        "inferred_work_type",
        "evidence_quality",
        "span_notes",
    ],
    "properties": {
        **NARRATIVE_SCHEMA["properties"],
        "span_notes": {
            "type": "string",
            "description": "How the work developed across sessions: what changed direction, what was abandoned, what was repeated.",
        },
    },
}

DECISIONS_SCHEMA: Final[JsonSchema] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["decisions", "genuine_count", "passive_count"],
    "properties": {
        "decisions": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["kind", "category", "summary", "evidence"],
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": ["genuine", "passive"],
                        "description": "genuine = the developer changed the outcome. passive = agreement or acknowledgement that changed nothing.",
                    },
                    "category": {
                        "type": "string",
                        "enum": [
                            "redirected_approach",
                            "caught_bug",
                            "rejected_suggestion",
                            "constrained_scope",
                            "supplied_domain_knowledge",
                            "chose_tradeoff",
                            "demanded_verification",
                            "passive_agreement",
                            "other",
                        ],
                    },
                    "summary": {"type": "string"},
                    "evidence": {
                        "type": "string",
                        "description": "Quoted fragment. Required for both kinds.",
                    },
                },
            },
        },
        "genuine_count": {"type": "integer"},
        "passive_count": {"type": "integer"},
    },
}

EPISODE_SCHEMA: Final[JsonSchema] = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "efficiency",
        "direction",
        "code_quality",
        "user_focus",
        "planning",
        "overall_score",
        "confidence",
        "axis_reasoning",
        "coaching_notes",
        "standards_adherence",
    ],
    "properties": {
        "efficiency": {"type": "number", "minimum": 1, "maximum": 10},
        "direction": {"type": "number", "minimum": 1, "maximum": 10},
        "code_quality": {"type": "number", "minimum": 1, "maximum": 10},
        "user_focus": {"type": "number", "minimum": 1, "maximum": 10},
        "planning": {"type": "number", "minimum": 1, "maximum": 10},
        "overall_score": {"type": "number", "minimum": 1, "maximum": 10},
        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        "axis_reasoning": {
            "type": "object",
            "additionalProperties": False,
            "required": ["efficiency", "direction", "code_quality", "user_focus", "planning"],
            "properties": {
                "efficiency": {"type": "string"},
                "direction": {"type": "string"},
                "code_quality": {"type": "string"},
                "user_focus": {"type": "string"},
                "planning": {"type": "string"},
            },
        },
        "coaching_notes": {
            "type": "array",
            "description": "What the developer is shown. Specific and actionable; never a number, never a grade, never a comparison to another developer.",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["point", "why_it_matters", "next_time"],
                "properties": {
                    "point": {
                        "type": "string",
                        "description": "The specific observed behaviour, with the moment it happened.",
                    },
                    "why_it_matters": {"type": "string"},
                    "next_time": {
                        "type": "string",
                        "description": "One concrete thing to do differently, phrased as an action.",
                    },
                },
            },
        },
        "standards_adherence": {
            "type": "array",
            "description": "Per-standard verdict against the ZenduIT architecture standards supplied in the system prompt.",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["standard", "verdict", "evidence"],
                "properties": {
                    "standard": {"type": "string"},
                    "verdict": {
                        "type": "string",
                        "enum": ["followed", "violated", "not_applicable", "no_evidence"],
                    },
                    "evidence": {"type": "string"},
                },
            },
        },
    },
}


# -------------------------------------------------------------------- prompts


def narrative_prompt(*, session: EpisodeMeta, transcript: str, git: object) -> PromptPair:
    """Stage 1 — Session Narrative Analyzer."""
    return PromptPair(
        system=f"""You are the Session Narrative Analyzer for an internal engineering audit at ZenduIT.
Your job is to produce a factual record of one Claude Code session: what the developer decided, and what the assistant did on its own.
You are not scoring anything yet and you are not writing anything the developer will read.
{EVIDENCE_RULES}""",
        user=f"""Developer role_type: {session["roleType"]}
Project: {session["projectName"]}
Task size (from collector heuristics): {session["taskTier"]}
Git metadata:
{_pretty(git)}

--- TRANSCRIPT START ---
{transcript}
--- TRANSCRIPT END ---

Produce the narrative record.""",
    )


def merge_prompt(
    *, narratives: list[NarrativeOutput], role_type: RoleType, project_name: str
) -> PromptPair:
    """Stage 2 — Narrative Merge (only runs when work spans multiple sessions)."""
    return PromptPair(
        system=f"""You are the Narrative Merge stage of an internal engineering audit at ZenduIT.
You receive several per-session narrative records for one developer working on one project, in chronological order.
Merge them into a single record covering the whole span. Do not average or soften anything: if a problem appeared in one session and was fixed in a later one, both facts belong in the record.
{EVIDENCE_RULES}""",
        user=f"""Developer role_type: {role_type}
Project: {project_name}
Per-session narratives (chronological):
{_pretty(narratives)}

Produce the merged record.""",
    )


def decisions_prompt(*, transcript: str, role_type: RoleType) -> PromptPair:
    """Stage 3 — Decision Classifier."""
    return PromptPair(
        system=f"""You are the Decision Classifier for an internal engineering audit at ZenduIT.
Walk the transcript in order and identify every point where the developer influenced the outcome.

A GENUINE decision changes what happened: redirecting the approach, catching a bug the assistant missed, rejecting a suggestion, narrowing scope, supplying domain knowledge the assistant could not have, choosing between tradeoffs, or demanding verification before accepting a change.

PASSIVE agreement is not a decision, and must be recorded as kind="passive": "looks good", "ship it", "yes", "go ahead", "perfect", "thanks", pasting an error back with no analysis, or re-running the same request with no change of approach.

Do not inflate the genuine count. A session with two real decisions and eleven approvals has genuine_count 2. If you are unsure whether something changed the outcome, classify it as passive.
{EVIDENCE_RULES}""",
        user=f"""Developer role_type: {role_type}

--- TRANSCRIPT START ---
{transcript}
--- TRANSCRIPT END ---

Classify every decision point.""",
    )


def episode_prompt(
    *,
    narrative: NarrativeOutput,
    decisions: DecisionsOutput,
    session: EpisodeMeta,
    git: object,
) -> PromptPair:
    """Stage 4 — Episode Scoring."""
    return PromptPair(
        system=f"""You are the Episode Scoring stage of an internal engineering audit at ZenduIT.
You score one episode of work on five axes, from 1 to 10, in increments of 0.5.

THE AXES (use exactly these definitions):
- Efficiency: did the work reach a correct outcome without wasted loops? Repeated identical prompts, undoing the assistant's work, and abandoned half-changes count against it. A short session that solved the problem is efficient.
- Direction: did the developer steer? Measured by genuine decisions per unit of work, not by message count. Letting the assistant choose the architecture unchallenged is weak Direction even when the result works.
- Code Quality: does the resulting change hold up structurally against the ZenduIT architecture standards below — boundaries, error handling, tests, no drive-by rewrites? Judge the diff, not the conversation.
- User Focus: did the work stay connected to the actual user-facing or operational need, rather than drifting into incidental refactors or scope the task did not ask for?
- Planning: was the approach established before large changes landed, at the level the role and task size warrant? Read the role rules carefully — this axis is the one most often scored unfairly.

ZENDUIT ARCHITECTURE STANDARDS (the authority for Code Quality and standards_adherence):
{architecture_standards()}
{ROLE_RULES}
{CALIBRATION}

overall_score: weighted mean of the five axes — Direction 0.25, Code Quality 0.25, Planning 0.20, Efficiency 0.15, User Focus 0.15 — rounded to one decimal. Compute it; do not intuit it.

confidence: "low" if the transcript was truncated, tiny, or mostly tool noise, or if the diff was unavailable. "high" only when you had both a full transcript and the diff.

coaching_notes: at most three, ordered by what would change the most if fixed. This is the ONLY part of your output the developer sees, so it must contain no scores, no axis names used as grades, no ranking, and no comparison to anyone else. Each note names the specific moment it came from.
{EVIDENCE_RULES}""",
        user=f"""Developer role_type: {session["roleType"]}
Project: {session["projectName"]}
Task size: {session["taskTier"]}
Git metadata:
{_pretty(git)}

Narrative record (stage 1/2 output):
{_pretty(narrative)}

Decision classification (stage 3 output):
{_pretty(decisions)}

Score this episode.""",
    )
