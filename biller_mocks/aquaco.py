import asyncio
import os
from decimal import Decimal, InvalidOperation

from fastapi import FastAPI, HTTPException, Request, Response

from biller_integration.aquaco import xml_fields, xml_message
from biller_mocks.store import Payments

app = FastAPI(title="AquaCo mock")
payments = Payments()
DUE = Decimal("75.00")


@app.post("/soap/{operation}")
async def soap(operation: str, request: Request):
    try:
        fields = xml_fields(await request.body(), operation)
        if operation == "Inquiry":
            fields["AccountNumber"]
            result = {"BalanceDue": str(DUE)}
        elif operation == "Payment":
            reference = fields["TransactionId"]
            amount = Decimal(fields["Amount"])
            if not amount.is_finite() or amount <= 0:
                raise ValueError("Invalid amount")
            overpaid = amount > DUE
            refused = fields["AccountNumber"].startswith("refuse-")
            result, _ = payments.record(
                reference,
                {
                    "ResultCode": "51" if overpaid else "14" if refused else "00",
                    "UtilityReference": f"aq-{reference}",
                    "ErrorText": "Amount exceeds balance due"
                    if overpaid
                    else "Invalid water account"
                    if refused
                    else "",
                },
            )
        elif operation == "Status":
            result = payments.get(fields["TransactionId"], {"ResultCode": "25"})
        else:
            raise HTTPException(404, "Unknown SOAP operation")
    except (KeyError, InvalidOperation, ValueError) as exc:
        raise HTTPException(400, "Invalid SOAP request") from exc
    if operation in {"Inquiry", "Payment"}:
        await asyncio.sleep(float(os.getenv("AQUACO_DELAY_SECONDS", "2")))
    return Response(xml_message(f"{operation}Response", result), media_type="text/xml")
