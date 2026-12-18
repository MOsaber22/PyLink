import logging
import os
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from payment_followup.models import Notification
from payment_processing.models import Payment, PaymentEvent, PaymentTransition
from payment_processing.service import State

logger = logging.getLogger(__name__)
RETRY_DELAYS = (15, 60, 300)


def enqueue_notifications(
    session: Session, event: PaymentEvent, transition: PaymentTransition
) -> None:
    payment = session.get(Payment, transition.payment_id)
    reference = payment.reference
    if transition.status == State.COMPLETED:
        message = (
            f"Payment {reference} completed. EGP {payment.quote.total:.2f} charged."
        )
    elif transition.status == State.REFUNDED:
        reason = transition.reason or "The biller refused the payment."
        message = f"Payment {reference} failed. Your held funds were released. {reason}"
    else:
        message = (
            f"Payment {reference} is still being processed. Your funds remain held."
        )
    channels = ("push",) if transition.status == State.UNKNOWN else ("sms", "push")
    session.add_all(
        [
            Notification(
                event_id=event.event_id,
                payment_id=payment.payment_id,
                channel=channel,
                message=message,
                due_at=transition.occurred_at,
            )
            for channel in channels
        ]
    )


def simulated_delivery(notification: Notification) -> bool:
    if notification.channel == "sms" and os.getenv("PAYLINK_SMS_OUTAGE") == "1":
        return False
    logger.info(
        "Simulated %s delivery for notification %s",
        notification.channel,
        notification.notification_id,
    )
    return True


def send_due(
    session: Session,
    now: datetime,
    deliver: Callable[[Notification], bool] = simulated_delivery,
) -> int:
    jobs = session.scalars(
        select(Notification)
        .where(Notification.due_at <= now)
        .order_by(Notification.due_at, Notification.notification_id)
        .limit(25)
        .with_for_update(skip_locked=True)
    ).all()
    for job in jobs:
        delivered = deliver(job)
        job.attempts += 1
        if delivered:
            job.status = "delivered"
            job.delivered_at = now
            job.due_at = None
        elif job.attempts > len(RETRY_DELAYS):
            job.status = "undelivered"
            job.due_at = None
        else:
            job.status = "retrying"
            job.due_at = now + timedelta(seconds=RETRY_DELAYS[job.attempts - 1])
    return len(jobs)
