"""
Passkey enrolment and sign-in, plus the narrow demo door.

There is no password field anywhere in this tool. WebAuthn challenges live in the
database for one use and five minutes; the row id travels in a short-lived cookie
so a challenge cannot be replayed from another browser.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any, Final

import webauthn
from fastapi import APIRouter, Request, Response
from webauthn.helpers import base64url_to_bytes, bytes_to_base64url, options_to_json_dict
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    AuthenticatorTransport,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from app.config import COOKIE_NAME, config
from app.db.store import all_rows, one, real_data_present, run
from app.middleware.auth import (
    HttpError,
    cookie_kwargs,
    create_auth_session,
    current_user,
    destroy_auth_session,
    now_ms,
    purge_expired,
    require_auth,
    set_session_cookie,
)
from app.models import ChallengeKind, ViewerRole

router: Final = APIRouter()

CHALLENGE_COOKIE: Final = "devscope_challenge"
CHALLENGE_TTL_MS: Final = 5 * 60 * 1000


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _parse_transports(raw: str | None) -> list[AuthenticatorTransport] | None:
    """Transports are stored as a JSON array of strings; unknown values are dropped."""
    if not raw:
        return None
    try:
        values = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(values, list):
        return None

    out: list[AuthenticatorTransport] = []
    for v in values:
        try:
            out.append(AuthenticatorTransport(v))
        except ValueError:
            continue  # an authenticator reporting a transport this library predates
    return out or None


def _descriptors(rows: list[dict[str, Any]]) -> list[PublicKeyCredentialDescriptor]:
    return [
        PublicKeyCredentialDescriptor(
            id=base64url_to_bytes(r["credential_id"]),
            transports=_parse_transports(r["transports"]),
        )
        for r in rows
    ]


def _credentials_for_user(user_id: int) -> list[dict[str, Any]]:
    """Credentials already enrolled for one user — used to build excludeCredentials."""
    return all_rows(
        "SELECT credential_id, transports FROM webauthn_credentials WHERE user_id = ?",
        user_id,
    )


def _credentials_for_email(email: str) -> list[dict[str, Any]]:
    """Credentials for one email — used to narrow allowCredentials at login."""
    return all_rows(
        """SELECT c.credential_id, c.transports FROM webauthn_credentials c
             JOIN users u ON u.id = c.user_id WHERE u.email = ?""",
        email,
    )


def _credential_count() -> int:
    row = one("SELECT COUNT(*) AS n FROM webauthn_credentials")
    return int(row["n"]) if row else 0


def _demo_state() -> dict[str, Any]:
    """Is the demo sign-in usable right now, and if not, why not."""
    if not config.demo_mode:
        return {"available": False, "reason": "DEMO_MODE is off on the server."}
    if real_data_present():
        return {
            "available": False,
            "reason": (
                "Real audit data is present, so the demo account is disabled. "
                "Sign in with a passkey."
            ),
        }
    return {"available": True, "code_required": bool(config.demo_access_code)}


def _stash_challenge(
    response: Response, *, challenge: bytes, kind: ChallengeKind, email: str | None = None
) -> None:
    purge_expired()
    info = run(
        "INSERT INTO webauthn_challenges (email, challenge, kind, expires_at) VALUES (?, ?, ?, ?)",
        email or None,
        bytes_to_base64url(challenge),
        kind,
        now_ms() + CHALLENGE_TTL_MS,
    )
    response.set_cookie(
        CHALLENGE_COOKIE,
        str(info.lastrowid),
        **cookie_kwargs(max_age_seconds=CHALLENGE_TTL_MS // 1000),
    )


def _take_challenge(
    request: Request, response: Response, kind: ChallengeKind
) -> dict[str, Any] | None:
    """Consume the pending challenge. One use only, whether or not it verifies."""
    challenge_id = request.cookies.get(CHALLENGE_COOKIE)
    response.delete_cookie(CHALLENGE_COOKIE, path="/")
    if not challenge_id:
        return None

    row = one("SELECT * FROM webauthn_challenges WHERE id = ? AND kind = ?", challenge_id, kind)
    if row:
        run("DELETE FROM webauthn_challenges WHERE id = ?", challenge_id)
    if not row or row["expires_at"] < now_ms():
        return None
    return row


def _find_or_create_user(email: str, display_name: str, viewer_role: ViewerRole) -> dict[str, Any]:
    existing = one("SELECT * FROM users WHERE email = ?", email)
    if existing:
        return existing
    info = run(
        "INSERT INTO users (email, display_name, viewer_role) VALUES (?, ?, ?)",
        email,
        display_name,
        viewer_role,
    )
    created = one("SELECT * FROM users WHERE id = ?", info.lastrowid)
    assert created is not None
    return created


async def _body(request: Request) -> dict[str, Any]:
    """The posted JSON object, or an empty dict — never a crash on a blank body."""
    try:
        parsed = await request.json()
    except Exception:
        return {}
    return parsed if isinstance(parsed, dict) else {}


@router.get("/me")
def me(request: Request) -> dict[str, Any]:
    """Who am I — the frontend calls this on load to decide login vs dashboard."""
    demo = _demo_state()
    user = current_user(request)
    credential_count = _credential_count()

    return {
        "user": ({**user, "isDemo": user["email"] == config.demo_email} if user else None),
        # First-run bootstrap: with no credential on file, anyone reaching the box
        # can enrol. After that, enrolment needs the invite token from .env.
        "registrationOpen": credential_count == 0,
        "inviteRequired": credential_count > 0 and bool(config.invite_token),
        "authEnabled": config.auth_enabled,
        "demoAvailable": demo["available"],
        "demoCodeRequired": bool(demo.get("code_required")),
        "demoUnavailableReason": None if demo["available"] else demo["reason"],
    }


@router.post("/demo")
async def demo_login(request: Request, response: Response) -> dict[str, Any]:
    """Sign in as the demo reviewer without a passkey.

    Deliberately narrow: env-gated, disabled as soon as real data exists, and it
    stores no credential of any kind. It is for walking someone through the
    dashboard on mock data, not for access to a real audit.
    """
    demo = _demo_state()
    if not demo["available"]:
        raise HttpError(403, demo["reason"])

    if config.demo_access_code:
        presented = str((await _body(request)).get("accessCode") or "")
        if not hmac.compare_digest(_sha256_hex(presented), _sha256_hex(config.demo_access_code)):
            raise HttpError(401, "Wrong demo access code.")

    user = _find_or_create_user(config.demo_email, config.demo_name, "coach")
    token, _ = create_auth_session(user["id"])
    set_session_cookie(response, token)
    return {
        "verified": True,
        "demo": True,
        "user": {"email": user["email"], "displayName": user["display_name"], "isDemo": True},
    }


@router.post("/passkey/register/options")
async def register_options(request: Request, response: Response) -> dict[str, Any]:
    body = await _body(request)
    email = str(body.get("email") or "").strip().lower()
    display_name = str(body.get("displayName") or "").strip() or email
    invite_token = str(body.get("inviteToken") or "")

    if not email:
        raise HttpError(400, "email is required.")

    bootstrapping = _credential_count() == 0
    if not bootstrapping and (
        not config.invite_token
        or not hmac.compare_digest(_sha256_hex(invite_token), _sha256_hex(config.invite_token))
    ):
        raise HttpError(403, "A valid invite token is required to enrol a new passkey.")

    user = _find_or_create_user(email, display_name, "leadership")

    options = webauthn.generate_registration_options(
        rp_id=config.rp_id,
        rp_name=config.rp_name,
        user_id=str(user["id"]).encode("utf-8"),
        user_name=user["email"],
        user_display_name=user["display_name"],
        exclude_credentials=_descriptors(_credentials_for_user(user["id"])),
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.PREFERRED,
        ),
    )

    _stash_challenge(response, challenge=options.challenge, kind="registration", email=email)
    return options_to_json_dict(options)


@router.post("/passkey/register")
async def register(request: Request, response: Response) -> dict[str, Any]:
    stored = _take_challenge(request, response, "registration")
    if not stored:
        raise HttpError(400, "Registration challenge expired. Start again.")

    user = one("SELECT * FROM users WHERE email = ?", stored["email"]) if stored["email"] else None
    if not user:
        raise HttpError(400, "Unknown enrolment.")

    body = await _body(request)
    try:
        verification = webauthn.verify_registration_response(
            credential=body,
            expected_challenge=base64url_to_bytes(stored["challenge"]),
            expected_origin=config.origin,
            expected_rp_id=config.rp_id,
            require_user_verification=False,
        )
    except Exception as err:
        raise HttpError(400, f"Passkey registration could not be verified: {err}") from err

    # Transports are reported by the browser, not by the verification, so they
    # come from the raw credential response.
    transports = (body.get("response") or {}).get("transports")

    run(
        """INSERT INTO webauthn_credentials
             (user_id, credential_id, public_key, counter, transports, device_type, backed_up)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        user["id"],
        bytes_to_base64url(verification.credential_id),
        bytes_to_base64url(verification.credential_public_key),
        verification.sign_count or 0,
        json.dumps(transports) if transports else None,
        getattr(verification.credential_device_type, "value", None),
        1 if verification.credential_backed_up else 0,
    )

    token, _ = create_auth_session(user["id"])
    set_session_cookie(response, token)
    return {
        "verified": True,
        "user": {"email": user["email"], "displayName": user["display_name"]},
    }


