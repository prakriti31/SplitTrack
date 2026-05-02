"""Auth service — signup, login, refresh, password hashing.

- Brute-force lockout: 5 wrong passwords in 15 minutes locks the account for 15 min.
- Refresh tokens are jti-rotated on every refresh; reuse of a revoked jti
  invalidates the whole family.
- Email verification: a token is issued at signup; users without a verified
  email get only a limited-scope access token until they verify.
"""
from __future__ import annotations

import logging
import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import redis.asyncio as redis
from fastapi import FastAPI, HTTPException, status
from passlib.context import CryptContext
from prometheus_fastapi_instrumentator import Instrumentator
from pydantic import BaseModel, EmailStr, Field

from shared.events.schemas import EventType, NotificationRequested, UserCreated
from shared.utils.jwt_util import (
    create_access_token,
    create_refresh_token,
    decode_token,
    is_refresh_jti_active,
    register_refresh_jti,
    revoke_all_refresh_for_user,
    revoke_refresh_jti,
)
from shared.utils.mongo import get_db
from shared.utils.rabbitmq import rabbit

log = logging.getLogger(__name__)
pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
MAX_LOGIN_FAILURES = int(os.getenv("MAX_LOGIN_FAILURES", "5"))
LOGIN_LOCKOUT_SECONDS = int(os.getenv("LOGIN_LOCKOUT_SECONDS", "900"))  # 15 min
LOGIN_FAILURE_WINDOW = int(os.getenv("LOGIN_FAILURE_WINDOW", "900"))    # 15 min
EMAIL_VERIFICATION_TTL = int(os.getenv("EMAIL_VERIFICATION_TTL", "86400"))  # 24h
REQUIRE_EMAIL_VERIFICATION = os.getenv("REQUIRE_EMAIL_VERIFICATION", "false").lower() == "true"

_rds: redis.Redis | None = None


async def rds() -> redis.Redis:
    global _rds
    if _rds is None:
        _rds = redis.from_url(REDIS_URL, decode_responses=True)
    return _rds


@asynccontextmanager
async def lifespan(_: FastAPI):
    await rabbit.connect()
    db = get_db()
    await db.users.create_index("email", unique=True)
    await db.users.create_index("email_verification_token")
    yield
    await rabbit.close()


app = FastAPI(title="auth-service", version="1.1.0", lifespan=lifespan)
Instrumentator().instrument(app).expose(app)


class SignupIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=200)
    full_name: str | None = Field(default=None, max_length=200)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=200)


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class RefreshIn(BaseModel):
    refresh_token: str


class VerifyEmailIn(BaseModel):
    token: str = Field(min_length=8, max_length=128)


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
    status_str = "ok" if all(v == "ok" for v in deps.values()) else "degraded"
    return {"status": status_str, **deps}


async def _login_lock_key(email: str) -> str:
    return f"login:lock:{email.lower()}"


async def _login_fail_key(email: str) -> str:
    return f"login:fail:{email.lower()}"


async def _check_lock(email: str) -> None:
    r = await rds()
    if await r.get(await _login_lock_key(email)):
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "account temporarily locked after too many failed attempts",
        )


async def _record_failure(email: str) -> None:
    r = await rds()
    key = await _login_fail_key(email)
    count = await r.incr(key)
    if count == 1:
        await r.expire(key, LOGIN_FAILURE_WINDOW)
    if count >= MAX_LOGIN_FAILURES:
        await r.setex(await _login_lock_key(email), LOGIN_LOCKOUT_SECONDS, "1")


async def _clear_failures(email: str) -> None:
    r = await rds()
    await r.delete(await _login_fail_key(email))


async def _issue_token_pair(user: dict) -> TokenPair:
    user_id = user["_id"]
    extra = {
        "role": user.get("role", "user"),
        "email": user["email"],
        "is_pro": bool(user.get("is_pro", False)),
        "email_verified": bool(user.get("email_verified", False)),
    }
    access = create_access_token(user_id, extra)
    refresh, jti = create_refresh_token(user_id)
    await register_refresh_jti(user_id, jti)
    return TokenPair(access_token=access, refresh_token=refresh)


