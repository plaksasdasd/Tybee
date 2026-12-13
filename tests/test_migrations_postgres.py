"""PostgreSQL-only checks for the schema_migrations data-patch mechanism."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db import base
from app.db.models import MediaCache, SchemaMigration


@unittest.skipUnless(os.getenv("TYBEE_TEST_POSTGRES_URL"), "requires an isolated PostgreSQL database")
class MigrationsPostgresTestCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        url = os.environ["TYBEE_TEST_POSTGRES_URL"]
        schema = f"migrations_test_{uuid4().hex}"
        admin = create_async_engine(url)
        self.addAsyncCleanup(admin.dispose)
        async with admin.begin() as connection:
            await connection.execute(text(f"CREATE SCHEMA {schema}"))

        async def drop_test_schema() -> None:
            async with admin.begin() as connection:
                await connection.execute(text(f"DROP SCHEMA {schema} CASCADE"))

        self.addAsyncCleanup(drop_test_schema)
        self.engine = create_async_engine(url, connect_args={"server_settings": {"search_path": schema}})
        self.addAsyncCleanup(self.engine.dispose)
        self.factory = async_sessionmaker(self.engine, expire_on_commit=False)

    async def _init(self) -> None:
        with patch.multiple(base, engine=self.engine, session_factory=self.factory):
            await base.init_models()

    async def test_data_patches_run_once_and_are_recorded(self) -> None:
        await self._init()
        async with self.factory() as session:
            names = set((await session.scalars(select(SchemaMigration.name))).all())
        self.assertEqual(names, set(base._DATA_PATCHES))

        await self._init()
        async with self.factory() as session:
            count = await session.scalar(select(func.count()).select_from(SchemaMigration))
        self.assertEqual(count, len(base._DATA_PATCHES))

    async def test_removed_marker_reruns_only_that_migration(self) -> None:
        await self._init()
        async with self.factory() as session:
            session.add(MediaCache(key="empty-file-id", file_id=""))
            await session.execute(
                text("DELETE FROM schema_migrations WHERE name = 'media_cache_empty_file_id'")
            )
            await session.commit()

        await self._init()
        async with self.factory() as session:
            self.assertIsNone(await session.get(MediaCache, "empty-file-id"))
            self.assertIsNotNone(await session.get(SchemaMigration, "media_cache_empty_file_id"))

    async def test_failing_data_migration_aborts_with_name(self) -> None:
        with patch.object(
            base, "_DATA_PATCHES", {"boom": ("SELECT * FROM definitely_missing_table",)}
        ):
            with self.assertRaises(RuntimeError) as ctx:
                await self._init()
        self.assertIn("Data migration 'boom' failed", str(ctx.exception))

        # The failed boot rolled back completely (create_all included): a normal
        # boot starts clean and records only the real migrations, never 'boom'.
        await self._init()
        async with self.factory() as session:
            names = set((await session.scalars(select(SchemaMigration.name))).all())
        self.assertEqual(names, set(base._DATA_PATCHES))

    async def test_concurrent_init_runs_data_patches_once(self) -> None:
        import asyncio

        with patch.multiple(base, engine=self.engine, session_factory=self.factory):
            await asyncio.gather(base.init_models(), base.init_models())
        async with self.factory() as session:
            count = await session.scalar(select(func.count()).select_from(SchemaMigration))
        self.assertEqual(count, len(base._DATA_PATCHES))
