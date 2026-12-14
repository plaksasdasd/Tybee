"""Background loop: support_inbox -> support threads, then Telegram notifications."""
from __future__ import annotations

import asyncio
import logging

from sqlalchemy import select

from app.db import base as db_base
from app.db.models import Cover
from app.support.ingest import process_inbox_batch
from app.support.notify import send_notifications
from panel import support_events

logger = logging.getLogger(__name__)


async def run_once() -> int:
    async with db_base.session_factory() as session:
        notes = await process_inbox_batch(session)
        await session.commit()
        if session.info.get("support_changed"):
            support_events.publish("support")
        slugs = {}
        if notes:
            slugs = dict((await session.execute(select(Cover.id, Cover.slug))).all())
    await send_notifications(notes, slugs)
    return len(notes)


async def run_support_worker(interval: float = 0.25) -> None:
    while True:
        try:
            handled = await run_once()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            logger.exception("support worker iteration failed")
            await asyncio.sleep(1.0)
            continue
        if not handled:
            await asyncio.sleep(interval)
