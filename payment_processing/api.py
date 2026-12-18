from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints
from sqlalchemy import and_, or_, select

from accounts_wallet.api import AuthenticatedUser, CurrentUser, DatabaseSession
from accounts_wallet.errors import Conflict, NotFound
from accounts_wallet.models import AuditLog, LedgerEntry, User
from accounts_wallet.schemas import LedgerEntryView, exact_amount_input
from payment_processing.billers import BillerGateway, get_biller_gateway
from payment_processing.models import Payment, PaymentQuote
from payment_processing.policy import PaymentPolicy, get_payment_policy
from payment_processing.service import State, quote_payment, submit_payment

router = APIRouter(tags=["Payments"])
Gateway = Annotated[BillerGateway, Depends(get_biller_gateway)]
Policy = Annotated[PaymentPolicy, Depends(get_payment_policy)]
Reference = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)
]


class QuoteInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    biller: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)
    ]
    bill_reference: Reference
    service_code: (
        Annotated[str, StringConstraints(min_length=1, max_length=40)] | None
    ) = None
    customer_id: Annotated[int, Field(gt=0)] | None = None


class QuoteView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    quote_id: int
    biller: str
    service_code: str | None
    bill_reference: str
    bill_amount: Decimal
    fee: Decimal
    total: Decimal
    expires_at: datetime
    approved_at: datetime | None


class PaymentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quote_id: Annotated[int, Field(gt=0)]
    confirmed_total: Annotated[
        Decimal,
        BeforeValidator(exact_amount_input),
        Field(gt=0, max_digits=12, decimal_places=2),
    ]


class PaymentView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    reference: str
    status: State
    reason: str | None
    biller_reference: str | None
    created_at: datetime
    quote: QuoteView


class TransitionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    status: State
    reason: str | None
    occurred_at: datetime


class SupportPaymentView(PaymentView):
    customer_id: int
    history: list[TransitionView]
    wallet_movements: list[LedgerEntryView]


class PaymentAuditView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    action: str
    actor_user_id: int
    created_at: datetime
    reason: str
    ledger_entry_id: int | None


class RestrictionInput(BaseModel):
    blocked: bool
    reason: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)
    ]


class ApprovalInput(BaseModel):
    confirmed_total: Annotated[
        Decimal,
        BeforeValidator(exact_amount_input),
        Field(gt=0, max_digits=12, decimal_places=2),
    ]


@router.post("/payments/quotes", response_model=QuoteView, status_code=201)
def create_quote(
    body: QuoteInput,
    user: CurrentUser,
    session: DatabaseSession,
    policy: Policy,
    gateway: Gateway,
):
    if user.role == "customer" and body.customer_id in (None, user.user_id):
        customer_id = user.user_id
    elif user.role == "agent" and body.customer_id is not None:
        customer_id = body.customer_id
    else:
        raise HTTPException(
            403, "Only customers and agents acting for a customer can request quotes"
        )
    try:
        quote = quote_payment(
            session,
            actor=user,
            customer_id=customer_id,
            biller=body.biller,
            bill_reference=body.bill_reference,
            service_code=body.service_code,
            policy=policy,
            gateway=gateway,
        )
    except TimeoutError as exc:
        raise HTTPException(504, "Biller inquiry timed out") from exc
    response = QuoteView.model_validate(quote)
    session.commit()
    return response


@router.get("/payments/quotes/{quote_id}", response_model=QuoteView)
def read_quote(quote_id: int, user: CurrentUser, session: DatabaseSession):
    quote = session.get(PaymentQuote, quote_id)
    if quote is None or user.user_id not in {quote.actor_id, quote.customer_id}:
        raise NotFound("Payment quote not found")
    return quote


@router.post("/payments/quotes/{quote_id}/approve", response_model=QuoteView)
def approve_quote(
    quote_id: int, body: ApprovalInput, user: CurrentUser, session: DatabaseSession
):
    quote = session.scalar(
        select(PaymentQuote)
        .where(
            PaymentQuote.quote_id == quote_id, PaymentQuote.customer_id == user.user_id
        )
        .with_for_update()
    )
    if quote is None:
        raise NotFound("Payment quote not found")
    now = datetime.now(UTC)
    if quote.expires_at <= now or body.confirmed_total != quote.total:
        raise Conflict("Quote expired or confirmed total does not match the quote")
    if quote.approved_at is None:
        quote.approved_at = now
    response = QuoteView.model_validate(quote)
    session.commit()
    return response


