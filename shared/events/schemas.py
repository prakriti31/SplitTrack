"""RabbitMQ event schemas shared across all services.

Every event is a Pydantic model with a fixed `event_type` discriminator so
consumers can validate and route without ambiguity.
"""
from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal, Optional
from uuid import uuid4

from pydantic import BaseModel, Field


class EventType(str, Enum):
    EXPENSE_CREATED = "expense.created"
    EXPENSE_CATEGORIZED = "expense.categorized"
    PAYMENT_SUCCESS = "payment.success"
    PAYMENT_FAILED = "payment.failed"
    USER_CREATED = "user.created"
    USER_UPDATED = "user.updated"
    NOTIFICATION_REQUESTED = "notification.requested"


class BaseEvent(BaseModel):
    event_id: str = Field(default_factory=lambda: str(uuid4()))
    occurred_at: datetime = Field(default_factory=datetime.utcnow)
    tenant_id: Optional[str] = None
    correlation_id: Optional[str] = None


class ExpenseCreated(BaseEvent):
    event_type: Literal[EventType.EXPENSE_CREATED] = EventType.EXPENSE_CREATED
    expense_id: str
    user_id: str
    amount: float
    currency: str = "USD"
    merchant: Optional[str] = None
    description: Optional[str] = None


class ExpenseCategorized(BaseEvent):
    event_type: Literal[EventType.EXPENSE_CATEGORIZED] = EventType.EXPENSE_CATEGORIZED
    expense_id: str
    user_id: str
    category: str
    confidence: float
    ai_model: str


class PaymentSuccess(BaseEvent):
    event_type: Literal[EventType.PAYMENT_SUCCESS] = EventType.PAYMENT_SUCCESS
    user_id: str
    stripe_customer_id: str
    stripe_subscription_id: Optional[str] = None
    amount: float
    currency: str = "USD"


class PaymentFailed(BaseEvent):
    event_type: Literal[EventType.PAYMENT_FAILED] = EventType.PAYMENT_FAILED
    user_id: str
    stripe_customer_id: str
    reason: str


class UserCreated(BaseEvent):
    event_type: Literal[EventType.USER_CREATED] = EventType.USER_CREATED
    user_id: str
    email: str


class UserUpdated(BaseEvent):
    event_type: Literal[EventType.USER_UPDATED] = EventType.USER_UPDATED
    user_id: str
    changed_fields: list[str]


class NotificationRequested(BaseEvent):
    event_type: Literal[EventType.NOTIFICATION_REQUESTED] = EventType.NOTIFICATION_REQUESTED
    user_id: str
    channel: Literal["email", "webhook", "push"]
    template: str
    payload: dict
