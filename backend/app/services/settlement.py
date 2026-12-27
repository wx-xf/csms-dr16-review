"""Quy tắc giới hạn phiên và quyết toán, dùng chung cho các dịch vụ."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from ..db import queries
from ..db.queries.coordination import active_for_user
from ..db.transaction import after_commit
from .pricing import money
from .session_events import SessionSettled, notify_settlement


async def booking(db, session):
    if session.reservation_id is not None:
        return await queries.reservations.get_reservation(db, session.reservation_id)


async def limit(db, session, account):
    reserved = await booking(db, session)
    funds = account.balance + (reserved.deposit_amount if reserved else 0)
    seconds = account.bonus_seconds + funds * 3600 / session.price_per_hour
    # Bound timestamps to the representable calendar for unusually low rates.
    seconds = min(seconds, (datetime.max.replace(tzinfo=timezone.utc) - session.start_time).days * 86400)
    cutoff = session.start_time + timedelta(seconds=float(seconds))
    # Lịch của chính tài xế không phải bàn giao: phiên chưa gắn lịch sẽ nhận lịch đó.
    booked = await queries.reservations.list_booked_by_charger(db, session.charger_id)
    upcoming = min(
        (r for r in booked
         if r.start_time > session.start_time and r.id != session.reservation_id
         and not (session.reservation_id is None and r.user_id == session.user_id)),
        key=lambda r: r.start_time, default=None,
    )
    if upcoming and upcoming.start_time <= cutoff:
        return upcoming.start_time, "handover"
    return cutoff, "funds"


def usage(session, account, end):
    elapsed = max(0, int((end - session.start_time).total_seconds()))
    used = min(elapsed, account.bonus_seconds)
    paid = elapsed - used
    return used, paid, money(session.price_per_hour * paid / 3600)


async def committed_cost(db, account, now):
    session = await active_for_user(db, account.id)
    if not session:
        return 0
    reserved = await booking(db, session)
    fee = usage(session, account, now)[2]
    return max(0, fee - (reserved.deposit_amount if reserved else 0))


async def settle_session(db, charger, session, ended_at, *, free_of_charge=False):
    if session.status != "charging":
        return
    account = await queries.users.get_user(db, session.user_id, for_update=True)
    reserved = await booking(db, session)
    deposit = reserved.deposit_amount if reserved else Decimal(0)
    cutoff, reason = await limit(db, session, account)
    if ended_at >= cutoff:
        ended_at = cutoff
        free_of_charge = False
    else:
        reason = "fault" if free_of_charge else "manual"
    fee = Decimal(0)
    if not free_of_charge:
        used, paid, fee = usage(session, account, ended_at)
        if reason == "funds":
            fee = account.balance + deposit
        milestones, account.paid_seconds = divmod(account.paid_seconds + paid, 18000)
        session.used_bonus = used
        session.paid_seconds = paid
        session.earned_bonus = milestones * 3600
        account.bonus_seconds += session.earned_bonus - used
    session.processed_at = datetime.now(timezone.utc)
    session.end_time = ended_at
    session.reason = reason
    session.status = "completed"
    session.total_amount = fee
    difference = deposit - fee
    session.refund_amount = max(0, difference)
    if reserved:
        reserved.status = "closed"
        reserved.refund_amount = max(0, difference)
    if difference:
        queries.payments.record(
            db, account, "refund" if difference > 0 else "charge", difference,
            session_id=session.id, reservation_id=session.reservation_id,
        )
    charger.status = "available"
    await db.flush()
    event = SessionSettled(session.id, charger.id, reason, ended_at)
    after_commit(db, lambda: notify_settlement(event))
