"""
Author: Luke Vogel

HTTP security headers and access logging.

Every response gets standard security headers. The web UI gets a strict Content Security
Policy: scripts, styles, and API calls may only come from this server, which blocks injected
scripts even if one slipped into the page. The interactive API docs at /docs load Swagger UI
from a CDN, so they get a slightly wider policy.

The access log records method, path, status, duration, and request ID for every request. It
never records request bodies, so chat messages and passwords stay out of the logs.
"""

import logging
import time

from fastapi import FastAPI, Request

access_logger = logging.getLogger("app.access")

BASE_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}
APP_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
    "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; "
    "frame-ancestors 'none'; form-action 'self'"
)
DOCS_CSP = (
    "default-src 'self'; script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "img-src 'self' data: https://fastapi.tiangolo.com; connect-src 'self'; "
    "frame-ancestors 'none'"
)
DOCS_PATHS = ("/docs", "/redoc")


def register_security(app: FastAPI) -> None:
    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        started = time.perf_counter()
        response = await call_next(request)
        for name, value in BASE_HEADERS.items():
            response.headers.setdefault(name, value)
        path = request.url.path
        response.headers.setdefault(
            "Content-Security-Policy", DOCS_CSP if path.startswith(DOCS_PATHS) else APP_CSP
        )
        if path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        elapsed_ms = (time.perf_counter() - started) * 1000
        response.headers["Server-Timing"] = f"app;dur={elapsed_ms:.1f}"
        access_logger.info(
            "%s %s %s %.1fms request_id=%s",
            request.method,
            path,
            response.status_code,
            elapsed_ms,
            getattr(request.state, "request_id", "-"),
        )
        return response
