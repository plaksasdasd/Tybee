"""Atomic file replacements shared by covers, catalog and attachments."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path


def atomic_write(
    path: str | Path,
    data: bytes,
    *,
    mode: int = 0o644,
    prefix: str | None = None,
    suffix: str = ".part",
) -> None:
    """Write ``data`` to a sibling temp file, then replace ``path`` in one step."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(
        dir=target.parent, prefix=prefix or f".{target.name}.", suffix=suffix
    )
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, target)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
