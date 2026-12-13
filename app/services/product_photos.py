"""Product photos across covers.

A Telegram ``file_id`` is valid only for the bot that produced it, so the
photo itself is kept on disk (``<data_dir>/products/<product_id>``) and every
cover gets its own file_id in ``cover_product_photos``.
"""
from __future__ import annotations

from pathlib import Path

from aiogram.types import FSInputFile
from sqlalchemy.ext.asyncio import AsyncSession

from app import repositories as repo
from app.config import get_settings
from app.db.models import Cover, Product


def product_photo_path(product_id: int) -> Path:
    return Path(get_settings().data_dir) / "products" / str(product_id)


async def get_product_photo(
    session: AsyncSession, product: Product, cover: Cover
) -> str | FSInputFile | None:
    """Photo to show for ``product`` in ``cover``: a file_id valid for that
    cover's bot, or a local file to upload (its file_id is then cached by
    ``show_screen(..., product_id=...)``). None when the product has no photo."""
    row = await repo.get_product_photo_row(session, product.id, cover.id)
    if row is not None and row.file_id:
        return row.file_id
    path = product_photo_path(product.id)
    if path.is_file():
        return FSInputFile(path)
    return None
