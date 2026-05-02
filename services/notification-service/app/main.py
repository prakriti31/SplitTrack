"""Notification service — consumes events, dispatches email/webhook/push.

- SMTP failures increment a Prometheus counter and emit a `notification.failed`
  audit row, so they don't disappear silently.
- Email verification template (`verify_email`) lets auth-service request the
  link be mailed without owning SMTP itself.
- Per-event idempotency via event_id dedup prevents double-sends on
  RabbitMQ redeliveries.
"""
from __future__ import annotations

import asyncio
import logging
import os
import smtplib
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from email.message import EmailMessage

from fastapi import FastAPI, Header, HTTPException, status
from prometheus_client import Counter
from prometheus_fastapi_instrumentator import Instrumentator
from pydantic import BaseModel

from shared.events.schemas import EventType
from shared.utils.mongo import get_db
from shared.utils.rabbitmq import rabbit, seen_event

log = logging.getLogger(__name__)

SMTP_HOST = os.getenv("SMTP_HOST", "")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USER = os.getenv("SMTP_USER", "")
SMTP_PASS = os.getenv("SMTP_PASS", "")
SMTP_FROM = os.getenv("SMTP_FROM", "no-reply@tracksplitai.com")
SMTP_FROM_NAME = os.getenv("SMTP_FROM_NAME", "TrackSplitAI")
APP_BASE_URL = os.getenv("APP_BASE_URL", "https://app.tracksplitai.com")
_SMTP_READY = bool(
    SMTP_HOST and SMTP_PASS
    and "your-" not in SMTP_PASS
    and "your-" not in SMTP_USER
)

EMAIL_SEND_FAILURES = Counter(
    "notification_smtp_failures_total",
    "SMTP delivery failures, by reason class.",
    ["reason"],
)
EMAIL_SEND_OK = Counter(
    "notification_smtp_sent_total",
    "Successful SMTP deliveries by template.",
    ["template"],
)


def _from_header() -> str:
    if SMTP_FROM_NAME:
        return f"{SMTP_FROM_NAME} <{SMTP_FROM}>"
    return SMTP_FROM


def _send_email(to: str, subject: str, body: str, *, template: str = "generic") -> bool:
    if not _SMTP_READY:
        log.info("[dry-run email] to=%s subject=%s", to, subject)
        EMAIL_SEND_OK.labels(template=f"{template}.dryrun").inc()
        return True
    msg = EmailMessage()
    msg["From"] = _from_header()
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    try:
        with smtplib.SMTP(SMTP_HOST, SMTP_PORT, timeout=15) as s:
            s.ehlo()
            s.starttls()
            s.ehlo()
            if SMTP_USER:
                s.login(SMTP_USER, SMTP_PASS)
            s.send_message(msg)
        log.info("email sent to=%s subject=%s", to, subject)
        EMAIL_SEND_OK.labels(template=template).inc()
        return True
    except smtplib.SMTPAuthenticationError:
        EMAIL_SEND_FAILURES.labels(reason="auth").inc()
        log.exception("SMTP auth failed to=%s", to)
    except smtplib.SMTPRecipientsRefused:
        EMAIL_SEND_FAILURES.labels(reason="recipient_refused").inc()
        log.warning("recipient refused to=%s", to)
    except (smtplib.SMTPException, OSError) as exc:
        EMAIL_SEND_FAILURES.labels(reason="transport").inc()
        log.warning("SMTP send failed to=%s subject=%s: %s", to, subject, exc)
    return False


async def _resolve_email(user_id: str) -> str | None:
    u = await get_db().users.find_one({"_id": user_id}, {"email": 1})
    return u.get("email") if u else None


async def _record_failure(user_id: str, template: str, to: str | None, reason: str) -> None:
    await get_db().notification_failures.insert_one({
        "user_id": user_id,
        "template": template,
        "to": to,
        "reason": reason,
        "at": datetime.now(timezone.utc),
    })


async def _send_and_record(
    user_id: str, email: str, subject: str, body: str, template: str
) -> None:
    ok = _send_email(email, subject, body, template=template)
    await get_db().notifications.insert_one({
        "user_id": user_id,
        "event": template,
        "ok": ok,
        "at": datetime.now(timezone.utc),
    })
    if not ok:
        await _record_failure(user_id, template, email, "smtp_failure")


