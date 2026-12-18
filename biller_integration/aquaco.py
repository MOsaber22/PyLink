from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree as ET

from biller_integration.transport import Transport, UpstreamUnavailable, bill_result


def xml_message(operation: str, fields: dict[str, str]) -> bytes:
    envelope = ET.Element("Envelope")
    body = ET.SubElement(envelope, "Body")
    action = ET.SubElement(body, operation)
    for name, value in fields.items():
        ET.SubElement(action, name).text = value
    return ET.tostring(envelope, encoding="utf-8")


def xml_fields(raw: bytes, operation: str) -> dict[str, str]:
    if len(raw) > 16_384 or b"<!" in raw:
        raise ValueError("Unsupported XML message")
    try:
        action = ET.fromstring(raw).find(f"./Body/{operation}")
    except ET.ParseError as exc:
        raise ValueError("Invalid XML message") from exc
    if action is None:
        raise ValueError("Missing XML operation")
    return {element.tag: element.text or "" for element in action}


@dataclass(frozen=True)
class AquaCo:
    transport: Transport

    def call(
        self, operation: str, fields: dict[str, str], timeout: int
    ) -> dict[str, str]:
        reply = self.transport.request(
            "POST",
            f"/soap/{operation}",
            timeout,
            body=xml_message(operation, fields),
            headers={"Content-Type": "text/xml; charset=utf-8"},
        )
        try:
            return xml_fields(reply.content, f"{operation}Response")
        except ValueError as exc:
            raise UpstreamUnavailable("AquaCo returned invalid XML") from exc

    def inquire(self, reference: str, timeout: int) -> Decimal:
        result = self.call("Inquiry", {"AccountNumber": reference}, timeout)
        try:
            return Decimal(result["BalanceDue"])
        except (InvalidOperation, KeyError) as exc:
            raise UpstreamUnavailable("AquaCo returned an invalid amount") from exc

    def pay(
        self, bill_reference: str, payment_reference: str, amount: Decimal, timeout: int
    ):
        return self.result(
            self.call(
                "Payment",
                {
                    "AccountNumber": bill_reference,
                    "TransactionId": payment_reference,
                    "Amount": str(amount),
                },
                timeout,
            )
        )

    def status(self, payment_reference: str, timeout: int):
        return self.result(
            self.call("Status", {"TransactionId": payment_reference}, timeout)
        )

    @staticmethod
    def result(fields: dict[str, str]):
        statuses = {
            "00": "paid",
            "14": "refused",
            "51": "refused",
            "09": "pending",
            "25": "missing",
        }
        return bill_result(
            statuses.get(fields.get("ResultCode")),
            fields.get("UtilityReference") or None,
            fields.get("ErrorText"),
        )
