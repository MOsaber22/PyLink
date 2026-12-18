from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from accounts_wallet.errors import Conflict, InsufficientFunds, InvalidAmount, NotFound
from accounts_wallet.models import AuditLog, Hold, LedgerEntry, TopUp, Wallet

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
MAX_AMOUNT = Decimal("9999999999.99")


@dataclass(frozen=True)
class Balance:
    available: Decimal
    held: Decimal


def _money(amount: Decimal) -> Decimal:
    if (
        not isinstance(amount, Decimal)
        or not amount.is_finite()
        or not ZERO < amount <= MAX_AMOUNT
    ):
        raise InvalidAmount(
            "Amount must be a positive decimal within the supported range"
        )
    exact = amount.quantize(CENT)
    if exact != amount:
        raise InvalidAmount("Amount must be an exact number of piasters")
    return exact


def _lock_wallet(session: Session, wallet_id: int) -> Wallet:
    wallet = session.scalar(
        select(Wallet).where(Wallet.wallet_id == wallet_id).with_for_update()
    )
    if wallet is None:
        raise NotFound("Wallet not found")
    return wallet


def get_balance(session: Session, wallet_id: int) -> Balance:
    available, held = session.execute(
        select(
            func.sum(LedgerEntry.available_delta), func.sum(LedgerEntry.held_delta)
        ).where(LedgerEntry.wallet_id == wallet_id)
    ).one()
    return Balance(available or ZERO, held or ZERO)


def get_history(
    session: Session, wallet_id: int, *, limit: int, before: int | None = None
) -> list[LedgerEntry]:
    query = select(LedgerEntry).where(LedgerEntry.wallet_id == wallet_id)
    if before is not None:
        query = query.where(LedgerEntry.ledger_entry_id < before)
    return list(
        session.scalars(query.order_by(LedgerEntry.ledger_entry_id.desc()).limit(limit))
    )


def _record_movement(
    session: Session,
    wallet_id: int,
    *,
    kind: str,
    reference: str,
    available_delta: Decimal,
    held_delta: Decimal,
    actor_user_id: int,
    reason: str,
) -> None:
    entry = LedgerEntry(
        wallet_id=wallet_id,
        kind=kind,
        reference=reference,
        available_delta=available_delta,
        held_delta=held_delta,
    )
    session.add(entry)
    session.flush()
    session.add(
        AuditLog(
            actor_user_id=actor_user_id,
            action=kind,
            target_type="wallet",
            target_id=wallet_id,
            reason=reason,
            ledger_entry_id=entry.ledger_entry_id,
        )
    )


def top_up(
    session: Session,
    wallet_id: int,
    amount: Decimal,
    *,
    method: str,
    reference: str,
    actor_user_id: int,
    accepted: bool,
) -> TopUp:
    amount = _money(amount)
    _lock_wallet(session, wallet_id)
    status = "completed" if accepted else "failed"
    existing = session.scalar(
        select(TopUp).where(TopUp.wallet_id == wallet_id, TopUp.reference == reference)
    )
    if existing is not None:
        intended = (amount, method, status, actor_user_id)
        if (
            existing.amount,
            existing.method,
            existing.status,
            existing.actor_user_id,
        ) != intended:
            raise Conflict("Top-up reference already used for a different request")
        return existing

    result = TopUp(
        wallet_id=wallet_id,
        amount=amount,
        method=method,
        reference=reference,
        actor_user_id=actor_user_id,
        status=status,
    )
    session.add(result)
    if accepted:
        _record_movement(
            session,
            wallet_id,
            kind="top_up",
            reference=reference,
            available_delta=amount,
            held_delta=ZERO,
            actor_user_id=actor_user_id,
            reason=f"Accepted simulated {method} top-up",
        )
    session.flush()
    return result


def credit_commission(
    session: Session,
    wallet_id: int,
    payment_reference: str,
    amount: Decimal,
    *,
    actor_user_id: int,
) -> None:
    """Credit the agent in the caller's payment settlement transaction."""
    amount = _money(amount)
    _lock_wallet(session, wallet_id)
    existing = session.scalar(
        select(LedgerEntry).where(
            LedgerEntry.wallet_id == wallet_id,
            LedgerEntry.kind == "commission",
            LedgerEntry.reference == payment_reference,
        )
    )
    if existing is not None:
        if existing.available_delta != amount:
            raise Conflict(
                "Payment reference already has a different commission amount"
            )
        return
    _record_movement(
        session,
        wallet_id,
        kind="commission",
        reference=payment_reference,
        available_delta=amount,
        held_delta=ZERO,
        actor_user_id=actor_user_id,
        reason="Agent commission for completed payment",
    )


def _find_hold(session: Session, wallet_id: int, payment_reference: str) -> Hold | None:
    return session.scalar(
        select(Hold).where(
            Hold.wallet_id == wallet_id, Hold.payment_reference == payment_reference
        )
    )


def hold_funds(
    session: Session,
    wallet_id: int,
    payment_reference: str,
    amount: Decimal,
    *,
    actor_user_id: int,
) -> Hold:
    """Reserve funds in the caller's transaction using the stable payment reference."""
    amount = _money(amount)
    _lock_wallet(session, wallet_id)
    existing = _find_hold(session, wallet_id, payment_reference)
    if existing is not None:
        if existing.amount != amount:
            raise Conflict(
                "Payment reference already has a hold for a different amount"
            )
        return existing
    if get_balance(session, wallet_id).available < amount:
        raise InsufficientFunds("Wallet has insufficient available funds")

    hold = Hold(wallet_id=wallet_id, payment_reference=payment_reference, amount=amount)
    session.add(hold)
    _record_movement(
        session,
        wallet_id,
        kind="hold",
        reference=payment_reference,
        available_delta=-amount,
        held_delta=amount,
        actor_user_id=actor_user_id,
        reason="Reserved funds for payment",
    )
    return hold


def _finalize_hold(
    session: Session,
    wallet_id: int,
    payment_reference: str,
    *,
    actor_user_id: int,
    capture: bool,
    reason: str,
) -> Hold:
    _lock_wallet(session, wallet_id)
    hold = _find_hold(session, wallet_id, payment_reference)
    if hold is None:
        raise NotFound("Payment hold not found")
    status = "captured" if capture else "released"
    if hold.status == status:
        return hold
    if hold.status != "held":
        raise Conflict(f"Payment hold was already {hold.status}")

    hold.status = status
    hold.finalized_at = datetime.now(UTC)
    _record_movement(
        session,
        wallet_id,
        kind="capture" if capture else "release",
        reference=payment_reference,
        available_delta=ZERO if capture else hold.amount,
        held_delta=-hold.amount,
        actor_user_id=actor_user_id,
        reason=reason,
    )
    return hold


def capture_funds(
    session: Session, wallet_id: int, payment_reference: str, *, actor_user_id: int
) -> Hold:
    return _finalize_hold(
        session,
        wallet_id,
        payment_reference,
        actor_user_id=actor_user_id,
        capture=True,
        reason="Biller confirmed payment",
    )


def release_funds(
    session: Session,
    wallet_id: int,
    payment_reference: str,
    *,
    actor_user_id: int,
    reason: str = "Payment confirmed failed",
) -> Hold:
    return _finalize_hold(
        session,
        wallet_id,
        payment_reference,
        actor_user_id=actor_user_id,
        capture=False,
        reason=reason,
    )
