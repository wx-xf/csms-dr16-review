"""Xử lý các sự kiện đến hạn trước khi thay đổi tiền hoặc lịch."""
from datetime import datetime, timezone

from ..db import queries
from ..db.queries.coordination import acquire
from .settlement import limit, settle_session


async def synchronize(db):
    """Resolve overdue events before changing funds or bookings."""
    await acquire(db)
    now = datetime.now(timezone.utc)
    for session in await queries.sessions.list_charging(db):
        account = await queries.users.get_user(db, session.user_id)
        cutoff, _ = await limit(db, session, account)
        if now >= cutoff:
            charger = await queries.chargers.get_charger(db, session.charger_id, for_update=True)
            await settle_session(db, charger, session, cutoff)
    for reserved in await queries.reservations.list_expired_booked(db, now, for_update=True):
        active = await queries.sessions.get_active_by_charger(db, reserved.charger_id)
        if not active or active.reservation_id != reserved.id:
            reserved.status = "no_show"
    await db.flush()
