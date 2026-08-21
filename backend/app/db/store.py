"""
SQLite access layer.

One process-wide connection guarded by one lock. SQLite is happy with that and
it keeps writes serialised whichever thread they come from — the request
threadpool, the scoring worker, or the seed script. Every query in this codebase
goes through the three helpers below.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any, Final, NamedTuple

from app.config import config
from app.db.migrate import apply_migrations
from app.models import CoachingNote, RoleType, ScoreInput, StageName, TaskTier

SCHEMA_PATH: Final = Path(__file__).resolve().parent / "schema.sql"

config.db_file.parent.mkdir(parents=True, exist_ok=True)

_lock: Final = threading.RLock()

# isolation_level=None keeps the driver out of the way: statements autocommit
# unless this module opens a transaction explicitly, which matches how the
# schema and every helper here expect to behave.
db: Final = sqlite3.connect(
    config.db_file,
    check_same_thread=False,
    isolation_level=None,
    timeout=15.0,
)
db.row_factory = sqlite3.Row

with _lock:
    db.execute("PRAGMA journal_mode = WAL")
    db.execute("PRAGMA foreign_keys = ON")
    # Older databases first: schema.sql adds columns to tables it will not
    # recreate, so its own indexes would reference columns that are not there yet.
    apply_migrations(db)
    db.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))


SqlParam = str | int | float | bytes | None


class RunResult(NamedTuple):
    lastrowid: int
    changes: int


# --------------------------------------------------------------- typed helpers


def one(sql: str, *params: SqlParam) -> dict[str, Any] | None:
    with _lock:
        row = db.execute(sql, params).fetchone()
    return dict(row) if row is not None else None


def all_rows(sql: str, *params: SqlParam) -> list[dict[str, Any]]:
    with _lock:
        rows = db.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def run(sql: str, *params: SqlParam) -> RunResult:
    with _lock:
        cur = db.execute(sql, params)
        return RunResult(cur.lastrowid or 0, cur.rowcount if cur.rowcount > 0 else 0)


def run_many(sql: str, rows: Iterable[Sequence[SqlParam]]) -> None:
    """One transaction for a batch of identical writes."""
    with _lock:
        db.execute("BEGIN")
        try:
            db.executemany(sql, list(rows))
        except Exception:
            db.execute("ROLLBACK")
            raise
        db.execute("COMMIT")


def close() -> None:
    with _lock:
        db.close()


# ------------------------------------------------------------------- entities


def upsert_developer(
    *, email: str, name: str | None = None, role_type: RoleType | None = None
) -> dict[str, Any]:
    """Find-or-create a developer by email. Email is the stable identity."""
    existing = one("SELECT * FROM developers WHERE email = ?", email)
    if existing:
        # A collector run may carry a corrected name or a re-classified role.
        name_changed = bool(name) and name != existing["name"]
        role_changed = bool(role_type) and role_type != existing["role_type"]
        if name_changed or role_changed:
            run(
                "UPDATE developers SET name = ?, role_type = ? WHERE id = ?",
                name or existing["name"],
                role_type or existing["role_type"],
                existing["id"],
            )
            refreshed = one("SELECT * FROM developers WHERE id = ?", existing["id"])
            assert refreshed is not None
            return refreshed
        return existing

    info = run(
        "INSERT INTO developers (name, email, role_type) VALUES (?, ?, ?)",
        name or email,
        email,
        role_type or "mixed",
    )
    created = one("SELECT * FROM developers WHERE id = ?", info.lastrowid)
    assert created is not None
    return created


def upsert_project(*, name: str, description: str | None = None) -> dict[str, Any]:
    existing = one("SELECT * FROM projects WHERE name = ?", name)
    if existing:
        return existing
    info = run("INSERT INTO projects (name, description) VALUES (?, ?)", name, description)
    created = one("SELECT * FROM projects WHERE id = ?", info.lastrowid)
    assert created is not None
    return created


def insert_session(
    *,
    developer_id: int,
    project_id: int,
    session_date: str,
    task_tier: TaskTier,
    git_commit_ref: str | None = None,
    transcript_summary: str | None = None,
) -> int:
    info = run(
        """INSERT INTO sessions
             (developer_id, project_id, session_date, task_tier, git_commit_ref, transcript_summary)
           VALUES (?, ?, ?, ?, ?, ?)""",
        developer_id,
        project_id,
        session_date,
        task_tier,
        git_commit_ref,
        transcript_summary,
    )
    return info.lastrowid


def save_score(session_id: int, s: ScoreInput) -> None:
    run("DELETE FROM scores WHERE session_id = ?", session_id)
    run(
        """INSERT INTO scores
             (session_id, efficiency, direction, code_quality, user_focus, planning,
              overall_score, confidence, coaching_notes)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        session_id,
        s["efficiency"],
        s["direction"],
        s["code_quality"],
        s["user_focus"],
        s["planning"],
        s["overall_score"],
        s["confidence"],
        json.dumps(s.get("coaching_notes") or []),
    )


def save_stage(
    session_id: int,
    stage: StageName,
    *,
    model: str | None = None,
    usage: dict | None = None,
    output: object = None,
) -> None:
    run(
        """INSERT INTO pipeline_stages
             (session_id, stage, model, input_tokens, output_tokens, output_json)
           VALUES (?, ?, ?, ?, ?, ?)""",
        session_id,
        stage,
        model,
        (usage or {}).get("input_tokens"),
        (usage or {}).get("output_tokens"),
        json.dumps(output),
    )


def save_decisions(session_id: int, decisions: list[dict] | None = None) -> None:
    run("DELETE FROM decisions WHERE session_id = ?", session_id)
    rows = [
        (
            session_id,
            d["kind"],
            d.get("category"),
            d["summary"],
            d.get("evidence"),
        )
        for d in (decisions or [])
        # A stage-3 entry missing its kind or summary is unusable; skip it rather
        # than fail the whole scoring run over one malformed item.
        if d.get("kind") in ("genuine", "passive") and d.get("summary")
    ]
    if not rows:
        return
    run_many(
        """INSERT INTO decisions (session_id, kind, category, summary, evidence)
           VALUES (?, ?, ?, ?, ?)""",
        rows,
    )


def real_data_present() -> bool:
    """Is any audited person real?

    Mock developers all use `.invalid` emails (RFC 2606), so anything else is a
    real audited person. This gates the demo account: no passkey-free session may
    ever read a colleague's audit.
    """
    row = one("SELECT COUNT(*) AS n FROM developers WHERE email NOT LIKE '%.invalid'")
    return bool(row and row["n"] > 0)


def parse_coaching_notes(raw: str | None) -> list[CoachingNote]:
    """Coaching notes are stored as a JSON array; tolerate legacy plain text."""
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (ValueError, TypeError):
        return [{"point": raw}]

    if isinstance(parsed, list):
        return [{"point": n} if isinstance(n, str) else n for n in parsed]
    return [{"point": str(parsed)}]
