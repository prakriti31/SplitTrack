"""Balance computation unit tests — uses a tiny in-memory stub for Mongo."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "expense-service"))


class _FakeCursor:
    def __init__(self, docs):
        self._docs = list(docs)

    def __aiter__(self):
        self._idx = 0
        return self

    async def __anext__(self):
        if self._idx >= len(self._docs):
            raise StopAsyncIteration
        d = self._docs[self._idx]
        self._idx += 1
        return d


class _FakeCollection:
    def __init__(self, docs):
        self._docs = docs

    def find(self, query, *args, **kwargs):
        return _FakeCursor(
            [d for d in self._docs if all(d.get(k) == v for k, v in query.items())]
        )


class _FakeDB:
    def __init__(self, docs):
        self.expenses = _FakeCollection(docs)


@pytest.mark.asyncio
async def test_balance_self_paid_for_friend():
    from app import main as m

    docs = [
        {
            "user_id": "u1",
            "paid_by": "self",
            "splits": [
                {"person_id": "self", "share": 25},
                {"person_id": "alice", "share": 25},
            ],
        }
    ]
    m.get_db = lambda: _FakeDB(docs)
    bal = await m._compute_balances("u1")
    assert bal.total_owed_to_me == 25.0
    assert bal.total_i_owe == 0.0
    assert bal.net == 25.0


@pytest.mark.asyncio
async def test_balance_friend_paid_for_self():
    from app import main as m

    docs = [
        {
            "user_id": "u1",
            "paid_by": "alice",
            "splits": [
                {"person_id": "self", "share": 40},
                {"person_id": "alice", "share": 40},
            ],
        }
    ]
    m.get_db = lambda: _FakeDB(docs)
    bal = await m._compute_balances("u1")
    assert bal.total_owed_to_me == 0.0
    assert bal.total_i_owe == 40.0
    assert bal.net == -40.0


@pytest.mark.asyncio
async def test_balance_settlement_cancels_out():
    from app import main as m

    docs = [
        {
            "user_id": "u1",
            "paid_by": "self",
            "splits": [
                {"person_id": "self", "share": 25},
                {"person_id": "alice", "share": 25},
            ],
        },
        # Alice pays me back $25 — settlement modeled as her paying me.
        {
            "user_id": "u1",
            "paid_by": "alice",
            "splits": [{"person_id": "self", "share": 25}],
            "is_settlement": True,
        },
    ]
    m.get_db = lambda: _FakeDB(docs)
    bal = await m._compute_balances("u1")
    assert bal.net == pytest.approx(0.0)


@pytest.mark.asyncio
async def test_balance_rolls_up_multiple_friends():
    from app import main as m

    docs = [
        # I owe Bob $10 for lunch
        {
            "user_id": "u1",
            "paid_by": "bob",
            "splits": [{"person_id": "self", "share": 10}, {"person_id": "bob", "share": 10}],
        },
        # Carol owes me $15 for a ticket
        {
            "user_id": "u1",
            "paid_by": "self",
            "splits": [{"person_id": "self", "share": 15}, {"person_id": "carol", "share": 15}],
        },
    ]
    m.get_db = lambda: _FakeDB(docs)
    bal = await m._compute_balances("u1")
    by = {b.person_id: b.net for b in bal.by_person}
    assert by["bob"] == -10.0
    assert by["carol"] == 15.0
    assert bal.total_owed_to_me == 15.0
    assert bal.total_i_owe == 10.0
    assert bal.net == 5.0


@pytest.mark.asyncio
async def test_balance_scoped_by_group():
    from app import main as m

    docs = [
        {"user_id": "u1", "group_id": "g1", "paid_by": "self",
         "splits": [{"person_id": "self", "share": 10}, {"person_id": "bob", "share": 10}]},
        {"user_id": "u1", "group_id": "g2", "paid_by": "self",
         "splits": [{"person_id": "self", "share": 20}, {"person_id": "bob", "share": 20}]},
    ]
    m.get_db = lambda: _FakeDB(docs)
    bal_all = await m._compute_balances("u1")
    assert bal_all.total_owed_to_me == 30.0
    bal_g1 = await m._compute_balances("u1", group_id="g1")
    assert bal_g1.total_owed_to_me == 10.0
