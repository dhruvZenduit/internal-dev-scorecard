"""
The dashboard API. Everything here is auth-gated.

One rule shapes these responses: the developer-facing coaching endpoint carries no
scores, no axis values and no comparisons, while the leadership endpoints carry
all three. Keep that separation when adding anything.
"""

from __future__ import annotations

import math
from typing import Any, Final

from fastapi import APIRouter, Depends, Request

from app.db.store import all_rows, one, parse_coaching_notes
from app.middleware.auth import HttpError, current_user, require_auth
from app.models import AXIS_KEYS, TaskTier

router: Final = APIRouter(dependencies=[Depends(require_auth)])

TIERS: Final[tuple[TaskTier, ...]] = ("small", "medium", "large")


def round1(n: float | None) -> float | None:
    """One decimal place, rounding halves upward so 7.25 reads as 7.3, never 7.2."""
    if n is None:
        return None
    return math.floor(n * 10 + 0.5) / 10


def axes_of(row: dict[str, Any]) -> dict[str, float | None]:
    return {a: round1(row.get(a)) for a in AXIS_KEYS}


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def _numbers(rows: list[dict[str, Any]], key: str) -> list[float]:
    return [r[key] for r in rows if r.get(key) is not None]


@router.get("/developers")
def developers(request: Request) -> dict[str, Any]:
    """One card per developer, latest score + trend."""
    devs = all_rows("SELECT * FROM developers ORDER BY name COLLATE NOCASE")

    rows = []
    for d in devs:
        scored = all_rows(
            """SELECT s.id AS session_id, s.session_date, s.task_tier, sc.*
                 FROM sessions s JOIN scores sc ON sc.session_id = s.id
                WHERE s.developer_id = ?
                ORDER BY s.session_date DESC""",
            d["id"],
        )

        latest = scored[0] if scored else None
        previous = scored[1] if len(scored) > 1 else None
        average = _mean(_numbers(scored, "overall_score"))

        # "Needs a coaching conversation" is a flag, not a ranking: it fires on a
        # low latest score or a clear downward move, and it is what leadership acts on.
        trend = (
            round1(latest["overall_score"] - previous["overall_score"])
            if latest
            and previous
            and latest.get("overall_score") is not None
            and previous.get("overall_score") is not None
            else None
        )

        flagged = bool(
            latest
            and latest.get("overall_score") is not None
            and (latest["overall_score"] < 6.5 or (trend is not None and trend <= -1))
        )

        rows.append(
            {
                "id": d["id"],
                "name": d["name"],
                "email": d["email"],
                "role_type": d["role_type"],
                "sessions_scored": len(scored),
                "latest": (
                    {
                        "session_id": latest["session_id"],
                        "session_date": latest["session_date"],
                        "task_tier": latest["task_tier"],
                        "overall_score": round1(latest["overall_score"]),
                        "confidence": latest["confidence"],
                        "axes": axes_of(latest),
                    }
                    if latest
                    else None
                ),
                "average_overall": round1(average),
                "trend": trend,
                "flagged": flagged,
                "coaching_points": (
                    len(parse_coaching_notes(latest["coaching_notes"])) if latest else 0
                ),
            }
        )

    return {"developers": rows, "viewer": current_user(request)}


