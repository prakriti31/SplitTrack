"""Minimal smoke tests so CI has something to run."""


def test_sanity():
    assert 1 + 1 == 2


def test_event_schema_roundtrip():
    from shared.events.schemas import EventType, ExpenseCreated

    e = ExpenseCreated(
        expense_id="x",
        user_id="u",
        amount=1.23,
        merchant="m",
        description="d",
    )
    j = e.model_dump(mode="json")
    assert j["event_type"] == EventType.EXPENSE_CREATED.value
    assert j["amount"] == 1.23
