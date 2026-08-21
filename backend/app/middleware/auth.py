"""
Session cookies, the collector bearer token, and the two guards routes depend on.

Timestamps here are milliseconds since the epoch, matching what the existing
database holds — the schema is shared with the TypeScript build this replaced.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from typing import Any, Final

from fastapi import Request
from starlette.responses import Response

from app.config import COOKIE_NAME, config
from app.db.store import one, real_data_present, run
from app.models import AuthUser

LOCAL_DEV_USER: Final[AuthUser] = {
    "id": 0,
    "email": "local@dev",
    "displayName": "Local dev",
    "viewerRole": "leadership",
}


class HttpError(Exception):
    """An error with a status code and a message the client is meant to read."""

    def __init__(self, status: int, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.extra = extra


def now_ms() -> int:
    return int(time.time() * 1000)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_auth_session(user_id: int) -> tuple[str, int]:
    """Returns (token, expires_at_ms). The token is never stored, only its hash."""
    token = secrets.token_urlsafe(32)
    expires_at = now_ms() + config.session_ttl_hours * 3600 * 1000
    run(
        "INSERT INTO auth_sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
        hash_token(token),
        user_id,
        expires_at,
    )
    return token, expires_at


def destroy_auth_session(token: str | None) -> None:
    if token:
        run("DELETE FROM auth_sessions WHERE token_hash = ?", hash_token(token))


def cookie_kwargs(max_age_seconds: int | None = None) -> dict[str, Any]:
    return {
        "httponly": True,
        "samesite": "lax",
        # The dev frontend runs on http://localhost:5173; anything else is served
        # over the tunnel or a real host, where the cookie must be Secure.
        "secure": not config.origin.startswith("http://localhost"),
        "max_age": (
            max_age_seconds if max_age_seconds is not None else config.session_ttl_hours * 3600
        ),
        "path": "/",
    }


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(COOKIE_NAME, token, **cookie_kwargs())


def resolve_user(request: Request) -> AuthUser | None:
    """Resolves the signed-in user from the session cookie. Never raises."""
    token = request.cookies.get(COOKIE_NAME)
    if token:
        row = one(
            """SELECT s.token_hash, s.expires_at, u.id, u.email, u.display_name, u.viewer_role
                 FROM auth_sessions s JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = ?""",
            hash_token(token),
        )

        if row:
            demo_session_now_unsafe = row["email"] == config.demo_email and (
                not config.demo_mode or real_data_present()
            )

            if row["expires_at"] < now_ms() or demo_session_now_unsafe:
                # A demo session opened before the first real audit must not survive it.
                run("DELETE FROM auth_sessions WHERE token_hash = ?", row["token_hash"])
            else:
                return {
                    "id": row["id"],
                    "email": row["email"],
                    "displayName": row["display_name"],
                    "viewerRole": row["viewer_role"],
                }

    if not config.auth_enabled:
        # AUTH_ENABLED=false is a local-development escape hatch only.
        return dict(LOCAL_DEV_USER)  # type: ignore[return-value]

    return None


def current_user(request: Request) -> AuthUser | None:
    """The user attached by the AttachUser middleware."""
    return getattr(request.state, "user", None)


def require_auth(request: Request) -> AuthUser:
    """FastAPI dependency: 401 unless a session is present."""
    user = current_user(request)
    if not user:
        raise HttpError(401, "Authentication required.")
    return user


def require_collector(request: Request) -> None:
    """Collector uploads authenticate with a shared bearer token, not a passkey."""
    if not config.collector_token:
        raise HttpError(
            503, "COLLECTOR_TOKEN is not configured on the server, so uploads are refused."
        )

    header = request.headers.get("authorization") or ""
    presented = header[7:] if header.startswith("Bearer ") else ""
    # Compared as fixed-length hashes so the comparison is timing-safe whatever
    # length the caller sends.
    if not hmac.compare_digest(hash_token(presented), hash_token(config.collector_token)):
        raise HttpError(401, "Invalid collector token.")


def purge_expired() -> None:
    """Purge expired auth sessions and stale WebAuthn challenges."""
    cutoff = now_ms()
    run("DELETE FROM auth_sessions WHERE expires_at < ?", cutoff)
    run("DELETE FROM webauthn_challenges WHERE expires_at < ?", cutoff)
