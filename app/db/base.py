from __future__ import annotations

import asyncio
import logging

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.config import get_settings

logger = logging.getLogger(__name__)


class Base(DeclarativeBase):
    pass


_settings = get_settings()
engine = create_async_engine(
    _settings.database_url, pool_pre_ping=True, pool_size=20, max_overflow=30
)
session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

# Lightweight, idempotent schema upgrades for databases created before these
# columns existed (the project ships no migration tool; create_all only adds
# whole tables, never new columns). DDL must stay additive/repeatable and runs
# on every boot; one-off data fixes belong to _DATA_PATCHES and run at most once.
_SCHEMA_PATCHES = (
    # The unban-invoice store outlived its "robokassa_" name and now serves every
    # provider. On databases that still have the old table, drop the empty shell
    # create_all just made for the renamed model and swap names; fresh or
    # already-migrated databases skip this.
    "DO $$\n"
    "BEGIN\n"
    "  IF EXISTS (SELECT 1 FROM information_schema.tables WHERE table_name = 'robokassa_payments') THEN\n"
    "    DROP TABLE IF EXISTS unban_payments;\n"
    "    ALTER TABLE unban_payments RENAME TO unban_payments;\n"
    "    ALTER TABLE unban_payments ALTER COLUMN provider SET DEFAULT '';\n"
    "    DROP INDEX IF EXISTS ix_robokassa_payments_external_id;\n"
    "  END IF;\n"
    "END $$",
    "ALTER TABLE orders ALTER COLUMN id TYPE BIGINT",
    "ALTER TABLE orders ALTER COLUMN id DROP DEFAULT",
    "ALTER TABLE users ALTER COLUMN current_order_id TYPE BIGINT",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_banned BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS source VARCHAR(16) NOT NULL DEFAULT 'telegram'",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS avito_user_id BIGINT",
    "ALTER TABLE users DROP COLUMN IF EXISTS is_admin",
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS description TEXT",
    "CREATE INDEX IF NOT EXISTS ix_users_username_lower ON users (lower(username))",
    # Multi-cover support (tables themselves come from create_all).
    "ALTER TABLE covers ADD COLUMN IF NOT EXISTS archived BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS cover_id INTEGER REFERENCES covers(id)",
    "CREATE INDEX IF NOT EXISTS ix_orders_cover_id ON orders (cover_id)",
    "ALTER TABLE support_outbox ADD COLUMN IF NOT EXISTS cover_id INTEGER",
    "ALTER TABLE support_inbox ADD COLUMN IF NOT EXISTS cover_id INTEGER",
    "ALTER TABLE unban_payments ADD COLUMN IF NOT EXISTS cover_id INTEGER",
    "ALTER TABLE staff ADD COLUMN IF NOT EXISTS position VARCHAR(128)",
    "ALTER TABLE staff ADD COLUMN IF NOT EXISTS created_by BIGINT",
    "ALTER TABLE staff ADD COLUMN IF NOT EXISTS on_shift BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE staff ADD COLUMN IF NOT EXISTS last_assigned_at TIMESTAMPTZ",
    # Stage 4 (finance). Tables come from create_all.
    "ALTER TABLE payroll_accruals DROP CONSTRAINT IF EXISTS uq_payroll_accruals_staff_period",
    "ALTER TABLE payroll_accruals ADD COLUMN IF NOT EXISTS cycle INTEGER NOT NULL DEFAULT 1",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_payroll_accruals_staff_period_cycle "
    "ON payroll_accruals(staff_id, period, cycle)",
    "ALTER TABLE staff ADD COLUMN IF NOT EXISTS payout_requisites TEXT",
    "ALTER TABLE staff ADD COLUMN IF NOT EXISTS base_salary_kop INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS paid_at TIMESTAMPTZ",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS paid_amount INTEGER",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS paid_staff_id BIGINT",
    "CREATE INDEX IF NOT EXISTS ix_orders_paid_at ON orders (paid_at)",
    # ТЗ-2 block A: support attachments (the table comes from create_all).
    "ALTER TABLE support_outbox ADD COLUMN IF NOT EXISTS attachment_id BIGINT",
    "ALTER TABLE support_attachments ADD COLUMN IF NOT EXISTS ephemeral BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE support_attachments ADD COLUMN IF NOT EXISTS remote_provider VARCHAR(24)",
    "ALTER TABLE support_attachments ADD COLUMN IF NOT EXISTS remote_id TEXT",
    "ALTER TABLE support_attachments ADD COLUMN IF NOT EXISTS remote_cover_id INTEGER",
    "ALTER TABLE support_attachments ADD COLUMN IF NOT EXISTS remote_profile_id INTEGER",
    # ТЗ-2 block B: refunds and /ping.
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS refunded_at TIMESTAMPTZ",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS refund_amount INTEGER",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS last_ping_at TIMESTAMPTZ",
    "CREATE INDEX IF NOT EXISTS ix_orders_refunded_at ON orders (refunded_at)",
    # ТЗ-2 block C: Avito profiles (avito_profiles / avito_chats come from create_all).
    "ALTER TABLE support_inbox ADD COLUMN IF NOT EXISTS avito_chat_ref BIGINT REFERENCES avito_chats(id)",
    "ALTER TABLE support_outbox ADD COLUMN IF NOT EXISTS avito_chat_ref BIGINT REFERENCES avito_chats(id)",
    "ALTER TABLE support_threads ADD COLUMN IF NOT EXISTS last_avito_chat_ref BIGINT REFERENCES avito_chats(id)",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS avito_profile_id INTEGER REFERENCES avito_profiles(id)",
    # Support workspace: additive, repeatable upgrades; no history is removed.
    "ALTER TABLE support_threads ADD COLUMN IF NOT EXISTS needs_reply BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE support_threads ADD COLUMN IF NOT EXISTS waiting_since TIMESTAMPTZ",
    "ALTER TABLE support_threads ADD COLUMN IF NOT EXISTS read_through_id BIGINT",
    "ALTER TABLE support_threads ADD COLUMN IF NOT EXISTS handoff_note TEXT",
    "ALTER TABLE support_threads ADD COLUMN IF NOT EXISTS next_step TEXT",
    "ALTER TABLE support_threads ADD COLUMN IF NOT EXISTS due_at TIMESTAMPTZ",
    "ALTER TABLE support_thread_messages ADD COLUMN IF NOT EXISTS request_key VARCHAR(100)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ix_support_message_request_key ON support_thread_messages(request_key)",
    "ALTER TABLE support_outbox ADD COLUMN IF NOT EXISTS attachment_sent BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE support_outbox ADD COLUMN IF NOT EXISTS body_sent BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE support_outbox ADD COLUMN IF NOT EXISTS delivery_uncertain BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE support_outbox ADD COLUMN IF NOT EXISTS next_attempt_at TIMESTAMPTZ",
    "CREATE INDEX IF NOT EXISTS ix_support_waiting ON support_threads(needs_reply, waiting_since, id)",
    # Shift presence (staff_shifts comes from create_all).
    "ALTER TABLE staff ADD COLUMN IF NOT EXISTS last_seen_at TIMESTAMPTZ",
    "ALTER TABLE staff ADD COLUMN IF NOT EXISTS last_active_at TIMESTAMPTZ",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_staff_open_shift ON staff_shifts(staff_id) WHERE ended_at IS NULL",
    "ALTER TABLE support_threads ADD COLUMN IF NOT EXISTS tag VARCHAR(24)",
    "ALTER TABLE support_threads ADD COLUMN IF NOT EXISTS transfer_requested_by BIGINT",
    "ALTER TABLE support_threads ADD COLUMN IF NOT EXISTS transfer_requested_at TIMESTAMPTZ",
    # Multi-provider payments.
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS payment_provider VARCHAR(24)",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS external_payment_id VARCHAR(128)",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS payment_url TEXT",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS payment_url_created_at TIMESTAMPTZ",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS payment_approved_by BIGINT",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS payment_proof_attachment_id BIGINT",
    "CREATE INDEX IF NOT EXISTS ix_orders_external_payment_id ON orders (external_payment_id)",
    "ALTER TABLE unban_payments ADD COLUMN IF NOT EXISTS provider VARCHAR(24) NOT NULL DEFAULT ''",
    "ALTER TABLE unban_payments ADD COLUMN IF NOT EXISTS external_id VARCHAR(128)",
    "ALTER TABLE unban_payments ADD COLUMN IF NOT EXISTS payment_url TEXT",
    "ALTER TABLE unban_payments ADD COLUMN IF NOT EXISTS payment_url_created_at TIMESTAMPTZ",
    "ALTER TABLE unban_payments ADD COLUMN IF NOT EXISTS approved_by BIGINT",
    "ALTER TABLE unban_payments ADD COLUMN IF NOT EXISTS proof_attachment_id BIGINT",
    "CREATE INDEX IF NOT EXISTS ix_unban_payments_external_id ON unban_payments (external_id)",
    "ALTER TABLE tybee_pay_links ADD COLUMN IF NOT EXISTS attempt INTEGER NOT NULL DEFAULT 1",
    "ALTER TABLE tybee_pay_links ADD COLUMN IF NOT EXISTS check_failures INTEGER NOT NULL DEFAULT 0",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_tybee_pay_order_attempt ON tybee_pay_links (order_id, attempt)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_tybee_pay_unban_attempt ON tybee_pay_links (unban_payment_id, attempt)",
    "ALTER TABLE tybee_pay_links DROP CONSTRAINT IF EXISTS tybee_pay_links_order_id_key",
    "ALTER TABLE tybee_pay_links DROP CONSTRAINT IF EXISTS tybee_pay_links_unban_payment_id_key",
)

