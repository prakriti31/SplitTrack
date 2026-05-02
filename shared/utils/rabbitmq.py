"""Async RabbitMQ publisher/consumer helpers with DLQ, retries, dedup, tracing.

Design:
- Single topic exchange + per-service durable queues bound to event keys.
- Each queue has a `x-dead-letter-exchange` so reject(requeue=False) → DLX.
- Retries: re-publish with bumped `x-retry-count` header up to MAX_RETRIES.
- Idempotency: handlers can call `seen_event(event_id)` (Redis SET NX) before
  doing work; duplicates ack-and-skip rather than re-applying side effects.
- Tracing: `x-request-id` header is preserved across publish/consume so a
  single request can be followed end-to-end through queues.
"""
from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import os
from typing import Awaitable, Callable, Optional

import aio_pika
import redis.asyncio as redis
from aio_pika import DeliveryMode, ExchangeType, Message
from aio_pika.abc import AbstractIncomingMessage

log = logging.getLogger(__name__)

RABBITMQ_URL = os.getenv("RABBITMQ_URL", "amqp://guest:guest@rabbitmq:5672/")
EXCHANGE = os.getenv("RABBITMQ_EXCHANGE", "tracksplitai")
DLX = os.getenv("RABBITMQ_DLX", "tracksplitai.dlx")
DLQ = os.getenv("RABBITMQ_DLQ", "tracksplitai.dlq")
MAX_RETRIES = int(os.getenv("RABBITMQ_MAX_RETRIES", "3"))
PREFETCH_COUNT = int(os.getenv("RABBITMQ_PREFETCH", "32"))
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
DEDUP_TTL = int(os.getenv("EVENT_DEDUP_TTL", "86400"))  # 24h

# Carries the request id of the message currently being handled, so logs and
# downstream publishes can stamp it for distributed tracing.
current_request_id: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "current_request_id", default=None
)

_rds: redis.Redis | None = None


async def _rds_client() -> redis.Redis:
    global _rds
    if _rds is None:
        _rds = redis.from_url(REDIS_URL, decode_responses=True)
    return _rds


async def seen_event(event_id: str, scope: str = "default") -> bool:
    """Return True if this event_id has been seen before in this consumer
    scope (and atomically mark it seen). Use as a guard at the top of
    consumer handlers to make event processing idempotent across
    redeliveries / retries.

    `scope` MUST be unique per consumer queue — otherwise fan-out events
    delivered to multiple consumers will be deduped against each other
    (the second consumer would see the event as "already seen" and skip)."""
    if not event_id:
        return False
    r = await _rds_client()
    # SET key value NX EX ttl — atomic. Returns True only on first set.
    set_ok = await r.set(f"event:seen:{scope}:{event_id}", "1", nx=True, ex=DEDUP_TTL)
    return not bool(set_ok)


class RabbitMQ:
    def __init__(self) -> None:
        self._conn: Optional[aio_pika.RobustConnection] = None
        self._channel: Optional[aio_pika.abc.AbstractRobustChannel] = None
        self._exchange: Optional[aio_pika.abc.AbstractRobustExchange] = None
        self._dlx: Optional[aio_pika.abc.AbstractRobustExchange] = None

    async def connect(self) -> None:
        if self._conn and not self._conn.is_closed:
            return
        delay = 1.0
        last_exc: Exception | None = None
        for attempt in range(1, 31):
            try:
                self._conn = await aio_pika.connect_robust(RABBITMQ_URL)
                last_exc = None
                break
            except (OSError, aio_pika.exceptions.AMQPException) as exc:
                last_exc = exc
                log.warning("broker connect attempt %d failed: %s", attempt, exc)
                await asyncio.sleep(delay)
                delay = min(delay * 1.5, 10.0)
        if last_exc is not None:
            raise RuntimeError(f"could not connect to broker at {RABBITMQ_URL}") from last_exc
        self._channel = await self._conn.channel()
        await self._channel.set_qos(prefetch_count=PREFETCH_COUNT)
        self._exchange = await self._channel.declare_exchange(
            EXCHANGE, ExchangeType.TOPIC, durable=True
        )
        self._dlx = await self._channel.declare_exchange(DLX, ExchangeType.TOPIC, durable=True)
        # Catch-all DLQ so messages exiting via DLX have somewhere to land.
        # Operators monitor depth on this queue (alert at >0 sustained).
        dlq = await self._channel.declare_queue(DLQ, durable=True)
        await dlq.bind(self._dlx, routing_key="#")
        log.info("RabbitMQ connected: exchange=%s dlx=%s dlq=%s", EXCHANGE, DLX, DLQ)

    async def publish(
        self,
        routing_key: str,
        payload: dict,
        *,
        request_id: str | None = None,
    ) -> None:
        if not self._exchange:
            await self.connect()
        body = json.dumps(payload, default=str).encode()
        rid = request_id or current_request_id.get() or ""
        headers: dict[str, str] = {}
        if rid:
            headers["x-request-id"] = rid
        if "event_id" in payload:
            headers["x-event-id"] = str(payload["event_id"])
        assert self._exchange is not None
        await self._exchange.publish(
            Message(
                body,
                delivery_mode=DeliveryMode.PERSISTENT,
                content_type="application/json",
                headers=headers or None,
            ),
            routing_key=routing_key,
        )
        log.debug("published %s rid=%s", routing_key, rid)

    async def consume(
        self,
        queue_name: str,
        routing_keys: list[str],
        handler: Callable[[dict], Awaitable[None]],
    ) -> None:
        """Bind queue → routing_keys, dispatch to `handler`. Retries up to
        MAX_RETRIES, then routes to DLX. Sets request-id contextvar from the
        incoming message so handlers and re-publishes inherit it."""
        if not self._channel or not self._exchange:
            await self.connect()
        assert self._channel is not None and self._exchange is not None

        queue = await self._channel.declare_queue(
            queue_name,
            durable=True,
            arguments={"x-dead-letter-exchange": DLX},
        )
        for rk in routing_keys:
            await queue.bind(self._exchange, routing_key=rk)

        async def _on_message(message: AbstractIncomingMessage) -> None:
            headers = dict(message.headers or {})
            retries = int(headers.get("x-retry-count", 0))
            rid = str(headers.get("x-request-id", "") or "")
            token = current_request_id.set(rid or None)
            try:
                payload = json.loads(message.body)
                await handler(payload)
                await message.ack()
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception(
                    "handler failed for %s rid=%s retry=%d", message.routing_key, rid, retries
                )
                if retries + 1 >= MAX_RETRIES:
                    await message.reject(requeue=False)  # → DLX → DLQ
                else:
                    headers["x-retry-count"] = retries + 1
                    await self._exchange.publish(  # type: ignore[union-attr]
                        Message(
                            message.body,
                            headers=headers,
                            delivery_mode=DeliveryMode.PERSISTENT,
                            content_type="application/json",
                        ),
                        routing_key=message.routing_key or "",
                    )
                    await message.ack()
            finally:
                current_request_id.reset(token)

        await queue.consume(_on_message)
        log.info("consuming queue=%s keys=%s", queue_name, routing_keys)

    async def close(self) -> None:
        if self._conn and not self._conn.is_closed:
            await self._conn.close()


rabbit = RabbitMQ()


async def run_consumer_forever(
    queue_name: str,
    routing_keys: list[str],
    handler: Callable[[dict], Awaitable[None]],
) -> None:
    await rabbit.connect()
    await rabbit.consume(queue_name, routing_keys, handler)
    while True:
        await asyncio.sleep(3600)
