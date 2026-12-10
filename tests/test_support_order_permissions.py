from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "site" / "backend"))

from app.db.base import Base
from app.db.models import Order, Staff, StaffRole, SupportOutbox, SupportThread, User
from panel.permissions import ROLE_PERMS, Perm
from panel.routes.support import StatusBody, order_ping, order_status


class SupportOrderPermissionsTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        engine = create_async_engine("sqlite+aiosqlite:///:memory:")
        self.addAsyncCleanup(engine.dispose)
        self.factory = async_sessionmaker(engine, expire_on_commit=False)
        self.staff = Staff(telegram_id=101, display_name="Support", role=StaffRole.CLIENT_MANAGER_1.value)
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
        async with self.factory() as session:
            session.add_all([
                User(id=201),
                SupportThread(user_id=201, assigned_to=102),
                Order(id=301, user_id=201, type="personal", status="approved"),
            ])
            await session.commit()

    async def test_order_changes_require_thread_visibility(self) -> None:
        support_only = {StaffRole.CLIENT_MANAGER_1: frozenset({Perm.SUPPORT_CHAT})}
        async with self.factory() as session:
            with patch.dict(ROLE_PERMS, support_only):
                with self.assertRaises(HTTPException) as ping:
                    await order_ping(301, me=self.staff, session=session)
                self.assertEqual(ping.exception.status_code, 403)
                with self.assertRaises(HTTPException) as status:
                    await order_status(301, StatusBody(status="bought"), me=self.staff, session=session)
                self.assertEqual(status.exception.status_code, 403)

            order = await session.get(Order, 301)
            self.assertIsNone(order.last_ping_at)
            self.assertEqual(order.status, "approved")
            self.assertIsNone(await session.scalar(select(SupportOutbox.id)))

    async def test_visible_thread_allows_order_actions_by_another_staff_member(self) -> None:
        async with self.factory() as session:
            self.assertTrue((await order_ping(301, me=self.staff, session=session))["ok"])
            self.assertTrue((await order_status(
                301, StatusBody(status="bought"), me=self.staff, session=session,
            ))["ok"])
            order = await session.get(Order, 301)
            self.assertIsNotNone(order.last_ping_at)
            self.assertEqual(order.status, "bought")
            self.assertCountEqual(
                list(await session.scalars(select(SupportOutbox.kind))), ["ping", "status:bought"],
            )
