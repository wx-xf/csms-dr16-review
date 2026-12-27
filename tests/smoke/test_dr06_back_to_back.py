"""DR-06b: hai lịch liên tiếp của cùng tài xế, đến lịch hai vẫn được sạc."""
import asyncio
import sys
import uuid
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import text

from app.core.config import settings
from app.db.session import AsyncSessionLocal
from app.main import app
from app.routers.wallet import sign
from app.services.ticker import run_cycle


async def sql(statement, **params):
    async with AsyncSessionLocal() as db:
        await db.execute(text(statement), params)
        await db.commit()


async def main():
    tag = uuid.uuid4().hex[:8]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        async def call(method, path, headers=None, **body):
            r = await c.request(method, path, headers=headers, json=body or None)
            r.raise_for_status()
            return r.json()

        async def bearer(path, username, password):
            data = await call("POST", path, username=username, password=password)
            return {"Authorization": "Bearer " + data["access_token"]}

        admin = await bearer("/api/auth/login", settings.admin_username, settings.admin_password)
        driver = await bearer("/api/auth/register", "early" + tag, "123456")
        ref = (await call("POST", "/api/wallet/topup", driver, amount=500000))["reference"]
        await call("POST", "/api/wallet/webhook", reference=ref, amount=500000, status="success",
                   signature=sign(f"{ref}:500000:success"))
        station = await call("POST", "/api/admin/stations", admin, address="DR early " + tag,
                             lat=21.03, lon=105.85, price_per_hour=40000)
        charger = await call("POST", f"/api/admin/stations/{station['id']}/chargers", admin, code="DR-6")
        start = datetime.now(timezone.utc) + timedelta(hours=2)
        booking = await call("POST", "/api/reservations", driver, charger_id=charger["id"],
                             start_time=start.isoformat(),
                             end_time=(start + timedelta(hours=1)).isoformat())
        second = await call("POST", "/api/reservations", driver, charger_id=charger["id"],
                            start_time=(start + timedelta(hours=1)).isoformat(),
                            end_time=(start + timedelta(hours=2)).isoformat())
        # Giả lập: đang trong lịch đầu và đã bắt đầu sạc.
        await sql("UPDATE reservations SET start_time = now() - interval '1 minute', "
                  "end_time = now() + interval '59 minute' WHERE id = :id", id=booking["id"])
        session = await call("POST", "/api/sessions/start", driver, charger_id=charger["id"])
        # Giả lập: tới giờ của lịch thứ hai.
        await sql("UPDATE sessions SET start_time = now() - interval '1 hour' WHERE id = :id", id=session["id"])
        await sql("UPDATE reservations SET start_time = now() - interval '1 hour', "
                  "end_time = now() - interval '1 second' WHERE id = :id", id=booking["id"])
        await sql("UPDATE reservations SET start_time = now() - interval '1 second', "
                  "end_time = now() + interval '1 hour' WHERE id = :id", id=second["id"])
        await run_cycle()
        await run_cycle()
        sessions = await call("GET", "/api/sessions/me", driver)
        active = [x for x in sessions if x["status"] == "charging"]
        states = {r["id"]: r["status"] for r in await call("GET", "/api/reservations/me", driver)}
        ok = len(active) == 1 and active[0]["reservation_id"] == second["id"] and states[booking["id"]] == "closed"
        print(f"{'PASS' if ok else 'FAIL'} | hai lịch liên tiếp | phiên đang sạc={len(active)}, lịch 1={states[booking['id']]}, lịch 2={states[second['id']]}")
        if ok:
            done = await call("POST", f"/api/sessions/{active[0]['id']}/stop", driver)
            ok = done["refund_amount"] == 40000 - done["total_amount"]
            print(f"{'PASS' if ok else 'FAIL'} | cọc lịch 2 cấn vào phí | phí={done['total_amount']}, hoàn={done['refund_amount']}")
    sys.exit(0 if ok else 1)


asyncio.run(main())
