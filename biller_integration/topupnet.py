from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from biller_integration.transport import Transport, UpstreamUnavailable, bill_result


@dataclass(frozen=True)
class TopUpNet:
    transport: Transport

    def inquire(self, reference: str, timeout: int) -> Decimal:
        result = self.transport.json(
            "POST", "/inquiries", timeout, payload={"mobile": reference}
        )
        try:
            return Decimal(result["topup_amount"])
        except (InvalidOperation, KeyError, TypeError) as exc:
            raise UpstreamUnavailable("TopUpNet returned an invalid amount") from exc

    def pay(
        self, bill_reference: str, payment_reference: str, amount: Decimal, timeout: int
    ):
        result = self.transport.json(
            "POST",
            "/payments",
            timeout,
            payload={
                "mobile": bill_reference,
                "merchant_reference": payment_reference,
                "topup_amount": str(amount),
            },
        )
        return self.result(result)

    def status(self, payment_reference: str, timeout: int):
        return self.result(
            self.transport.json("GET", f"/payments/{payment_reference}", timeout)
        )

    @staticmethod
    def result(result: dict):
        states = {
            "accepted": "pending",
            "success": "paid",
            "failed": "refused",
            "unknown": "missing",
        }
        state = result.get("state")
        return bill_result(
            states.get(state) if isinstance(state, str) else None,
            result.get("operator_reference"),
            result.get("reason"),
        )
