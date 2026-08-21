"""
Mock data so every view can be reviewed before any real developer session is
processed. Calls no Claude API and costs nothing.

    python seed.py            # add mock rows (re-runs add sessions)
    python seed.py --reset     # wipe audit rows first, then seed

Everything here is deliberately fake: placeholder names, and emails on
`.invalid` (RFC 2606, never resolvable). The demo sign-in checks for exactly
that — it refuses to work once a non-.invalid developer exists, so the
passkey-free door closes the moment real audit data lands.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Final

from app.config import config
from app.db.store import (
    insert_session,
    one,
    run,
    save_decisions,
    save_score,
    save_stage,
    upsert_developer,
    upsert_project,
)
from app.models import AXIS_KEYS, AXIS_WEIGHTS, Confidence, RoleType, TaskTier

AUDIT_TABLES: Final = (
    "decisions",
    "pipeline_stages",
    "scores",
    "uploads",
    "sessions",
    "developers",
    "projects",
)


@dataclass
class CastMember:
    """One mock developer: a distinct story rather than a random score spread."""

    name: str
    email: str
    role_type: RoleType
    story: str
    base: dict[str, float]
    drift: float
    sessions: int
    projects: list[str]
    note_keys: list[str]
    force_confidence: Confidence | None = None


PROJECTS: Final = [
    {"name": "Zenduone", "description": "Core fleet platform"},
    {"name": "Driver app", "description": "Mobile driver companion"},
    {"name": "Mobile app", "description": "Customer-facing mobile client"},
    {"name": "Geotab integrations", "description": "Telematics ingestion and sync"},
    {"name": "Internal tooling", "description": "Scripts, dashboards, team utilities"},
]

# Each mock developer is a distinct story, so the dashboard shows the cases
# leadership actually has to tell apart — not six variations of "fine".
CAST: Final[list[CastMember]] = [
    CastMember(
        name="Demo Alpha",
        email="demo.alpha@example.invalid",
        role_type="feature",
        story="Strong feature developer, steadily improving. Plans before large edits.",
        base={
            "efficiency": 7.5,
            "direction": 8,
            "code_quality": 8,
            "user_focus": 7.5,
            "planning": 8.5,
        },
        drift=0.1,
        sessions=7,
        projects=["Zenduone", "Driver app"],
        note_keys=["scope", "verification"],
    ),
    CastMember(
        name="Demo Bravo",
        email="demo.bravo@example.invalid",
        role_type="bugfix",
        story=(
            "Bug-fixer with a tight reproduce -> fix -> verify loop. Little written "
            "planning, and scored well for it — the role rule at work."
        ),
        base={
            "efficiency": 8.5,
            "direction": 7.5,
            "code_quality": 7.5,
            "user_focus": 8,
            "planning": 7.5,
        },
        drift=0.1,
        sessions=6,
        projects=["Zenduone", "Geotab integrations"],
        note_keys=["direction"],
    ),
    CastMember(
        name="Demo Charlie",
        email="demo.charlie@example.invalid",
        role_type="mixed",
        story="Solid and flat. Nothing failing, nothing exceptional — the 7 case.",
        base={
            "efficiency": 7,
            "direction": 7,
            "code_quality": 7,
            "user_focus": 7,
            "planning": 7,
        },
        drift=0,
        sessions=6,
        projects=["Mobile app", "Internal tooling"],
        note_keys=["direction", "scope"],
    ),
    CastMember(
        name="Demo Delta",
        email="demo.delta@example.invalid",
        role_type="feature",
        story=(
            "Was fine, now sliding. Accepts large generated diffs unread. "
            "Flagged on trend, not on level."
        ),
        base={
            "efficiency": 7.5,
            "direction": 7.5,
            "code_quality": 7.5,
            "user_focus": 7,
            "planning": 7.5,
        },
        drift=-0.45,
        sessions=6,
        projects=["Zenduone", "Mobile app"],
        note_keys=["unread_diff", "planning", "direction"],
    ),
    CastMember(
        name="Demo Echo",
        email="demo.echo@example.invalid",
        role_type="feature",
        story="New joiner, three sessions in. Low scores are an onboarding signal, not a verdict.",
        base={
            "efficiency": 5.5,
            "direction": 5,
            "code_quality": 5.5,
            "user_focus": 6,
            "planning": 4.5,
        },
        drift=0.3,
        sessions=3,
        projects=["Driver app"],
        note_keys=["planning", "verification", "standards"],
    ),
    CastMember(
        name="Demo Foxtrot",
        email="demo.foxtrot@example.invalid",
        role_type="bugfix",
        story="One thin session. Low confidence — too little evidence to conclude anything.",
        base={
            "efficiency": 7,
            "direction": 6.5,
            "code_quality": 7,
            "user_focus": 7,
            "planning": 7,
        },
        drift=0,
        sessions=1,
        projects=["Geotab integrations"],
        note_keys=["thin_evidence"],
        force_confidence="low",
    ),
]

NOTES: Final[dict[str, dict[str, str]]] = {
    "planning": {
        "point": (
            "The migration ran before the approach was written down — the first plan in "
            "the session appears after the schema had already changed."
        ),
        "why_it_matters": (
            "A schema change is the hardest thing to walk back, so it is the change that "
            "most needs an agreed shape first."
        ),
        "next_time": (
            "Write the migration plan (tables, columns, rollback) into the session before "
            "letting any migration run."
        ),
    },
    "direction": {
        "point": (
            "The assistant chose the retry strategy and it was accepted without discussion, "
            "then reworked twice over the next twenty minutes."
        ),
        "why_it_matters": (
            "Rework late in a session costs far more than the two minutes it takes to state "
            "the constraint up front."
        ),
        "next_time": (
            "State the constraint — max attempts, backoff, what must never be retried — "
            "before asking for the implementation."
        ),
    },
    "verification": {
        "point": (
            'The fix was accepted on "that should do it": no reproduction beforehand, '
            "no check afterwards."
        ),
        "why_it_matters": (
            "Without a before and after, the fix is a guess — and a guess that happens to "
            "work still leaves the real cause in place."
        ),
        "next_time": (
            "Reproduce the bug in the session first, then re-run that same reproduction "
            "after the change."
        ),
    },
    "scope": {
        "point": (
            "A formatting sweep and a dependency bump rode along with the bug fix in one commit."
        ),
        "why_it_matters": (
            "A mixed commit turns a revert into an all-or-nothing choice when the fix turns "
            "out to be wrong."
        ),
        "next_time": "Keep the fix in its own commit and raise the cleanup separately.",
    },
    "unread_diff": {
        "point": (
            "A 400-line generated diff was accepted about ninety seconds after it appeared, "
            "with no comment on any part of it."
        ),
        "why_it_matters": (
            "Reading generated code is the step that catches the plausible-but-wrong change, "
            "and it is the step that gets skipped under time pressure."
        ),
        "next_time": (
            "Ask for the change in two or three smaller pieces so each one is small enough "
            "to actually read."
        ),
    },
    "standards": {
        "point": (
            "The new query was written directly in the route handler rather than in the data layer."
        ),
        "why_it_matters": (
            "Queries in handlers are the boundary violation that makes later changes ripple "
            "across unrelated files."
        ),
        "next_time": (
            "Put the query behind the existing data-layer function and call it from the handler."
        ),
    },
    "thin_evidence": {
        "point": (
            "The session is short and mostly tool output, so there is little to draw on "
            "beyond the change itself."
        ),
        "why_it_matters": (
            "Thin sessions produce low-confidence audits, which are not much use to "
            "you as feedback."
        ),
        "next_time": (
            "Say what you are trying to achieve at the start of a session — one line is "
            "enough to make the rest legible."
        ),
    },
    "silent_catch": {
        "point": (
            "A catch block that logged and continued was accepted, leaving the caller to "
            "carry on with a default value."
        ),
        "why_it_matters": (
            "A swallowed failure surfaces later as wrong data, a long way from where it "
            "actually broke."
        ),
        "next_time": (
            "Decide explicitly what the caller should do on failure, and make the code do that."
        ),
    },
}

DECISION_POOL: Final[dict[str, list[dict[str, str]]]] = {
    "genuine": [
        {
            "category": "caught_bug",
            "summary": "Spotted that the retry wrapper discarded the original error",
            "evidence": '"wait, that catch loses the cause — we need the stack"',
        },
        {
            "category": "redirected_approach",
            "summary": "Rejected a new table in favour of an existing relation",
            "evidence": '"we already have that join, use it instead of a new table"',
        },
        {
            "category": "constrained_scope",
            "summary": "Held the change to the reported bug",
            "evidence": '"leave the formatting alone for now"',
        },
        {
            "category": "supplied_domain_knowledge",
            "summary": "Explained that Geotab sends duplicate events on reconnect",
            "evidence": (
                '"the device replays the last hour when it reconnects, so dedupe on '
                'device id + timestamp"'
            ),
        },
        {
            "category": "demanded_verification",
            "summary": "Refused the fix until the bug was reproduced",
            "evidence": '"reproduce it first, then fix it"',
        },
        {
            "category": "chose_tradeoff",
            "summary": "Took the slower query to avoid a cache invalidation path",
            "evidence": '"slower is fine here, I do not want another cache to keep correct"',
        },
        {
            "category": "rejected_suggestion",
            "summary": "Turned down an extracted abstraction with one caller",
            "evidence": '"one caller, leave it inline"',
        },
    ],
    "passive": [
        {
            "category": "passive_agreement",
            "summary": "Accepted the generated migration without review",
            "evidence": '"looks good, ship it"',
        },
        {
            "category": "passive_agreement",
            "summary": "Re-ran the same request with no change of approach",
            "evidence": '"try again"',
        },
        {
            "category": "passive_agreement",
            "summary": "Approved the diff with no comment",
            "evidence": '"perfect thanks"',
        },
        {
            "category": "passive_agreement",
            "summary": "Pasted the error back with no analysis",
            "evidence": '"[stack trace]"',
        },
    ],
}

SUMMARIES: Final[dict[str, list[str]]] = {
    "small": [
        "Corrected an off-by-one in the pagination helper.",
        "Fixed a timezone conversion in the daily summary job.",
        "Renamed a misleading field in the device payload mapper.",
    ],
    "medium": [
        "Traced an intermittent sync failure and fixed the error propagation.",
        "Added filtering to the vehicle list endpoint and its tests.",
        "Reworked the login redirect so deep links survive authentication.",
    ],
    "large": [
        "Added a new ingestion path and reworked the retry handling around it.",
        "Split the reporting module out of the monolith behind an interface.",
        "Migrated the events table to partitioning, with a backfill script.",
    ],
}

TIERS: Final[list[TaskTier]] = ["small", "medium", "large"]

START: Final = datetime(2026, 5, 4, 9, 15, tzinfo=UTC)


class Rand:
    """Deterministic pseudo-random: repeated seeds produce a stable-looking team."""

    def __init__(self, seed: int = 20260820) -> None:
        self.state = seed

    def next(self) -> float:
        self.state = (self.state * 1103515245 + 12345) % 2147483648
        return self.state / 2147483648

    def pick(self, items: list):
        return items[int(self.next() * len(items))]

    def int_between(self, low: int, span: int) -> int:
        return low + int(self.next() * span)


def half(n: float) -> float:
    return round(n * 2) / 2


def clamp(n: float) -> float:
    """Capped at 9: the scoring prompt calls 9+ exceptional and rare, so mock data
    must not casually sit there and reset everyone's expectations."""
    return min(9.0, max(1.0, n))


