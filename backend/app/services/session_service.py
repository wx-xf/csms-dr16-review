"""UC04–05. Shared charging limits and atomic settlement."""
from datetime import datetime, timezone

from fastapi import HTTPException

from ..db import queries, transaction
from ..db.queries.coordination import active_for_user
from .settlement import booking, limit, settle_session
from .synchronization import synchronize


async def get_price_per_hour(db, charger):
    return await queries.chargers.get_station_price(db, charger.station_id)


async def start_session(db, charger_id, user):
    await synchronize(db)
    charger = await queries.chargers.get_charger(db, charger_id, for_update=True)
    if not charger:
        raise HTTPException(404, "Không tìm thấy trụ.")
    if await active_for_user(db, user.id):
        raise HTTPException(409, "Bạn đang có phiên sạc khác.")
    if charger.status == "offline":
        raise HTTPException(409, "Trụ đang bảo trì hoặc gặp sự cố.")
    if charger.status != "available":
        raise HTTPException(409, "Trụ đang được người khác sử dụng.")
    now = datetime.now(timezone.utc)
    reserved = await queries.reservations.get_reservation_in_window(db, charger_id, now)
    if reserved and reserved.user_id != user.id:
        raise HTTPException(409, "Trụ đang được giữ cho người khác.")
    if not (user.balance or user.bonus_seconds or (reserved and reserved.deposit_amount)):
        raise HTTPException(402, "Bạn đã hết cả tiền và thời gian thưởng.")
    price = reserved.price_per_hour if reserved else await get_price_per_hour(db, charger)
    async with transaction(db):
        session = await queries.sessions.create_session(
            db, charger_id, now, user_id=user.id, price_per_hour=price,
            reservation_id=reserved.id if reserved else None,
        )
        charger.status = "charging"
    return session


async def stop_session(db, session_id, user):
    await synchronize(db)
    session = await queries.sessions.get_session(db, session_id, for_update=True)
    if not session:
        raise HTTPException(404, "Không tìm thấy phiên.")
    if session.user_id != user.id:
        raise HTTPException(403, "Phiên thuộc tài khoản khác.")
    async with transaction(db):
        if session.status == "charging":
            charger = await queries.chargers.get_charger(db, session.charger_id, for_update=True)
            await settle_session(db, charger, session, datetime.now(timezone.utc))
    return session
