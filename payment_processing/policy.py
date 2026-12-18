import os
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, Field, PositiveInt, model_validator

from accounts_wallet.errors import NotFound

Money = Annotated[Decimal, Field(ge=0, max_digits=10, decimal_places=2)]
Rate = Annotated[Decimal, Field(ge=0, le=1)]


def to_piasters(amount: Decimal) -> Decimal:
    return amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class FixedFee(BaseModel):
    kind: Literal["fixed"]
    fee: Money

    def calculate(self, amount: Decimal) -> Decimal:
        return self.fee


class PercentageFee(BaseModel):
    kind: Literal["percentage"]
    rate: Rate
    minimum: Money

    def calculate(self, amount: Decimal) -> Decimal:
        return max(self.minimum, amount * self.rate)


class TieredFee(BaseModel):
    kind: Literal["tiered"]
    threshold: Money
    lower_fee: Money
    upper_fee: Money

    def calculate(self, amount: Decimal) -> Decimal:
        return self.lower_fee if amount <= self.threshold else self.upper_fee


FeeStrategy = Annotated[
    FixedFee | PercentageFee | TieredFee, Field(discriminator="kind")
]


class Promotion(BaseModel):
    biller: str
    starts_at: AwareDatetime
    ends_at: AwareDatetime

    @model_validator(mode="after")
    def validate_dates(self):
        if self.starts_at >= self.ends_at:
            raise ValueError("Promotion end must follow its start")
        return self


class DailyLimits(BaseModel):
    basic: Money
    verified: Money


class PaymentPolicy(BaseModel):
    minimum_payment: Money
    maximum_payment: Money
    daily_limits: DailyLimits
    velocity_count: PositiveInt
    velocity_window_seconds: PositiveInt
    block_seconds: PositiveInt
    timeout_seconds: PositiveInt
    quote_seconds: PositiveInt
    commission_rate: Rate
    fees: dict[str, FeeStrategy]
    promotion: Promotion | None

    def calculate_fee(
        self, *, biller: str, service: str, amount: Decimal, now: datetime
    ) -> Decimal:
        strategy = self.fees.get(service)
        if strategy is None:
            raise NotFound("No fee rule is configured for that service")
        promo = self.promotion
        if promo and promo.biller == biller and promo.starts_at <= now < promo.ends_at:
            return Decimal("0.00")
        return to_piasters(strategy.calculate(amount))


def get_payment_policy() -> PaymentPolicy:
    configured = os.getenv("PAYLINK_PAYMENT_POLICY")
    path = Path(configured) if configured else Path(__file__).with_name("policy.json")
    return PaymentPolicy.model_validate_json(path.read_bytes())
