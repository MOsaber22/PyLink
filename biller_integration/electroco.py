import json
import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from biller_integration.signing import request_signature
from biller_integration.transport import (
    Transport,
    UpstreamUnavailable,
    bill_result,
    json_object,
)


@dataclass(frozen=True)
class ElectroCo:
    transport: Transport

    @property
    def use_v2(self) -> bool:
        version = os.getenv("ELECTROCO_API_VERSION", "v2")
        if version not in {"v1", "v2"}:
            raise UpstreamUnavailable("ElectroCo API version must be v1 or v2")
        return version == "v2"

    def signed_call(
        self, method: str, path: str, timeout: int, payload: dict | None = None
    ) -> dict:
        secret = os.getenv("ELECTROCO_SIGNING_SECRET")
        if not secret:
            raise UpstreamUnavailable("ElectroCo v2 signing secret is not configured")
        body = (
            json.dumps(payload, separators=(",", ":")).encode()
            if payload is not None
            else b""
        )
        return json_object(
            self.transport.request(
                method,
                path,
                timeout,
                body=body,
                headers={
                    "Content-Type": "application/json",
                    "X-ElectroCo-Signature": request_signature(
                        secret, method, path, body
                    ),
                },
            )
        )

    def inquire(self, reference: str, timeout: int) -> Decimal:
        if self.use_v2:
            result = self.signed_call(
                "POST", "/v2/lookup", timeout, {"meterNumber": reference}
            )
            piasters = result.get("balancePiasters")
            if type(piasters) is not int:
                raise UpstreamUnavailable(
                    "ElectroCo v2 returned a non-integer piaster balance"
                )
            return Decimal(piasters) / 100
        result = self.transport.json(
            "POST", "/v1/inquiries", timeout, payload={"meter": reference}
        )
        try:
            amount = result.get("amount_egp")
            if not isinstance(amount, str):
                raise UpstreamUnavailable("ElectroCo returned an invalid amount")
            return Decimal(amount)
        except (InvalidOperation, KeyError, TypeError) as exc:
            raise UpstreamUnavailable("ElectroCo returned an invalid amount") from exc

    def pay(
        self, bill_reference: str, payment_reference: str, amount: Decimal, timeout: int
    ):
        if self.use_v2:
            piasters = amount * 100
            if piasters != piasters.to_integral_value():
                raise UpstreamUnavailable("ElectroCo v2 needs an exact piaster amount")
            return self.v2_result(
                self.signed_call(
                    "POST",
                    "/v2/settlements",
                    timeout,
                    {
                        "meterNumber": bill_reference,
                        "merchantPaymentId": payment_reference,
                        "paymentPiasters": int(piasters),
                    },
                )
            )
        result = self.transport.json(
            "POST",
            "/v1/payments",
            timeout,
            payload={
                "meter": bill_reference,
                "request_id": payment_reference,
                "amount_egp": str(amount),
            },
        )
        return bill_result(
            result.get("status"), result.get("reference"), result.get("reason")
        )

    def status(self, payment_reference: str, timeout: int):
        if self.use_v2:
            return self.v2_result(
                self.signed_call("GET", f"/v2/settlements/{payment_reference}", timeout)
            )
        result = self.transport.json(
            "GET", f"/v1/payments/{payment_reference}", timeout
        )
        return bill_result(
            result.get("status"), result.get("reference"), result.get("reason")
        )

    @staticmethod
    def v2_result(result: dict):
        statuses = {"SETTLED": "paid", "DECLINED": "refused", "NOT_FOUND": "missing"}
        code = result.get("resultCode")
        return bill_result(
            statuses.get(code) if isinstance(code, str) else None,
            result.get("settlementId"),
            result.get("failureMessage"),
        )
