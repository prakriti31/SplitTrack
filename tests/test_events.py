"""Event schema round-trip: Pydantic serialize → deserialize must preserve fields."""
from __future__ import annotations

import json
from datetime import datetime

from shared.events.schemas import (
    BaseEvent,
    EventType,
    ExpenseCategorized,
    ExpenseCreated,
    NotificationRequested,
    PaymentFailed,
    PaymentSuccess,
    UserCreated,
    UserUpdated,
)


def test_expense_created_has_correct_discriminator():
    e = ExpenseCreated(expense_id="e1", user_id="u1", amount=42.50, merchant="Starbucks")
    assert e.event_type == EventType.EXPENSE_CREATED
    assert e.event_type.value == "expense.created"


def test_expense_created_json_round_trip():
    e = ExpenseCreated(expense_id="e1", user_id="u1", amount=12.34)
    data = e.model_dump(mode="json")
    as_str = json.dumps(data)
    parsed = json.loads(as_str)
    reconstructed = ExpenseCreated.model_validate(parsed)
    assert reconstructed.amount == 12.34
    assert reconstructed.expense_id == "e1"


def test_base_event_default_event_id_unique():
    a = ExpenseCreated(expense_id="e1", user_id="u1", amount=1.0)
    b = ExpenseCreated(expense_id="e1", user_id="u1", amount=1.0)
    assert a.event_id != b.event_id


def test_base_event_default_occurred_at_populated():
    e = ExpenseCategorized(
        expense_id="e1", user_id="u1", category="Food & Dining", confidence=0.9, ai_model="test"
    )
    assert isinstance(e.occurred_at, datetime)


def test_payment_success_fields():
    e = PaymentSuccess(user_id="u1", stripe_customer_id="cus_1", amount=12.0)
    assert e.event_type.value == "payment.success"
    assert e.currency == "USD"


def test_payment_failed_fields():
    e = PaymentFailed(user_id="u1", stripe_customer_id="cus_1", reason="card declined")
    assert e.event_type.value == "payment.failed"
    assert e.reason == "card declined"


def test_user_created_and_updated():
    a = UserCreated(user_id="u1", email="a@b.c")
    b = UserUpdated(user_id="u1", changed_fields=["full_name"])
    assert a.event_type.value == "user.created"
    assert b.event_type.value == "user.updated"


def test_notification_requested_rejects_invalid_channel():
    import pytest

    with pytest.raises(Exception):
        NotificationRequested(user_id="u1", channel="carrier-pigeon", template="x", payload={})


def test_base_event_correlation_optional():
    e = BaseEvent()
    assert e.correlation_id is None
    assert e.tenant_id is None
