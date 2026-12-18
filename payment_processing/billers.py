from collections.abc import Iterator
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Annotated, Protocol

import httpx
from fastapi import Depends
from sqlalchemy.orm import Session

from accounts_wallet.errors import AccountWalletError, NotFound
from database import get_session


class BillerUnavailable(AccountWalletError):
    pass


class Outcome(StrEnum):
    CONFIRMED = "confirmed"
    REFUSED = "refused"
    ACCEPTED = "accepted"
    TIMEOUT = "timeout"


@dataclass(frozen=True)
class Bill:
    service_type: str
    amount: Decimal
    service_code: str | None = None


@dataclass(frozen=True)
class BillerResult:
    outcome: Outcome
    reference: str | None = None
    reason: str | None = None


class BillerGateway(Protocol):
    def inquire(
        self,
        *,
        biller: str,
        bill_reference: str,
        timeout_seconds: int,
        service_code: str | None = None,
    ) -> Bill: ...

    def validate_payment(self, *, biller: str, service_code: str | None) -> None: ...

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
        self,
        *,
        biller: str,
        bill_reference: str,
        timeout_seconds: int,
        service_code: str | None = None,
    ) -> Bill:
        if biller != "electroco":
            raise NotFound("Biller is unavailable in the ElectroCo demo")
        return Bill("electricity", Decimal("50.00"))

    def validate_payment(self, *, biller: str, service_code: str | None) -> None:
        if biller != "electroco":
            raise NotFound("Biller is unavailable in the ElectroCo demo")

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


def get_biller_gateway(
    session: Annotated[Session, Depends(get_session)],
) -> Iterator[BillerGateway]:
    from biller_integration.gateway import CatalogGateway

    with httpx.Client(trust_env=False) as client:
        yield CatalogGateway(session, client)
