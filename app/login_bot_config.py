"""Shared, local configuration for the staff login bot."""
from __future__ import annotations

import json
from pathlib import Path

from app.config import get_settings
from app.storage import atomic_write


def token() -> str:
    path = Path(get_settings().data_dir) / "login_bot.json"
    try:
        return str(json.loads(path.read_text(encoding="utf-8"))["token"])
    except FileNotFoundError:
        return get_settings().web_login_bot_token


def save(value: str) -> None:
    directory = Path(get_settings().data_dir)
    atomic_write(
        directory / "login_bot.json",
        json.dumps({"token": value}).encode("utf-8"),
        mode=0o600,
        prefix=".login-bot-",
        suffix=".tmp",
    )
