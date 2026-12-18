import argparse
import logging
import time
from datetime import UTC, datetime

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from database import get_engine
from payment_followup.events import consume_payment_events
from payment_followup.notifications import enqueue_notifications, send_due
from payment_followup.reconciliation import reconcile_next, track_payment_outcome

logger = logging.getLogger(__name__)


def run_notifications(sessions: sessionmaker) -> None:
    with sessions.begin() as session:
        consume_payment_events(session, "notifications", enqueue_notifications)
    with sessions.begin() as session:
        send_due(session, datetime.now(UTC))


def run_reconciliation(sessions: sessionmaker) -> None:
    with sessions.begin() as session:
        consume_payment_events(session, "reconciliation", track_payment_outcome)
    for _ in range(50):
        with sessions.begin() as session:
            if not reconcile_next(session):
                break


def main() -> None:
    parser = argparse.ArgumentParser(description="Run a PayLink payment event consumer")
    parser.add_argument("worker", choices=("notifications", "reconciliation"))
    parser.add_argument(
        "--once", action="store_true", help="Process one batch and exit"
    )
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    sessions = sessionmaker(get_engine())
    run = run_notifications if args.worker == "notifications" else run_reconciliation
    while True:
        try:
            run(sessions)
        except OperationalError:
            if args.once:
                raise
            logger.warning(
                "PostgreSQL unavailable. Retrying the %s worker.", args.worker
            )
        if args.once:
            return
        time.sleep(2)


if __name__ == "__main__":
    main()
