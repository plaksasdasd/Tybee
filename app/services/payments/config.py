from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import PaymentProviderConfig, PaymentSettings
from app.services.payments.base import (
    PROVIDER_NAMES,
    PaymentConfigError,
    ProviderRuntimeConfig,
)
from app.services.secret_box import (
    SecretBoxError,
    decrypt_secret,
    encrypt_secret,
    key_configured,
)

logger = logging.getLogger(__name__)


async def get_active_provider_name(session: AsyncSession) -> str:
    """Return the active payment provider name, defaulting to manual review."""
    row = await session.get(PaymentSettings, 1)
    if row is None or not row.active_provider:
        return "manual"
    return row.active_provider


async def load_provider_config(session: AsyncSession, provider: str) -> ProviderRuntimeConfig:
    """Load provider runtime configuration."""
    if provider not in PROVIDER_NAMES:
        raise PaymentConfigError(f"Unknown payment provider: {provider}")

    row = await session.get(PaymentProviderConfig, provider)
    if row is not None:
        public = dict(row.public_config or {})
        secrets: dict[str, str] = {}
        enabled = bool(row.enabled)
        if row.secrets_enc:
            try:
                parsed = json.loads(decrypt_secret(row.secrets_enc))
                if not isinstance(parsed, dict):
                    raise ValueError("Decrypted payment secrets must be a JSON object")
                secrets = {str(k): str(v) for k, v in parsed.items() if v is not None}
            except (SecretBoxError, ValueError, TypeError) as exc:
                logger.warning("Could not decrypt payment config for %s: %s", provider, exc)
                secrets = {}
                enabled = False
        return ProviderRuntimeConfig(
            provider=provider,
            enabled=enabled,
            public=public,
            secrets=secrets,
            updated_at=row.updated_at,
        )

    return ProviderRuntimeConfig(
        provider=provider,
        enabled=False,
        public={},
        secrets={},
        updated_at=None,
    )


async def save_provider_config(
    session: AsyncSession,
    provider: str,
    *,
    public_config: dict[str, Any],
    secrets_update: dict[str, str],
    actor_id: int | None,
) -> PaymentProviderConfig:
    """Validate, encrypt, and persist provider configuration in the current transaction."""
    if provider not in PROVIDER_NAMES:
        raise PaymentConfigError(f"Unknown payment provider: {provider}")

    from app.services.payments.providers import get_provider

    adapter = get_provider(provider)
    if adapter.secret_fields and not key_configured():
        raise PaymentConfigError("encryption_not_configured")

    try:
        clean_public = adapter.validate_public_config(public_config)
    except PaymentConfigError:
        raise
    except ValueError as exc:
        raise PaymentConfigError(str(exc)) from exc

    row = await session.get(PaymentProviderConfig, provider, with_for_update=True)
    if row is None:
        row = PaymentProviderConfig(provider=provider)
        session.add(row)

    incoming_secrets: dict[str, str] = {}
    for field in adapter.secret_fields:
        raw_val = secrets_update.get(field)
        incoming_secrets[field] = raw_val.strip() if isinstance(raw_val, str) else ""
    if (
        provider == "tybee_pay" and incoming_secrets["api_key"]
        and not adapter.is_configured(clean_public, incoming_secrets)
    ):
        raise PaymentConfigError("Укажите корректный API-ключ Tybee Pay")

    needs_existing = any(not incoming_secrets[field] for field in adapter.secret_fields)
    existing_secrets: dict[str, str] = {}
    if (needs_existing or provider == "tybee_pay") and row.secrets_enc:
        try:
            parsed = json.loads(decrypt_secret(row.secrets_enc))
        except (SecretBoxError, ValueError):
            if needs_existing:
                raise
            parsed = None
        if isinstance(parsed, dict):
            existing_secrets = {str(k): str(v) for k, v in parsed.items() if v is not None}

    merged_secrets = {
        field: incoming_secrets[field] or existing_secrets.get(field, "")
        for field in adapter.secret_fields
    }

    now = datetime.now(timezone.utc)
    if provider == "tybee_pay":
        old_key = existing_secrets.get("api_key")
        if old_key and old_key != merged_secrets["api_key"]:
            merged_secrets["previous_api_key"] = old_key
            merged_secrets["previous_api_key_until"] = str(int((now + timedelta(days=1)).timestamp()))
        elif existing_secrets.get("previous_api_key_until", "").isdigit():
            expires = existing_secrets["previous_api_key_until"]
            if int(expires) > now.timestamp() and existing_secrets.get("previous_api_key"):
                merged_secrets["previous_api_key"] = existing_secrets["previous_api_key"]
                merged_secrets["previous_api_key_until"] = expires
    row.public_config = clean_public
    row.secrets_enc = encrypt_secret(json.dumps(merged_secrets)) if adapter.secret_fields else ""
    row.enabled = adapter.is_configured(clean_public, merged_secrets)
    row.updated_by = actor_id
    row.updated_at = now

    await session.flush()
    return row


async def set_active_provider(
    session: AsyncSession,
    provider: str,
    *,
    actor_id: int | None,
) -> PaymentSettings:
    """Switch the active payment provider after verifying it is fully configured."""
    if provider not in PROVIDER_NAMES:
        raise PaymentConfigError(f"Unknown payment provider: {provider}")

    from app.services.payments.providers import get_provider

    adapter = get_provider(provider)
    cfg = await load_provider_config(session, provider)
    if not adapter.is_configured(cfg.public, cfg.secrets):
        raise PaymentConfigError(f"Провайдер {provider} не настроен")

    settings_row = await session.get(PaymentSettings, 1, with_for_update=True)
    if settings_row is None:
        settings_row = PaymentSettings(id=1)
        session.add(settings_row)
    settings_row.active_provider = provider
    settings_row.updated_by = actor_id
    settings_row.updated_at = datetime.now(timezone.utc)
    await session.flush()
    return settings_row
