"""User service — profile, settings, people, groups, Pro account state.

- People search escapes regex specials and anchors via prefix-only match to
  prevent ReDoS and limit user enumeration via timing.
- Pro upgrades, downgrades, and payment failures append to `audit_log` for
  compliance + post-hoc investigation.
"""
from __future__ import annotations

import asyncio
import logging
import re
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Header, HTTPException, Query, Response, status
from prometheus_fastapi_instrumentator import Instrumentator
from pydantic import BaseModel, EmailStr, Field

from shared.events.schemas import EventType, UserUpdated
from shared.utils.mongo import get_db
from shared.utils.rabbitmq import rabbit, seen_event

log = logging.getLogger(__name__)


async def _audit(user_id: str, action: str, detail: dict[str, Any] | None = None) -> None:
    await get_db().audit_log.insert_one({
        "user_id": user_id,
        "action": action,
        "detail": detail or {},
        "at": datetime.now(timezone.utc),
    })


async def _on_event(payload: dict) -> None:
    event_id = str(payload.get("event_id", ""))
    if event_id and await seen_event(event_id, scope="user-service.payments"):
        return
    etype = payload.get("event_type")
    user_id = payload.get("user_id")
    if not user_id:
        return
    db = get_db()
    if etype == EventType.PAYMENT_SUCCESS.value:
        await db.users.update_one(
            {"_id": user_id},
            {"$set": {
                "is_pro": True,
                "pro_since": datetime.now(timezone.utc),
                "stripe_customer_id": payload.get("stripe_customer_id"),
                "stripe_subscription_id": payload.get("stripe_subscription_id"),
            }},
        )
        await _audit(user_id, "pro_upgrade", {
            "stripe_customer_id": payload.get("stripe_customer_id"),
            "stripe_subscription_id": payload.get("stripe_subscription_id"),
            "amount": payload.get("amount"),
        })
        log.info("upgraded user=%s to Pro", user_id)
    elif etype == EventType.PAYMENT_FAILED.value:
        await db.users.update_one(
            {"_id": user_id},
            {"$set": {
                "last_payment_failure": payload.get("reason"),
                "last_payment_failure_at": datetime.now(timezone.utc),
            }},
        )
        await _audit(user_id, "payment_failed", {"reason": payload.get("reason")})


@asynccontextmanager
async def lifespan(_: FastAPI):
    await rabbit.connect()
    db = get_db()
    await db.people.create_index([("user_id", 1), ("name", 1)])
    await db.people.create_index([("user_id", 1), ("email", 1)])
    await db.groups.create_index([("user_id", 1), ("name", 1)])
    await db.audit_log.create_index([("user_id", 1), ("at", -1)])
    task = asyncio.create_task(
        rabbit.consume(
            "user-service.payments",
            [EventType.PAYMENT_SUCCESS.value, EventType.PAYMENT_FAILED.value],
            _on_event,
        )
    )
    yield
    task.cancel()
    await rabbit.close()


app = FastAPI(title="user-service", version="1.1.0", lifespan=lifespan)
Instrumentator().instrument(app).expose(app)


class ProfileOut(BaseModel):
    user_id: str
    email: str
    full_name: str | None = None
    role: str = "user"
    settings: dict[str, Any] = {}
    is_pro: bool = False
    pro_since: datetime | None = None
    last_payment_failure: str | None = None
    email_verified: bool = False


class ProfileUpdate(BaseModel):
    full_name: str | None = Field(default=None, max_length=200)
    settings: dict[str, Any] | None = None


def _require_user(x_user_id: str | None) -> str:
    if not x_user_id:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "missing x-user-id header")
    return x_user_id


@app.get("/health")
async def health() -> dict[str, str]:
    deps = {}
    try:
        await get_db().command("ping")
        deps["mongo"] = "ok"
    except Exception as exc:
        deps["mongo"] = f"down: {exc.__class__.__name__}"
    state = "ok" if all(v == "ok" for v in deps.values()) else "degraded"
    return {"status": state, **deps}


def _profile_from(uid: str, user: dict) -> ProfileOut:
    return ProfileOut(
        user_id=uid,
        email=user["email"],
        full_name=user.get("full_name"),
        role=user.get("role", "user"),
        settings=user.get("settings", {}),
        is_pro=bool(user.get("is_pro", False)),
        pro_since=user.get("pro_since"),
        last_payment_failure=user.get("last_payment_failure"),
        email_verified=bool(user.get("email_verified", False)),
    )


@app.get("/api/users/me", response_model=ProfileOut)
async def me(x_user_id: str | None = Header(default=None)) -> ProfileOut:
    uid = _require_user(x_user_id)
    user = await get_db().users.find_one({"_id": uid})
    if not user:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "user not found")
    return _profile_from(uid, user)


@app.patch("/api/users/me", response_model=ProfileOut)
async def update_me(
    data: ProfileUpdate,
    x_user_id: str | None = Header(default=None),
) -> ProfileOut:
    uid = _require_user(x_user_id)
    update = {k: v for k, v in data.model_dump(exclude_none=True).items()}
    if not update:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "nothing to update")
    result = await get_db().users.find_one_and_update(
        {"_id": uid}, {"$set": update}, return_document=True
    )
    if not result:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "user not found")
    await rabbit.publish(
        EventType.USER_UPDATED.value,
        UserUpdated(user_id=uid, changed_fields=list(update.keys())).model_dump(mode="json"),
    )
    return _profile_from(uid, result)


# ---------------------------------------------------------------------------
# People
# ---------------------------------------------------------------------------


class PersonIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, max_length=40)
    avatar_url: str | None = Field(default=None, max_length=500)