# One-off data fixes, each applied at most once and recorded in schema_migrations.
# Keep statements idempotent anyway: existing databases re-run them once on the
# first boot after this mechanism ships.
_DATA_PATCHES: dict[str, tuple[str, ...]] = {
    # An older bug stored empty file_ids — they make Telegram reject sends
    # with MEDIA_EMPTY; wipe them so banners re-upload from disk.
    "media_cache_empty_file_id": (
        "DELETE FROM media_cache WHERE file_id = ''",
    ),
    # Approximate backfill for orders paid before paid_at existed.
    "orders_paid_at_backfill": (
        "UPDATE orders SET paid_at = updated_at, paid_amount = price "
        "WHERE paid_at IS NULL AND status IN ('approved','accepted','bought','shipping_to_ru',"
        "'customs','shipping_in_ru','awaiting_pickup','received')",
    ),
    # Recover open unanswered work once; read_through_id marks migrated records.
    "threads_needs_reply_recovery": (
        "UPDATE support_threads SET needs_reply = TRUE, waiting_since = COALESCE(last_client_message_at, created_at) WHERE read_through_id IS NULL AND status = 'open' AND (unread > 0 OR EXISTS (SELECT 1 FROM support_thread_messages c WHERE c.thread_id = support_threads.id AND c.direction = 'client' AND NOT EXISTS (SELECT 1 FROM support_thread_messages r JOIN support_outbox o ON o.id = r.outbox_id WHERE r.thread_id = c.thread_id AND r.direction = 'staff' AND r.id > c.id AND o.processed_at IS NOT NULL AND o.last_error IS NULL)))",
        "UPDATE support_threads SET read_through_id = 0 WHERE read_through_id IS NULL",
    ),
    # Close older duplicate open shifts before enforcing the one-open-shift invariant.
    "staff_shifts_dedup": (
        "UPDATE staff_shifts SET ended_at = CURRENT_TIMESTAMP, end_reason = 'deactivated' "
        "WHERE ended_at IS NULL AND id NOT IN (SELECT MAX(id) FROM staff_shifts WHERE ended_at IS NULL GROUP BY staff_id)",
    ),
    "payment_messages_direction": (
        "UPDATE support_thread_messages SET direction = 'system' WHERE kind IN ('payment_success', 'payment_after_cancel') AND direction = 'client'",
    ),
    # The Robokassa provider was removed entirely: its settings table goes away
    # and historical records move to the manual payment method (they stay
    # readable in the panel; nothing new depends on them).
    "drop_robokassa_settings": (
        "DROP TABLE IF EXISTS robokassa_settings",
    ),
    "remap_robokassa_providers": (
        "UPDATE unban_payments SET provider = 'manual' WHERE provider = 'robokassa'",
        "UPDATE orders SET payment_provider = 'manual' WHERE payment_provider = 'robokassa'",
        "UPDATE payment_references SET provider = 'manual' "
        "WHERE provider = 'robokassa' "
        "AND external_id NOT IN (SELECT external_id FROM payment_references WHERE provider = 'manual')",
    ),
}

