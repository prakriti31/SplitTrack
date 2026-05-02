"""Gateway route resolution + Redis-backed rate limiter — pure in-process.

Loads the gateway via a unique module name so it doesn't collide with
expense-service's app.main already in sys.modules. The rate limiter is
covered with a small in-memory fake Redis (INCR + EXPIRE).
"""
from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "api-gateway" / "app" / "main.py"


def _load_gw():
    spec = importlib.util.spec_from_file_location("tracksplit_gw_main", SRC)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class _FakeRedis:
    def __init__(self):
        self._store: dict[str, int] = {}

    async def incr(self, key: str) -> int:
        self._store[key] = self._store.get(key, 0) + 1
        return self._store[key]

    async def expire(self, key: str, ttl: int) -> bool:
        return True

    async def ping(self) -> bool:
        return True


def test_route_resolution_maps_to_right_service():
    gw = _load_gw()
    assert gw._resolve_upstream("/api/auth/login") == gw.AUTH_URL
    assert gw._resolve_upstream("/api/users/me") == gw.USER_URL
    assert gw._resolve_upstream("/api/people") == gw.USER_URL
    assert gw._resolve_upstream("/api/groups/abc") == gw.USER_URL
    assert gw._resolve_upstream("/api/expenses") == gw.EXPENSE_URL
    assert gw._resolve_upstream("/api/balances") == gw.EXPENSE_URL
    assert gw._resolve_upstream("/api/dashboard") == gw.EXPENSE_URL
    assert gw._resolve_upstream("/api/ai/insights") == gw.AI_URL
    assert gw._resolve_upstream("/api/ai/chat") == gw.AI_URL
    assert gw._resolve_upstream("/api/payments/webhook") == gw.PAYMENT_URL
    assert gw._resolve_upstream("/api/notifications") == gw.NOTIFICATION_URL
    assert gw._resolve_upstream("/api/analytics/summary") == gw.ANALYTICS_URL


def test_route_resolution_returns_none_for_unknown():
    gw = _load_gw()
    assert gw._resolve_upstream("/api/totally-unknown") is None
    assert gw._resolve_upstream("/not-an-api") is None


def _install_fake_redis(gw):
    fake = _FakeRedis()

    async def _rds():
        return fake

    gw.rds = _rds
    return fake


def test_rate_limiter_blocks_after_threshold():
    gw = _load_gw()
    _install_fake_redis(gw)

    async def run():
        for _ in range(3):
            await gw._rate_limit("user-a", 3)
        with pytest.raises(Exception) as exc:
            await gw._rate_limit("user-a", 3)
        assert getattr(exc.value, "status_code", None) == 429

    asyncio.run(run())


def test_rate_limiter_per_key_independent():
    gw = _load_gw()
    _install_fake_redis(gw)

    async def run():
        for _ in range(2):
            await gw._rate_limit("a", 2)
        # `b` has its own bucket, so it should not be blocked.
        await gw._rate_limit("b", 2)
        await gw._rate_limit("b", 2)

    asyncio.run(run())


def test_rate_limiter_fails_open_when_redis_down():
    gw = _load_gw()

    class _Broken:
        async def incr(self, _k):
            raise RuntimeError("redis down")

        async def expire(self, *_):
            return True

    async def _rds():
        return _Broken()

    gw.rds = _rds

    async def run():
        # Should not raise — limiter falls open instead of returning 503.
        await gw._rate_limit("user-x", 1)

    asyncio.run(run())
