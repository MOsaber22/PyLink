from collections.abc import Callable

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from payment_followup.models import PaymentEventReceipt
from payment_processing.models import PaymentEvent, PaymentTransition


def consume_payment_events(
    session: Session,
    consumer: str,
    handler: Callable[[Session, PaymentEvent, PaymentTransition], None],
) -> int:
    events = session.execute(
        select(PaymentEvent, PaymentTransition)
        .join(
            PaymentTransition,
            PaymentTransition.transition_id == PaymentEvent.transition_id,
        )
        .outerjoin(
            PaymentEventReceipt,
            and_(
                PaymentEventReceipt.event_id == PaymentEvent.event_id,
                PaymentEventReceipt.consumer == consumer,
            ),
        )
        .where(PaymentEventReceipt.event_id.is_(None))
        .order_by(PaymentEvent.event_id)
        .limit(25)
        .with_for_update(of=PaymentEvent, skip_locked=True)
    ).all()
    for event, transition in events:
        if session.get(PaymentEventReceipt, (consumer, event.event_id)) is not None:
            continue
        handler(session, event, transition)
        session.add(PaymentEventReceipt(consumer=consumer, event_id=event.event_id))
    return len(events)
