"""Guards for the boot-time schema patch mechanism (no database needed)."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from sqlalchemy.exc import OperationalError, ProgrammingError

from app.db import base


class SchemaPatchGuardsTestCase(unittest.TestCase):
    def test_schema_patches_contain_no_oneoff_dml(self) -> None:
        for statement in base._SCHEMA_PATCHES:
            head = statement.lstrip().split(None, 1)[0].upper()
            self.assertNotIn(head, {"UPDATE", "DELETE", "INSERT", "TRUNCATE"}, statement[:80])

    def test_data_patches_cover_expected_migrations(self) -> None:
        self.assertEqual(
            set(base._DATA_PATCHES),
            {
                "media_cache_empty_file_id",
                "orders_paid_at_backfill",
                "threads_needs_reply_recovery",
                "staff_shifts_dedup",
                "payment_messages_direction",
                "drop_robokassa_settings",
                "remap_robokassa_providers",
            },
        )

    def test_data_patch_names_fit_marker_column(self) -> None:
        for name in base._DATA_PATCHES:
            self.assertLessEqual(len(name), 100)


class _FakeConnection:
    """Minimal async connection double: run_sync no-op, execute counted/failing."""

    def __init__(self, fail_execute_index: int | None = None):
        self.fail_execute_index = fail_execute_index
        self.execute_calls = 0

    async def execute(self, clause, *args, **kwargs):
        index = self.execute_calls
        self.execute_calls += 1
        if index == self.fail_execute_index:
            raise ProgrammingError("SELECT 1", {}, Exception("boom"))
        result = MagicMock()
        result.scalars.return_value.all.return_value = []
        return result

    async def run_sync(self, fn):
        return None


class _FakeBegin:
    def __init__(self, conn):
        self.conn = conn

    async def __aenter__(self):
        return self.conn

    async def __aexit__(self, *exc):
        return False


class InitModelsFailureModeTestCase(unittest.IsolatedAsyncioTestCase):
    async def test_retries_only_connection_errors(self) -> None:
        engine = MagicMock()
        engine.begin.side_effect = OperationalError("SELECT 1", {}, ConnectionRefusedError())
        sleeps: list[float] = []
        with (
            patch.multiple(base, engine=engine),
            patch("asyncio.sleep", side_effect=lambda s: sleeps.append(s)),
        ):
            with self.assertRaises(OperationalError):
                await base.init_models()
        self.assertEqual(len(sleeps), 9)

    async def test_schema_patch_error_aborts_without_retry(self) -> None:
        # execute call 0 is the advisory lock; call 1 is the first schema patch.
        conn = _FakeConnection(fail_execute_index=1)
        engine = MagicMock()
        engine.begin.return_value = _FakeBegin(conn)
        sleeps: list[float] = []
        with (
            patch.multiple(base, engine=engine),
            patch("asyncio.sleep", side_effect=lambda s: sleeps.append(s)),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                await base.init_models()
        self.assertIn("Schema patch #0 failed", str(ctx.exception))
        self.assertEqual(engine.begin.call_count, 1)
        self.assertEqual(sleeps, [])

    async def test_data_patch_error_aborts_with_migration_name(self) -> None:
        fail_index = 1 + len(base._SCHEMA_PATCHES) + 1  # advisory, schema, marker select
        conn = _FakeConnection(fail_execute_index=fail_index)
        engine = MagicMock()
        engine.begin.return_value = _FakeBegin(conn)
        with (
            patch.multiple(base, engine=engine),
            patch("asyncio.sleep"),
            patch.object(base, "_DATA_PATCHES", {"boom": ("SELECT * FROM definitely_missing_table",)}),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                await base.init_models()
        self.assertIn("Data migration 'boom' failed", str(ctx.exception))
