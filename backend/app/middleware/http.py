"""
Cross-cutting HTTP middleware: the security headers, the request rate limits, and
the per-request user lookup.

The dashboard is same-origin and self-contained, so the CSP can be strict: no
external script, style, font or image host is ever needed.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Final

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.middleware.auth import resolve_user

CSP: Final = "; ".join(
    [
        "default-src 'self'",
        "base-uri 'self'",
        "font-src 'self' data:",
        "form-action 'self'",
        "frame-ancestors 'none'",
        "img-src 'self' data:",
        "object-src 'none'",
        "script-src 'self'",
        "script-src-attr 'none'",
        "style-src 'self' 'unsafe-inline'",
        "connect-src 'self'",
        "upgrade-insecure-requests",
    ]
)

SECURITY_HEADERS: Final = {
    "Content-Security-Policy": CSP,
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Origin-Agent-Cluster": "?1",
    "Referrer-Policy": "no-referrer",
    "Strict-Transport-Security": "max-age=15552000; includeSubDomains",
    "X-Content-Type-Options": "nosniff",
    "X-DNS-Prefetch-Control": "off",
    "X-Download-Options": "noopen",
    "X-Frame-Options": "SAMEORIGIN",
    "X-Permitted-Cross-Domain-Policies": "none",
    "X-XSS-Protection": "0",
}


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        response = await call_next(request)
        for name, value in SECURITY_HEADERS.items():
            response.headers.setdefault(name, value)
        return response


class AttachUserMiddleware(BaseHTTPMiddleware):
    """Resolves request.state.user once per request, so no handler re-reads the cookie."""

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        request.state.user = resolve_user(request)
        return await call_next(request)


class _Bucket:
    """A sliding window of hit timestamps for one client and one rule."""

    __slots__ = ("hits",)

    def __init__(self) -> None:
        self.hits: deque[float] = deque()


class RateLimitMiddleware(BaseHTTPMiddleware):
    """A sliding-window limiter over path prefixes.

    Rules are checked in order and the first matching prefix wins, so the tighter
    limit on `/api/auth` is not loosened by the general `/api` rule. Health checks
    are exempt: a monitor must never be told to slow down.
    """

    def __init__(
        self,
        app,
        rules: list[tuple[str, int]],
        *,
        window_seconds: int = 60,
        exempt: tuple[str, ...] = (),
    ) -> None:
        super().__init__(app)
        self.rules = rules
        self.window = window_seconds
        self.exempt = exempt
        self._buckets: dict[tuple[str, str], _Bucket] = {}
        self._lock = threading.Lock()
        self._last_sweep = time.monotonic()

    def _rule_for(self, path: str) -> tuple[str, int] | None:
        if any(path == e or path.startswith(e.rstrip("/") + "/") for e in self.exempt):
            return None
        for prefix, limit in self.rules:
            if path == prefix or path.startswith(prefix.rstrip("/") + "/"):
                return prefix, limit
        return None

    def _client_key(self, request: Request) -> str:
        # Behind the Cloudflare Tunnel the peer address is the proxy, so trust the
        # first hop it reports. There is exactly one proxy in front of this app.
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            return forwarded.split(",")[0].strip()
        return request.client.host if request.client else "unknown"

    def _sweep(self, now: float) -> None:
        """Drop buckets nothing has touched for a full window."""
        if now - self._last_sweep < self.window:
            return
        self._last_sweep = now
        stale = [
            k for k, b in self._buckets.items() if not b.hits or now - b.hits[-1] > self.window
        ]
        for k in stale:
            del self._buckets[k]

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        rule = self._rule_for(request.url.path)
        if rule is None:
            return await call_next(request)

        prefix, limit = rule
        now = time.monotonic()
        key = (self._client_key(request), prefix)

        with self._lock:
            self._sweep(now)
            bucket = self._buckets.setdefault(key, _Bucket())
            while bucket.hits and now - bucket.hits[0] >= self.window:
                bucket.hits.popleft()

            if len(bucket.hits) >= limit:
                retry_after = max(1, int(self.window - (now - bucket.hits[0])) + 1)
                return JSONResponse(
                    {"error": "Too many requests. Slow down and try again shortly."},
                    status_code=429,
                    headers={
                        "Retry-After": str(retry_after),
                        "RateLimit-Limit": str(limit),
                        "RateLimit-Remaining": "0",
                        "RateLimit-Reset": str(retry_after),
                    },
                )

            bucket.hits.append(now)
            remaining = limit - len(bucket.hits)

        response = await call_next(request)
        response.headers["RateLimit-Limit"] = str(limit)
        response.headers["RateLimit-Remaining"] = str(remaining)
        return response
