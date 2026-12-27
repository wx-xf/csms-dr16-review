"""DR-06: đến sớm rồi sạc, phiên không được bị ngắt bởi chính lịch của mình."""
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
        session = await call("POST", "/api/sessions/start", driver, charger_id=charger["id"])
        # Giả lập: tài xế đến sớm 5 phút và bây giờ đã tới giờ hẹn.
        await sql("UPDATE sessions SET start_time = now() - interval '5 minute' WHERE id = :id",
                  id=session["id"])
        await sql("UPDATE reservations SET start_time = now() - interval '1 second', "
                  "end_time = now() + interval '1 hour' WHERE id = :id", id=booking["id"])
        await run_cycle()
        now = await call("GET", f"/api/sessions/{session['id']}", driver)
        ok = now["status"] == "charging"
        print(f"{'PASS' if ok else 'FAIL'} | đến giờ hẹn của chính mình | "
              f"phiên={now['status']}, lý do={now.get('reason')}")
        if ok:
            done = await call("POST", f"/api/sessions/{session['id']}/stop", driver)
            res = (await call("GET", "/api/reservations/me", driver))[0]
            ok = res["status"] == "closed" and done["refund_amount"] == 40000 - done["total_amount"]
            print(f"{'PASS' if ok else 'FAIL'} | cọc cấn vào phí | lịch={res['status']}, "
                  f"phí={done['total_amount']}, hoàn={done['refund_amount']}")
        else:
            await sql("UPDATE reservations SET start_time = now() - interval '2 hour', "
                      "end_time = now() - interval '1 hour' WHERE id = :id", id=booking["id"])
            await run_cycle()
            res = (await call("GET", "/api/reservations/me", driver))[0]
            print(f"HỆ QUẢ | nếu không bấm sạc lại: lịch={res['status']}, hoàn={res['refund_amount']}")
    sys.exit(0 if ok else 1)


asyncio.run(main())
