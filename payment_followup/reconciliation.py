import csv
import hashlib
import io
import json
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from accounts_wallet.errors import AccountWalletError, NotFound
from accounts_wallet.models import AuditLog
from biller_integration.models import Biller
from payment_followup.models import ReconciliationWatch, SettlementBatch
from payment_processing.billers import BillerResult, Outcome
from payment_processing.models import (
    Payment,
    PaymentEvent,
    PaymentQuote,
    PaymentTransition,
)
from payment_processing.service import CAIRO, State, apply_biller_result

CSV_COLUMNS = ("payment_reference", "biller_reference", "amount", "status")
MAX_ROWS = 1000


class InvalidSettlement(AccountWalletError):
    """Invalid biller settlement input."""


def parse_settlement(raw: bytes) -> list[dict[str, str]]:
    try:
        reader = csv.DictReader(
            io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True
        )
        if tuple(reader.fieldnames or ()) != CSV_COLUMNS:
            raise InvalidSettlement(f"CSV columns must be {', '.join(CSV_COLUMNS)}")
        rows = []
        payment_references = set()
        biller_references = set()
        for row in reader:
            if (
                len(rows) >= MAX_ROWS
                or None in row
                or any(value is None for value in row.values())
            ):
                raise InvalidSettlement(
                    f"Invalid CSV row or more than {MAX_ROWS} entries"
                )
            values = {key: value.strip() for key, value in row.items()}
            reference, biller_reference, raw_amount, status = (
                values[column] for column in CSV_COLUMNS
            )
            amount = Decimal(raw_amount)
            if (
                status not in {"confirmed", "refused"}
                or not 1 <= len(reference) <= 40
                or not 1 <= len(biller_reference) <= 120
                or not amount.is_finite()
                or not 0 < amount <= Decimal("9999999999.99")
                or amount != amount.quantize(Decimal("0.01"))
            ):
                raise InvalidSettlement(
                    f"Invalid settlement values on CSV line {reader.line_num}"
                )
            if reference in payment_references or biller_reference in biller_references:
                raise InvalidSettlement(
                    f"Duplicate payment or biller reference on CSV line {reader.line_num}"
                )
            payment_references.add(reference)
            biller_references.add(biller_reference)
            values["amount"] = f"{amount:.2f}"
            rows.append(values)
        return sorted(rows, key=lambda entry: entry["payment_reference"])
    except (UnicodeError, csv.Error, InvalidOperation) as exc:
        raise InvalidSettlement(
            "Invalid UTF-8 settlement CSV or decimal amount"
        ) from exc


def queue_settlement(
    session: Session,
    biller: str,
    settlement_date: date,
    raw: bytes,
    *,
    complete_statement: bool,
    actor_user_id: int | None,
) -> tuple[SettlementBatch, bool]:
    if session.scalar(select(Biller.biller_id).where(Biller.code == biller)) is None:
        raise NotFound("Biller not found")
    rows = parse_settlement(raw)
    normalized = json.dumps(
        [complete_statement, rows], separators=(",", ":"), sort_keys=True
    )
    fingerprint = hashlib.sha256(normalized.encode()).hexdigest()
    inserted = session.scalar(
        insert(SettlementBatch)
        .values(
            biller=biller,
            settlement_date=settlement_date,
            fingerprint=fingerprint,
            complete_statement=complete_statement,
            rows=rows,
            row_count=len(rows),
        )
        .on_conflict_do_nothing(constraint="uq_settlement_batch")
        .returning(SettlementBatch.batch_id)
    )
    if inserted is None:
        batch = session.scalars(
            select(SettlementBatch).where(
                SettlementBatch.biller == biller,
                SettlementBatch.settlement_date == settlement_date,
                SettlementBatch.fingerprint == fingerprint,
            )
        ).one()
        return batch, False
    if actor_user_id is not None:
        session.add(
            AuditLog(
                actor_user_id=actor_user_id,
                action="queue_settlement",
                target_type="settlement_batch",
                target_id=inserted,
                reason="Submitted biller settlement CSV for reconciliation",
            )
        )
    return session.get(SettlementBatch, inserted), True


