"""
Application wiring and the entry point.

    python -m app.main          # run the server
    uvicorn app.main:app        # or let uvicorn own the process
"""

from __future__ import annotations

import logging
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Final

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import config
from app.db.store import close as close_db
from app.middleware.auth import HttpError, purge_expired
from app.middleware.http import (
    AttachUserMiddleware,
    RateLimitMiddleware,
    SecurityHeadersMiddleware,
)
from app.routes import auth as auth_routes
from app.routes import data as data_routes
from app.routes import upload as upload_routes
from app.services.llm import provider_status
from app.services.scoring import ScoringError
from app.services.worker import shutdown as shutdown_worker

log: Final = logging.getLogger("devscope")

PURGE_INTERVAL_SECONDS: Final = 15 * 60

# Transcripts are the payload, so the body limit is generous but bounded.
MAX_BODY_BYTES: Final = 64 * 1024 * 1024


class _Purger:
    """Clears expired sessions and challenges on a timer, and on startup."""

    def __init__(self) -> None:
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        purge_expired()
        self._thread = threading.Thread(target=self._loop, name="devscope-purge", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.wait(PURGE_INTERVAL_SECONDS):
            try:
                purge_expired()
            except Exception:
                log.exception("Purging expired sessions failed; will retry next interval.")

    def stop(self) -> None:
        self._stop.set()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    purger = _Purger()
    purger.start()
    _announce()
    try:
        yield
    finally:
        purger.stop()
        # Let a scoring run in flight finish rather than leaving an upload stuck
        # on 'received' with no way to tell what happened.
        shutdown_worker(wait=True)
        try:
            close_db()
        except Exception:
            pass


def _announce() -> None:
    print(f"DevScope backend on http://localhost:{config.port}")
    print(f"  database        {config.db_file}")
    if config.llm_provider == "ollama":
        print(f"  scoring model   {config.ollama_model} via Ollama at {config.ollama_base_url}")
        print(
            f"                  thinking {'on' if config.ollama_thinking else 'off'}, "
            f"num_ctx {config.ollama_num_ctx} — transcripts stay on this host"
        )
    else:
        print(f"  scoring model   {config.model} (effort {config.effort}) via the Claude API")
        if not config.anthropic_api_key:
            print("  WARNING: ANTHROPIC_API_KEY unset — uploads will fail to score.")
    if config.llm_fallback_provider:
        print(
            f"  WARNING: LLM_FALLBACK_PROVIDER={config.llm_fallback_provider} — a failed "
            f"{config.llm_provider} call will be retried against it."
        )
    if not config.collector_token:
        print("  WARNING: COLLECTOR_TOKEN unset — uploads are refused.")
    if not config.auth_enabled:
        print("  WARNING: AUTH_ENABLED=false — dashboard is unauthenticated.")
    for warning in config.passkey_warnings():
        print(f"  WARNING: {warning}")


def create_app() -> FastAPI:
    app = FastAPI(
        title="ZenduIT DevScope",
        version="0.1.0",
        lifespan=lifespan,
        # An internal tool with a known frontend needs no public API explorer.
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    # Starlette runs middleware in reverse registration order, so the last one
    # added is the outermost. Security headers must wrap everything, including
    # the rate limiter's own 429 responses.
    app.add_middleware(AttachUserMiddleware)
    app.add_middleware(
        RateLimitMiddleware,
        # First matching prefix wins: sign-in attempts are held tighter than the
        # dashboard's own reads.
        rules=[("/api/auth", 20), ("/api", 30)],
        window_seconds=60,
        exempt=("/api/health",),
    )
    app.add_middleware(SecurityHeadersMiddleware)

    @app.middleware("http")
    async def limit_body_size(request: Request, call_next):  # type: ignore[no-untyped-def]
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
            return JSONResponse(
                {"error": f"Payload exceeds the {MAX_BODY_BYTES // (1024 * 1024)}MB limit."},
                status_code=413,
            )
        return await call_next(request)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        status = provider_status()
        return {
            "ok": True,
            "collector_configured": bool(config.collector_token),
            "auth_enabled": config.auth_enabled,
            # The model that would score an upload right now, under whichever
            # provider is configured. Kept as `model` because it always meant
            # that; the llm_* fields say which provider it belongs to.
            "model": status["llm_model"],
            **status,
        }

    app.include_router(auth_routes.router, prefix="/api/auth")
    app.include_router(upload_routes.router, prefix="/api")
    app.include_router(data_routes.router, prefix="/api")

    _register_error_handlers(app)
    _register_static(app)
    return app


def _register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(HttpError)
    async def _http_error(_request: Request, exc: HttpError) -> JSONResponse:
        return JSONResponse({"error": exc.message, **exc.extra}, status_code=exc.status)

    @app.exception_handler(ScoringError)
    async def _scoring_error(_request: Request, exc: ScoringError) -> JSONResponse:
        # A missing key is an operator problem, not a client one.
        status = 503 if exc.code == "NO_API_KEY" else 500
        return JSONResponse({"error": exc.message}, status_code=status)

    @app.exception_handler(404)
    async def _not_found(_request: Request, _exc: Exception) -> JSONResponse:
        return JSONResponse({"error": "Not found."}, status_code=404)

    @app.exception_handler(Exception)
    async def _unhandled(_request: Request, exc: Exception) -> JSONResponse:
        log.exception("Unhandled error", exc_info=exc)
        return JSONResponse({"error": "Internal error."}, status_code=500)


def _register_static(app: FastAPI) -> None:
    """Serve the built frontend, with an SPA fallback for client-side routes."""
    if not (config.serve_static and config.static_dir.is_dir()):
        return

    index = config.static_dir / "index.html"
    app.mount(
        "/assets",
        StaticFiles(directory=config.static_dir / "assets", check_dir=False),
        name="assets",
    )

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str) -> Any:
        if path.startswith("api/"):
            return JSONResponse({"error": "Not found."}, status_code=404)
        # A real file wins; anything else is a client-side route and gets the shell.
        candidate = (config.static_dir / path).resolve()
        if path and candidate.is_file() and candidate.is_relative_to(config.static_dir.resolve()):
            return FileResponse(candidate)
        if index.is_file():
            return FileResponse(index)
        return JSONResponse({"error": "Not found."}, status_code=404)


app: Final = create_app()


def run() -> None:
    """Console entry point: `devscope-backend`, or `python -m app.main`."""
    import uvicorn

    try:
        uvicorn.run(
            app,
            host="0.0.0.0",  # noqa: S104 — bound to loopback by the compose port mapping
            port=config.port,
            log_level="info",
            access_log=config.env != "production",
        )
    except OSError as err:
        _explain_bind_failure(err)
        raise SystemExit(1) from err


def _explain_bind_failure(err: OSError) -> None:
    """A busy port is an ordinary operator situation, not a crash."""
    # 10048 is WSAEADDRINUSE; errno 98 is Linux EADDRINUSE.
    if err.errno in (98, 10048) or "address already in use" in str(err).lower():
        print(f"\nPort {config.port} is already in use, so the backend did not start.")
        print("Something else — most often an earlier DevScope run — is still holding it.\n")
        print("Find and stop it:")
        print(f"  Windows   netstat -ano | findstr :{config.port}     then  taskkill /F /PID <pid>")
        print(f"  macOS     lsof -nP -iTCP:{config.port} -sTCP:LISTEN   then  kill <pid>")
        print(f"\nOr run on a different port:  PORT={config.port + 1} python -m app.main\n")
    elif err.errno in (13, 10013):
        print(
            f"\nNot permitted to bind port {config.port}. "
            "Ports below 1024 need elevation — pick a higher PORT.\n"
        )
    else:
        print(f"\nThe backend could not start: {err}\n")


if __name__ == "__main__":
    run()
