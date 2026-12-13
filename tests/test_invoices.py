"""Unban invoice creation and reuse (provider-neutral)."""
from __future__ import annotations

import os
import unittest

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.base import Base
from app.db.models import Order, UnbanPayment, User
from app.services.payments.invoices import create_unban_payment


class UnbanInvoiceTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.engine = create_async_engine("sqlite+aiosqlite://")
        self.addAsyncCleanup(self.engine.dispose)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with self.factory() as session:
            session.add(User(id=1001))
            await session.commit()

    async def test_creates_pending_invoice_with_default_fine(self) -> None:
        async with self.factory() as session:
            user = await session.get(User, 1001)
            payment = await create_unban_payment(session, user)
            await session.commit()
            self.assertEqual(payment.user_id, 1001)
            self.assertEqual(payment.status, "pending")
            self.assertGreater(payment.amount, 0)
            self.assertEqual(payment.provider, "")

    async def test_reuses_open_invoice_instead_of_duplicating(self) -> None:
        async with self.factory() as session:
            user = await session.get(User, 1001)
            first = await create_unban_payment(session, user)
            second = await create_unban_payment(session, user)
            await session.commit()
            self.assertEqual(first.id, second.id)
            count = await session.scalar(select(func.count()).select_from(UnbanPayment))
            self.assertEqual(count, 1)

    async def test_new_invoice_after_payment_is_not_reused(self) -> None:
        async with self.factory() as session:
            user = await session.get(User, 1001)
            first = await create_unban_payment(session, user)
            first.status = "paid"
            second = await create_unban_payment(session, user)
            await session.commit()
            self.assertNotEqual(first.id, second.id)
            count = await session.scalar(select(func.count()).select_from(UnbanPayment))
            self.assertEqual(count, 2)

    async def test_invoice_id_never_collides_with_order_ids(self) -> None:
        async with self.factory() as session:
            user = await session.get(User, 1001)
            session.add(Order(id=2_000_000_001, user_id=1001, type="personal"))
            payment = await create_unban_payment(session, user)
            await session.flush()
            self.assertNotEqual(payment.id, 2_000_000_001)
            self.assertIsNone(await session.get(Order, payment.id))


if __name__ == "__main__":
    unittest.main()
