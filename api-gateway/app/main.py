"""TrackSplitAI API Gateway.

Single public entrypoint. Validates JWTs, rate limits per user (Redis-backed,
shared across replicas), reverse-proxies to internal microservices, and
propagates a request id for distributed tracing.
"""
from __future__ import annotations

import logging
import os
import time
import uuid
from typing import Any

import httpx
import redis.asyncio as redis
from fastapi import FastAPI, HTTPException, Request, Response, status
from fastapi.middleware.cors import CORSMiddleware
from prometheus_fastapi_instrumentator import Instrumentator

from shared.utils.jwt_util import decode_token

log = logging.getLogger(__name__)

AUTH_URL = os.getenv("AUTH_SERVICE_URL", "http://auth-service:8001")
USER_URL = os.getenv("USER_SERVICE_URL", "http://user-service:8002")
EXPENSE_URL = os.getenv("EXPENSE_SERVICE_URL", "http://expense-service:8003")
AI_URL = os.getenv("AI_SERVICE_URL", "http://ai-categorization-service:8004")
PAYMENT_URL = os.getenv("PAYMENT_SERVICE_URL", "http://payment-service:8005")
NOTIFICATION_URL = os.getenv("NOTIFICATION_SERVICE_URL", "http://notification-service:8006")
ANALYTICS_URL = os.getenv("ANALYTICS_SERVICE_URL", "http://analytics-service:8007")

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
RATE_LIMIT = int(os.getenv("RATE_LIMIT_PER_MINUTE", "120"))
SIGNUP_RATE_LIMIT = int(os.getenv("SIGNUP_RATE_LIMIT_PER_MINUTE", "5"))
LOGIN_RATE_LIMIT = int(os.getenv("LOGIN_RATE_LIMIT_PER_MINUTE", "10"))

PUBLIC_PREFIXES = ("/api/auth", "/api/payments/webhook", "/health", "/metrics", "/docs", "/openapi.json")

ROUTE_MAP: list[tuple[str, str]] = [
    ("/api/auth", AUTH_URL),
    ("/api/users", USER_URL),
    ("/api/people", USER_URL),
    ("/api/groups", USER_URL),
    ("/api/expenses", EXPENSE_URL),
    ("/api/balances", EXPENSE_URL),
    ("/api/dashboard", EXPENSE_URL),
    ("/api/ai", AI_URL),
    ("/api/payments", PAYMENT_URL),
    ("/api/notifications", NOTIFICATION_URL),
    ("/api/analytics", ANALYTICS_URL),
]

app = FastAPI(title="TrackSplitAI Gateway", version="1.1.0")

# CORS — default locked to localhost; set CORS_ALLOW_ORIGINS to a comma-separated list in prod.
_cors_env = os.getenv("CORS_ALLOW_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000")
_cors_origins = [o.strip() for o in _cors_env.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Request-Id"],
)
Instrumentator().instrument(app).expose(app)

_rds: redis.Redis | None = None


async def rds() -> redis.Redis:
    global _rds
    if _rds is None:
        _rds = redis.from_url(REDIS_URL, decode_responses=True)
    return _rds


@app.get("/health")
async def health() -> dict[str, Any]:
    """Deep health — verifies Redis is reachable."""
    deps: dict[str, str] = {}
    try:
        await (await rds()).ping()
        deps["redis"] = "ok"
    except Exception as exc:
        deps["redis"] = f"down: {exc.__class__.__name__}"
        return Response(
            content='{"status":"degraded","deps":' + str(deps).replace("'", '"') + "}",
            media_type="application/json",
            status_code=503,
        )  # type: ignore[return-value]
    return {"status": "ok", "deps": deps}


def _resolve_upstream(path: str) -> str | None:
    for prefix, url in ROUTE_MAP:
        if path.startswith(prefix):
            return url
    return None


async def _rate_limit(key: str, limit: int) -> None:
    """Sliding-window-ish counter in Redis. Same key across replicas → fair limit.

    Uses INCR + EXPIRE on a per-minute bucket, which is good enough for an API
    rate limiter (cheap, atomic, ~1 RTT). Falls open if Redis is down — better
    than 503 on rate-limiter outage; alerting catches the redis incident.
    """
    try:
        r = await rds()
        bucket = int(time.time() // 60)
        rkey = f"ratelimit:{key}:{bucket}"
        count = await r.incr(rkey)
        if count == 1:
            await r.expire(rkey, 70)
        if count > limit:
            raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "rate limit exceeded")
    except HTTPException:
        raise
    except Exception:
        log.exception("rate limiter unavailable, failing open")


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return fwd or (request.client.host if request.client else "unknown")


_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "X-Robots-Tag": "noindex, nofollow",
}


@app.api_route("/{full_path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def proxy(full_path: str, request: Request) -> Response:
    path = "/" + full_path
    upstream = _resolve_upstream(path)
    if upstream is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "unknown route")

    request_id = request.headers.get("x-request-id") or str(uuid.uuid4())

    # Per-IP limits on the auth surface (defense against spam/brute-force) —
    # applied BEFORE we examine bodies so unauth callers can't bypass.
    if path.startswith("/api/auth/signup"):
        await _rate_limit(f"signup:{_client_ip(request)}", SIGNUP_RATE_LIMIT)
    elif path.startswith("/api/auth/login"):
        await _rate_limit(f"login:{_client_ip(request)}", LOGIN_RATE_LIMIT)

    claims: dict[str, Any] = {}
    if not any(path.startswith(p) for p in PUBLIC_PREFIXES):
        auth = request.headers.get("authorization", "")
        if not auth.lower().startswith("bearer "):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing bearer token")
        claims = decode_token(auth.split(" ", 1)[1])
        if claims.get("type") != "access":
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "wrong token type")
        await _rate_limit(f"user:{claims.get('sub', 'anon')}", RATE_LIMIT)

    url = f"{upstream}{path}"
    headers = {k: v for k, v in request.headers.items() if k.lower() != "host"}
    headers["x-request-id"] = request_id
    if claims:
        headers["x-user-id"] = str(claims.get("sub", ""))
        headers["x-user-role"] = str(claims.get("role", "user"))
        if claims.get("is_pro") is not None:
            headers["x-user-is-pro"] = "true" if claims.get("is_pro") else "false"

    async with httpx.AsyncClient(timeout=30.0) as client:
        upstream_response = await client.request(
            request.method,
            url,
            content=await request.body(),
            headers=headers,
            params=request.query_params,
        )

    # Forward upstream headers verbatim (incl. content-encoding so gzip works).
    # Strip hop-by-hop headers per RFC 7230 §6.1; keep everything else.
    hop_by_hop = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
                  "te", "trailers", "transfer-encoding", "upgrade"}
    out_headers = {k: v for k, v in upstream_response.headers.items() if k.lower() not in hop_by_hop}
    out_headers.setdefault("x-request-id", request_id)
    for hk, hv in _SECURITY_HEADERS.items():
        out_headers.setdefault(hk, hv)
    return Response(
        content=upstream_response.content,
        status_code=upstream_response.status_code,
        headers=out_headers,
    )