@app.post("/api/auth/signup", response_model=TokenPair, status_code=status.HTTP_201_CREATED)
async def signup(data: SignupIn) -> TokenPair:
    db = get_db()
    if await db.users.find_one({"email": data.email}):
        raise HTTPException(status.HTTP_409_CONFLICT, "email already registered")
    user_id = str(uuid4())
    verification_token = secrets.token_urlsafe(32)
    user_doc = {
        "_id": user_id,
        "email": data.email,
        "password_hash": pwd.hash(data.password),
        "full_name": data.full_name,
        "role": "user",
        "email_verified": False,
        "email_verification_token": verification_token,
        "email_verification_sent_at": datetime.now(timezone.utc),
        "created_at": datetime.now(timezone.utc),
    }
    await db.users.insert_one(user_doc)
    await rabbit.publish(
        EventType.USER_CREATED.value,
        UserCreated(user_id=user_id, email=data.email).model_dump(mode="json"),
    )
    # Send verification email via notification-service.
    await rabbit.publish(
        EventType.NOTIFICATION_REQUESTED.value,
        NotificationRequested(
            user_id=user_id,
            channel="email",
            template="verify_email",
            payload={"email": data.email, "token": verification_token},
        ).model_dump(mode="json"),
    )
    return await _issue_token_pair(user_doc)


@app.post("/api/auth/login", response_model=TokenPair)
async def login(data: LoginIn) -> TokenPair:
    await _check_lock(data.email)
    db = get_db()
    user = await db.users.find_one({"email": data.email})
    if not user or not pwd.verify(data.password, user["password_hash"]):
        await _record_failure(data.email)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid credentials")
    if REQUIRE_EMAIL_VERIFICATION and not user.get("email_verified", False):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            "email not verified — check your inbox for the verification link",
        )
    await _clear_failures(data.email)
    return await _issue_token_pair(user)


@app.post("/api/auth/refresh", response_model=TokenPair)
async def refresh(data: RefreshIn) -> TokenPair:
    claims = decode_token(data.refresh_token)
    if claims.get("type") != "refresh":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "wrong token type")
    user_id = claims["sub"]
    jti = claims.get("jti")
    if not jti:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "refresh token missing jti")
    if not await is_refresh_jti_active(user_id, jti):
        # Reuse-detection: a non-active jti means token was already rotated or
        # explicitly revoked. Nuke the family — someone is replaying.
        await revoke_all_refresh_for_user(user_id)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "refresh token reused or revoked")
    db = get_db()
    user = await db.users.find_one({"_id": user_id})
    if not user:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "user no longer exists")
    # Rotate: revoke old jti before issuing new pair.
    await revoke_refresh_jti(user_id, jti)
    return await _issue_token_pair(user)


class LogoutIn(BaseModel):
    refresh_token: str | None = None
    all_sessions: bool = False


@app.post("/api/auth/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(data: LogoutIn):
    if data.refresh_token:
        try:
            claims = decode_token(data.refresh_token)
        except HTTPException:
            return  # Invalid token → nothing to revoke; logout is best-effort.
        user_id = claims.get("sub", "")
        jti = claims.get("jti", "")
        if data.all_sessions and user_id:
            await revoke_all_refresh_for_user(user_id)
        elif user_id and jti:
            await revoke_refresh_jti(user_id, jti)


@app.post("/api/auth/verify-email", status_code=status.HTTP_200_OK)
async def verify_email(data: VerifyEmailIn) -> dict[str, str]:
    db = get_db()
    user = await db.users.find_one({"email_verification_token": data.token})
    if not user:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "invalid or expired verification token")
    sent_at = user.get("email_verification_sent_at")
    if sent_at and sent_at.tzinfo is None:
        sent_at = sent_at.replace(tzinfo=timezone.utc)
    if sent_at and datetime.now(timezone.utc) - sent_at > timedelta(seconds=EMAIL_VERIFICATION_TTL):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "verification token expired")
    await db.users.update_one(
        {"_id": user["_id"]},
        {
            "$set": {"email_verified": True, "email_verified_at": datetime.now(timezone.utc)},
            "$unset": {"email_verification_token": "", "email_verification_sent_at": ""},
        },
    )
    return {"status": "verified"}
