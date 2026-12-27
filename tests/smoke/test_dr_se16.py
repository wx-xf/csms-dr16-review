"""DR SE_16: Before/After cho 3 lỗi. Chạy trong container backend; mã thoát 1 nếu còn lỗi.
Script tạo tài khoản, lịch thử riêng và chỉ sửa lịch do chính nó tạo."""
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

results = []


def check(name, ok, detail):
    results.append(ok)
    print(f"{'PASS' if ok else 'FAIL'} | {name} | {detail}")


async def main():
    tag = uuid.uuid4().hex[:8]
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        async def bearer(path, username, password):
            r = await c.post(path, json={"username": username, "password": password})
            r.raise_for_status()
            return {"Authorization": "Bearer " + r.json()["access_token"]}

        admin = await bearer("/api/auth/login", settings.admin_username, settings.admin_password)
        driver = await bearer("/api/auth/register", "dr" + tag, "123456")

        # DR-01: doanh thu phải gồm tiền cọc bị giữ lại
        topup = (await c.post("/api/wallet/topup", headers=driver, json={"amount": 500000})).json()
        ref = topup["reference"]
        (await c.post("/api/wallet/webhook", json={
            "reference": ref, "amount": 500000, "status": "success",
            "signature": sign(f"{ref}:500000:success")})).raise_for_status()
        station = (await c.post("/api/admin/stations", headers=admin, json={
            "address": "DR test " + tag, "lat": 21.03, "lon": 105.85,
            "price_per_hour": 40000})).json()
        charger = (await c.post(f"/api/admin/stations/{station['id']}/chargers",
                                headers=admin, json={"code": "DR-1"})).json()
        start = datetime.now(timezone.utc) + timedelta(hours=2)
        r = await c.post("/api/reservations", headers=driver, json={
            "charger_id": charger["id"], "start_time": start.isoformat(),
            "end_time": (start + timedelta(hours=1)).isoformat()})
        r.raise_for_status()
        booking = r.json()
        before = (await c.get("/api/admin/overview", headers=admin)).json()["total_revenue"]
        async with AsyncSessionLocal() as db:  # giả lập đã qua hết khung giờ
            await db.execute(text(
                "UPDATE reservations SET start_time = now() - interval '2 hour', "
                "end_time = now() - interval '1 hour' WHERE id = :id"), {"id": booking["id"]})
            await db.commit()
        await run_cycle()
        status = (await c.get("/api/reservations/me", headers=driver)).json()[0]["status"]
        after = (await c.get("/api/admin/overview", headers=admin)).json()["total_revenue"]
        check("DR-01 doanh thu khi vắng mặt", status == "no_show" and after - before == 40000,
              f"status={status}, mất cọc 40000, doanh thu tăng {after - before:.0f}")

        # DR-02: tên đăng nhập toàn khoảng trắng
        blank = " " * (10 + int(tag, 16) % 80)
        r = await c.post("/api/auth/register", json={"username": blank, "password": "123456"})
        check("DR-02 tên toàn khoảng trắng", r.status_code == 422,
              f"mong 422, thực tế {r.status_code}")

        # DR-03: thời điểm vượt giới hạn khi đổi sang UTC
        r = await c.post("/api/reservations", headers=driver, json={
            "charger_id": charger["id"], "start_time": "9999-12-31T23:00:00-12:00",
            "end_time": "9999-12-31T23:30:00-12:00"})
        check("DR-03 thời gian cực biên", r.status_code == 422,
              f"mong 422, thực tế {r.status_code}")

    print(f"TỔNG: {sum(results)}/{len(results)} PASS")
    sys.exit(0 if all(results) else 1)


asyncio.run(main())