@router.post("/passkey/login/options")
async def login_options(request: Request, response: Response) -> dict[str, Any]:
    email = str((await _body(request)).get("email") or "").strip().lower()
    allow = _descriptors(_credentials_for_email(email)) if email else []

    options = webauthn.generate_authentication_options(
        rp_id=config.rp_id,
        user_verification=UserVerificationRequirement.PREFERRED,
        allow_credentials=allow or None,
    )

    _stash_challenge(response, challenge=options.challenge, kind="authentication", email=email)
    return options_to_json_dict(options)


@router.post("/passkey/login")
async def login(request: Request, response: Response) -> dict[str, Any]:
    stored = _take_challenge(request, response, "authentication")
    if not stored:
        raise HttpError(400, "Login challenge expired. Start again.")

    body = await _body(request)
    row = one(
        """SELECT c.*, u.email, u.display_name FROM webauthn_credentials c
             JOIN users u ON u.id = c.user_id WHERE c.credential_id = ?""",
        str(body.get("id") or ""),
    )
    if not row:
        raise HttpError(401, "Unknown passkey.")

    try:
        verification = webauthn.verify_authentication_response(
            credential=body,
            expected_challenge=base64url_to_bytes(stored["challenge"]),
            expected_origin=config.origin,
            expected_rp_id=config.rp_id,
            credential_public_key=base64url_to_bytes(row["public_key"]),
            credential_current_sign_count=row["counter"],
            require_user_verification=False,
        )
    except Exception as err:
        raise HttpError(401, f"Passkey verification failed: {err}") from err

    run(
        """UPDATE webauthn_credentials
              SET counter = ?, last_used_at = CURRENT_TIMESTAMP
            WHERE id = ?""",
        verification.new_sign_count,
        row["id"],
    )

    token, _ = create_auth_session(row["user_id"])
    set_session_cookie(response, token)
    return {
        "verified": True,
        "user": {"email": row["email"], "displayName": row["display_name"]},
    }


@router.post("/logout")
def logout(request: Request, response: Response) -> dict[str, Any]:
    require_auth(request)
    destroy_auth_session(request.cookies.get(COOKIE_NAME))
    response.delete_cookie(COOKIE_NAME, path="/")
    return {"ok": True}