@router.post("/payments", response_model=PaymentView)
def pay(
    body: PaymentInput,
    user: AuthenticatedUser,
    session: DatabaseSession,
    policy: Policy,
    gateway: Gateway,
    idempotency_key: Annotated[
        str, Header(alias="Idempotency-Key", min_length=1, max_length=120)
    ],
):
    key = idempotency_key.strip()
    if not key:
        raise HTTPException(
            422, "Idempotency-Key must contain a non-whitespace character"
        )
    payment = submit_payment(
        session,
        actor=user,
        quote_id=body.quote_id,
        confirmed_total=body.confirmed_total,
        key=key,
        policy=policy,
        gateway=gateway,
    )
    response = PaymentView.model_validate(payment)
    session.commit()
    return response


@router.get("/payments/{reference}", response_model=PaymentView)
def payment_status(reference: str, user: AuthenticatedUser, session: DatabaseSession):
    payment = session.scalar(select(Payment).where(Payment.reference == reference))
    if payment is None or user.user_id not in {
        payment.customer_id,
        payment.quote.actor_id,
    }:
        raise NotFound("Payment not found")
    return payment


@router.get("/support/payments/{reference}", response_model=SupportPaymentView)
def support_payment(reference: str, user: CurrentUser, session: DatabaseSession):
    if user.role not in {"support", "admin"}:
        raise HTTPException(403, "Support access required")
    payment = session.scalar(select(Payment).where(Payment.reference == reference))
    if payment is None:
        raise NotFound("Payment not found")
    movements = session.scalars(
        select(LedgerEntry)
        .where(
            LedgerEntry.reference == reference,
            LedgerEntry.kind.in_(["hold", "capture", "release", "commission"]),
        )
        .order_by(LedgerEntry.ledger_entry_id)
    )
    return SupportPaymentView(
        **PaymentView.model_validate(payment).model_dump(),
        customer_id=payment.customer_id,
        history=[TransitionView.model_validate(step) for step in payment.history],
        wallet_movements=[LedgerEntryView.model_validate(entry) for entry in movements],
    )


@router.get(
    "/support/payments/{reference}/audit", response_model=list[PaymentAuditView]
)
def payment_audit(reference: str, user: CurrentUser, session: DatabaseSession):
    if user.role not in {"support", "admin"}:
        raise HTTPException(403, "Support access required")
    payment_id = session.scalar(
        select(Payment.payment_id).where(Payment.reference == reference)
    )
    if payment_id is None:
        raise NotFound("Payment not found")
    return list(
        session.scalars(
            select(AuditLog)
            .outerjoin(LedgerEntry)
            .where(
                or_(
                    and_(
                        AuditLog.target_type == "payment",
                        AuditLog.target_id == payment_id,
                    ),
                    and_(
                        LedgerEntry.reference == reference,
                        LedgerEntry.kind.in_(
                            (
                                "hold",
                                "capture",
                                "release",
                                "commission",
                            )
                        ),
                    ),
                )
            )
            .order_by(AuditLog.audit_log_id)
        )
    )


@router.put("/support/accounts/{user_id}/restriction")
def change_restriction(
    user_id: int, body: RestrictionInput, user: CurrentUser, session: DatabaseSession
):
    if user.role not in {"support", "admin"} or (
        user.user_id == user_id and body.blocked
    ):
        raise HTTPException(
            403, "Support access required to change another account's restriction"
        )
    target = session.scalar(
        select(User).where(User.user_id == user_id).with_for_update()
    )
    if target is None:
        raise NotFound("Account not found")
    status = "blocked" if body.blocked else "active"
    if target.account_status != status or (
        not body.blocked and target.blocked_until is not None
    ):
        target.account_status = status
        if not body.blocked:
            target.blocked_until = None
        session.add(
            AuditLog(
                actor_user_id=user.user_id,
                action="block_account" if body.blocked else "unblock_account",
                target_type="user",
                target_id=user_id,
                reason=body.reason,
            )
        )
    session.commit()
    return {"user_id": user_id, "account_status": status}
