"""Expense service — CRUD, splits, settlements, balances, dashboard.

- Idempotency: clients can pass `Idempotency-Key` to dedupe POSTs.
- Balance snapshots: incremental net-by-person stored in `expense_balances`,
  updated on every write so reads are O(1) instead of O(N) per query.
- Settlement events: `is_settlement` is part of the published payload so
  consumers can filter rather than relying on the absence of an event.
"""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

import redis.asyncio as redis
from fastapi import FastAPI, Header, HTTPException, Query, Response, status
from prometheus_fastapi_instrumentator import Instrumentator
from pydantic import BaseModel, Field, model_validator

from shared.events.schemas import EventType, ExpenseCreated
from shared.utils.mongo import get_db
from shared.utils.rabbitmq import rabbit

log = logging.getLogger(__name__)

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
BALANCE_CACHE_TTL = int(os.getenv("BALANCE_CACHE_TTL", "300"))  # 5 min
IDEMPOTENCY_TTL = int(os.getenv("IDEMPOTENCY_TTL", "86400"))    # 24h

_rds: redis.Redis | None = None


async def rds() -> redis.Redis:
    global _rds
    if _rds is None:
        _rds = redis.from_url(REDIS_URL, decode_responses=True)
    return _rds


async def _invalidate_balance(user_id: str) -> None:
    r = await rds()
    keys = [k async for k in r.scan_iter(match=f"balance:{user_id}:*", count=100)]
    if keys:
        await r.delete(*keys)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await rabbit.connect()
    db = get_db()
    await db.expenses.create_index([("user_id", 1), ("created_at", -1)])
    await db.expenses.create_index("category")
    await db.expenses.create_index([("user_id", 1), ("group_id", 1)])
    await db.expenses.create_index([("user_id", 1), ("splits.person_id", 1)])
    await db.expense_balances.create_index([("user_id", 1), ("group_id", 1), ("counterparty", 1)], unique=True)
    yield
    await rabbit.close()


app = FastAPI(title="expense-service", version="1.2.0", lifespan=lifespan)
Instrumentator().instrument(app).expose(app)


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class Split(BaseModel):
    person_id: str                  # "self" represents the user
    share: float = Field(ge=0)


class ExpenseIn(BaseModel):
    amount: float = Field(gt=0)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    merchant: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    occurred_at: datetime | None = None
    paid_by: str = "self"
    group_id: str | None = None
    split_type: Literal["equal", "exact", "percentage", "share"] = "equal"
    participants: list[str] | None = None
    splits: list[Split] | None = None

    @model_validator(mode="after")
    def _validate(self) -> "ExpenseIn":
        if self.splits is None and not self.participants:
            self.splits = [Split(person_id=self.paid_by, share=self.amount)]
            self.participants = [self.paid_by]
            return self
        if self.split_type == "equal":
            people = self.participants or [s.person_id for s in (self.splits or [])]
            if not people:
                raise ValueError("equal split needs participants")
            base = round(self.amount / len(people), 2)
            residual = round(self.amount - base * len(people), 2)
            splits: list[Split] = []
            for p in people:
                splits.append(Split(person_id=p, share=base))
            # Apply residual: prefer payer, else first participant.
            if residual != 0 and splits:
                target_idx = next(
                    (i for i, s in enumerate(splits) if s.person_id == self.paid_by), 0
                )
                splits[target_idx] = Split(
                    person_id=splits[target_idx].person_id,
                    share=round(splits[target_idx].share + residual, 2),
                )
            self.splits = splits
            self.participants = people
        elif self.split_type == "exact":
            if not self.splits:
                raise ValueError("exact split needs splits[]")
            total = sum(s.share for s in self.splits)
            if abs(total - self.amount) > 0.01:
                raise ValueError(f"splits total {total} != amount {self.amount}")
            self.participants = [s.person_id for s in self.splits]
        elif self.split_type == "percentage":
            if not self.splits:
                raise ValueError("percentage split needs splits[]")
            total_pct = sum(s.share for s in self.splits)
            if abs(total_pct - 100.0) > 0.01:
                raise ValueError("percentages must sum to 100")
            self.splits = [
                Split(person_id=s.person_id, share=round(self.amount * s.share / 100.0, 2))
                for s in self.splits
            ]
            self.participants = [s.person_id for s in self.splits]
        elif self.split_type == "share":
            if not self.splits:
                raise ValueError("share split needs splits[] with share counts")
            total_shares = sum(s.share for s in self.splits)
            if total_shares <= 0:
                raise ValueError("total shares must be positive")
            self.splits = [
                Split(
                    person_id=s.person_id,
                    share=round(self.amount * s.share / total_shares, 2),
                )
                for s in self.splits
            ]
            self.participants = [s.person_id for s in self.splits]
        return self