AVITO_ID_BASE = 10 ** 12


_RETRYABLE_CONNECT_ERRORS = (
    OperationalError,
    OSError,
    ConnectionError,
    asyncio.TimeoutError,
)


async def _execute_schema_patches(conn) -> None:
    for index, statement in enumerate(_SCHEMA_PATCHES):
        try:
            await conn.execute(text(statement))
        except SQLAlchemyError as exc:
            raise RuntimeError(
                f"Schema patch #{index} failed: {statement[:120]}"
            ) from exc


async def _apply_data_patches(conn) -> None:
    from sqlalchemy import insert, select

    from app.db.models import SchemaMigration

    applied = set(
        (await conn.execute(select(SchemaMigration.name))).scalars().all()
    )
    for name, statements in _DATA_PATCHES.items():
        if name in applied:
            continue
        try:
            for sql in statements:
                await conn.execute(text(sql))
            await conn.execute(insert(SchemaMigration).values(name=name))
        except SQLAlchemyError as exc:
            raise RuntimeError(
                f"Data migration '{name}' failed: {statements[0][:120]}"
            ) from exc


async def init_models() -> None:
    # Import models so they are registered on Base.metadata before create_all.
    from app.db import models  # noqa: F401

    for attempt in range(10):
        try:
            async with engine.begin() as conn:
                await conn.execute(text("SELECT pg_advisory_xact_lock(1511244814)"))
                await conn.run_sync(Base.metadata.create_all)
                await _execute_schema_patches(conn)
                await _apply_data_patches(conn)
            await migrate_to_covers()
            await migrate_payment_settings()
            return
        except _RETRYABLE_CONNECT_ERRORS:
            if attempt == 9:
                raise
            logger.warning("DB not ready (attempt %d/10), retrying in 2s...", attempt + 1)
            await asyncio.sleep(2)


