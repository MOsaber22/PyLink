from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from accounts_wallet.api import CurrentUser, DatabaseSession
from accounts_wallet.errors import NotFound
from payment_followup.models import Notification, ReconciliationWatch, SettlementBatch
from payment_followup.reconciliation import queue_settlement
from payment_processing.models import Payment
from payment_processing.service import State

router = APIRouter(tags=["Notifications and Reconciliation"])
MAX_UPLOAD = 256 * 1024


class NotificationView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    notification_id: int
    channel: str
    message: str
    status: str
    attempts: int
    due_at: datetime | None
    delivered_at: datetime | None


class SettlementView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    batch_id: int
    biller: str
    settlement_date: date
    complete_statement: bool
    row_count: int
    processed: int
    matched: int
    resolved: int
    issues: list[dict]
    submitted_at: datetime
    completed_at: datetime | None


def _staff(user: CurrentUser) -> None:
    if user.role not in {"support", "admin"}:
        raise HTTPException(403, "Support or administrator access required")


async def read_csv(request: Request) -> bytes:
    if (
        request.headers.get("content-type", "").partition(";")[0].strip().lower()
        != "text/csv"
    ):
        raise HTTPException(415, "Send a text/csv request body")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_UPLOAD:
            raise HTTPException(413, "Settlement CSV exceeds 256 KiB")
        raw.extend(chunk)
    return bytes(raw)


@router.get("/notifications", response_model=list[NotificationView])
def list_notifications(user: CurrentUser, session: DatabaseSession):
    return list(
        session.scalars(
            select(Notification)
            .join(Payment)
            .where(Payment.customer_id == user.user_id)
            .order_by(Notification.notification_id.desc())
            .limit(100)
        )
    )


@router.get("/support/notifications/{reference}", response_model=list[NotificationView])
def lookup_notifications(reference: str, user: CurrentUser, session: DatabaseSession):
    _staff(user)
    payment_id = session.scalar(
        select(Payment.payment_id).where(Payment.reference == reference)
    )
    if payment_id is None:
        raise NotFound("Payment not found")
    return list(
        session.scalars(
            select(Notification)
            .where(Notification.payment_id == payment_id)
            .order_by(Notification.notification_id)
        )
    )


@router.post(
    "/support/reconciliation/imports", response_model=SettlementView, status_code=201
)
def import_settlement(
    biller: str,
    settlement_date: date,
    raw: Annotated[bytes, Depends(read_csv)],
    user: CurrentUser,
    session: DatabaseSession,
    response: Response,
    complete_statement: bool = False,
):
    _staff(user)
    batch, created = queue_settlement(
        session,
        biller,
        settlement_date,
        raw,
        complete_statement=complete_statement,
        actor_user_id=user.user_id,
    )
    result = SettlementView.model_validate(batch)
    session.commit()
    if not created:
        response.status_code = 200
    return result


@router.get("/support/reconciliation/imports", response_model=list[SettlementView])
def list_settlements(
    user: CurrentUser,
    session: DatabaseSession,
    biller: str | None = None,
    settlement_date: date | None = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
):
    _staff(user)
    query = (
        select(SettlementBatch).order_by(SettlementBatch.batch_id.desc()).limit(limit)
    )
    if biller is not None:
        query = query.where(SettlementBatch.biller == biller)
    if settlement_date is not None:
        query = query.where(SettlementBatch.settlement_date == settlement_date)
    return list(session.scalars(query))


@router.get("/support/reconciliation/imports/{batch_id}", response_model=SettlementView)
def get_settlement(batch_id: int, user: CurrentUser, session: DatabaseSession):
    _staff(user)
    batch = session.get(SettlementBatch, batch_id)
    if batch is None:
        raise NotFound("Settlement import not found")
    return batch


@router.get("/support/reconciliation/pending")
def pending_reconciliation(user: CurrentUser, session: DatabaseSession):
    _staff(user)
    return [
        {"reference": reference, "status": status}
        for reference, status in session.execute(
            select(Payment.reference, Payment.status)
            .join(
                ReconciliationWatch,
                ReconciliationWatch.payment_id == Payment.payment_id,
            )
            .where(
                ReconciliationWatch.status == State.UNKNOWN,
                Payment.status == State.UNKNOWN,
            )
            .order_by(Payment.payment_id)
            .limit(100)
        )
    ]
