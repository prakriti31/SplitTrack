"""Payment service — Stripe subscriptions + webhook handler.

Webhooks are deduped on Stripe `event.id` so retried deliveries (Stripe's
default behavior on 5xx) don't double-publish PaymentSuccess into RabbitMQ.
"""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

import stripe
from fastapi import FastAPI, Header, HTTPException, Request, status
from prometheus_fastapi_instrumentator import Instrumentator
from pydantic import BaseModel
from pymongo.errors import DuplicateKeyError

from shared.events.schemas import EventType, PaymentFailed, PaymentSuccess
from shared.utils.mongo import get_db
from shared.utils.rabbitmq import rabbit

log = logging.getLogger(__name__)

stripe.api_key = os.getenv("STRIPE_SECRET_KEY", "")
STRIPE_WEBHOOK_SECRET = os.getenv("STRIPE_WEBHOOK_SECRET", "")
STRIPE_PRICE_ID = os.getenv("STRIPE_PRICE_ID", "")


@asynccontextmanager
async def lifespan(_: FastAPI):
    await rabbit.connect()
    db = get_db()
    await db.stripe_customers.create_index("user_id", unique=True)
    await db.stripe_webhook_events.create_index("at", expireAfterSeconds=60 * 60 * 24 * 30)
    yield
    await rabbit.close()


app = FastAPI(title="payment-service", version="1.1.0", lifespan=lifespan)
Instrumentator().instrument(app).expose(app)


class CheckoutIn(BaseModel):
    success_url: str
    cancel_url: str


class CheckoutOut(BaseModel):
    checkout_url: str
    session_id: str


@app.get("/health")
async def health() -> dict[str, str]:
    deps = {"stripe_configured": "true" if stripe.api_key else "false"}
    try:
        await get_db().command("ping")
        deps["mongo"] = "ok"
    except Exception as exc:
        deps["mongo"] = f"down: {exc.__class__.__name__}"
    state = "ok" if deps.get("mongo") == "ok" else "degraded"
    return {"status": state, **deps}


@app.post("/api/payments/checkout", response_model=CheckoutOut)
async def create_checkout(
    data: CheckoutIn, x_user_id: str | None = Header(default=None)
) -> CheckoutOut:
    if not x_user_id:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing x-user-id")
    if not STRIPE_PRICE_ID:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "stripe not configured")
    db = get_db()
    rec = await db.stripe_customers.find_one({"user_id": x_user_id})
    if not rec:
        customer = stripe.Customer.create(metadata={"user_id": x_user_id})
        await db.stripe_customers.insert_one(
            {"user_id": x_user_id, "stripe_customer_id": customer.id}
        )
        customer_id = customer.id
    else:
        customer_id = rec["stripe_customer_id"]

    session = stripe.checkout.Session.create(
        customer=customer_id,
        mode="subscription",
        line_items=[{"price": STRIPE_PRICE_ID, "quantity": 1}],
        success_url=data.success_url,
        cancel_url=data.cancel_url,
        metadata={"user_id": x_user_id},
    )
    return CheckoutOut(checkout_url=session.url or "", session_id=session.id)


@app.post("/api/payments/webhook")
async def stripe_webhook(request: Request, stripe_signature: str = Header(default="")):
    body = await request.body()
    try:
        event = stripe.Webhook.construct_event(body, stripe_signature, STRIPE_WEBHOOK_SECRET)
    except (ValueError, stripe.error.SignatureVerificationError) as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "invalid signature") from exc

    # Idempotency: Stripe retries on 5xx; dedupe on event.id so we don't
    # double-publish PaymentSuccess into the event bus.
    event_id = event.get("id", "")
    db = get_db()
    if event_id:
        try:
            from datetime import datetime, timezone
            await db.stripe_webhook_events.insert_one(
                {"_id": event_id, "type": event["type"], "at": datetime.now(timezone.utc)}
            )
        except DuplicateKeyError:
            return {"received": True, "duplicate": True}

    etype = event["type"]
    data_obj = event["data"]["object"]
    user_id = (data_obj.get("metadata") or {}).get("user_id") or ""

    if etype in ("checkout.session.completed", "invoice.payment_succeeded"):
        await rabbit.publish(
            EventType.PAYMENT_SUCCESS.value,
            PaymentSuccess(
                user_id=user_id,
                stripe_customer_id=data_obj.get("customer", ""),
                stripe_subscription_id=data_obj.get("subscription"),
                amount=(data_obj.get("amount_total") or data_obj.get("amount_paid") or 0) / 100.0,
            ).model_dump(mode="json"),
        )
    elif etype == "invoice.payment_failed":
        await rabbit.publish(
            EventType.PAYMENT_FAILED.value,
            PaymentFailed(
                user_id=user_id,
                stripe_customer_id=data_obj.get("customer", ""),
                reason=data_obj.get("last_payment_error", {}).get("message", "unknown"),
            ).model_dump(mode="json"),
        )
    else:
        log.info("unhandled stripe event: %s", etype)
    return {"received": True}