async def migrate_to_covers(factory=None) -> None:
    """Idempotent data migration to the multi-cover schema.

    Creates the ``default`` cover and moves the single-bot state of Telegram
    clients, orders, outbox and the banner cache onto it. Safe to run on every
    start: nothing is duplicated or overwritten when it is already done.
    """
    from sqlalchemy import select, update

    from app.db.models import (
        Cover,
        CoverMediaCache,
        MediaCache,
        Order,
        SupportOutbox,
        User,
        UserCover,
    )

    factory = factory or session_factory
    settings = get_settings()
    async with factory() as session:
        default = await session.scalar(select(Cover).where(Cover.slug == "default"))
        if default is None:
            default = Cover(
                slug="default", path=f"{settings.covers_root.rstrip('/')}/default", enabled=True
            )
            session.add(default)
            await session.flush()
        cover_id = default.id

        # 2. Telegram clients without a per-cover state get one on "default".
        missing = (
            select(
                User.id,
                User.state,
                User.screen_message_id,
                User.current_order_id,
            )
            .where(
                User.source == "telegram",
                ~select(UserCover.user_id)
                .where(UserCover.user_id == User.id, UserCover.cover_id == cover_id)
                .exists(),
            )
        )
        rows = (await session.execute(missing)).all()
        for user_id, state, screen_id, order_id in rows:
            session.add(
                UserCover(
                    user_id=user_id,
                    cover_id=cover_id,
                    state=state,
                    screen_message_id=screen_id,
                    current_order_id=order_id,
                )
            )

        # 3. Orders without a cover belong to the default one.
        await session.execute(
            update(Order).where(Order.cover_id.is_(None)).values(cover_id=cover_id)
        )
        # Not-yet-delivered outbox events of the single-bot era.
        await session.execute(
            update(SupportOutbox)
            .where(SupportOutbox.cover_id.is_(None), SupportOutbox.processed_at.is_(None))
            .values(cover_id=cover_id)
        )

        # 5. Banner file_id cache -> default cover (empty fingerprint = re-upload once).
        have = set(
            await session.scalars(
                select(CoverMediaCache.key).where(CoverMediaCache.cover_id == cover_id)
            )
        )
        for old in await session.scalars(select(MediaCache)):
            if old.key not in have and old.file_id:
                session.add(
                    CoverMediaCache(
                        cover_id=cover_id, key=old.key, file_id=old.file_id, fingerprint=""
                    )
                )
        await session.commit()


async def migrate_payment_settings(factory=None) -> None:
    """Idempotent: make sure the single payment-settings row exists."""
    from app.db.models import PaymentSettings

    factory = factory or session_factory
    async with factory() as session:
        if await session.get(PaymentSettings, 1) is not None:
            return
        session.add(PaymentSettings(id=1, active_provider="manual"))
        try:
            await session.commit()
        except IntegrityError:
            await session.rollback()
