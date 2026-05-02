"""Async MongoDB (motor) client factory shared across services."""
from __future__ import annotations

import os
from functools import lru_cache

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorDatabase

MONGO_URI = os.getenv("MONGO_URI", "mongodb://mongo:27017")
MONGO_DB = os.getenv("MONGO_DB", "tracksplitai")


@lru_cache
def get_client() -> AsyncIOMotorClient:
    return AsyncIOMotorClient(MONGO_URI, uuidRepresentation="standard")


def get_db(name: str | None = None) -> AsyncIOMotorDatabase:
    return get_client()[name or MONGO_DB]
