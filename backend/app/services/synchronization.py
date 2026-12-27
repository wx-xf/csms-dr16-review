"""Xử lý các sự kiện đến hạn trước khi thay đổi tiền hoặc lịch."""
from datetime import datetime, timezone

from ..db import queries
from ..db.queries.coordination import acquire
from .settlement import limit, settle_session


async def attach_own_booking(db, session, account, now):
    """Đến giờ lịch của chính mình khi đang sạc: gắn lịch vào phiên để cấn cọc."""
    if session.reservation_id is not None:
        return
    booked = await queries.reservations.list_booked_by_charger(db, session.charger_id)
    own = min(
        (r for r in booked
         if r.user_id == session.user_id and session.start_time < r.start_time <= now),
        key=lambda r: r.start_time, default=None,
    )
    # Chỉ gắn nếu phiên còn đủ nguồn chi trả để kéo tới giờ hẹn.
    if own and (await limit(db, session, account))[0] >= own.start_time:
        session.reservation_id = own.id
        await db.flush()


async def continue_own_booking(db, charger, ended, now):
    """Lịch kế tiếp là của chính tài xế: chốt phiên cũ (BRL04) rồi mở phiên mới theo lịch đó."""
    if ended.reason != "handover":
        return
    booked = await queries.reservations.list_booked_by_charger(db, ended.charger_id)
    own = next((r for r in booked if r.user_id == ended.user_id
                and r.start_time == ended.end_time and r.start_time <= now < r.end_time), None)
    if own:
        await queries.sessions.create_session(
            db, ended.charger_id, own.start_time, user_id=ended.user_id,
            price_per_hour=own.price_per_hour, reservation_id=own.id)
        charger.status = "charging"
        await db.flush()


async def synchronize(db):
    """Resolve overdue events before changing funds or bookings."""
    await acquire(db)
    now = datetime.now(timezone.utc)
    for session in await queries.sessions.list_charging(db):
        account = await queries.users.get_user(db, session.user_id)
        await attach_own_booking(db, session, account, now)
        cutoff, _ = await limit(db, session, account)
        if now >= cutoff:
            charger = await queries.chargers.get_charger(db, session.charger_id, for_update=True)
            await settle_session(db, charger, session, cutoff)
            await continue_own_booking(db, charger, session, now)
    for reserved in await queries.reservations.list_expired_booked(db, now, for_update=True):
        active = await queries.sessions.get_active_by_charger(db, reserved.charger_id)
        if not active or active.reservation_id != reserved.id:
            reserved.status = "no_show"
    await db.flush()
