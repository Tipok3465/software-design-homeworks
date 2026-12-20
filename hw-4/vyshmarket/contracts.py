from typing import Annotated, Literal
from uuid import UUID

from fastapi import Header
from pydantic import BaseModel, Field

MAX_BALANCE = 10**15
UserId = Annotated[str, Header(alias="X-User-Id", pattern=r"^[A-Za-z0-9_-]{1,100}$")]
Amount = Annotated[int, Field(strict=True, gt=0, le=MAX_BALANCE)]

PAYMENT_REQUESTS = "payment.requested"
PAYMENT_RESULTS = "payment.completed"


class Deposit(BaseModel):
    amount: Amount


class NewOrder(Deposit):
    description: Annotated[str, Field(min_length=1, max_length=500)]


class PaymentRequested(BaseModel):
    event_id: UUID
    order_id: UUID
    user_id: str
    amount: Amount


class PaymentCompleted(BaseModel):
    event_id: UUID
    order_id: UUID
    success: bool
    reason: Literal["ACCOUNT_NOT_FOUND", "INSUFFICIENT_FUNDS"] | None = None