@router.get("/developers/{developer_id}")
def developer_profile(developer_id: str) -> dict[str, Any]:
    """Full profile: history, per-session detail, decisions."""
    dev = one("SELECT * FROM developers WHERE id = ?", developer_id)
    if not dev:
        raise HttpError(404, "Unknown developer.")

    sessions = all_rows(
        """SELECT s.id, s.session_date, s.task_tier, s.git_commit_ref, s.transcript_summary,
                  p.name AS project_name,
                  sc.efficiency, sc.direction, sc.code_quality, sc.user_focus, sc.planning,
                  sc.overall_score, sc.confidence, sc.coaching_notes
             FROM sessions s
             LEFT JOIN projects p ON p.id = s.project_id
             LEFT JOIN scores sc ON sc.session_id = s.id
            WHERE s.developer_id = ?
            ORDER BY s.session_date ASC""",
        dev["id"],
    )

    decisions_by_session: dict[int, list[dict[str, Any]]] = {}
    for row in all_rows(
        """SELECT d.session_id, d.kind, d.category, d.summary, d.evidence
             FROM decisions d JOIN sessions s ON s.id = d.session_id
            WHERE s.developer_id = ?""",
        dev["id"],
    ):
        decisions_by_session.setdefault(row["session_id"], []).append(
            {
                "kind": row["kind"],
                "category": row["category"],
                "summary": row["summary"],
                "evidence": row["evidence"],
            }
        )

    scored = [s for s in sessions if s["overall_score"] is not None]
    axis_averages = {a: round1(_mean(_numbers(scored, a))) for a in AXIS_KEYS}

    return {
        "developer": {
            "id": dev["id"],
            "name": dev["name"],
            "email": dev["email"],
            "role_type": dev["role_type"],
            "created_at": dev["created_at"],
        },
        "axis_averages": axis_averages,
        "sessions": [
            {
                "id": s["id"],
                "session_date": s["session_date"],
                "project_name": s["project_name"],
                "task_tier": s["task_tier"],
                "git_commit_ref": s["git_commit_ref"],
                "transcript_summary": s["transcript_summary"],
                "overall_score": round1(s["overall_score"]),
                "confidence": s["confidence"],
                "axes": None if s["overall_score"] is None else axes_of(s),
                "coaching_notes": parse_coaching_notes(s["coaching_notes"]),
                "decisions": decisions_by_session.get(s["id"], []),
            }
            for s in sessions
        ],
    }


@router.get("/developers/{developer_id}/coaching")
def developer_coaching(developer_id: str) -> dict[str, Any]:
    """The developer-facing artifact.

    Deliberately carries no scores, no axis values and no comparison: this is the
    only shape that is safe to forward to the person being audited.
    """
    dev = one("SELECT * FROM developers WHERE id = ?", developer_id)
    if not dev:
        raise HttpError(404, "Unknown developer.")

    rows = all_rows(
        """SELECT s.session_date, p.name AS project_name, sc.coaching_notes
             FROM sessions s
             JOIN scores sc ON sc.session_id = s.id
             LEFT JOIN projects p ON p.id = s.project_id
            WHERE s.developer_id = ?
            ORDER BY s.session_date DESC""",
        dev["id"],
    )

    return {
        "developer": {"name": dev["name"], "email": dev["email"]},
        "coaching": [
            {
                "session_date": r["session_date"],
                "project_name": r["project_name"],
                **note,
            }
            for r in rows
            for note in parse_coaching_notes(r["coaching_notes"])
        ],
    }


@router.get("/projects")
def projects() -> dict[str, Any]:
    """List with session counts, for the filter row."""
    return {
        "projects": all_rows(
            """SELECT p.id, p.name, p.description, COUNT(s.id) AS session_count
                 FROM projects p LEFT JOIN sessions s ON s.project_id = p.id
                GROUP BY p.id ORDER BY p.name COLLATE NOCASE"""
        )
    }


@router.get("/projects/{project_id}/sessions")
def project_sessions(project_id: str) -> dict[str, Any]:
    """Every session for one project."""
    project = one("SELECT * FROM projects WHERE id = ?", project_id)
    if not project:
        raise HttpError(404, "Unknown project.")

    sessions = all_rows(
        """SELECT s.id, s.session_date, s.task_tier, s.git_commit_ref, s.transcript_summary,
                  d.id AS developer_id, d.name AS developer_name, d.role_type,
                  sc.overall_score, sc.confidence, sc.efficiency, sc.direction,
                  sc.code_quality, sc.user_focus, sc.planning
             FROM sessions s
             JOIN developers d ON d.id = s.developer_id
             LEFT JOIN scores sc ON sc.session_id = s.id
            WHERE s.project_id = ?
            ORDER BY s.session_date DESC""",
        project["id"],
    )

    return {
        "project": project,
        "sessions": [
            {
                **s,
                "overall_score": round1(s["overall_score"]),
                "axes": None if s["overall_score"] is None else axes_of(s),
            }
            for s in sessions
        ],
    }


