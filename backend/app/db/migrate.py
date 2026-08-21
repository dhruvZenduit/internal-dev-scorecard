"""
Schema upgrades for databases created before a column or constraint existed.

schema.sql is written with CREATE TABLE IF NOT EXISTS, which says nothing about a
table that already exists with fewer columns. So a column added to schema.sql
never reaches an older database, and the first statement that touches it — an
index, a query — fails at startup instead.

Every step below is guarded by the state it changes, so running it twice is a
no-op; the `migrations` ledger records what ran for the operator rather than as
the guard. Steps run before schema.sql, so the schema's own indexes see the
migrated columns.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from typing import Final

Step = Callable[[sqlite3.Connection], None]


def _table_exists(db: sqlite3.Connection, table: str) -> bool:
    found = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone()
    return found is not None


def _has_column(db: sqlite3.Connection, table: str, column: str) -> bool:
    # PRAGMA takes no bound parameters, hence the interpolation; every caller
    # here passes a literal from this module, never anything client-supplied.
    return any(row[1] == column for row in db.execute(f"PRAGMA table_info({table})"))


def _add_column(table: str, column: str, decl: str) -> Step:
    def step(db: sqlite3.Connection) -> None:
        if _table_exists(db, table) and not _has_column(db, table, column):
            db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {decl}")

    return step


def _widen_users_viewer_role(db: sqlite3.Connection) -> None:
    """Admit 'admin' to the users.viewer_role CHECK.

    A CHECK constraint cannot be altered in place, so the table is rebuilt: the
    twelve-step rebuild from the SQLite docs, kept in one transaction so a failure
    leaves the original table untouched.
    """
    if not _table_exists(db, "users"):
        return
    row = db.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'users'"
    ).fetchone()
    if not row or "'admin'" in (row[0] or ""):
        return

    db.execute("PRAGMA foreign_keys = OFF")
    try:
        db.execute("BEGIN")
        db.execute(
            """CREATE TABLE users_migrated (
                 id INTEGER PRIMARY KEY AUTOINCREMENT,
                 email TEXT UNIQUE NOT NULL,
                 display_name TEXT NOT NULL,
                 viewer_role TEXT NOT NULL CHECK(viewer_role IN ('admin', 'leadership', 'coach'))
                   DEFAULT 'leadership',
                 created_at DATETIME DEFAULT CURRENT_TIMESTAMP
               )"""
        )
        db.execute(
            """INSERT INTO users_migrated (id, email, display_name, viewer_role, created_at)
               SELECT id, email, display_name, viewer_role, created_at FROM users"""
        )
        db.execute("DROP TABLE users")
        db.execute("ALTER TABLE users_migrated RENAME TO users")
        db.execute("COMMIT")
    except Exception:
        db.execute("ROLLBACK")
        raise
    finally:
        db.execute("PRAGMA foreign_keys = ON")

    broken = db.execute("PRAGMA foreign_key_check").fetchall()
    if broken:
        raise RuntimeError(f"Rebuilding `users` left dangling references: {broken}")


# Ordered, and append-only: a name here has already run on someone's database.
STEPS: Final[tuple[tuple[str, Step], ...]] = (
    ("developers.archived_at", _add_column("developers", "archived_at", "DATETIME")),
    ("projects.archived_at", _add_column("projects", "archived_at", "DATETIME")),
    ("users.viewer_role admits admin", _widen_users_viewer_role),
)


def apply_migrations(db: sqlite3.Connection) -> list[str]:
    """Run every step this database has not recorded. Returns the names applied."""
    db.execute(
        """CREATE TABLE IF NOT EXISTS migrations (
             name TEXT PRIMARY KEY,
             applied_at DATETIME DEFAULT CURRENT_TIMESTAMP
           )"""
    )
    done = {r[0] for r in db.execute("SELECT name FROM migrations")}

    applied: list[str] = []
    for name, step in STEPS:
        if name in done:
            continue
        step(db)
        db.execute("INSERT OR IGNORE INTO migrations (name) VALUES (?)", (name,))
        applied.append(name)
    return applied
