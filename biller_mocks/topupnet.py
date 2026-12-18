import asyncio
import json
import logging
import os
from decimal import Decimal

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException
from pydantic import BaseModel

from biller_integration.signing import signature
from biller_mocks.store import Payments

app = FastAPI(title="TopUpNet mock")
payments = Payments()
logger = logging.getLogger(__name__)
AMOUNT = Decimal("25.00")


class Inquiry(BaseModel):
    mobile: str


class Payment(Inquiry):
    merchant_reference: str
    topup_amount: Decimal


async def complete(reference: str, refused: bool, url: str, secret: str) -> None:
    await asyncio.sleep(float(os.getenv("TOPUPNET_CALLBACK_DELAY_SECONDS", "3")))
    final = {
        "state": "failed" if refused else "success",
        "operator_reference": f"tu-{reference}",
        "reason": "TopUpNet refused the mobile number or amount" if refused else None,
    }
    payments.replace(reference, final)
    body = json.dumps(
        {"event_id": f"tu-final-{reference}", "payment_reference": reference, **final}
    ).encode()
    await deliver(url, body, secret, reference)


async def deliver(url: str, body: bytes, secret: str, reference: str) -> None:
    try:
        async with httpx.AsyncClient(timeout=5, trust_env=False) as client:
            response = await client.post(
                url,
                content=body,
                headers={
                    "Content-Type": "application/json",
                    "X-TopUpNet-Signature": signature(secret, body),
                },
            )
            response.raise_for_status()
    except httpx.HTTPError:
        logger.warning(
            "Callback for %s failed. The final outcome is available through status lookup.",
            reference,
        )


@app.post("/inquiries")
def inquire(body: Inquiry):
    return {"topup_amount": str(AMOUNT)}


@app.post("/payments", status_code=202)
def pay(body: Payment, background: BackgroundTasks):
    secret = os.getenv("TOPUPNET_CALLBACK_SECRET")
    if not secret:
        raise HTTPException(503, "TopUpNet callback secret is not configured")
    reference = body.merchant_reference
    result, new = payments.record(
        reference, {"state": "accepted", "operator_reference": f"tu-{reference}"}
    )
    if new:
        url = os.getenv(
            "TOPUPNET_CALLBACK_URL", "http://127.0.0.1:8000/billers/topupnet/callback"
        )
        background.add_task(
            complete,
            reference,
            body.mobile.startswith("000") or body.topup_amount != AMOUNT,
            url,
            secret,
        )
    return result


@app.get("/payments/{reference}")
def payment_status(reference: str):
    return payments.get(reference, {"state": "unknown"})
