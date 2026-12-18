import os
import re
from collections.abc import Callable
from decimal import Decimal

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from accounts_wallet.errors import InvalidAmount, NotFound
from biller_integration.aquaco import AquaCo
from biller_integration.electroco import ElectroCo
from biller_integration.models import Biller, BillerService
from biller_integration.topupnet import TopUpNet
from biller_integration.transport import Adapter, Transport, UpstreamUnavailable
from payment_processing.billers import Bill, BillerResult, BillerUnavailable

ADAPTERS: dict[str, tuple[Callable[[Transport], Adapter], str]] = {
    "electroco": (ElectroCo, "http://127.0.0.1:8011"),
    "aquaco": (AquaCo, "http://127.0.0.1:8012"),
    "topupnet": (TopUpNet, "http://127.0.0.1:8013"),
}


def make_adapter(key: str, client: httpx.Client) -> Adapter:
    configuration = ADAPTERS.get(key)
    if configuration is None:
        raise BillerUnavailable("The biller's adapter is not configured")
    factory, default_url = configuration
    base_url = os.getenv(f"PAYLINK_{key.upper()}_URL", default_url)
    return factory(Transport(client, base_url))


class CatalogGateway:
    def __init__(self, session: Session, client: httpx.Client):
        self.session = session
        self.client = client
        self._payment_adapter: Adapter | None = None

    def _active_service(
        self, biller: str, service_code: str | None
    ) -> tuple[Biller, BillerService]:
        services = (
            select(Biller, BillerService)
            .join(BillerService)
            .where(
                Biller.code == biller,
                Biller.active.is_(True),
                BillerService.active.is_(True),
            )
        )
        if service_code is not None:
            services = services.where(BillerService.code == service_code)
        matches = self.session.execute(services.limit(2)).all()
        if not matches:
            raise NotFound("Biller or service is unavailable")
        if len(matches) != 1:
            raise InvalidAmount("Choose a service_code for this biller")
        provider, service = matches[0]
        return provider, service

    def inquire(
        self,
        *,
        biller: str,
        bill_reference: str,
        timeout_seconds: int,
        service_code: str | None = None,
    ) -> Bill:
        provider, service = self._active_service(biller, service_code)
        pattern = (
            r"[0-9]{7,19}"
            if service.reference_format == "digits"
            else r"[A-Za-z0-9_-]{1,120}"
        )
        if re.fullmatch(pattern, bill_reference) is None:
            raise InvalidAmount(f"Invalid {service.required_input}")
        try:
            amount = make_adapter(provider.adapter, self.client).inquire(
                bill_reference, timeout_seconds
            )
        except UpstreamUnavailable as exc:
            raise BillerUnavailable(str(exc)) from exc
        return Bill(service.service_type, amount, service.code)

    def validate_payment(self, *, biller: str, service_code: str | None) -> None:
        provider, _service = self._active_service(biller, service_code)
        self._payment_adapter = make_adapter(provider.adapter, self.client)

    def pay(
        self,
        *,
        biller: str,
        bill_reference: str,
        payment_reference: str,
        amount: Decimal,
        timeout_seconds: int,
    ) -> BillerResult:
        if self._payment_adapter is None:
            raise RuntimeError(
                "Validate the payment's catalog entry before contacting the biller"
            )
        try:
            return self._payment_adapter.pay(
                bill_reference, payment_reference, amount, timeout_seconds
            )
        except UpstreamUnavailable as exc:
            raise TimeoutError("Biller outcome is uncertain") from exc