def track_payment_outcome(
    session: Session, event: PaymentEvent, transition: PaymentTransition
) -> None:
    statement = insert(ReconciliationWatch).values(
        payment_id=transition.payment_id,
        event_id=event.event_id,
        status=transition.status,
    )
    session.execute(
        statement.on_conflict_do_update(
            index_elements=[ReconciliationWatch.payment_id],
            set_={
                "event_id": statement.excluded.event_id,
                "status": statement.excluded.status,
            },
            where=ReconciliationWatch.event_id < statement.excluded.event_id,
        )
    )


def _compare_row(session: Session, batch: SettlementBatch, row: dict[str, str]) -> None:
    reference = row["payment_reference"]
    payment = session.scalar(
        select(Payment).where(Payment.reference == reference).with_for_update()
    )
    confirmed = row["status"] == "confirmed"
    issue = None
    if payment is None:
        issue = "external_only"
    elif payment.quote.biller != batch.biller:
        issue = "biller_mismatch"
    elif payment.quote.bill_amount != Decimal(row["amount"]):
        issue = "amount_mismatch"
    elif (
        payment.biller_reference and payment.biller_reference != row["biller_reference"]
    ):
        issue = "reference_mismatch"
    elif payment.status in {State.UNKNOWN, State.SENT}:
        apply_biller_result(
            session,
            reference,
            BillerResult(
                Outcome.CONFIRMED if confirmed else Outcome.REFUSED,
                row["biller_reference"],
                "Biller settlement confirmed refusal" if not confirmed else None,
            ),
        )
        batch.resolved += 1
    elif (confirmed and payment.status == State.COMPLETED) or (
        not confirmed and payment.status in {State.FAILED, State.REFUNDED}
    ):
        batch.matched += 1
    else:
        issue = "state_mismatch"
    if issue:
        batch.issues = [
            *batch.issues,
            {
                "code": issue,
                "payment_reference": reference,
                "payment_status": payment.status if payment is not None else None,
                "biller_reference": row["biller_reference"],
                "biller_status": row["status"],
            },
        ]


def _missing_payments(session: Session, batch: SettlementBatch) -> list[dict]:
    start = datetime.combine(batch.settlement_date, time.min, CAIRO)
    end = datetime.combine(batch.settlement_date + timedelta(days=1), time.min, CAIRO)
    included = {row["payment_reference"] for row in batch.rows}
    possible = session.execute(
        select(Payment.reference, Payment.status)
        .join(PaymentQuote, PaymentQuote.quote_id == Payment.quote_id)
        .join(PaymentTransition, PaymentTransition.payment_id == Payment.payment_id)
        .where(
            PaymentQuote.biller == batch.biller,
            Payment.status.in_((State.COMPLETED, State.UNKNOWN)),
            PaymentTransition.status == Payment.status,
            PaymentTransition.occurred_at >= start,
            PaymentTransition.occurred_at < end,
        )
        .order_by(Payment.reference)
    )
    return [
        {
            "code": "internal_only",
            "payment_reference": reference,
            "payment_status": status,
        }
        for reference, status in possible
        if reference not in included
    ]


def reconcile_next(session: Session) -> bool:
    batch = session.scalar(
        select(SettlementBatch)
        .where(SettlementBatch.completed_at.is_(None))
        .order_by(SettlementBatch.batch_id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if batch is None:
        return False
    if batch.processed < batch.row_count:
        _compare_row(session, batch, batch.rows[batch.processed])
        batch.processed += 1
    else:
        if batch.complete_statement:
            batch.issues = [*batch.issues, *_missing_payments(session, batch)]
        batch.completed_at = datetime.now(UTC)
    return True
