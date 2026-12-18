import asyncio
import hmac
import os
from decimal import Decimal

from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from biller_integration.signing import request_signature
from biller_mocks.store import Payments

app = FastAPI(title="ElectroCo mock")
payments = Payments()
DUE = Decimal("50.00")


class Inquiry(BaseModel):
    meter: str


class Payment(Inquiry):
    request_id: str
    amount_egp: Decimal


async def process(reference: str, meter: str, amount: Decimal) -> dict:
    accepted = amount == DUE and not meter.startswith("refuse-")
    result = {
        "status": "paid" if accepted else "refused",
        "reference": f"ec-{reference}",
        "reason": None if accepted else "ElectroCo refused the bill",
    }
    saved, new = payments.record(reference, result)
    if new and meter.startswith("slow-"):
        await asyncio.sleep(float(os.getenv("ELECTROCO_SLOW_SECONDS", "12")))
    return saved


@app.post("/v1/inquiries")
def inquire(body: Inquiry):
    return {"amount_egp": str(DUE)}


@app.post("/v1/payments")
async def pay(body: Payment):
    return await process(body.request_id, body.meter, body.amount_egp)


@app.get("/v1/payments/{reference}")
def payment_status(reference: str):
    return payments.get(reference, {"status": "missing"})


class V2Inquiry(BaseModel):
    meterNumber: str


class V2Payment(V2Inquiry):
    merchantPaymentId: str
    paymentPiasters: int = Field(strict=True, gt=0)


async def require_signature(request: Request) -> None:
    secret = os.getenv("ELECTROCO_SIGNING_SECRET")
    if not secret:
        raise HTTPException(503, "ElectroCo signing secret is not configured")
    provided = request.headers.get("X-ElectroCo-Signature", "")
    expected = request_signature(
        secret, request.method, request.url.path, await request.body()
    )
    if not hmac.compare_digest(provided.encode(), expected.encode()):
        raise HTTPException(401, "Invalid ElectroCo signature")


def v2_reply(result: dict) -> dict:
    codes = {"paid": "SETTLED", "refused": "DECLINED", "missing": "NOT_FOUND"}
    return {
        "resultCode": codes[result["status"]],
        "settlementId": result.get("reference"),
        "failureMessage": result.get("reason"),
    }


@app.post("/v2/lookup", dependencies=[Depends(require_signature)])
def inquire_v2(body: V2Inquiry):
    return {"balancePiasters": int(DUE * 100)}


@app.post("/v2/settlements", dependencies=[Depends(require_signature)])
async def pay_v2(body: V2Payment):
    result = await process(
        body.merchantPaymentId, body.meterNumber, Decimal(body.paymentPiasters) / 100
    )
    return v2_reply(result)


@app.get("/v2/settlements/{reference}", dependencies=[Depends(require_signature)])
def payment_status_v2(reference: str):
    return v2_reply(payments.get(reference, {"status": "missing"}))
