"""Hardening headers shared by every panel response."""
from __future__ import annotations

from fastapi import Request


def _https(request: Request) -> bool:
    forwarded = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return request.url.scheme == "https" or forwarded == "https"


def _csp(request: Request, *, widget: bool) -> str:
    host = request.headers.get("host", "")
    ws_scheme = "wss" if _https(request) else "ws"
    connect = "'self'" + (f" {ws_scheme}://{host}" if host else "")
    # The Telegram widget parses ``data-onauth`` with eval(), so only the pages that
    # embed it get ``unsafe-eval``; the rest of the panel keeps a strict policy.
    script = "'self'" + (" https://telegram.org 'unsafe-eval'" if widget else "")
    return "; ".join(
        (
            "default-src 'self'",
            "base-uri 'self'",
            "object-src 'none'",
            f"script-src {script}",
            "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
            "img-src 'self' data: blob: https:",
            "media-src 'self' blob:",
            "font-src 'self' data: https://fonts.gstatic.com",
            f"connect-src {connect}",
            "frame-src https://oauth.telegram.org https://t.me",
            "form-action 'self'",
            "frame-ancestors 'none'",
        )
    )


def security_headers(request: Request) -> dict[str, str]:
    """Headers applied to every response, including API JSON and static files."""
    path = request.url.path
    headers = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
        "Cross-Origin-Opener-Policy": "same-origin-allow-popups",
        "Content-Security-Policy": _csp(request, widget=path == "/login" or path.startswith("/invite/")),
    }
    if _https(request):
        headers["Strict-Transport-Security"] = "max-age=31536000"
    return headers