class ExpenseOut(BaseModel):
    expense_id: str
    user_id: str
    amount: float
    currency: str
    merchant: str | None = None
    description: str | None = None
    category: str | None = None
    ai_confidence: float | None = None
    occurred_at: datetime | None = None
    created_at: datetime
    paid_by: str
    group_id: str | None = None
    split_type: str
    splits: list[Split]
    is_settlement: bool = False


def _to_out(doc: dict[str, Any]) -> ExpenseOut:
    return ExpenseOut(
        expense_id=doc["_id"],
        user_id=doc["user_id"],
        amount=doc["amount"],
        currency=doc.get("currency", "USD"),
        merchant=doc.get("merchant"),
        description=doc.get("description"),
        category=doc.get("category"),
        ai_confidence=doc.get("ai_confidence"),
        occurred_at=doc.get("occurred_at"),
        created_at=doc["created_at"],
        paid_by=doc.get("paid_by", "self"),
        group_id=doc.get("group_id"),
        split_type=doc.get("split_type", "equal"),
        splits=[Split(**s) for s in doc.get("splits", [])],
        is_settlement=doc.get("is_settlement", False),
    )


def _uid(h: str | None) -> str:
    if not h:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing x-user-id")
    return h


# ---------------------------------------------------------------------------
# Idempotency helpers
# ---------------------------------------------------------------------------


async def _idempotency_lookup(user_id: str, key: str) -> str | None:
    r = await rds()
    return await r.get(f"idem:{user_id}:{key}")


async def _idempotency_store(user_id: str, key: str, expense_id: str) -> None:
    r = await rds()
    await r.setex(f"idem:{user_id}:{key}", IDEMPOTENCY_TTL, expense_id)


# ---------------------------------------------------------------------------
# Balance snapshots — incrementally maintained, O(1) reads.
# Stored in `expense_balances` keyed by (user_id, group_id, counterparty).
# `net` > 0 ⇒ counterparty owes me; < 0 ⇒ I owe them.
# ---------------------------------------------------------------------------


def _balance_deltas(doc: dict[str, Any]) -> dict[tuple[str, str | None], float]:
    """Compute per-counterparty deltas (signed) for one expense."""
    out: dict[tuple[str, str | None], float] = {}
    payer = doc.get("paid_by", "self")
    group_id = doc.get("group_id")
    for s in doc.get("splits", []):
        pid = s["person_id"]
        share = float(s["share"])
        if payer == "self" and pid != "self":
            out[(pid, group_id)] = out.get((pid, group_id), 0.0) + share
        elif payer != "self" and pid == "self":
            out[(payer, group_id)] = out.get((payer, group_id), 0.0) - share
    return out


async def _apply_balance_deltas(user_id: str, doc: dict, sign: int = 1) -> None:
    db = get_db()
    for (counterparty, group_id), delta in _balance_deltas(doc).items():
        await db.expense_balances.update_one(
            {"user_id": user_id, "group_id": group_id, "counterparty": counterparty},
            {"$inc": {"net": sign * delta}},
            upsert=True,
        )


