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
from urllib.parse import urlparse

from dotenv import load_dotenv

BACKEND_ROOT: Final = Path(__file__).resolve().parent.parent

# backend/.env holds the secrets; values already in the real environment win, so
# docker-compose's `environment:` block still overrides the file.
load_dotenv(BACKEND_ROOT / ".env", override=False)

Effort = Literal["low", "medium", "high", "xhigh", "max"]
EFFORTS: Final[tuple[Effort, ...]] = ("low", "medium", "high", "xhigh", "max")

ProviderName = Literal["anthropic", "ollama"]
PROVIDERS: Final[tuple[ProviderName, ...]] = ("anthropic", "ollama")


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


def _provider(name: str, fallback: str) -> ProviderName:
    raw = os.environ.get(name)
    candidate = (raw or fallback).strip().lower()
    if candidate not in PROVIDERS:
        raise ValueError(f"{name} must be one of {', '.join(PROVIDERS)} — got {raw!r}.")
    return candidate  # type: ignore[return-value]


def _fallback_provider() -> ProviderName | None:
    """`none` (the default) means a failed scoring call fails, and stays failed."""
    raw = os.environ.get("LLM_FALLBACK_PROVIDER")
    candidate = (raw or "none").strip().lower()
    if candidate in ("", "none"):
        return None
    if candidate not in PROVIDERS:
        raise ValueError(
            f"LLM_FALLBACK_PROVIDER must be 'none' or one of {', '.join(PROVIDERS)} — got {raw!r}."
        )
    return candidate  # type: ignore[return-value]


class Config:
    """Immutable once constructed; the module-level `config` is the only instance."""

    def __init__(self) -> None:
        self.env: Final = os.environ.get("APP_ENV") or os.environ.get("NODE_ENV") or "development"
        self.port: Final = _int("PORT", 4000)

        self.db_file: Final = Path(
            os.environ.get("DB_FILE") or BACKEND_ROOT / "data" / "devscope.sqlite"
        )

        # Which provider answers a scoring call. `ollama` keeps every transcript
        # on this host; `anthropic` sends it to the Claude API. Never inferred —
        # an operator who wants local scoring has to say so.
        self.llm_provider: Final[ProviderName] = _provider("LLM_PROVIDER", "anthropic")
        # A fallback has to be asked for explicitly. Falling back from ollama to
        # anthropic would move a transcript off the host, which is the one thing
        # local mode exists to prevent, so the default is to fail instead.
        self.llm_fallback_provider: Final[ProviderName | None] = _fallback_provider()

        # Scoring engine. The key lives here and only here — never on a dev machine.
        self.anthropic_api_key: Final = os.environ.get("ANTHROPIC_API_KEY", "")
        self.model: Final = os.environ.get("DEVSCOPE_MODEL") or "claude-opus-5"
        self.effort: Final[Effort] = _effort(os.environ.get("DEVSCOPE_EFFORT"))

        # Ollama on the host machine. From inside the container that is the
        # Docker host bridge; running the backend directly, it is localhost.
        self.ollama_base_url: Final = (
            os.environ.get("OLLAMA_BASE_URL") or "http://host.docker.internal:11434"
        )
        self.ollama_model: Final = os.environ.get("OLLAMA_MODEL") or "qwen3:4b"
        # Qwen thinks by default. On the office hardware that costs minutes per
        # stage, and DevScope scores from quoted evidence rather than from a
        # reasoning trace it would have to store to use.
        self.ollama_thinking: Final = _bool("OLLAMA_THINKING", False)
        # The context window asked of Ollama, and the ceiling the provider's
        # own input guard is derived from. Larger windows cost host memory.
        self.ollama_num_ctx: Final = _int("OLLAMA_NUM_CTX", 32768)
        # A 4B model on integrated graphics is slow; a scoring stage is allowed
        # to take a while before it counts as unreachable.
        self.ollama_timeout_seconds: Final = _int("OLLAMA_TIMEOUT_SECONDS", 900)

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

    def passkey_warnings(self) -> list[str]:
        """Settings that will break passkey verification without saying why.

        WebAuthn matches the browser's origin and the RP id against ORIGIN and
        RP_ID exactly. A mismatch surfaces only as a sign-in that keeps failing,
        with a 401 and nothing in the log to explain it, so the contradictions we
        can actually detect are worth stating at startup.
        """
        out: list[str] = []
        parsed = urlparse(self.origin)
        host = parsed.hostname or ""

        # The RP id must be the origin's own hostname, or a parent domain of it.
        if host and self.rp_id != host and not host.endswith(f".{self.rp_id}"):
            out.append(
                f"RP_ID={self.rp_id!r} is not the hostname of ORIGIN={self.origin!r} "
                "— passkey verification will fail."
            )

        # Serving the frontend ourselves puts the browser on this app's own port,
        # so an ORIGIN left pointing at the Vite dev server can never match. Only
        # loopback is checked: behind a tunnel or reverse proxy the public origin
        # legitimately differs from the port we bind.
        if self.serve_static and host in ("localhost", "127.0.0.1"):
            origin_port = parsed.port or (443 if parsed.scheme == "https" else 80)
            if origin_port != self.port:
                out.append(
                    f"SERVE_STATIC is on and this app serves port {self.port}, but "
                    f"ORIGIN={self.origin!r} points at port {origin_port} — passkey "
                    "verification will fail. Set ORIGIN to the URL the browser uses."
                )
        return out


config: Final = Config()

COOKIE_NAME: Final = "devscope_session"
