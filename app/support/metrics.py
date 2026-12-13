"""Support metrics shared by payroll and the leaderboard.

Both reports must agree on the same facts: outgoing messages, first replies,
paid orders and top-mark reviews. These helpers return per-employee values so
one code path serves a single person and a whole team.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from statistics import median

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Order, SupportReview, SupportThreadMessage


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


async def message_volume(
    session: AsyncSession, staff_ids: list[int], lo: datetime, hi: datetime
) -> dict[int, tuple[int, int]]:
    """staff_id -> (outgoing messages, total body length)."""
    rows = (
        await session.execute(
            select(
                SupportThreadMessage.staff_id,
                func.count(),
                func.coalesce(func.sum(func.length(SupportThreadMessage.body)), 0),
            )
            .where(
                SupportThreadMessage.direction == "staff",
                SupportThreadMessage.kind == "message",
                SupportThreadMessage.staff_id.in_(staff_ids),
                SupportThreadMessage.created_at >= lo,
                SupportThreadMessage.created_at < hi,
            )
            .group_by(SupportThreadMessage.staff_id)
        )
    ).all()
    return {int(staff_id): (int(count or 0), int(chars or 0)) for staff_id, count, chars in rows}


async def first_replies(
    session: AsyncSession, staff_ids: list[int], lo: datetime, hi: datetime
) -> tuple[Counter[int], dict[int, float | None]]:
    """New clients answered first inside the period, and each employee's median first answer."""
    initiated = (
        select(SupportThreadMessage.thread_id)
        .where(SupportThreadMessage.direction == "system", SupportThreadMessage.kind == "initiate")
        .scalar_subquery()
    )
    first_staff_message = (
        select(func.min(SupportThreadMessage.id))
        .where(SupportThreadMessage.direction == "staff", SupportThreadMessage.kind == "message")
        .group_by(SupportThreadMessage.thread_id)
        .scalar_subquery()
    )
    first = (
        await session.execute(
            select(
                SupportThreadMessage.staff_id,
                SupportThreadMessage.thread_id,
                SupportThreadMessage.id,
                SupportThreadMessage.created_at,
            ).where(
                SupportThreadMessage.id.in_(first_staff_message),
                SupportThreadMessage.staff_id.in_(staff_ids),
                SupportThreadMessage.created_at >= lo,
                SupportThreadMessage.created_at < hi,
                # Dialogs started by staff are not new clients.
                ~SupportThreadMessage.thread_id.in_(initiated),
            )
        )
    ).all()
    new_clients = Counter({int(row.staff_id): 0 for row in first})
    for row in first:
        new_clients[int(row.staff_id)] += 1
    if not first:
        return new_clients, {}

    thread_ids = {row.thread_id for row in first}
    client_rows = (
        await session.execute(
            select(
                SupportThreadMessage.thread_id,
                SupportThreadMessage.id,
                SupportThreadMessage.created_at,
            ).where(
                SupportThreadMessage.thread_id.in_(thread_ids),
                SupportThreadMessage.direction == "client",
            )
        )
    ).all()
    first_by_thread = {row.thread_id: row.id for row in first}
    last_client: dict[int, tuple[int, datetime]] = {}
    for thread_id, message_id, created_at in client_rows:
        if message_id >= first_by_thread[thread_id]:
            continue
        known = last_client.get(thread_id)
        if known is None or message_id > known[0]:
            last_client[thread_id] = (message_id, created_at)

    waits: dict[int, list[float]] = defaultdict(list)
    for row in first:
        known = last_client.get(row.thread_id)
        if known is None or row.created_at is None:
            continue
        waits[int(row.staff_id)].append(max(0.0, (_utc(row.created_at) - _utc(known[1])).total_seconds()))
    return new_clients, {staff_id: median(values) for staff_id, values in waits.items()}


async def paid_orders(
    session: AsyncSession, staff_ids: list[int], lo: datetime, hi: datetime
) -> dict[int, tuple[int, int]]:
    """staff_id -> (paid orders, amount in kopecks) without refunded orders."""
    rows = (
        await session.execute(
            select(Order.paid_staff_id, func.count(), func.coalesce(func.sum(Order.paid_amount), 0))
            .where(
                Order.paid_staff_id.in_(staff_ids),
                Order.paid_at.is_not(None),
                Order.paid_at >= lo,
                Order.paid_at < hi,
                Order.paid_amount.is_not(None),
                Order.refunded_at.is_(None),
            )
            .group_by(Order.paid_staff_id)
        )
    ).all()
    return {int(staff_id): (int(count or 0), int(rubles or 0) * 100) for staff_id, count, rubles in rows}


async def top_reviews(
    session: AsyncSession, staff_ids: list[int], lo: datetime, hi: datetime
) -> Counter[int]:
    rows = (
        await session.execute(
            select(SupportReview.staff_id, func.count())
            .where(
                SupportReview.staff_id.in_(staff_ids),
                SupportReview.confirmed.is_(True),
                SupportReview.rating >= 5,
                SupportReview.created_at >= lo,
                SupportReview.created_at < hi,
            )
            .group_by(SupportReview.staff_id)
        )
    ).all()
    return Counter({int(staff_id): int(count or 0) for staff_id, count in rows})