# ---------------------------------------------------------------------------
# Endpoints
# ---------------------------------------------------------------------------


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


@app.post("/api/expenses", response_model=ExpenseOut, status_code=status.HTTP_201_CREATED)
async def create_expense(
    data: ExpenseIn,
    x_user_id: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> ExpenseOut:
    user_id = _uid(x_user_id)
    if idempotency_key:
        existing_id = await _idempotency_lookup(user_id, idempotency_key)
        if existing_id:
            doc = await get_db().expenses.find_one({"_id": existing_id, "user_id": user_id})
            if doc:
                return _to_out(doc)
    expense_id = str(uuid4())
    payload = data.model_dump()
    if not payload.get("occurred_at"):
        payload["occurred_at"] = datetime.now(timezone.utc)
    doc = {
        "_id": expense_id,
        "user_id": user_id,
        **payload,
        "is_settlement": False,
        "created_at": datetime.now(timezone.utc),
    }
    await get_db().expenses.insert_one(doc)
    await _apply_balance_deltas(user_id, doc, sign=+1)
    await _invalidate_balance(user_id)
    if idempotency_key:
        await _idempotency_store(user_id, idempotency_key, expense_id)
    await rabbit.publish(
        EventType.EXPENSE_CREATED.value,
        {
            **ExpenseCreated(
                expense_id=expense_id,
                user_id=user_id,
                amount=data.amount,
                currency=data.currency,
                merchant=data.merchant,
                description=data.description,
            ).model_dump(mode="json"),
            "is_settlement": False,
        },
    )
    return _to_out(doc)


@app.get("/api/expenses", response_model=list[ExpenseOut])
async def list_expenses(
    x_user_id: str | None = Header(default=None),
    limit: int = Query(50, le=500),
    skip: int = 0,
    cursor: str | None = None,
    category: str | None = None,
    group_id: str | None = None,
    person_id: str | None = None,
) -> list[ExpenseOut]:
    user_id = _uid(x_user_id)
    q: dict[str, Any] = {"user_id": user_id}
    if category:
        q["category"] = category
    if group_id:
        q["group_id"] = group_id
    if person_id:
        q["$or"] = [{"paid_by": person_id}, {"splits.person_id": person_id}]
    if cursor:
        # Cursor pagination on _id breaks the O(N) skip cost for large offsets.
        q["_id"] = {"$lt": cursor}
        skip = 0
    cursor_db = get_db().expenses.find(q).sort([("created_at", -1), ("_id", -1)]).skip(skip).limit(limit)
    return [_to_out(d) async for d in cursor_db]


@app.get("/api/expenses/{expense_id}", response_model=ExpenseOut)
async def get_expense(expense_id: str, x_user_id: str | None = Header(default=None)) -> ExpenseOut:
    user_id = _uid(x_user_id)
    doc = await get_db().expenses.find_one({"_id": expense_id, "user_id": user_id})
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
    return _to_out(doc)


@app.delete(
    "/api/expenses/{expense_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def delete_expense(expense_id: str, x_user_id: str | None = Header(default=None)):
    user_id = _uid(x_user_id)
    doc = await get_db().expenses.find_one({"_id": expense_id, "user_id": user_id})
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
    await get_db().expenses.delete_one({"_id": expense_id, "user_id": user_id})
    await _apply_balance_deltas(user_id, doc, sign=-1)
    await _invalidate_balance(user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# Settlements
# ---------------------------------------------------------------------------


class SettleIn(BaseModel):
    person_id: str
    amount: float = Field(gt=0)
    direction: Literal["they_paid_me", "i_paid_them"] = "they_paid_me"
    note: str | None = Field(default=None, max_length=500)


@app.post("/api/expenses/settle", response_model=ExpenseOut, status_code=status.HTTP_201_CREATED)
async def settle_up(
    data: SettleIn,
    x_user_id: str | None = Header(default=None),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> ExpenseOut:
    user_id = _uid(x_user_id)
    if idempotency_key:
        existing_id = await _idempotency_lookup(user_id, idempotency_key)
        if existing_id:
            existing = await get_db().expenses.find_one({"_id": existing_id, "user_id": user_id})
            if existing:
                return _to_out(existing)
    expense_id = str(uuid4())
    if data.direction == "they_paid_me":
        payer, receiver = data.person_id, "self"
    else:
        payer, receiver = "self", data.person_id
    doc = {
        "_id": expense_id,
        "user_id": user_id,
        "amount": data.amount,
        "currency": "USD",
        "merchant": "Settlement",
        "description": data.note or f"Settlement between self and {data.person_id}",
        "paid_by": payer,
        "split_type": "exact",
        "splits": [{"person_id": receiver, "share": data.amount}],
        "participants": [receiver],
        "group_id": None,
        "is_settlement": True,
        "category": "Settlement",
        "ai_confidence": 1.0,
        "created_at": datetime.now(timezone.utc),
    }
    await get_db().expenses.insert_one(doc)
    await _apply_balance_deltas(user_id, doc, sign=+1)
    await _invalidate_balance(user_id)
    if idempotency_key:
        await _idempotency_store(user_id, idempotency_key, expense_id)
    # Publish the event with is_settlement=true so consumers can filter
    # explicitly instead of relying on the absence of an event.
    await rabbit.publish(
        EventType.EXPENSE_CREATED.value,
        {
            **ExpenseCreated(
                expense_id=expense_id,
                user_id=user_id,
                amount=data.amount,
                currency="USD",
                merchant="Settlement",
                description=doc["description"],
            ).model_dump(mode="json"),
            "is_settlement": True,
        },
    )
    return _to_out(doc)


# ---------------------------------------------------------------------------
# Balances — Mongo-backed snapshot, Redis-cached
# ---------------------------------------------------------------------------


class PersonBalance(BaseModel):
    person_id: str
    net: float


class BalancesOut(BaseModel):
    user_id: str
    by_person: list[PersonBalance]
    total_owed_to_me: float
    total_i_owe: float
    net: float


async def _read_balances(user_id: str, group_id: str | None) -> BalancesOut:
    db = get_db()
    q: dict[str, Any] = {"user_id": user_id}
    if group_id is not None:
        q["group_id"] = group_id
    rows: list[PersonBalance] = []
    async for d in db.expense_balances.find(q):
        net = round(float(d.get("net", 0.0)), 2)
        if abs(net) >= 0.01:
            rows.append(PersonBalance(person_id=d["counterparty"], net=net))
    rows.sort(key=lambda r: r.net, reverse=True)
    owed = sum(r.net for r in rows if r.net > 0)
    i_owe = -sum(r.net for r in rows if r.net < 0)
    return BalancesOut(
        user_id=user_id,
        by_person=rows,
        total_owed_to_me=round(owed, 2),
        total_i_owe=round(i_owe, 2),
        net=round(owed - i_owe, 2),
    )


async def _compute_balances(user_id: str, group_id: str | None = None) -> BalancesOut:
    """Recompute balances by scanning the expenses collection.

    Used for snapshot recovery / migrations / tests. The hot read path is
    `_read_balances` against the materialized `expense_balances` collection.
    """
    q: dict[str, Any] = {"user_id": user_id}
    if group_id:
        q["group_id"] = group_id
    net_by_person: dict[str, float] = {}
    async for doc in get_db().expenses.find(q):
        payer = doc.get("paid_by", "self")
        for s in doc.get("splits", []):
            pid = s["person_id"]
            share = float(s["share"])
            if payer == "self" and pid != "self":
                net_by_person[pid] = net_by_person.get(pid, 0.0) + share
            elif payer != "self" and pid == "self":
                net_by_person[payer] = net_by_person.get(payer, 0.0) - share
    rows = [
        PersonBalance(person_id=p, net=round(v, 2))
        for p, v in net_by_person.items()
        if abs(v) >= 0.01
    ]
    rows.sort(key=lambda r: r.net, reverse=True)
    owed = sum(r.net for r in rows if r.net > 0)
    i_owe = -sum(r.net for r in rows if r.net < 0)
    return BalancesOut(
        user_id=user_id,
        by_person=rows,
        total_owed_to_me=round(owed, 2),
        total_i_owe=round(i_owe, 2),
        net=round(owed - i_owe, 2),
    )


@app.get("/api/balances", response_model=BalancesOut)
async def balances(
    x_user_id: str | None = Header(default=None),
    group_id: str | None = None,
) -> BalancesOut:
    user_id = _uid(x_user_id)
    cache_key = f"balance:{user_id}:{group_id or 'all'}"
    r = await rds()
    cached = await r.get(cache_key)
    if cached:
        return BalancesOut.model_validate_json(cached)
    result = await _read_balances(user_id, group_id)
    await r.setex(cache_key, BALANCE_CACHE_TTL, result.model_dump_json())
    return result


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------


class CategorySlice(BaseModel):
    category: str
    total: float


class DashboardOut(BaseModel):
    user_id: str
    total_paid: float
    total_my_share: float
    total_owed_to_me: float
    total_i_owe: float
    net: float
    expense_count: int
    settlement_count: int
    top_categories: list[CategorySlice]
    recent_expense_ids: list[str]


@app.get("/api/dashboard", response_model=DashboardOut)
async def dashboard(x_user_id: str | None = Header(default=None)) -> DashboardOut:
    user_id = _uid(x_user_id)
    db = get_db()
    pipeline = [
        {"$match": {"user_id": user_id}},
        {
            "$facet": {
                "totals": [
                    {
                        "$group": {
                            "_id": "$is_settlement",
                            "count": {"$sum": 1},
                            "paid_total": {
                                "$sum": {
                                    "$cond": [{"$eq": ["$paid_by", "self"]}, "$amount", 0]
                                }
                            },
                        }
                    }
                ],
                "categories": [
                    {"$match": {"is_settlement": {"$ne": True}}},
                    {"$group": {"_id": {"$ifNull": ["$category", "Uncategorized"]}, "total": {"$sum": "$amount"}}},
                    {"$sort": {"total": -1}},
                    {"$limit": 5},
                ],
                "recent": [
                    {"$sort": {"created_at": -1}},
                    {"$limit": 10},
                    {"$project": {"_id": 1}},
                ],
                "my_share": [
                    {"$match": {"is_settlement": {"$ne": True}}},
                    {"$unwind": "$splits"},
                    {"$match": {"splits.person_id": "self"}},
                    {"$group": {"_id": None, "total": {"$sum": "$splits.share"}}},
                ],
            }
        },
    ]
    agg = [r async for r in db.expenses.aggregate(pipeline)]
    res = agg[0] if agg else {}
    paid_total = 0.0
    exp_count = 0
    settle_count = 0
    for row in res.get("totals", []):
        exp_count += int(row.get("count", 0))
        if row.get("_id") is True:
            settle_count = int(row.get("count", 0))
        else:
            paid_total += float(row.get("paid_total", 0.0))
    top = [
        CategorySlice(category=r["_id"], total=round(float(r["total"]), 2))
        for r in res.get("categories", [])
    ]
    recent = [r["_id"] for r in res.get("recent", [])]
    my_share = float(res.get("my_share", [{"total": 0}])[0].get("total", 0)) if res.get("my_share") else 0.0
    bals = await _read_balances(user_id, None)
    return DashboardOut(
        user_id=user_id,
        total_paid=round(paid_total, 2),
        total_my_share=round(my_share, 2),
        total_owed_to_me=bals.total_owed_to_me,
        total_i_owe=bals.total_i_owe,
        net=bals.net,
        expense_count=exp_count,
        settlement_count=settle_count,
        top_categories=top,
        recent_expense_ids=recent,
    )
