from datetime import UTC, datetime, timedelta
from decimal import Decimal
from enum import StrEnum
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from accounts_wallet.errors import Conflict, InsufficientFunds, InvalidAmount, NotFound
from accounts_wallet.models import AuditLog, User
from accounts_wallet.wallet import (
    capture_funds,
    credit_commission,
    hold_funds,
    release_funds,
)
from payment_processing.billers import BillerGateway, BillerResult, Outcome
from payment_processing.models import (
    Payment,
    PaymentEvent,
    PaymentQuote,
    PaymentSettlement,
    PaymentTransition,
)
from payment_processing.policy import PaymentPolicy, to_piasters

CAIRO = ZoneInfo("Africa/Cairo")


class State(StrEnum):
    INITIATED = "Initiated"
    FUNDS_HELD = "FundsHeld"
    REJECTED = "Rejected"
    SENT = "SentToBiller"
    COMPLETED = "Completed"
    FAILED = "Failed"
    UNKNOWN = "Unknown"
    REFUNDED = "Refunded"


TRANSITIONS = {
    State.INITIATED: {State.FUNDS_HELD, State.REJECTED},
    State.FUNDS_HELD: {State.SENT},
    State.SENT: {State.COMPLETED, State.FAILED, State.UNKNOWN},
    State.UNKNOWN: {State.COMPLETED, State.FAILED},
    State.FAILED: {State.REFUNDED},
}
EVENT_STATES = {State.COMPLETED, State.UNKNOWN, State.REFUNDED}
LIMIT_STATES = {State.FUNDS_HELD, State.SENT, State.UNKNOWN, State.COMPLETED}


def _transition(
    session: Session, payment: Payment, state: State, reason: str | None = None
) -> None:
    if state not in TRANSITIONS.get(payment.status, ()):
        raise Conflict(f"Invalid payment transition from {payment.status} to {state}")
    payment.status = state
    payment.reason = reason
    record = PaymentTransition(
        payment_id=payment.payment_id, status=state, reason=reason
    )
    session.add(record)
    if state in EVENT_STATES:
        session.flush()
        session.add(PaymentEvent(transition_id=record.transition_id))


def _blocked(user: User, now: datetime) -> bool:
    return user.account_status != "active" or (
        user.blocked_until is not None and user.blocked_until > now
    )


def _payment_rejection(
    session: Session,
    payment: Payment,
    customer: User,
    actor: User,
    policy: PaymentPolicy,
    now: datetime,
) -> str | None:
    quote = payment.quote
    if _blocked(customer, now) or _blocked(actor, now):
        return "Account is blocked"
    if not policy.minimum_payment <= quote.bill_amount <= policy.maximum_payment:
        return f"Single payment must be between {policy.minimum_payment} and {policy.maximum_payment} EGP"

    start = now.astimezone(CAIRO).replace(hour=0, minute=0, second=0, microsecond=0)
    total = session.scalar(
        select(func.sum(PaymentQuote.bill_amount))
        .join(Payment, Payment.quote_id == PaymentQuote.quote_id)
        .where(
            Payment.customer_id == customer.user_id,
            Payment.created_at >= start,
            Payment.status.in_(LIMIT_STATES),
        )
    ) or Decimal("0.00")
    limit = getattr(policy.daily_limits, customer.verification_level)
    if total + quote.bill_amount > limit:
        return f"Payment exceeds the daily limit of {limit} EGP"

    recent = session.scalar(
        select(func.count())
        .select_from(Payment)
        .where(
            Payment.customer_id == customer.user_id,
            Payment.created_at
            >= now - timedelta(seconds=policy.velocity_window_seconds),
            Payment.payment_id != payment.payment_id,
        )
    )
    if recent >= policy.velocity_count:
        customer.blocked_until = now + timedelta(seconds=policy.block_seconds)
        session.add(
            AuditLog(
                actor_user_id=actor.user_id,
                action="velocity_block",
                target_type="user",
                target_id=customer.user_id,
                reason="Exceeded payment velocity limit",
            )
        )
        return "Account temporarily blocked for exceeding the payment velocity limit"
    return None


def quote_payment(
    session: Session,
    *,
    actor: User,
    customer_id: int,
    biller: str,
    bill_reference: str,
    policy: PaymentPolicy,
    gateway: BillerGateway,
    service_code: str | None = None,
) -> PaymentQuote:
    customer = session.get(User, customer_id)
    if customer is None or customer.role != "customer":
        raise NotFound("Customer not found")
    bill = gateway.inquire(
        biller=biller,
        bill_reference=bill_reference,
        timeout_seconds=policy.timeout_seconds,
        service_code=service_code,
    )
    amount = bill.amount
    if not isinstance(amount, Decimal) or not amount.is_finite() or amount <= 0:
        raise InvalidAmount("Biller returned an invalid amount")
    if amount > Decimal("9999999999.99") or amount != to_piasters(amount):
        raise InvalidAmount("Biller amount is outside the supported EGP precision")
    now = datetime.now(UTC)
    fee = policy.calculate_fee(
        biller=biller, service=bill.service_type, amount=amount, now=now
    )
    if amount + fee > Decimal("9999999999.99"):
        raise InvalidAmount("Payment total is outside the supported EGP range")
    quote = PaymentQuote(
        customer_id=customer_id,
        actor_id=actor.user_id,
        biller=biller,
        service_code=bill.service_code,
        bill_reference=bill_reference,
        bill_amount=to_piasters(amount),
        fee=fee,
        total=to_piasters(amount + fee),
        commission=to_piasters(fee * policy.commission_rate)
        if actor.role == "agent"
        else Decimal("0.00"),
        expires_at=now + timedelta(seconds=policy.quote_seconds),
    )
    session.add(quote)
    session.flush()
    return quote


