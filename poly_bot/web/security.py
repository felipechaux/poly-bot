"""
Dashboard access control: HTTP Basic auth on every route, rate limits, security headers.

Basic auth sits in the app (not only in Caddy) so the same password protects every way in:
Caddy on the server, the Cloudflare tunnel and `make run` on the Mac. The browser asks once and
re-sends the credentials with every fetch() of the dashboard, so the page's JS needs no changes.

Fails closed: without DASHBOARD_PASSWORD every route except /health and /robots.txt answers 503.
"""

from __future__ import annotations

import base64
import binascii
import secrets
import time
from collections import deque
from typing import Awaitable, Callable

from fastapi import Request
from fastapi.responses import JSONResponse, PlainTextResponse, Response

from poly_bot.observability.logging import get_logger

log = get_logger(__name__)

PUBLIC_PATHS = frozenset({"/health", "/robots.txt"})
SECURITY_HEADERS = {
    "X-Robots-Tag": "noindex, nofollow",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
}


class SlidingWindow:
    """At most `limit` hits per `window` seconds for each key (in memory, one process)."""

    def __init__(self, limit: int, window: float, max_keys: int = 10_000) -> None:
        self.limit = limit
        self.window = window
        self.max_keys = max_keys
        self._hits: dict[str, deque[float]] = {}

    def _prune(self, key: str, now: float) -> deque[float]:
        q = self._hits.setdefault(key, deque())
        while q and now - q[0] >= self.window:
            q.popleft()
        return q

    def retry_after(self, key: str = "", now: float | None = None) -> float:
        """Seconds until `key` may hit again; 0 if it may hit now."""
        now = time.monotonic() if now is None else now
        q = self._prune(key, now)
        return 0.0 if len(q) < self.limit else self.window - (now - q[0])

    def hit(self, key: str = "", now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        if len(self._hits) >= self.max_keys and key not in self._hits:
            self._hits.clear()  # crude bound on memory if many IPs fail
        self._prune(key, now).append(now)


def client_ip(request: Request) -> str:
    """The visitor's IP. Caddy and cloudflared append it to X-Forwarded-For (right-most entry);
    the app's port is only bound to 127.0.0.1, so that header can't be forged from outside."""
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[-1].strip()
    return request.client.host if request.client else "?"


def _parse_basic(header: str | None) -> tuple[str, str] | None:
    if not header or not header.lower().startswith("basic "):
        return None
    try:
        raw = base64.b64decode(header[6:].strip(), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError):
        return None
    user, sep, password = raw.partition(":")
    return (user, password) if sep else None


def basic_auth_middleware(user: str, password: str, failures: SlidingWindow
                          ) -> Callable[[Request, Callable[[Request], Awaitable[Response]]],
                                        Awaitable[Response]]:
    """Every route except PUBLIC_PATHS needs user:password; repeated bad tries per IP get 429."""
    if not password:
        log.warning("web.auth_disabled", reason="DASHBOARD_PASSWORD not set: dashboard locked (503)")

    async def middleware(request: Request,
                         call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        if request.url.path in PUBLIC_PATHS:
            return _secure(await call_next(request))
        if not password:
            return _secure(PlainTextResponse(
                "Dashboard bloqueado: define DASHBOARD_PASSWORD en el .env del servidor.", 503))
        ip = client_ip(request)
        wait = failures.retry_after(ip)
        if wait > 0:
            return _secure(PlainTextResponse("Demasiados intentos. Espera unos minutos.", 429,
                                             headers={"Retry-After": str(int(wait) + 1)}))
        creds = _parse_basic(request.headers.get("authorization"))
        if creds is not None:
            ok_user = secrets.compare_digest(creds[0].encode(), user.encode())
            ok_pass = secrets.compare_digest(creds[1].encode(), password.encode())
            if ok_user and ok_pass:
                return _secure(await call_next(request))
            failures.hit(ip)
            log.warning("web.auth_failed", ip=ip, path=request.url.path)
        return _secure(PlainTextResponse(
            "Autenticación requerida", 401,
            headers={"WWW-Authenticate": 'Basic realm="Invest Bot", charset="UTF-8"'}))

    return middleware


def _secure(resp: Response) -> Response:
    for k, v in SECURITY_HEADERS.items():
        resp.headers.setdefault(k, v)
    return resp


def too_many(retry_after: float, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=429,
                        headers={"Retry-After": str(int(retry_after) + 1)})