class PersonOut(PersonIn):
    person_id: str
    user_id: str
    created_at: datetime


def _person_out(doc: dict[str, Any]) -> PersonOut:
    return PersonOut(
        person_id=doc["_id"],
        user_id=doc["user_id"],
        name=doc["name"],
        email=doc.get("email"),
        phone=doc.get("phone"),
        avatar_url=doc.get("avatar_url"),
        created_at=doc["created_at"],
    )


@app.get("/api/people", response_model=list[PersonOut])
async def list_people(
    x_user_id: str | None = Header(default=None),
    limit: int = Query(200, le=500),
    skip: int = 0,
    q: str | None = Query(default=None, max_length=80),
) -> list[PersonOut]:
    uid = _require_user(x_user_id)
    query: dict[str, Any] = {"user_id": uid}
    if q:
        # Anchor + escape: prefix-only, no user-controlled regex specials.
        # Prevents ReDoS and limits enumeration latency-side-channels.
        query["name"] = {"$regex": f"^{re.escape(q)}", "$options": "i"}
    cursor = (
        get_db().people.find(query)
        .sort("name", 1).skip(skip).limit(limit).max_time_ms(2000)
    )
    return [_person_out(d) async for d in cursor]


@app.post("/api/people", response_model=PersonOut, status_code=status.HTTP_201_CREATED)
async def create_person(
    data: PersonIn, x_user_id: str | None = Header(default=None)
) -> PersonOut:
    uid = _require_user(x_user_id)
    person_id = str(uuid4())
    doc = {
        "_id": person_id,
        "user_id": uid,
        **data.model_dump(),
        "created_at": datetime.now(timezone.utc),
    }
    await get_db().people.insert_one(doc)
    return _person_out(doc)


@app.get("/api/people/{person_id}", response_model=PersonOut)
async def get_person(person_id: str, x_user_id: str | None = Header(default=None)) -> PersonOut:
    uid = _require_user(x_user_id)
    doc = await get_db().people.find_one({"_id": person_id, "user_id": uid})
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "person not found")
    return _person_out(doc)


@app.patch("/api/people/{person_id}", response_model=PersonOut)
async def update_person(
    person_id: str,
    data: PersonIn,
    x_user_id: str | None = Header(default=None),
) -> PersonOut:
    uid = _require_user(x_user_id)
    update = {k: v for k, v in data.model_dump(exclude_none=True).items()}
    if not update:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "nothing to update")
    doc = await get_db().people.find_one_and_update(
        {"_id": person_id, "user_id": uid}, {"$set": update}, return_document=True
    )
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "person not found")
    return _person_out(doc)


@app.delete(
    "/api/people/{person_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def delete_person(person_id: str, x_user_id: str | None = Header(default=None)):
    uid = _require_user(x_user_id)
    res = await get_db().people.delete_one({"_id": person_id, "user_id": uid})
    if res.deleted_count == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "person not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------------------
# Groups
# ---------------------------------------------------------------------------


class GroupIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    icon: str | None = Field(default=None, max_length=40)
    emoji: str | None = Field(default=None, max_length=10)
    member_ids: list[str] = Field(default_factory=list, max_length=200)


class GroupOut(GroupIn):
    group_id: str
    user_id: str
    created_at: datetime


def _group_out(doc: dict[str, Any]) -> GroupOut:
    return GroupOut(
        group_id=doc["_id"],
        user_id=doc["user_id"],
        name=doc["name"],
        description=doc.get("description"),
        icon=doc.get("icon"),
        emoji=doc.get("emoji"),
        member_ids=doc.get("member_ids", []),
        created_at=doc["created_at"],
    )


@app.get("/api/groups", response_model=list[GroupOut])
async def list_groups(x_user_id: str | None = Header(default=None)) -> list[GroupOut]:
    uid = _require_user(x_user_id)
    cursor = get_db().groups.find({"user_id": uid}).sort("name", 1)
    return [_group_out(d) async for d in cursor]


@app.post("/api/groups", response_model=GroupOut, status_code=status.HTTP_201_CREATED)
async def create_group(data: GroupIn, x_user_id: str | None = Header(default=None)) -> GroupOut:
    uid = _require_user(x_user_id)
    group_id = str(uuid4())
    doc = {
        "_id": group_id,
        "user_id": uid,
        **data.model_dump(),
        "created_at": datetime.now(timezone.utc),
    }
    await get_db().groups.insert_one(doc)
    return _group_out(doc)


@app.get("/api/groups/{group_id}", response_model=GroupOut)
async def get_group(group_id: str, x_user_id: str | None = Header(default=None)) -> GroupOut:
    uid = _require_user(x_user_id)
    doc = await get_db().groups.find_one({"_id": group_id, "user_id": uid})
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "group not found")
    return _group_out(doc)


@app.patch("/api/groups/{group_id}", response_model=GroupOut)
async def update_group(
    group_id: str,
    data: GroupIn,
    x_user_id: str | None = Header(default=None),
) -> GroupOut:
    uid = _require_user(x_user_id)
    update = {k: v for k, v in data.model_dump(exclude_none=True).items()}
    if not update:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "nothing to update")
    doc = await get_db().groups.find_one_and_update(
        {"_id": group_id, "user_id": uid}, {"$set": update}, return_document=True
    )
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "group not found")
    return _group_out(doc)


@app.delete(
    "/api/groups/{group_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
async def delete_group(group_id: str, x_user_id: str | None = Header(default=None)):
    uid = _require_user(x_user_id)
    res = await get_db().groups.delete_one({"_id": group_id, "user_id": uid})
    if res.deleted_count == 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "group not found")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
