"""JWT helpers reused by every service.

Refresh tokens are tracked by `jti` in Redis; rotation invalidates the old jti
on every refresh, so a stolen token only works until its first use by either
party (reuse-detection then nukes the family).
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import redis.asyncio as redis
from fastapi import Header, HTTPException, status
from jose import JWTError, jwt

JWT_SECRET = os.getenv("JWT_SECRET", "")
JWT_ALG = os.getenv("JWT_ALGORITHM", "HS256")
ACCESS_EXPIRES = int(os.getenv("JWT_ACCESS_TOKEN_EXPIRES_MIN", "30"))
REFRESH_EXPIRES = int(os.getenv("JWT_REFRESH_TOKEN_EXPIRES_DAYS", "30"))
APP_ENV = os.getenv("APP_ENV", "development").lower()
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")

if not JWT_SECRET:
    if APP_ENV == "production":
        raise RuntimeError("JWT_SECRET is required in production")
    JWT_SECRET = "dev-only-insecure-change-me"


_rds_client_cache: redis.Redis | None = None


async def _rds() -> redis.Redis:
    """Lazy redis client. Cache key is renamed so it doesn't shadow this function."""
    global _rds_client_cache
    if _rds_client_cache is None:
        _rds_client_cache = redis.from_url(REDIS_URL, decode_responses=True)
    return _rds_client_cache


def create_access_token(subject: str, extra: dict[str, Any] | None = None) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": subject,
        "iat": now,
        "exp": now + timedelta(minutes=ACCESS_EXPIRES),
        "type": "access",
        **(extra or {}),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALG)


def create_refresh_token(subject: str, jti: str | None = None) -> tuple[str, str]:
    """Returns (token, jti). Persist jti via `register_refresh_jti`."""
    jti = jti or str(uuid4())
    now = datetime.now(timezone.utc)
    payload = {
        "sub": subject,
        "iat": now,
        "exp": now + timedelta(days=REFRESH_EXPIRES),
        "type": "refresh",
        "jti": jti,
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALG), jti


async def register_refresh_jti(user_id: str, jti: str) -> None:
    r = await _rds()
    ttl = REFRESH_EXPIRES * 86400
    await r.setex(f"refresh:{user_id}:{jti}", ttl, "active")


async def is_refresh_jti_active(user_id: str, jti: str) -> bool:
    r = await _rds()
    return (await r.get(f"refresh:{user_id}:{jti}")) == "active"


async def revoke_refresh_jti(user_id: str, jti: str) -> None:
    r = await _rds()
    await r.delete(f"refresh:{user_id}:{jti}")


async def revoke_all_refresh_for_user(user_id: str) -> int:
    """Token-reuse detection nukes the whole family; also used on logout-all."""
    r = await _rds()
    pattern = f"refresh:{user_id}:*"
    keys = [k async for k in r.scan_iter(match=pattern, count=100)]
    if keys:
        return await r.delete(*keys)
    return 0


def decode_token(token: str) -> dict[str, Any]:
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
    except JWTError as exc:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid token") from exc


async def require_auth(authorization: str = Header(default="")) -> dict[str, Any]:
    """FastAPI dependency — validates Bearer JWT and returns the claims."""
    if not authorization.lower().startswith("bearer "):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing bearer token")
    token = authorization.split(" ", 1)[1]
    claims = decode_token(token)
    if claims.get("type") != "access":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "wrong token type")
    return claims


def resolve_user_id(authorization: str = "", x_user_id: str = "") -> str:
    """Resolve effective user_id for an internal-service request.

    Priority: valid Bearer JWT (sub) > x-user-id header (set by gateway after
    JWT validation; trusted only inside the cluster, behind NetworkPolicy).
    """
    auth = (authorization or "").strip()
    if auth.lower().startswith("bearer "):
        token = auth.split(" ", 1)[1]
        try:
            claims = decode_token(token)
        except HTTPException:
            claims = {}
        if claims.get("type") == "access" and claims.get("sub"):
            return str(claims["sub"])
    if x_user_id:
        return x_user_id
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "no authenticated user")


def require_role(*roles: str):
    async def _checker(claims: dict | None = None):
        claims = claims or await require_auth()
        if claims.get("role") not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "insufficient role")
        return claims
    return _checker
