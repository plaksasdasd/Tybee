"""Small response helpers shared by panel routes."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import HTTPException


def iso(value: datetime | None) -> str | None:
    """ISO timestamp; SQLite can return naive values, the app stores UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def http_error(exc: Exception) -> HTTPException:
    """Convert a service error with ``status`` into an HTTP answer."""
    return HTTPException(getattr(exc, "status", 500), str(exc))
