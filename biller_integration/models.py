from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    Identity,
    Integer,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database import Base


class Biller(Base):
    __tablename__ = "billers"

    biller_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    adapter: Mapped[str] = mapped_column(String(40))
    active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    services: Mapped[list["BillerService"]] = relationship(
        order_by="BillerService.code"
    )


class BillerService(Base):
    __tablename__ = "biller_services"
    __table_args__ = (
        UniqueConstraint("biller_code", "code", name="uq_biller_service_code"),
    )

    service_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    biller_code: Mapped[str] = mapped_column(ForeignKey("billers.code"))
    code: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(120))
    service_type: Mapped[str] = mapped_column(String(40))
    required_input: Mapped[str] = mapped_column(String(40))
    reference_format: Mapped[str] = mapped_column(String(12))
    active: Mapped[bool] = mapped_column(Boolean, server_default="true")


class CallbackReceipt(Base):
    __tablename__ = "biller_callback_receipts"

    event_id: Mapped[str] = mapped_column(String(120), primary_key=True)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.payment_id"))
    outcome: Mapped[str] = mapped_column(String(20))
    biller_reference: Mapped[str] = mapped_column(String(120))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class PaymentStatusCheck(Base):
    __tablename__ = "biller_status_checks"

    payment_id: Mapped[int] = mapped_column(
        ForeignKey("payments.payment_id"), primary_key=True
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    attempts: Mapped[int] = mapped_column(Integer, server_default="0")
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    lease_token: Mapped[str | None] = mapped_column(String(32))
