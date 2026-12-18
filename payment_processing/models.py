from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database import Base


class PaymentQuote(Base):
    __tablename__ = "payment_quotes"

    quote_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.user_id"))
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.user_id"))
    biller: Mapped[str] = mapped_column(String(40))
    service_code: Mapped[str | None] = mapped_column(String(40))
    bill_reference: Mapped[str] = mapped_column(String(120))
    bill_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    fee: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    total: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    commission: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (
        UniqueConstraint(
            "customer_id", "idempotency_key", name="uq_payment_customer_key"
        ),
        Index("ix_payment_customer_created", "customer_id", "created_at"),
        CheckConstraint(
            "status IN ('Initiated', 'FundsHeld', 'Rejected', 'SentToBiller', "
            "'Completed', 'Failed', 'Unknown', 'Refunded')",
            name="payment_status",
        ),
    )

    payment_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    quote_id: Mapped[int] = mapped_column(
        ForeignKey("payment_quotes.quote_id"), unique=True
    )
    customer_id: Mapped[int] = mapped_column(ForeignKey("users.user_id"))
    wallet_id: Mapped[int] = mapped_column(ForeignKey("wallets.wallet_id"))
    idempotency_key: Mapped[str] = mapped_column(String(120))
    reference: Mapped[str] = mapped_column(String(40), unique=True)
    status: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(String(255))
    biller_reference: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    quote: Mapped[PaymentQuote] = relationship()
    history: Mapped[list["PaymentTransition"]] = relationship(
        order_by="PaymentTransition.transition_id", back_populates="payment"
    )


class PaymentTransition(Base):
    __tablename__ = "payment_transitions"

    transition_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    payment_id: Mapped[int] = mapped_column(
        ForeignKey("payments.payment_id"), index=True
    )
    status: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(String(255))
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    payment: Mapped[Payment] = relationship(back_populates="history")


class PaymentSettlement(Base):
    __tablename__ = "payment_settlements"

    payment_id: Mapped[int] = mapped_column(
        ForeignKey("payments.payment_id"), primary_key=True
    )
    fee_income: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    agent_commission: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class PaymentEvent(Base):
    __tablename__ = "payment_events"

    event_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    transition_id: Mapped[int] = mapped_column(
        ForeignKey("payment_transitions.transition_id"), unique=True
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    transition: Mapped[PaymentTransition] = relationship()
