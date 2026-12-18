import json
from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

import httpx

from payment_processing.billers import BillerResult, Outcome


class UpstreamUnavailable(Exception):
    """A provider response did not establish a verified outcome."""


class Adapter(Protocol):
    def inquire(self, reference: str, timeout: int) -> Decimal: ...
    def pay(
        self, bill_reference: str, payment_reference: str, amount: Decimal, timeout: int
    ) -> BillerResult: ...
    def status(self, payment_reference: str, timeout: int) -> BillerResult: ...


@dataclass(frozen=True)
class Transport:
    client: httpx.Client
    base_url: str

    def request(
        self,
        method: str,
        path: str,
        timeout: int,
        *,
        body: bytes = b"",
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        try:
            response = self.client.request(
                method,
                self.base_url.rstrip("/") + path,
                content=body,
                headers=headers,
                timeout=timeout,
            )
            response.raise_for_status()
        except httpx.TimeoutException as exc:
            raise TimeoutError("Biller request timed out") from exc
        except httpx.HTTPError as exc:
            raise UpstreamUnavailable("Biller HTTP request failed") from exc
        return response

    def json(
        self,
        method: str,
        path: str,
        timeout: int,
        *,
        payload: dict | None = None,
    ) -> dict:
        content = json.dumps(payload).encode() if payload is not None else b""
        return json_object(
            self.request(
                method,
                path,
                timeout,
                body=content,
                headers={"Content-Type": "application/json"},
            )
        )


def json_object(response: httpx.Response) -> dict:
    try:
        payload = response.json()
    except ValueError as exc:
        raise UpstreamUnavailable("Biller returned invalid JSON") from exc
    if not isinstance(payload, dict):
        raise UpstreamUnavailable("Biller returned an unexpected response")
    return payload


def bill_result(
    status: object, reference: object = None, reason: object = None
) -> BillerResult:
    outcomes = {
        "paid": Outcome.CONFIRMED,
        "refused": Outcome.REFUSED,
        "pending": Outcome.ACCEPTED,
        "missing": Outcome.ACCEPTED,
    }
    if not isinstance(status, str) or status not in outcomes:
        raise UpstreamUnavailable("Biller returned an unrecognized payment status")
    if reference is not None and (
        not isinstance(reference, str) or not 0 < len(reference) <= 120
    ):
        raise UpstreamUnavailable("Biller returned an invalid payment reference")
    return BillerResult(
        outcomes[status], reference, str(reason)[:255] if reason else None
    )
