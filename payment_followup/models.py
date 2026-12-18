from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from database import Base


class PaymentEventReceipt(Base):
    __tablename__ = "payment_event_receipts"

    consumer: Mapped[str] = mapped_column(String(30), primary_key=True)
    event_id: Mapped[int] = mapped_column(
        ForeignKey("payment_events.event_id"), primary_key=True
    )
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Notification(Base):
    __tablename__ = "notifications"
    __table_args__ = (
        UniqueConstraint("event_id", "channel", name="uq_notification_event_channel"),
    )

    notification_id: Mapped[int] = mapped_column(
        BigInteger, Identity(), primary_key=True
    )
    event_id: Mapped[int] = mapped_column(ForeignKey("payment_events.event_id"))
    payment_id: Mapped[int] = mapped_column(
        ForeignKey("payments.payment_id"), index=True
    )
    channel: Mapped[str] = mapped_column(String(10))
    message: Mapped[str] = mapped_column(String(440))
    status: Mapped[str] = mapped_column(String(20), server_default="queued")
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReconciliationWatch(Base):
    __tablename__ = "reconciliation_watch"

    payment_id: Mapped[int] = mapped_column(
        ForeignKey("payments.payment_id"), primary_key=True
    )
    event_id: Mapped[int] = mapped_column(ForeignKey("payment_events.event_id"))
    status: Mapped[str] = mapped_column(String(20))


class SettlementBatch(Base):
    __tablename__ = "settlement_batches"
    __table_args__ = (
        UniqueConstraint(
            "biller", "settlement_date", "fingerprint", name="uq_settlement_batch"
        ),
    )

    batch_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    biller: Mapped[str] = mapped_column(ForeignKey("billers.code"))
    settlement_date: Mapped[date] = mapped_column(Date)
    fingerprint: Mapped[str] = mapped_column(String(64))
    complete_statement: Mapped[bool] = mapped_column(Boolean)
    rows: Mapped[list[dict]] = mapped_column(JSONB)
    row_count: Mapped[int] = mapped_column(Integer)
    processed: Mapped[int] = mapped_column(Integer, server_default="0")
    matched: Mapped[int] = mapped_column(Integer, server_default="0")
    resolved: Mapped[int] = mapped_column(Integer, server_default="0")
    issues: Mapped[list[dict]] = mapped_column(JSONB, server_default="[]")
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), index=True
    )
