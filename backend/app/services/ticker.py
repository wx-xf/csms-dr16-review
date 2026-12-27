"""Ticker xử lý lịch và phiên đến hạn.

Chạy trong ``lifespan`` của FastAPI bằng ``asyncio.create_task``; mỗi chu kỳ mở
một ``AsyncSession`` riêng và bọc toàn bộ trong ``transaction(db)``.
"""

import asyncio
import logging
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import settings
from ..db import AsyncSessionLocal, transaction
from .synchronization import synchronize

logger = logging.getLogger(__name__)

async def run_cycle():
    async with AsyncSessionLocal() as db:
        async with transaction(db):
            await synchronize(db)


async def ticker_loop(stop_event: asyncio.Event) -> None:
    logger.info(
        "Background ticker khởi động (chu kỳ %ss)", settings.tick_interval_seconds
    )
    while not stop_event.is_set():
        try:
            await run_cycle()
        except Exception:
            logger.exception("Không thể cập nhật phiên, sẽ thử lại ở chu kỳ tiếp theo")
        try:
            await asyncio.wait_for(
                stop_event.wait(), timeout=settings.tick_interval_seconds
            )
        except asyncio.TimeoutError:
            continue
    logger.info("Background ticker đã dừng")
