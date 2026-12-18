from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Protocol

from accounts_wallet.errors import NotFound


class Outcome(StrEnum):
    CONFIRMED = "confirmed"
    REFUSED = "refused"
    ACCEPTED = "accepted"
    TIMEOUT = "timeout"


@dataclass(frozen=True)
class Bill:
    service_type: str
    amount: Decimal


@dataclass(frozen=True)
class BillerResult:
    outcome: Outcome
    reference: str | None = None
    reason: str | None = None


class BillerGateway(Protocol):
    def inquire(
        self, *, biller: str, bill_reference: str, timeout_seconds: int
    ) -> Bill: ...

    def pay(
        self,
        *,
        biller: str,
        bill_reference: str,
        payment_reference: str,
        amount: Decimal,
        timeout_seconds: int,
    ) -> BillerResult: ...


class DemoElectroCo:
    """Local fixed-amount adapter until the Biller Integration module is connected."""

    def inquire(
        self, *, biller: str, bill_reference: str, timeout_seconds: int
    ) -> Bill:
        if biller != "electroco":
            raise NotFound("Biller is unavailable in the ElectroCo demo")
        return Bill("electricity", Decimal("50.00"))

    def pay(
        self,
        *,
        biller: str,
        bill_reference: str,
        payment_reference: str,
        amount: Decimal,
        timeout_seconds: int,
    ) -> BillerResult:
        return BillerResult(Outcome.CONFIRMED, reference=f"demo-{payment_reference}")


def get_biller_gateway() -> BillerGateway:
    return DemoElectroCo()