def overall_of(axes: dict[str, float]) -> float:
    """Weights live in models.py so the seed and the real pipeline cannot disagree."""
    return round(sum(axes[k] * AXIS_WEIGHTS[k] for k in AXIS_KEYS), 1)


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    reset = "--reset" in args
    rand = Rand()

    if reset:
        for table in AUDIT_TABLES:
            run(f"DELETE FROM {table}")
        print("Cleared audit data (enrolled passkeys left intact).")

    projects = [upsert_project(name=p["name"], description=p["description"]) for p in PROJECTS]
    project_by_name = {p["name"]: p for p in projects}

    day_cursor = 0
    created = {"sessions": 0, "scored": 0, "unscored": 0, "failed": 0, "inflight": 0}

    for person in CAST:
        dev = upsert_developer(name=person.name, email=person.email, role_type=person.role_type)

        for i in range(person.sessions):
            project = project_by_name[rand.pick(person.projects)]
            tier = rand.pick(TIERS)
            day_cursor += 1 + int(rand.next() * 4)
            session_date = (START + timedelta(days=day_cursor)).isoformat().replace("+00:00", "Z")
            summary = rand.pick(SUMMARIES[tier])

            session_id = insert_session(
                developer_id=dev["id"],
                project_id=project["id"],
                session_date=session_date,
                task_tier=tier,
                git_commit_ref=format(int(rand.next() * 0xFFFFFFF), "07x"),
                transcript_summary=summary,
            )
            created["sessions"] += 1

            # Two sessions in the whole set are deliberately not scored, so the
            # Session Log shows what an in-flight run and a failed run look like.
            is_failed = person.email.startswith("demo.charlie") and i == person.sessions - 1
            is_inflight = person.email.startswith("demo.echo") and i == person.sessions - 1

            if tier == "small":
                turns, lines = rand.int_between(8, 8), rand.int_between(15, 40)
            elif tier == "medium":
                turns, lines = rand.int_between(20, 25), rand.int_between(90, 280)
            else:
                turns, lines = rand.int_between(55, 60), rand.int_between(450, 900)

            run(
                """INSERT INTO uploads
                     (developer_id, project_id, session_id, source_hash, collector_version,
                      transcript_turns, lines_changed, status, error)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                dev["id"],
                project["id"],
                session_id,
                f"mock-{session_id}",
                "0.1.0",
                turns,
                lines,
                "failed" if is_failed else "received" if is_inflight else "scored",
                (
                    'Stage "episode" hit a rate limit after 3 retries. '
                    "The transcript is kept; re-run scoring."
                    if is_failed
                    else None
                ),
            )

            if is_failed:
                created["failed"] += 1
                created["unscored"] += 1
                continue
            if is_inflight:
                created["inflight"] += 1
                created["unscored"] += 1
                continue

            drift = person.drift * i
            # Light planning is fine for bug fixes.
            role_bonus = 0.5 if person.role_type == "bugfix" else 0.0

            def jitter(base: float, spread: float = 1.2) -> float:
                return clamp(half(base + (rand.next() - 0.5) * spread))

            axes = {
                "efficiency": jitter(person.base["efficiency"] + drift),
                "direction": jitter(person.base["direction"] + drift),
                "code_quality": jitter(person.base["code_quality"] + drift),
                "user_focus": jitter(person.base["user_focus"] + drift),
                "planning": jitter(person.base["planning"] + drift + role_bonus),
            }
            overall = overall_of(axes)

            confidence: Confidence = person.force_confidence or (
                "medium"
                if tier == "small" and rand.next() < 0.35
                else "high"
                if rand.next() < 0.8
                else "medium"
            )

            # Weaker sessions carry more coaching points, capped at three.
            note_count = 3 if overall < 6 else 2 if overall < 7.2 else 1
            keys = [*person.note_keys, "silent_catch", "scope"]
            notes = [NOTES[keys[(i + k) % len(keys)]] for k in range(note_count)]

            save_score(
                session_id,
                {
                    **axes,
                    "overall_score": overall,
                    "confidence": confidence,
                    "coaching_notes": notes,
                },  # type: ignore[typeddict-item]
            )

            # Genuine decisions track Direction; passive agreement fills the rest.
            genuine_count = max(0, round((axes["direction"] - 5) / 1.1))
            passive_count = max(1, 6 - genuine_count)
            passive_pool = DECISION_POOL["passive"][:passive_count]
            decisions = [
                {**d, "kind": "genuine"} for d in DECISION_POOL["genuine"][:genuine_count]
            ] + [{**d, "kind": "passive"} for d in passive_pool]
            save_decisions(session_id, decisions)

            # Audit trail: what each stage returned. Shaped like the real pipeline
            # output so the trail is inspectable, with mock token counts.
            save_stage(
                session_id,
                "narrative",
                model="mock-seed",
                usage={
                    "input_tokens": rand.int_between(12000, 40000),
                    "output_tokens": rand.int_between(900, 600),
                },
                output={
                    "task_summary": summary,
                    "human_actions": [
                        {"action": d["summary"], "evidence": d["evidence"]}
                        for d in decisions
                        if d["kind"] == "genuine"
                    ],
                    "assistant_actions": [
                        {
                            "action": "Wrote the implementation",
                            "supervised": axes["code_quality"] >= 7,
                        },
                        {
                            "action": "Added or updated tests",
                            "supervised": axes["code_quality"] >= 7.5,
                        },
                    ],
                    "observations": [n["point"] for n in notes],
                    "inferred_work_type": person.role_type,
                    "evidence_quality": confidence,
                },
            )
            save_stage(
                session_id,
                "decisions",
                model="mock-seed",
                usage={
                    "input_tokens": rand.int_between(12000, 40000),
                    "output_tokens": rand.int_between(500, 400),
                },
                output={
                    "decisions": decisions,
                    "genuine_count": genuine_count,
                    "passive_count": len(decisions) - genuine_count,
                },
            )
            save_stage(
                session_id,
                "episode",
                model="mock-seed",
                usage={
                    "input_tokens": rand.int_between(6000, 9000),
                    "output_tokens": rand.int_between(1100, 700),
                },
                output={
                    **axes,
                    "overall_score": overall,
                    "confidence": confidence,
                    "coaching_notes": notes,
                    "axis_reasoning": {
                        k: f"Mock reasoning for {k.replace('_', ' ')} at {axes[k]}."
                        for k in AXIS_KEYS
                    },
                    "standards_adherence": [
                        {
                            "standard": "Module boundaries",
                            "verdict": "followed" if axes["code_quality"] >= 7 else "violated",
                            "evidence": "mock",
                        },
                        {
                            "standard": "Verification",
                            "verdict": "followed" if overall >= 7 else "no_evidence",
                            "evidence": "mock",
                        },
                        {
                            "standard": "Scope discipline",
                            "verdict": "followed" if axes["user_focus"] >= 7 else "violated",
                            "evidence": "mock",
                        },
                    ],
                },
            )
            created["scored"] += 1

    _seed_demo_user()
    _report(created)
    return 0


def _seed_demo_user() -> None:
    """The demo dashboard user, so the passkey-free sign-in has an account to land on."""
    if not config.demo_mode:
        print(
            "DEMO_MODE is off, so no demo account was created. "
            "Set DEMO_MODE=true in backend/.env to enable it."
        )
        return

    if not one("SELECT * FROM users WHERE email = ?", config.demo_email):
        run(
            "INSERT INTO users (email, display_name, viewer_role) VALUES (?, ?, ?)",
            config.demo_email,
            config.demo_name,
            "coach",
        )
    print(f"Demo account ready: {config.demo_email} (DEMO_MODE is on — no passkey needed).")


def _report(created: dict[str, int]) -> None:
    counts: dict[str, Any] = (
        one(
            """SELECT (SELECT COUNT(*) FROM developers) AS developers,
                  (SELECT COUNT(*) FROM projects) AS projects,
                  (SELECT COUNT(*) FROM sessions) AS sessions,
                  (SELECT COUNT(*) FROM scores) AS scores,
                  (SELECT COUNT(*) FROM decisions) AS decisions,
                  (SELECT COUNT(*) FROM pipeline_stages) AS pipeline_stages"""
        )
        or {}
    )

    print("Seeded mock data:", counts)
    print(
        f"  {created['scored']} scored · {created['unscored']} unscored "
        f"({created['failed']} failed, {created['inflight']} still scoring)"
    )


if __name__ == "__main__":
    raise SystemExit(main())
