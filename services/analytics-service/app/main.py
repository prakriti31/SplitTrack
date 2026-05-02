"""Analytics service — listens to expense.categorized, maintains aggregations.

Daily rollups are idempotent on event_id: each event applies at most once even
if RabbitMQ redelivers (which it does on transient handler errors / restarts).
"""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import redis.asyncio as redis
from fastapi import FastAPI, Header, HTTPException, status
from prometheus_fastapi_instrumentator import Instrumentator
from pydantic import BaseModel
from pymongo.errors import DuplicateKeyError

from shared.events.schemas import EventType
from shared.utils.mongo import get_db
from shared.utils.rabbitmq import rabbit, seen_event

log = logging.getLogger(__name__)

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
_rds: redis.Redis | None = None


async def rds() -> redis.Redis:
    global _rds
    if _rds is None:
        _rds = redis.from_url(REDIS_URL, decode_responses=True)
    return _rds


async def _on_categorized(payload: dict) -> None:
    event_id = str(payload.get("event_id", ""))
    if event_id and await seen_event(event_id, scope="analytics.categorized"):
        return
    user_id = payload["user_id"]
    category = payload["category"]
    expense_id = payload["expense_id"]
    db = get_db()
    exp = await db.expenses.find_one({"_id": expense_id}, {"amount": 1, "is_settlement": 1})
    if not exp or exp.get("is_settlement"):
        return  # settlements don't contribute to spend analytics
    amount = float(exp.get("amount", 0))

    # Atomic-applied marker: insert into `analytics_applied` with event_id as
    # _id; if the event has already been applied this fails with DuplicateKey
    # and we skip — preventing double-counting on broker redelivery.
    if event_id:
        try:
            await db.analytics_applied.insert_one({"_id": event_id, "at": datetime.now(timezone.utc)})
        except DuplicateKeyError:
            return

    r = await rds()
    await r.hincrbyfloat(f"analytics:{user_id}:total", "total", amount)
    await r.hincrbyfloat(f"analytics:{user_id}:by_category", category, amount)
    await db.analytics_daily.update_one(
        {
            "user_id": user_id,
            "day": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "category": category,
        },
        {"$inc": {"total": amount, "count": 1}},
        upsert=True,
    )


@asynccontextmanager
async def lifespan(_: FastAPI):
    await rabbit.connect()
    db = get_db()
    await db.analytics_daily.create_index([("user_id", 1), ("day", -1)])
    await db.analytics_applied.create_index("at", expireAfterSeconds=60 * 60 * 24 * 30)  # 30d
    task = asyncio.create_task(
        rabbit.consume(
            "analytics.categorized",
            [EventType.EXPENSE_CATEGORIZED.value],
            _on_categorized,
        )
    )
    yield
    task.cancel()
    await rabbit.close()


app = FastAPI(title="analytics-service", version="1.1.0", lifespan=lifespan)
Instrumentator().instrument(app).expose(app)


class SummaryOut(BaseModel):
    user_id: str
    total: float
    by_category: dict[str, float]


class DailyRow(BaseModel):
    day: str
    category: str
    total: float
    count: int


@app.get("/health")
async def health() -> dict[str, str]:
    deps = {}
    try:
        await (await rds()).ping()
        deps["redis"] = "ok"
    except Exception as exc:
        deps["redis"] = f"down: {exc.__class__.__name__}"
    try:
        await get_db().command("ping")
        deps["mongo"] = "ok"
    except Exception as exc:
        deps["mongo"] = f"down: {exc.__class__.__name__}"
    state = "ok" if all(v == "ok" for v in deps.values()) else "degraded"
    return {"status": state, **deps}


@app.get("/api/analytics/summary", response_model=SummaryOut)
async def summary(x_user_id: str | None = Header(default=None)) -> SummaryOut:
    if not x_user_id:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing x-user-id")
    r = await rds()
    total_h = await r.hget(f"analytics:{x_user_id}:total", "total")
    by_cat = await r.hgetall(f"analytics:{x_user_id}:by_category")
    return SummaryOut(
        user_id=x_user_id,
        total=float(total_h or 0),
        by_category={k: float(v) for k, v in by_cat.items()},
    )


@app.get("/api/analytics/daily", response_model=list[DailyRow])
async def daily(
    x_user_id: str | None = Header(default=None), days: int = 30
) -> list[DailyRow]:
    if not x_user_id:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing x-user-id")
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    cursor = get_db().analytics_daily.find(
        {"user_id": x_user_id, "day": {"$gte": since}}
    ).sort("day", -1).max_time_ms(3000)
    return [
        DailyRow(day=d["day"], category=d["category"], total=d["total"], count=d["count"])
        async for d in cursor
    ]
