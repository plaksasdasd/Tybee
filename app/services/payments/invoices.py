"""Unban-fine invoices: creation and reuse, provider-neutral.

Every payment provider settles unban payments through the same ``unban_payments``
row, so nothing here depends on a specific provider."""
from __future__ import annotations

import secrets

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import Order, UnbanPayment, User


async def create_unban_payment(
    session: AsyncSession, user: User, *, cover_id: int | None = None, amount: int | None = None
) -> UnbanPayment:
    """Reuse the client's open unban invoice or create a new pending one."""
    await session.scalar(select(User).where(User.id == user.id).with_for_update())
    existing = await session.scalar(
        select(UnbanPayment)
        .where(
            UnbanPayment.user_id == user.id,
            UnbanPayment.status.in_(("pending", "review")),
        )
        .order_by(UnbanPayment.id.desc())
        .limit(1)
    )
    if existing is not None:
        if cover_id is not None:
            existing.cover_id = cover_id
        return existing
    while True:
        invoice_id = secrets.randbelow(100_000_000) + 2_000_000_001
        if await session.get(UnbanPayment, invoice_id) is not None:
            continue
        if await session.get(Order, invoice_id) is None:
            break
    payment = UnbanPayment(
        id=invoice_id,
        user_id=user.id,
        amount=amount if amount is not None else get_settings().unban_fine_rub,
        cover_id=cover_id,
    )
    session.add(payment)
    await session.flush()
    return payment
