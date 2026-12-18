from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, literal_column, select, text
from sqlalchemy.orm import Session

from accounts_wallet.errors import Conflict, InsufficientFunds, InvalidAmount, NotFound
from accounts_wallet.models import Hold, LedgerEntry, TopUp, Wallet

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
    session.flush()
    session.execute(
        text(
            "SELECT paylink_wallet_movement(:wallet, :kind, :reference, :available, :held, :actor, :reason)"
        ),
        {
            "wallet": wallet_id,
            "kind": kind,
            "reference": reference,
            "available": available_delta,
            "held": held_delta,
            "actor": actor_user_id,
            "reason": reason,
        },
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


def _execute_hold(
    session: Session, statement: str, parameters: dict
) -> tuple[Hold | None, str]:
    session.flush()
    row = session.execute(
        select(Hold, literal_column("result"))
        .from_statement(text(statement))
        .execution_options(populate_existing=True),
        parameters,
    ).one()
    if row.result == "wallet_missing":
        raise NotFound("Wallet not found")
    return row[0], row.result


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
    hold, result = _execute_hold(
        session,
        "SELECT result, (reservation).* FROM paylink_wallet_reserve(:wallet, :reference, :amount, :actor)",
        {
            "wallet": wallet_id,
            "reference": payment_reference,
            "amount": amount,
            "actor": actor_user_id,
        },
    )
    if result == "insufficient":
        raise InsufficientFunds("Wallet has insufficient available funds")
    if result == "amount_conflict":
        raise Conflict("Payment reference already has a hold for a different amount")
    assert hold is not None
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
    hold, result = _execute_hold(
        session,
        "SELECT result, (reservation).* FROM paylink_wallet_finish(:wallet, :reference, :actor, :capture, :reason)",
        {
            "wallet": wallet_id,
            "reference": payment_reference,
            "actor": actor_user_id,
            "capture": capture,
            "reason": reason,
        },
    )
    if hold is None:
        raise NotFound("Payment hold not found")
    if result == "status_conflict":
        raise Conflict(f"Payment hold was already {hold.status}")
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
