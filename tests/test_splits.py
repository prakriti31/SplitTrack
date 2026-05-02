"""Unit tests for the ExpenseIn split validator.

These tests exercise every split_type: equal / exact / percentage / share.
They run entirely in-process, no Docker, no network.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "services" / "expense-service"))
from app.main import ExpenseIn  # noqa: E402


# ----------------------------- equal -----------------------------


def test_equal_split_exact_division():
    e = ExpenseIn(amount=100, paid_by="self", participants=["self", "alice", "bob", "carol"])
    assert len(e.splits) == 4
    assert all(s.share == 25 for s in e.splits)
    assert sum(s.share for s in e.splits) == pytest.approx(100)


def test_equal_split_rounding_residual_goes_to_payer():
    # $100 split 3 ways = $33.33 base, 1¢ residual → payer pays $33.34
    e = ExpenseIn(amount=100, paid_by="self", participants=["self", "alice", "bob"])
    shares = {s.person_id: s.share for s in e.splits}
    assert shares["self"] == 33.34
    assert shares["alice"] == 33.33
    assert shares["bob"] == 33.33
    assert round(sum(s.share for s in e.splits), 2) == 100.00


def test_equal_split_rounding_residual_with_non_self_payer():
    e = ExpenseIn(amount=10, paid_by="alice", participants=["self", "alice", "bob"])
    shares = {s.person_id: s.share for s in e.splits}
    # alice paid, so she eats the residual
    assert shares["alice"] == 3.34
    assert shares["self"] == 3.33
    assert shares["bob"] == 3.33


def test_no_participants_becomes_solo_expense():
    # Omitting participants is valid — it models "I bought this for myself".
    e = ExpenseIn(amount=50, split_type="equal")
    assert len(e.splits) == 1
    assert e.splits[0].person_id == "self"
    assert e.splits[0].share == 50


# ----------------------------- exact -----------------------------


def test_exact_split_valid():
    e = ExpenseIn(
        amount=100,
        split_type="exact",
        splits=[{"person_id": "self", "share": 60}, {"person_id": "alice", "share": 40}],
    )
    shares = {s.person_id: s.share for s in e.splits}
    assert shares == {"self": 60, "alice": 40}


def test_exact_split_must_sum_to_amount():
    with pytest.raises(Exception):
        ExpenseIn(
            amount=100,
            split_type="exact",
            splits=[{"person_id": "self", "share": 60}, {"person_id": "alice", "share": 30}],
        )


# ----------------------------- percentage -----------------------------


def test_percentage_split_valid():
    e = ExpenseIn(
        amount=200,
        split_type="percentage",
        splits=[
            {"person_id": "self", "share": 25},
            {"person_id": "alice", "share": 75},
        ],
    )
    shares = {s.person_id: s.share for s in e.splits}
    assert shares == {"self": 50.0, "alice": 150.0}


def test_percentage_split_must_sum_to_100():
    with pytest.raises(Exception):
        ExpenseIn(
            amount=100,
            split_type="percentage",
            splits=[{"person_id": "self", "share": 50}, {"person_id": "alice", "share": 40}],
        )


# ----------------------------- share -----------------------------


def test_share_split_basic():
    # 2 shares : 1 share of $90 → $60 / $30
    e = ExpenseIn(
        amount=90,
        split_type="share",
        splits=[
            {"person_id": "self", "share": 2},
            {"person_id": "alice", "share": 1},
        ],
    )
    shares = {s.person_id: s.share for s in e.splits}
    assert shares["self"] == 60.0
    assert shares["alice"] == 30.0


def test_share_split_four_way_uneven():
    # Driver takes 2 shares, 3 passengers 1 each, on $100 of gas → 40 / 20 / 20 / 20
    e = ExpenseIn(
        amount=100,
        paid_by="self",
        split_type="share",
        splits=[
            {"person_id": "self", "share": 2},
            {"person_id": "p1", "share": 1},
            {"person_id": "p2", "share": 1},
            {"person_id": "p3", "share": 1},
        ],
    )
    shares = {s.person_id: s.share for s in e.splits}
    assert shares["self"] == 40.0
    assert shares["p1"] == 20.0
    assert round(sum(s.share for s in e.splits), 2) == 100.00


def test_share_split_rejects_zero_total():
    with pytest.raises(Exception):
        ExpenseIn(
            amount=50,
            split_type="share",
            splits=[{"person_id": "self", "share": 0}, {"person_id": "alice", "share": 0}],
        )


def test_share_split_rejects_negative():
    with pytest.raises(Exception):
        ExpenseIn(
            amount=50,
            split_type="share",
            splits=[{"person_id": "self", "share": -1}],
        )
