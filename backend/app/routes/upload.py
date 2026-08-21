"""
Collector intake.

The collector posts transcripts and git metadata; this module validates them,
records the session, and hands the episode to the scoring worker. Scoring takes
minutes, so the response comes back immediately and the collector polls.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import UTC, datetime
from typing import Any, Final, NamedTuple

from fastapi import APIRouter, Depends, Request
from starlette.responses import JSONResponse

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
from app.middleware.auth import HttpError, require_collector
from app.models import ROLE_TYPES, TASK_TIERS, RoleType, TaskTier
from app.services.scoring import score_episode
from app.services.worker import enqueue

router: Final = APIRouter(dependencies=[Depends(require_collector)])
log: Final = logging.getLogger("devscope.upload")

TURN_MARKER: Final = re.compile(r"^### ", re.MULTILINE)


def infer_tier(*, turns: int, lines_changed: int) -> TaskTier:
    """Task size when the collector did not classify it. Documented in the README."""
    if turns <= 15 and lines_changed <= 50:
        return "small"
    if turns <= 50 and lines_changed <= 400:
        return "medium"
    return "large"


def _int_or_zero(value: Any) -> int:
    """JS `Number(x) || fallback` semantics: anything unparseable counts as zero."""
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        return 0
    return n


def _obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


class NormalisedUpload(NamedTuple):
    collector_version: str
    developer_name: str
    developer_email: str
    developer_role: RoleType | None
    project_name: str
    project_description: str | None
    sessions: list[dict[str, Any]]
    task_tier: TaskTier
    turns: int
    lines_changed: int
    git_commit_ref: str | None


def normalise(body: Any) -> tuple[list[str], NormalisedUpload]:
    """Validate the wire payload and put it in one shape the rest of the route uses."""
    body = _obj(body)
    errors: list[str] = []

    developer = _obj(body.get("developer"))
    project = _obj(body.get("project"))
    session_meta = _obj(body.get("session"))
    metrics = _obj(body.get("metrics"))

    email = str(developer.get("email") or "").strip().lower()
    name = str(developer.get("name") or "").strip()
    project_name = str(project.get("name") or "").strip()

    if not email:
        errors.append("developer.email is required")
    if not project_name:
        errors.append("project.name is required")

    role_type: RoleType | None = None
    raw_role = developer.get("role_type")
    if raw_role not in (None, ""):
        if raw_role in ROLE_TYPES:
            role_type = raw_role
        else:
            errors.append("developer.role_type must be 'feature', 'bugfix' or 'mixed'")

    raw_sessions = body.get("sessions")
    if isinstance(raw_sessions, list) and raw_sessions:
        pass
    elif body.get("transcript"):
        raw_sessions = [
            {
                "transcript": body.get("transcript"),
                "git": body.get("git") or {},
                "session_date": session_meta.get("session_date"),
            }
        ]
    else:
        raw_sessions = []
        errors.append("sessions[] (or transcript) is required")

    now_iso = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    sessions: list[dict[str, Any]] = []
    for raw in raw_sessions:
        entry = _obj(raw)
        sessions.append(
            {
                "transcript": str(entry.get("transcript") or ""),
                "git": _obj(entry.get("git")),
                "sessionDate": (
                    str(entry["session_date"]) if entry.get("session_date") else now_iso
                ),
            }
        )
    if any(not s["transcript"].strip() for s in sessions):
        errors.append("every session needs a non-empty transcript")

    turns = _int_or_zero(metrics.get("transcript_turns")) or sum(
        len(TURN_MARKER.findall(s["transcript"])) for s in sessions
    )
    lines_changed = _int_or_zero(metrics.get("lines_changed")) or sum(
        _int_or_zero(s["git"].get("lines_changed")) for s in sessions
    )

    raw_tier = session_meta.get("task_tier")
    task_tier: TaskTier = (
        raw_tier if raw_tier in TASK_TIERS else infer_tier(turns=turns, lines_changed=lines_changed)
    )

    last_session = sessions[-1] if sessions else None
    explicit_ref = session_meta.get("git_commit_ref")
    git_commit_ref = (
        str(explicit_ref)
        if explicit_ref
        else (last_session["git"].get("head") if last_session else None)
    )

    return errors, NormalisedUpload(
        collector_version=str(body.get("collector_version") or "unknown"),
        developer_name=name,
        developer_email=email,
        developer_role=role_type,
        project_name=project_name,
        project_description=(
            str(project.get("description")) if project.get("description") else None
        ),
        sessions=sessions,
        task_tier=task_tier,
        turns=turns,
        lines_changed=lines_changed,
        git_commit_ref=git_commit_ref,
    )


def _source_hash(payload: NormalisedUpload) -> str:
    """Stable identity for a submission, so the same transcripts never re-score.

    The separators keep this byte-identical to the hash the previous
    implementation wrote, so uploads recorded before the rewrite still deduplicate.
    """
    canonical = json.dumps(
        {
            "e": payload.developer_email,
            "p": payload.project_name,
            "t": [s["transcript"] for s in payload.sessions],
        },
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _score_in_background(
    *,
    upload_id: int,
    session_id: int,
    payload: NormalisedUpload,
    developer: dict[str, Any],
    project_name: str,
) -> None:
    try:
        result = score_episode(
            meta={
                "roleType": developer["role_type"] or "mixed",
                "projectName": project_name,
                "taskTier": payload.task_tier,
                "developerName": developer["name"],
            },
            sessions=payload.sessions,  # type: ignore[arg-type]
            on_stage=lambda stage, res: save_stage(
                session_id, stage, model=res.model, usage=res.usage, output=res.output
            ),
        )

        run(
            "UPDATE sessions SET transcript_summary = ? WHERE id = ?",
            result.narrative.get("task_summary"),
            session_id,
        )
        save_decisions(session_id, result.decisions.get("decisions") or [])
        save_score(session_id, result.episode)  # type: ignore[arg-type]
        run("UPDATE uploads SET status = 'scored', error = NULL WHERE id = ?", upload_id)
    except Exception as err:  # noqa: BLE001 — the failure belongs in the uploads row
        message = str(err) or err.__class__.__name__
        log.error("upload %s failed to score: %s", upload_id, message)
        run("UPDATE uploads SET status = 'failed', error = ? WHERE id = ?", message, upload_id)


@router.post("/upload")
async def upload(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except Exception:
        body = None

    errors, payload = normalise(body)
    if errors:
        raise HttpError(400, "Invalid payload", details=errors)

    # Same transcripts uploaded twice must not re-score or re-bill.
    source_hash = _source_hash(payload)
    existing = one("SELECT * FROM uploads WHERE source_hash = ?", source_hash)
    if existing:
        return JSONResponse(
            {
                "duplicate": True,
                "upload_id": existing["id"],
                "session_id": existing["session_id"],
                "status": existing["status"],
                "message": "This transcript was already submitted; the existing result stands.",
            }
        )

    developer = upsert_developer(
        email=payload.developer_email,
        name=payload.developer_name,
        role_type=payload.developer_role,
    )
    project = upsert_project(name=payload.project_name, description=payload.project_description)
    last_session = payload.sessions[-1]

    session_id = insert_session(
        developer_id=developer["id"],
        project_id=project["id"],
        session_date=last_session["sessionDate"],
        task_tier=payload.task_tier,
        git_commit_ref=payload.git_commit_ref,
        transcript_summary=None,
    )

    upload_info = run(
        """INSERT INTO uploads
             (developer_id, project_id, session_id, source_hash, collector_version,
              transcript_turns, lines_changed, status)
           VALUES (?, ?, ?, ?, ?, ?, ?, 'received')""",
        developer["id"],
        project["id"],
        session_id,
        source_hash,
        payload.collector_version,
        payload.turns,
        payload.lines_changed,
    )
    upload_id = upload_info.lastrowid

    # Scoring takes minutes; answer now and let the collector poll.
    enqueue(
        lambda: _score_in_background(
            upload_id=upload_id,
            session_id=session_id,
            payload=payload,
            developer=developer,
            project_name=project["name"],
        )
    )

    return JSONResponse(
        {
            "upload_id": upload_id,
            "session_id": session_id,
            "developer_id": developer["id"],
            "project_id": project["id"],
            "task_tier": payload.task_tier,
            "status": "received",
            "poll": f"/api/upload/{upload_id}",
        },
        status_code=202,
    )


@router.get("/upload/{upload_id}")
def upload_status(upload_id: str) -> dict[str, Any]:
    """Collector polls this until status is 'scored' or 'failed'."""
    row = one(
        "SELECT id, session_id, status, error, created_at FROM uploads WHERE id = ?",
        upload_id,
    )
    if not row:
        raise HttpError(404, "Unknown upload.")
    return row