def submit_payment(
    session: Session,
    *,
    actor: User,
    quote_id: int,
    confirmed_total: Decimal,
    key: str,
    policy: PaymentPolicy,
    gateway: BillerGateway,
) -> Payment:
    quote = session.get(PaymentQuote, quote_id)
    if quote is None or quote.actor_id != actor.user_id:
        raise NotFound("Payment quote not found")
    participants = session.scalars(
        select(User)
        .where(User.user_id.in_({quote.customer_id, actor.user_id}))
        .order_by(User.user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    customer = {user.user_id: user for user in participants}[quote.customer_id]
    existing = session.scalar(
        select(Payment).where(
            Payment.customer_id == quote.customer_id,
            Payment.idempotency_key == key,
        )
    )
    if existing:
        if existing.quote_id != quote_id or confirmed_total != quote.total:
            raise Conflict("Idempotency key already used for a different payment")
        return existing
    if confirmed_total != quote.total:
        raise Conflict("Confirmed total does not match the quote")
    now = datetime.now(UTC)
    if quote.expires_at <= now:
        raise Conflict("Payment quote expired")
    if quote.actor_id != quote.customer_id:
        session.refresh(quote, attribute_names=["approved_at"])
        if quote.approved_at is None:
            raise Conflict("The customer must approve this agent payment quote")
    if (
        session.scalar(select(Payment.payment_id).where(Payment.quote_id == quote_id))
        is not None
    ):
        raise Conflict("Payment quote already used")

    gateway.validate_payment(biller=quote.biller, service_code=quote.service_code)
    payment = Payment(
        quote=quote,
        customer_id=customer.user_id,
        wallet_id=customer.wallet.wallet_id,
        idempotency_key=key,
        reference=uuid4().hex,
        status=State.INITIATED,
        created_at=now,
    )
    session.add(payment)
    session.flush()
    session.add(
        PaymentTransition(payment_id=payment.payment_id, status=State.INITIATED)
    )
    rejection = _payment_rejection(session, payment, customer, actor, policy, now)
    if rejection:
        _transition(session, payment, State.REJECTED, rejection)
        return payment
    try:
        hold_funds(
            session,
            payment.wallet_id,
            payment.reference,
            quote.total,
            actor_user_id=actor.user_id,
        )
    except InsufficientFunds as exc:
        _transition(session, payment, State.REJECTED, str(exc))
        return payment

    _transition(session, payment, State.FUNDS_HELD)
    _transition(session, payment, State.SENT)
    reference, biller, bill_reference, amount = (
        payment.reference,
        quote.biller,
        quote.bill_reference,
        quote.bill_amount,
    )
    session.commit()
    try:
        result = gateway.pay(
            biller=biller,
            bill_reference=bill_reference,
            payment_reference=reference,
            amount=amount,
            timeout_seconds=policy.timeout_seconds,
        )
    except TimeoutError:
        result = BillerResult(Outcome.TIMEOUT)
    return apply_biller_result(session, reference, result)


def apply_biller_result(
    session: Session, reference: str, result: BillerResult
) -> Payment:
    """Apply trusted adapter, retry or settlement evidence in the caller's transaction."""
    payment = session.scalar(
        select(Payment)
        .where(Payment.reference == reference)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if payment is None:
        raise NotFound("Payment not found")
    if result.outcome in {Outcome.ACCEPTED, Outcome.TIMEOUT}:
        if payment.status == State.SENT and result.outcome == Outcome.TIMEOUT:
            _transition(session, payment, State.UNKNOWN, "Biller response timed out")
        elif payment.status == State.SENT and result.reference:
            payment.biller_reference = result.reference
        return payment

    quote = payment.quote
    if result.outcome == Outcome.CONFIRMED:
        if payment.status == State.COMPLETED:
            return payment
        _transition(session, payment, State.COMPLETED)
        capture_funds(
            session, payment.wallet_id, reference, actor_user_id=quote.actor_id
        )
        session.add(
            PaymentSettlement(
                payment_id=payment.payment_id,
                fee_income=quote.fee,
                agent_commission=quote.commission,
            )
        )
        if quote.fee:
            session.add(
                AuditLog(
                    actor_user_id=quote.actor_id,
                    action="recognize_fee",
                    target_type="payment",
                    target_id=payment.payment_id,
                    reason="Service fee earned on biller confirmation",
                )
            )
        if quote.commission:
            agent = session.get(User, quote.actor_id)
            credit_commission(
                session,
                agent.wallet.wallet_id,
                reference,
                quote.commission,
                actor_user_id=agent.user_id,
            )
    elif result.outcome == Outcome.REFUSED:
        if payment.status == State.REFUNDED:
            return payment
        reason = (result.reason or "Biller refused payment")[:255]
        _transition(session, payment, State.FAILED, reason)
        release_funds(
            session,
            payment.wallet_id,
            reference,
            actor_user_id=quote.actor_id,
            reason=reason,
        )
        _transition(session, payment, State.REFUNDED, reason)
    else:
        raise Conflict("Unrecognized biller outcome")
    if result.reference:
        payment.biller_reference = result.reference
    return payment