@router.get("/tier-comparison")
def tier_comparison() -> dict[str, Any]:
    """Score distribution across small/medium/large tasks.

    Returns team-wide rows plus a per-developer breakdown so one view serves both.
    """
    team = all_rows(
        """SELECT s.task_tier AS tier, COUNT(*) AS sessions,
                  AVG(sc.overall_score) AS overall,
                  AVG(sc.efficiency) AS efficiency, AVG(sc.direction) AS direction,
                  AVG(sc.code_quality) AS code_quality, AVG(sc.user_focus) AS user_focus,
                  AVG(sc.planning) AS planning
             FROM sessions s JOIN scores sc ON sc.session_id = s.id
            GROUP BY s.task_tier"""
    )

    per_developer = all_rows(
        """SELECT d.id AS developer_id, d.name AS developer_name, d.role_type,
                  s.task_tier AS tier, COUNT(*) AS sessions, AVG(sc.overall_score) AS overall
             FROM sessions s
             JOIN developers d ON d.id = s.developer_id
             JOIN scores sc ON sc.session_id = s.id
            GROUP BY d.id, s.task_tier
            ORDER BY d.name COLLATE NOCASE"""
    )

    def by_tier(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for tier in TIERS:
            row = next((r for r in rows if r["tier"] == tier), None)
            out.append(
                {
                    "tier": tier,
                    "sessions": row["sessions"] if row else 0,
                    "overall": round1(row["overall"]) if row else None,
                    "axes": axes_of(row) if row else axes_of({}),
                }
            )
        return out

    # One entry per developer, keyed so every tier row for the same person folds
    # into a single card.
    unique: dict[int, dict[str, Any]] = {}
    for r in per_developer:
        unique[r["developer_id"]] = r

    def tiers_for(developer_id: int) -> list[dict[str, Any]]:
        out = []
        for tier in TIERS:
            row = next(
                (
                    r
                    for r in per_developer
                    if r["developer_id"] == developer_id and r["tier"] == tier
                ),
                None,
            )
            out.append(
                {
                    "tier": tier,
                    "sessions": row["sessions"] if row else 0,
                    "overall": round1(row["overall"]) if row else None,
                }
            )
        return out

    developers_out = [
        {
            "developer_id": d["developer_id"],
            "developer_name": d["developer_name"],
            "role_type": d["role_type"],
            "tiers": tiers_for(d["developer_id"]),
        }
        for d in unique.values()
    ]

    return {"team": by_tier(team), "developers": developers_out}


@router.get("/sessions")
def sessions() -> dict[str, Any]:
    """The full audit trail behind the Session Log view."""
    rows = all_rows(
        """SELECT s.id, s.session_date, s.task_tier, s.git_commit_ref, s.transcript_summary,
                  d.id AS developer_id, d.name AS developer_name, d.role_type,
                  p.name AS project_name,
                  sc.overall_score, sc.confidence, sc.efficiency, sc.direction,
                  sc.code_quality, sc.user_focus, sc.planning, sc.coaching_notes,
                  u.status AS upload_status, u.error AS upload_error,
                  (SELECT COUNT(*) FROM decisions dd
                    WHERE dd.session_id = s.id AND dd.kind = 'genuine') AS genuine_decisions
             FROM sessions s
             JOIN developers d ON d.id = s.developer_id
             LEFT JOIN projects p ON p.id = s.project_id
             LEFT JOIN scores sc ON sc.session_id = s.id
             LEFT JOIN uploads u ON u.session_id = s.id
            ORDER BY s.session_date DESC"""
    )

    return {
        "sessions": [
            {
                "id": r["id"],
                "session_date": r["session_date"],
                "developer_id": r["developer_id"],
                "developer_name": r["developer_name"],
                "role_type": r["role_type"],
                "project_name": r["project_name"],
                "task_tier": r["task_tier"],
                "git_commit_ref": r["git_commit_ref"],
                "transcript_summary": r["transcript_summary"],
                "overall_score": round1(r["overall_score"]),
                "confidence": r["confidence"],
                "axes": None if r["overall_score"] is None else axes_of(r),
                "coaching_points": len(parse_coaching_notes(r["coaching_notes"])),
                "genuine_decisions": r["genuine_decisions"],
                "status": r["upload_status"]
                or ("unscored" if r["overall_score"] is None else "scored"),
                "error": r["upload_error"],
            }
            for r in rows
        ]
    }
