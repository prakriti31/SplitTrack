"""AI service.

- Consumes `expense.created` (skipping settlements) → Gemini text → publishes
  `expense.categorized` (idempotent via event_id dedup).
- Pro check is JWT-claim-first (set by gateway) with a Redis fallback cache so
  we don't fan out an HTTP call to user-service for every receipt.
- A simple circuit breaker around Gemini fails fast after consecutive errors,
  so an outage doesn't queue up 30s timeouts on every expense.
"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import redis.asyncio as redis
from fastapi import FastAPI, File, Header, HTTPException, UploadFile, status
from prometheus_fastapi_instrumentator import Instrumentator
from pydantic import BaseModel, Field

from shared.events.schemas import EventType, ExpenseCategorized
from shared.utils.mongo import get_db
from shared.utils.rabbitmq import rabbit, seen_event

log = logging.getLogger(__name__)

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash-lite")
GEMINI_ENDPOINT = (
    f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
)
USER_SERVICE_URL = os.getenv("USER_SERVICE_URL", "http://user-service:8002")
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
PRO_CACHE_TTL = int(os.getenv("PRO_CACHE_TTL", "60"))

MAX_UPLOAD_BYTES = int(os.getenv("MAX_RECEIPT_UPLOAD_BYTES", str(8 * 1024 * 1024)))
MAX_RAW_TEXT_LEN = int(os.getenv("MAX_RAW_TEXT_LEN", "5000"))

CATEGORIES = [
    "Food & Dining", "Groceries", "Transportation", "Housing", "Utilities",
    "Entertainment", "Shopping", "Health & Fitness", "Travel", "Education",
    "Subscriptions", "Business", "Settlement", "Other",
]
_CATEGORIES_SET = set(CATEGORIES)

_rds: redis.Redis | None = None


async def rds() -> redis.Redis:
    global _rds
    if _rds is None:
        _rds = redis.from_url(REDIS_URL, decode_responses=True)
    return _rds


# ---------------------------------------------------------------------------
# Circuit breaker
# ---------------------------------------------------------------------------


class CircuitBreaker:
    def __init__(self, name: str, fail_threshold: int = 5, reset_after: float = 30.0):
        self.name = name
        self.fail_threshold = fail_threshold
        self.reset_after = reset_after
        self._failures = 0
        self._opened_at = 0.0

    def is_open(self) -> bool:
        if self._failures < self.fail_threshold:
            return False
        if time.monotonic() - self._opened_at >= self.reset_after:
            self._failures = 0  # half-open: let next call probe
            return False
        return True

    def record_success(self) -> None:
        self._failures = 0

    def record_failure(self) -> None:
        self._failures += 1
        if self._failures == self.fail_threshold:
            self._opened_at = time.monotonic()
            log.warning("circuit breaker OPEN: %s", self.name)


_gemini_cb = CircuitBreaker("gemini", fail_threshold=5, reset_after=30.0)


class GeminiUnavailable(RuntimeError):
    pass


async def _gemini(parts: list[dict], *, timeout: float = 20.0) -> str:
    if not GEMINI_API_KEY:
        raise GeminiUnavailable("GEMINI_API_KEY not configured")
    if _gemini_cb.is_open():
        raise GeminiUnavailable("gemini circuit open")
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            r = await client.post(
                GEMINI_ENDPOINT,
                params={"key": GEMINI_API_KEY},
                json={"contents": [{"parts": parts}]},
            )
            r.raise_for_status()
            try:
                text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            except (KeyError, IndexError, ValueError) as exc:
                raise GeminiUnavailable(f"unexpected Gemini response: {r.text[:300]}") from exc
            _gemini_cb.record_success()
            return text
    except (httpx.HTTPError, GeminiUnavailable):
        _gemini_cb.record_failure()
        raise
    except Exception:
        _gemini_cb.record_failure()
        raise


def _parse_json_block(text: str) -> dict:
    t = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    return json.loads(t)


# ---------------------------------------------------------------------------
# Categorization consumer
# ---------------------------------------------------------------------------


async def categorize_with_gemini(
    merchant: str | None, description: str | None, amount: float
) -> tuple[str, float]:
    if not GEMINI_API_KEY:
        return "Other", 0.0
    # Truncate user-controlled inputs so we cap prompt budget and limit any
    # injection blast radius in the model context.
    merchant_s = (merchant or "unknown")[:120]
    description_s = (description or "none")[:500]
    prompt = (
        "Classify this expense into exactly one of these categories: "
        f"{', '.join(CATEGORIES)}.\n"
        f"merchant={merchant_s} description={description_s} amount=${amount:.2f}\n"
        'Respond as compact JSON: {"category": "...", "confidence": 0.0-1.0}'
    )
    try:
        text = await _gemini([{"text": prompt}], timeout=15.0)
        parsed = _parse_json_block(text)
        cat = parsed.get("category", "Other")
        conf = float(parsed.get("confidence", 0.5))
        if not isinstance(cat, str) or cat not in _CATEGORIES_SET:
            cat = "Other"
        return cat, max(0.0, min(1.0, conf))
    except (GeminiUnavailable, httpx.HTTPError, json.JSONDecodeError, ValueError, TypeError):
        log.exception("gemini categorize failed")
        return "Other", 0.0


async def _handle_expense_created(payload: dict) -> None:
    if payload.get("is_settlement"):
        return  # settlements already carry category="Settlement"; skip Gemini.
    event_id = str(payload.get("event_id", ""))
    if event_id and await seen_event(event_id, scope="ai-categorization.expense-created"):
        return
    expense_id = payload["expense_id"]
    user_id = payload["user_id"]
    category, confidence = await categorize_with_gemini(
        payload.get("merchant"), payload.get("description"), float(payload["amount"])
    )
    await get_db().expenses.update_one(
        {"_id": expense_id},
        {"$set": {"category": category, "ai_confidence": confidence, "ai_model": GEMINI_MODEL}},
    )
    await rabbit.publish(
        EventType.EXPENSE_CATEGORIZED.value,
        ExpenseCategorized(
            expense_id=expense_id,
            user_id=user_id,
            category=category,
            confidence=confidence,
            ai_model=GEMINI_MODEL,
        ).model_dump(mode="json"),
    )
    log.info("categorized %s -> %s (%.2f)", expense_id, category, confidence)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await rabbit.connect()
    task = asyncio.create_task(
        rabbit.consume(
            "ai-categorization.expense-created",
            [EventType.EXPENSE_CREATED.value],
            _handle_expense_created,
        )
    )
    yield
    task.cancel()
    await rabbit.close()


app = FastAPI(title="ai-categorization-service", version="1.3.0", lifespan=lifespan)
Instrumentator().instrument(app).expose(app)


# ---------------------------------------------------------------------------
# Pro gating — JWT-claim first (gateway-set), Redis cache fallback to
# user-service. Avoids per-request HTTP fan-out and survives user-service
# blips for the cache TTL window.
# ---------------------------------------------------------------------------


async def _require_pro(user_id: str, x_user_is_pro: str | None) -> None:
    # Trust the gateway-stamped header ONLY when it says "true" (fast path).
    # If it says "false" or is absent, fall through to a live check — the
    # JWT is minted at login time, so a user who upgraded after their last
    # login still has is_pro=false in their token until they re-auth.
    if x_user_is_pro and x_user_is_pro.lower() == "true":
        return
    r = await rds()
    cached = await r.get(f"pro:{user_id}")
    if cached is not None:
        if cached == "1":
            return
        raise HTTPException(
            status.HTTP_402_PAYMENT_REQUIRED,
            "This feature requires a Pro subscription. Upgrade in /pricing.",
        )
    try:
        async with httpx.AsyncClient(timeout=5.0) as client:
            resp = await client.get(
                f"{USER_SERVICE_URL}/api/users/me",
                headers={"x-user-id": user_id},
            )
        if resp.status_code >= 400:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "could not verify pro status")
        is_pro = bool(resp.json().get("is_pro", False))
    except httpx.HTTPError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "user-service unreachable") from exc
    await r.setex(f"pro:{user_id}", PRO_CACHE_TTL, "1" if is_pro else "0")
    if not is_pro:
        raise HTTPException(
            status.HTTP_402_PAYMENT_REQUIRED,
            "This feature requires a Pro subscription. Upgrade in /pricing.",
        )


def _uid(h: str | None) -> str:
    if not h:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing x-user-id")
    return h


# ---------------------------------------------------------------------------
# Health
# ---------------------------------------------------------------------------


@app.get("/health")
async def health() -> dict[str, Any]:
    deps: dict[str, Any] = {}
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
    deps["gemini_circuit"] = "open" if _gemini_cb.is_open() else "closed"
    state = "ok" if deps["redis"] == "ok" and deps["mongo"] == "ok" else "degraded"
    return {"status": state, **deps}


# ---------------------------------------------------------------------------
# Insights (free)
# ---------------------------------------------------------------------------


class InsightOut(BaseModel):
    user_id: str
    top_categories: list[dict]
    total_spend: float
    recommendation: str


@app.get("/api/ai/insights", response_model=InsightOut)
async def insights(x_user_id: str | None = Header(default=None)) -> InsightOut:
    uid = _uid(x_user_id)
    pipeline = [
        {"$match": {"user_id": uid, "is_settlement": {"$ne": True}}},
        {"$group": {"_id": "$category", "total": {"$sum": "$amount"}, "n": {"$sum": 1}}},
        {"$sort": {"total": -1}},
        {"$limit": 5},
    ]
    rows = [r async for r in get_db().expenses.aggregate(pipeline, maxTimeMS=5000)]
    top = [{"category": r["_id"] or "Uncategorized", "total": r["total"], "count": r["n"]} for r in rows]
    total = sum(r["total"] for r in rows)
    rec = f"Your top spend is {top[0]['category']}" if top else "Add expenses to get insights"
    return InsightOut(user_id=uid, top_categories=top, total_spend=total, recommendation=rec)


# ---------------------------------------------------------------------------
# Chat (Pro)
# ---------------------------------------------------------------------------


class ChatIn(BaseModel):
    question: str = Field(min_length=2, max_length=1000)
    history: list[dict[str, str]] = Field(default_factory=list)


class ChatOut(BaseModel):
    answer: str
    facts: dict[str, Any]


def _date_window_from_question(q: str) -> tuple[datetime, datetime]:
    now = datetime.now(timezone.utc)
    ql = q.lower()
    if "today" in ql:
        return now - timedelta(days=1), now
    if "yesterday" in ql:
        return now - timedelta(days=2), now
    if "this week" in ql or "last week" in ql or "past week" in ql or "7 day" in ql:
        return now - timedelta(days=14), now
    if "this month" in ql or "last month" in ql or "past month" in ql or "30 day" in ql:
        return now - timedelta(days=60), now
    if "year" in ql:
        return now - timedelta(days=365), now
    return now - timedelta(days=180), now


@app.post("/api/ai/chat", response_model=ChatOut)
async def chat(
    data: ChatIn,
    x_user_id: str | None = Header(default=None),
    x_user_is_pro: str | None = Header(default=None),
) -> ChatOut:
    uid = _uid(x_user_id)
    await _require_pro(uid, x_user_is_pro)

    since, until = _date_window_from_question(data.question)
    db = get_db()
    cursor = db.expenses.find(
        {"user_id": uid, "created_at": {"$gte": since, "$lte": until}},
        {"amount": 1, "category": 1, "merchant": 1, "created_at": 1, "description": 1, "paid_by": 1, "splits": 1},
    ).sort("created_at", -1).max_time_ms(5000).limit(400)
    rows = [r async for r in cursor]

    total = sum(float(r.get("amount", 0)) for r in rows)
    my_share = 0.0
    for r in rows:
        for s in r.get("splits", []):
            if s.get("person_id") == "self":
                my_share += float(s.get("share", 0))
    by_cat: dict[str, float] = {}
    by_merchant: dict[str, float] = {}
    for r in rows:
        c = r.get("category") or "Uncategorized"
        m = r.get("merchant") or "Unknown"
        by_cat[c] = by_cat.get(c, 0) + float(r.get("amount", 0))
        by_merchant[m] = by_merchant.get(m, 0) + float(r.get("amount", 0))

    top_cat = sorted(by_cat.items(), key=lambda x: x[1], reverse=True)[:6]
    top_mer = sorted(by_merchant.items(), key=lambda x: x[1], reverse=True)[:6]

    facts = {
        "window_start": since.isoformat(),
        "window_end": until.isoformat(),
        "expense_count": len(rows),
        "total_amount": round(total, 2),
        "your_share": round(my_share, 2),
        "top_categories": [{"category": c, "total": round(v, 2)} for c, v in top_cat],
        "top_merchants": [{"merchant": m, "total": round(v, 2)} for m, v in top_mer],
        "recent_sample": [
            {
                "date": r.get("created_at").isoformat() if r.get("created_at") else None,
                "merchant": (r.get("merchant") or "")[:80],
                "amount": r.get("amount"),
                "category": r.get("category"),
            }
            for r in rows[:30]
        ],
    }

    system = (
        "You are TrackSplitAI, a concise financial assistant. Answer the user's question using ONLY "
        "the numbers in 'facts'. Cite specific dollar amounts and categories. Keep it under 120 words. "
        "If the data doesn't cover the question's time range, say so. Never invent numbers. "
        "Do not output HTML, scripts, or markdown links."
    )
    safe_question = data.question[:1000]
    history_text = "\n".join(
        f"{(m.get('role') or 'user')[:20]}: {(m.get('content') or '')[:500]}"
        for m in data.history[-6:]
    )
    prompt = (
        f"{system}\n\n"
        f"Prior conversation:\n{history_text}\n\n"
        f"facts:\n{json.dumps(facts, default=str)}\n\n"
        f"Question: {safe_question}\n"
        "Answer:"
    )
    try:
        answer = (await _gemini([{"text": prompt}], timeout=25.0)).strip()
    except (GeminiUnavailable, httpx.HTTPError) as exc:
        log.exception("chat gemini call failed")
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"AI unavailable: {exc}") from exc
    # Defense-in-depth: strip any HTML tags the model might have produced.
    answer = answer.replace("<", "&lt;").replace(">", "&gt;")
    return ChatOut(answer=answer[:4000], facts=facts)


# ---------------------------------------------------------------------------
# Receipt parsing (Pro)
# ---------------------------------------------------------------------------


class ParsedReceipt(BaseModel):
    merchant: str | None = None
    amount: float | None = None
    currency: str = "USD"
    date: str | None = None
    category: str | None = None
    items: list[dict[str, Any]] = Field(default_factory=list)
    confidence: float = 0.5
    raw_text: str | None = None


def _coerce_str(v: Any, max_len: int) -> str | None:
    if v is None:
        return None
    s = str(v)[:max_len]
    return s.replace("<", "&lt;").replace(">", "&gt;")


def _coerce_items(items: Any) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        return []
    out: list[dict[str, Any]] = []
    for it in items[:50]:
        if not isinstance(it, dict):
            continue
        out.append({
            "name": _coerce_str(it.get("name"), 120),
            "qty": float(it["qty"]) if isinstance(it.get("qty"), (int, float)) else None,
            "price": float(it["price"]) if isinstance(it.get("price"), (int, float)) else None,
        })
    return out


@app.post("/api/ai/parse-receipt", response_model=ParsedReceipt)
async def parse_receipt(
    x_user_id: str | None = Header(default=None),
    x_user_is_pro: str | None = Header(default=None),
    file: UploadFile = File(...),
) -> ParsedReceipt:
    uid = _uid(x_user_id)
    await _require_pro(uid, x_user_is_pro)

    mime = file.content_type or "image/jpeg"
    if not mime.startswith("image/"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "expected an image")

    # Stream-read with cap so a malicious large upload can't OOM the pod.
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(64 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_UPLOAD_BYTES:
            raise HTTPException(
                status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                f"max {MAX_UPLOAD_BYTES // (1024 * 1024)}MB",
            )
        chunks.append(chunk)
    content = b"".join(chunks)

    prompt = (
        "Extract structured data from this receipt image. Return compact JSON with keys: "
        "merchant (string), amount (number, the final total), currency (ISO code like USD), "
        "date (ISO YYYY-MM-DD if visible), category (one of: "
        f"{', '.join(CATEGORIES)}), items (array of {{name, qty, price}}), "
        "confidence (0-1), raw_text (the transcribed receipt text, max 5000 chars). "
        "If unreadable, set null for unknown fields. Do not include HTML or scripts."
    )
    parts = [
        {"text": prompt},
        {"inline_data": {"mime_type": mime, "data": base64.b64encode(content).decode()}},
    ]
    try:
        text = await _gemini(parts, timeout=30.0)
        parsed = _parse_json_block(text)
    except (GeminiUnavailable, httpx.HTTPError, json.JSONDecodeError, ValueError) as exc:
        log.exception("receipt parse failed")
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"AI failed to parse: {exc}") from exc

    if not isinstance(parsed, dict):
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "AI returned malformed payload")

    cat = parsed.get("category")
    if cat and cat not in _CATEGORIES_SET:
        cat = None
    try:
        amt = float(parsed["amount"]) if parsed.get("amount") is not None else None
    except (TypeError, ValueError):
        amt = None
    try:
        conf = max(0.0, min(1.0, float(parsed.get("confidence", 0.5))))
    except (TypeError, ValueError):
        conf = 0.5

    return ParsedReceipt(
        merchant=_coerce_str(parsed.get("merchant"), 200),
        amount=amt,
        currency=_coerce_str(parsed.get("currency"), 3) or "USD",
        date=_coerce_str(parsed.get("date"), 20),
        category=cat,
        items=_coerce_items(parsed.get("items")),
        confidence=conf,
        raw_text=_coerce_str(parsed.get("raw_text"), MAX_RAW_TEXT_LEN),
    )