async def _on_event(payload: dict) -> None:
    event_id = str(payload.get("event_id", ""))
    if event_id and await seen_event(event_id, scope="notification.fanout"):
        return
    etype = payload.get("event_type")
    user_id = payload.get("user_id", "")

    # NotificationRequested carries explicit recipient in payload.payload —
    # used by auth-service for verify_email links so email goes out before
    # the user record has been opened on the user-service side.
    if etype == EventType.NOTIFICATION_REQUESTED.value:
        template = payload.get("template", "")
        body_payload = payload.get("payload") or {}
        to = body_payload.get("email") or (await _resolve_email(user_id) if user_id else None)
        if not to:
            return
        if template == "verify_email":
            link = f"{APP_BASE_URL}/verify-email?token={body_payload.get('token', '')}"
            await _send_and_record(
                user_id, to,
                "Confirm your TrackSplitAI email",
                f"Click this link to verify your email: {link}\n\nThis link expires in 24 hours.",
                "verify_email",
            )
        elif template == "password_reset":
            link = f"{APP_BASE_URL}/reset-password?token={body_payload.get('token', '')}"
            await _send_and_record(
                user_id, to,
                "Reset your TrackSplitAI password",
                f"Use this link to reset your password: {link}",
                "password_reset",
            )
        return

    email = await _resolve_email(user_id) if user_id else None
    if not email:
        return
    if etype == EventType.EXPENSE_CATEGORIZED.value:
        await _send_and_record(
            user_id, email,
            "Expense categorized",
            f"We categorized your expense as {payload.get('category')}.",
            "expense_categorized",
        )
    elif etype == EventType.PAYMENT_SUCCESS.value:
        await _send_and_record(
            user_id, email,
            "Payment received",
            f"We received ${payload.get('amount')}. Thanks!",
            "payment_success",
        )
    elif etype == EventType.PAYMENT_FAILED.value:
        await _send_and_record(
            user_id, email,
            "Payment failed",
            f"Reason: {payload.get('reason')}",
            "payment_failed",
        )
    elif etype == EventType.USER_CREATED.value:
        await _send_and_record(
            user_id, email,
            "Welcome to TrackSplitAI",
            "Thanks for signing up!",
            "welcome",
        )


@asynccontextmanager
async def lifespan(_: FastAPI):
    await rabbit.connect()
    db = get_db()
    await db.notifications.create_index([("user_id", 1), ("at", -1)])
    await db.notification_failures.create_index([("user_id", 1), ("at", -1)])
    task = asyncio.create_task(
        rabbit.consume(
            "notification.fanout",
            [
                EventType.EXPENSE_CATEGORIZED.value,
                EventType.PAYMENT_SUCCESS.value,
                EventType.PAYMENT_FAILED.value,
                EventType.USER_CREATED.value,
                EventType.NOTIFICATION_REQUESTED.value,
            ],
            _on_event,
        )
    )
    yield
    task.cancel()
    await rabbit.close()


app = FastAPI(title="notification-service", version="1.1.0", lifespan=lifespan)
Instrumentator().instrument(app).expose(app)


class NotificationOut(BaseModel):
    user_id: str
    event: str


@app.get("/health")
async def health() -> dict[str, str]:
    deps = {}
    try:
        await get_db().command("ping")
        deps["mongo"] = "ok"
    except Exception as exc:
        deps["mongo"] = f"down: {exc.__class__.__name__}"
    deps["smtp_configured"] = "true" if _SMTP_READY else "false"
    state = "ok" if deps["mongo"] == "ok" else "degraded"
    return {"status": state, **deps}


@app.get("/api/notifications", response_model=list[NotificationOut])
async def list_notifications(
    x_user_id: str | None = Header(default=None), limit: int = 50
) -> list[NotificationOut]:
    if not x_user_id:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing x-user-id")
    cursor = (
        get_db()
        .notifications.find({"user_id": x_user_id})
        .sort("_id", -1)
        .limit(limit)
    )
    return [NotificationOut(user_id=d["user_id"], event=d["event"]) async for d in cursor]
