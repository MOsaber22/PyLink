import hmac
import os
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, StringConstraints, ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError

from accounts_wallet.api import CurrentUser, DatabaseSession
from accounts_wallet.errors import Conflict, NotFound
from accounts_wallet.models import AuditLog
from biller_integration.gateway import ADAPTERS
from biller_integration.models import Biller, BillerService, CallbackReceipt
from biller_integration.signing import signature
from payment_processing.billers import BillerResult, Outcome
from payment_processing.models import Payment, PaymentQuote
from payment_processing.policy import get_payment_policy
from payment_processing.service import apply_biller_result

router = APIRouter(tags=["Billers"])
Code = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
Label = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]
Reference = Annotated[str, StringConstraints(min_length=1, max_length=120)]
Reason = Annotated[str, StringConstraints(max_length=255)]


class BillerInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: Code
    name: Label
    adapter: Code


class ServiceInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: Code
    name: Label
    service_type: Code
    required_input: Code
    reference_format: Literal["text", "digits"]


class BillerChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Label | None = None
    active: bool | None = None


class ServiceChange(BillerChange):
    required_input: Code | None = None
    reference_format: Literal["text", "digits"] | None = None


class ServiceView(ServiceInput):
    model_config = ConfigDict(from_attributes=True)

    active: bool


class BillerView(BaseModel):
    code: str
    name: str
    active: bool
    services: list[ServiceView]


class CallbackInput(BaseModel):
    event_id: Reference
    payment_reference: Reference
    state: Literal["success", "failed"]
    operator_reference: Reference
    reason: Reason | None = None


def _view(biller: Biller, *, active_only: bool = False) -> BillerView:
    return BillerView(
        code=biller.code,
        name=biller.name,
        active=biller.active,
        services=[
            ServiceView.model_validate(service)
            for service in biller.services
            if not active_only or service.active
        ],
    )


def _admin(user: CurrentUser) -> None:
    if user.role != "admin":
        raise HTTPException(403, "Biller administration requires an admin account")


def _audit(
    session: DatabaseSession, actor: CurrentUser, action: str, kind: str, target: int
) -> None:
    session.add(
        AuditLog(
            actor_user_id=actor.user_id,
            action=action,
            target_type=kind,
            target_id=target,
            reason="Admin updated the biller catalog",
        )
    )


def _find_biller(session: DatabaseSession, code: str) -> Biller:
    biller = session.scalar(select(Biller).where(Biller.code == code))
    if biller is None:
        raise NotFound("Biller not found")
    return biller


@router.get("/billers", response_model=list[BillerView])
def list_billers(session: DatabaseSession):
    billers = session.scalars(
        select(Biller).where(Biller.active.is_(True)).order_by(Biller.code)
    )
    return [_view(biller, active_only=True) for biller in billers]


@router.get("/billers/{code}/services", response_model=list[ServiceView])
def list_services(code: str, session: DatabaseSession):
    biller = _find_biller(session, code)
    if not biller.active:
        raise NotFound("Biller is disabled")
    return [service for service in biller.services if service.active]


@router.post("/admin/billers", response_model=BillerView, status_code=201)
def create_biller(body: BillerInput, user: CurrentUser, session: DatabaseSession):
    _admin(user)
    if body.adapter not in ADAPTERS:
        raise HTTPException(422, "Unknown adapter configuration")
    biller = Biller(**body.model_dump())
    session.add(biller)
    try:
        session.flush()
    except IntegrityError as exc:
        raise Conflict("Biller code is already in use") from exc
    _audit(session, user, "create_biller", "biller", biller.biller_id)
    response = _view(biller)
    session.commit()
    return response


@router.patch("/admin/billers/{code}", response_model=BillerView)
def update_biller(
    code: str, body: BillerChange, user: CurrentUser, session: DatabaseSession
):
    _admin(user)
    biller = _find_biller(session, code)
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(biller, field, value)
    _audit(session, user, "update_biller", "biller", biller.biller_id)
    response = _view(biller)
    session.commit()
    return response


@router.post(
    "/admin/billers/{code}/services", response_model=ServiceView, status_code=201
)
def create_service(
    code: str, body: ServiceInput, user: CurrentUser, session: DatabaseSession
):
    _admin(user)
    _find_biller(session, code)
    if body.service_type not in get_payment_policy().fees:
        raise HTTPException(422, "Unknown service fee type")
    service = BillerService(biller_code=code, **body.model_dump())
    session.add(service)
    try:
        session.flush()
    except IntegrityError as exc:
        raise Conflict("Service code is already in use for this biller") from exc
    _audit(session, user, "create_service", "biller_service", service.service_id)
    response = ServiceView.model_validate(service)
    session.commit()
    return response


@router.patch(
    "/admin/billers/{code}/services/{service_code}", response_model=ServiceView
)
def update_service(
    code: str,
    service_code: str,
    body: ServiceChange,
    user: CurrentUser,
    session: DatabaseSession,
):
    _admin(user)
    service = session.scalar(
        select(BillerService).where(
            BillerService.biller_code == code,
            BillerService.code == service_code,
        )
    )
    if service is None:
        raise NotFound("Biller service not found")
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(service, field, value)
    _audit(session, user, "update_service", "biller_service", service.service_id)
    response = ServiceView.model_validate(service)
    session.commit()
    return response


async def callback_body(request: Request) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 8192:
            raise HTTPException(413, "Callback body is too large")
    return bytes(body)


@router.post("/billers/topupnet/callback")
def topupnet_callback(
    raw: Annotated[bytes, Depends(callback_body)],
    session: DatabaseSession,
    supplied: Annotated[str | None, Header(alias="X-TopUpNet-Signature")] = None,
):
    secret = os.getenv("TOPUPNET_CALLBACK_SECRET")
    if (
        not secret
        or not supplied
        or not hmac.compare_digest(signature(secret, raw).encode(), supplied.encode())
    ):
        raise HTTPException(401, "Invalid TopUpNet callback signature")
    try:
        event = CallbackInput.model_validate_json(raw)
    except ValidationError as exc:
        raise HTTPException(422, "Invalid TopUpNet callback payload") from exc
    payment_id = session.scalar(
        select(Payment.payment_id)
        .join(PaymentQuote)
        .join(Biller, Biller.code == PaymentQuote.biller)
        .where(
            Payment.reference == event.payment_reference, Biller.adapter == "topupnet"
        )
    )
    if payment_id is None:
        raise NotFound("TopUpNet payment not found")
    outcome = Outcome.CONFIRMED if event.state == "success" else Outcome.REFUSED
    receipt = session.scalar(
        insert(CallbackReceipt)
        .values(
            event_id=event.event_id,
            payment_id=payment_id,
            outcome=outcome,
            biller_reference=event.operator_reference,
        )
        .on_conflict_do_nothing(index_elements=[CallbackReceipt.event_id])
        .returning(CallbackReceipt.event_id)
    )
    if receipt is None:
        previous = session.get(CallbackReceipt, event.event_id)
        if (previous.payment_id, previous.outcome, previous.biller_reference) != (
            payment_id,
            outcome,
            event.operator_reference,
        ):
            raise Conflict("Callback event ID already used for a different result")
        return {"status": "duplicate"}
    apply_biller_result(
        session,
        event.payment_reference,
        BillerResult(
            outcome,
            event.operator_reference,
            event.reason,
        ),
    )
    session.commit()
    return {"status": "processed"}
