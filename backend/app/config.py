"""
Server configuration, read once from the environment at import time.

Every value the operator can change lives here and nowhere else, so a question
like "where does the API key come from" has exactly one answer.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Final, Literal

from dotenv import load_dotenv

BACKEND_ROOT: Final = Path(__file__).resolve().parent.parent

# backend/.env holds the secrets; values already in the real environment win, so
# docker-compose's `environment:` block still overrides the file.
load_dotenv(BACKEND_ROOT / ".env", override=False)

Effort = Literal["low", "medium", "high", "xhigh", "max"]
EFFORTS: Final[tuple[Effort, ...]] = ("low", "medium", "high", "xhigh", "max")


def _bool(name: str, fallback: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return fallback
    return bool(re.fullmatch(r"1|true|yes|on", raw.strip(), re.IGNORECASE))


def _int(name: str, fallback: int) -> int:
    raw = os.environ.get(name)
    if not raw:
        return fallback
    try:
        return int(raw)
    except ValueError as err:
        raise ValueError(f"{name} must be a whole number — got {raw!r}.") from err


def _effort(raw: str | None) -> Effort:
    candidate = (raw or "high").strip().lower()
    if candidate not in EFFORTS:
        raise ValueError(f"DEVSCOPE_EFFORT must be one of {', '.join(EFFORTS)} — got {raw!r}.")
    return candidate  # type: ignore[return-value]


class Config:
    """Immutable once constructed; the module-level `config` is the only instance."""

    def __init__(self) -> None:
        self.env: Final = os.environ.get("APP_ENV") or os.environ.get("NODE_ENV") or "development"
        self.port: Final = _int("PORT", 4000)

        self.db_file: Final = Path(
            os.environ.get("DB_FILE") or BACKEND_ROOT / "data" / "devscope.sqlite"
        )

        # Scoring engine. The key lives here and only here — never on a dev machine.
        self.anthropic_api_key: Final = os.environ.get("ANTHROPIC_API_KEY", "")
        self.model: Final = os.environ.get("DEVSCOPE_MODEL") or "claude-opus-5"
        self.effort: Final[Effort] = _effort(os.environ.get("DEVSCOPE_EFFORT"))

        # Shared secret the collector sends as `Authorization: Bearer <token>`.
        self.collector_token: Final = os.environ.get("COLLECTOR_TOKEN", "")

        # Passkeys. rp_id must be the bare hostname the dashboard is served from.
        self.rp_name: Final = os.environ.get("RP_NAME") or "ZenduIT DevScope"
        self.rp_id: Final = os.environ.get("RP_ID") or "localhost"
        self.origin: Final = os.environ.get("ORIGIN") or "http://localhost:5173"

        # Registration is open only while no credential exists (first-run bootstrap),
        # unless an invite token is configured for adding later leadership users.
        self.invite_token: Final = os.environ.get("INVITE_TOKEN", "")

        # Demo account: a passkey-free sign-in for showing the dashboard to people who
        # have no credential enrolled. Off unless DEMO_MODE is explicitly true, and
        # refused outright once real audit data is present (see routes/auth.py).
        self.demo_mode: Final = _bool("DEMO_MODE", False)
        self.demo_email: Final = (os.environ.get("DEMO_EMAIL") or "demo@devscope.local").lower()
        self.demo_name: Final = os.environ.get("DEMO_NAME") or "Demo reviewer"
        # Optional shared code so a tunnelled demo is not open to whoever finds the URL.
        self.demo_access_code: Final = os.environ.get("DEMO_ACCESS_CODE", "")

        self.session_ttl_hours: Final = _int("SESSION_TTL_HOURS", 12)
        # Set false only for a throwaway local run; the dashboard is auth-gated by default.
        self.auth_enabled: Final = _bool("AUTH_ENABLED", True)
        # Serve the built frontend (root `dist/`) from the app. On in the container.
        self.serve_static: Final = _bool("SERVE_STATIC", False)
        self.static_dir: Final = Path(os.environ.get("STATIC_DIR") or BACKEND_ROOT.parent / "dist")


config: Final = Config()

COOKIE_NAME: Final = "devscope_session"
