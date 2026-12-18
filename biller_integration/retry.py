import argparse
import logging
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from accounts_wallet.errors import Conflict
from biller_integration.gateway import make_adapter
from biller_integration.models import Biller, PaymentStatusCheck
from biller_integration.transport import UpstreamUnavailable
from database import get_engine
from payment_processing.billers import BillerResult, BillerUnavailable, Outcome
from payment_processing.models import Payment, PaymentQuote, PaymentTransition
from payment_processing.policy import get_payment_policy
from payment_processing.service import State, apply_biller_result

logger = logging.getLogger(__name__)
OFFSETS = [timedelta(minutes=value) for value in (1, 5, 15)]
PENDING = (State.UNKNOWN, State.SENT)


@dataclass(frozen=True)
class Claim:
    payment_id: int
    reference: str
    adapter: str
    token: str


def enqueue_due(session: Session, now: datetime) -> None:
    candidates = (
        select(
            Payment.payment_id,
            PaymentTransition.occurred_at,
            PaymentTransition.occurred_at + OFFSETS[0],
        )
        .join(PaymentTransition, PaymentTransition.payment_id == Payment.payment_id)
        .join(PaymentQuote, PaymentQuote.quote_id == Payment.quote_id)
        .join(Biller, Biller.code == PaymentQuote.biller)
        .outerjoin(
            PaymentStatusCheck, PaymentStatusCheck.payment_id == Payment.payment_id
        )
        .where(
            Payment.status.in_(PENDING),
            PaymentTransition.status == Payment.status,
            PaymentTransition.occurred_at <= now - OFFSETS[0],
            PaymentStatusCheck.payment_id.is_(None),
        )
    )
    session.execute(
        insert(PaymentStatusCheck)
        .from_select(["payment_id", "started_at", "due_at"], candidates)
        .on_conflict_do_nothing(index_elements=[PaymentStatusCheck.payment_id])
    )


def claim_due(session: Session, now: datetime, timeout: int) -> Claim | None:
    row = session.execute(
        select(PaymentStatusCheck, Payment.reference, Biller.adapter)
        .select_from(PaymentStatusCheck)
        .join(Payment, Payment.payment_id == PaymentStatusCheck.payment_id)
        .join(PaymentQuote, PaymentQuote.quote_id == Payment.quote_id)
        .join(Biller, Biller.code == PaymentQuote.biller)
        .where(
            Payment.status.in_(PENDING),
            PaymentStatusCheck.due_at <= now,
            or_(
                PaymentStatusCheck.lease_until.is_(None),
                PaymentStatusCheck.lease_until <= now,
            ),
        )
        .order_by(PaymentStatusCheck.due_at, PaymentStatusCheck.payment_id)
        .limit(1)
        .with_for_update(of=PaymentStatusCheck, skip_locked=True)
    ).first()
    if row is None:
        return None
    job, reference, adapter = row
    token = uuid4().hex
    job.lease_token = token
    job.lease_until = now + timedelta(seconds=2 * timeout + 30)
    return Claim(job.payment_id, reference, adapter, token)


def finish_check(
    session: Session, claim: Claim, result: BillerResult | None, now: datetime
) -> None:
    job = session.get(PaymentStatusCheck, claim.payment_id, with_for_update=True)
    if job is None or job.lease_token != claim.token:
        return
    payment = session.get(Payment, claim.payment_id, with_for_update=True)
    job.attempts += 1
    job.lease_token = None
    job.lease_until = None
    if payment.status not in PENDING:
        job.due_at = None
        return
    if result is not None and result.outcome in {Outcome.CONFIRMED, Outcome.REFUSED}:
        apply_biller_result(session, claim.reference, result)
        job.due_at = None
    elif job.attempts == len(OFFSETS):
        # The hold remains in place until reconciliation or later trusted evidence.
        apply_biller_result(session, claim.reference, BillerResult(Outcome.TIMEOUT))
        job.due_at = None
    else:
        job.due_at = max(
            job.started_at + OFFSETS[job.attempts], now + timedelta(seconds=5)
        )


def process_due(
    sessions: sessionmaker, client: httpx.Client, now: datetime, timeout: int
) -> int:
    with sessions.begin() as session:
        enqueue_due(session, now)
    processed = 0
    for _ in range(25):
        with sessions.begin() as session:
            claim = claim_due(session, now, timeout)
        if claim is None:
            break
        try:
            result = make_adapter(claim.adapter, client).status(
                claim.reference, timeout
            )
        except (TimeoutError, UpstreamUnavailable, BillerUnavailable):
            logger.warning("No definitive status for payment %s", claim.reference)
            result = None
        try:
            with sessions.begin() as session:
                finish_check(session, claim, result, now)
        except Conflict:
            logger.exception("Biller status contradicted payment %s", claim.reference)
            with sessions.begin() as session:
                finish_check(session, claim, None, now)
        processed += 1
    return processed


def main() -> None:
    parser = argparse.ArgumentParser(description="Re-query biller payment status")
    parser.add_argument("--once", action="store_true", help="Run one polling pass")
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    sessions = sessionmaker(get_engine())
    with httpx.Client(trust_env=False) as client:
        while True:
            process_due(
                sessions,
                client,
                datetime.now(UTC),
                get_payment_policy().timeout_seconds,
            )
            if arguments.once:
                return
            time.sleep(5)


if __name__ == "__main__":
    main()
