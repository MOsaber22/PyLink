from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints
from pydantic_core import PydanticCustomError


def exact_amount_input(value: object) -> object:
    if isinstance(value, (float, bool)):
        raise PydanticCustomError(
            "money_type", "Send fractional amounts as decimal strings"
        )
    return value


class AccountInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
    ]
    phone: Annotated[
        str, StringConstraints(strip_whitespace=True, pattern=r"^\+?[0-9]{7,19}$")
    ]
    email: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            to_lower=True,
            max_length=160,
            pattern=r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}$",
        ),
    ]
    password: Annotated[
        str, StringConstraints(min_length=8, max_length=128, pattern=r"^[ -~]+$")
    ]


class AccountView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    user_id: int
    full_name: str
    phone: str
    email: str
    role: str
    verification_level: str
    account_status: str
    created_at: datetime


class VerificationInput(BaseModel):
    reason: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)
    ]


class TopUpInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: Annotated[
        Decimal,
        BeforeValidator(exact_amount_input),
        Field(gt=0, max_digits=12, decimal_places=2),
    ]
    reference: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
    ]
    simulate_failure: bool = False


class TopUpView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    top_up_id: int
    reference: str
    amount: Decimal
    method: Literal["card", "agent_cash"]
    status: Literal["completed", "failed"]
    created_at: datetime


class BalanceView(BaseModel):
    wallet_id: int
    currency: str
    available: Decimal
    held: Decimal


class LedgerEntryView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    ledger_entry_id: int
    kind: str
    reference: str
    available_delta: Decimal
    held_delta: Decimal
    created_at: datetime
