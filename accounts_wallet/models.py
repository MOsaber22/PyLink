from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    LargeBinary,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from database import Base


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("phone", name="uq_users_phone"),
        UniqueConstraint("email", name="uq_users_email"),
        CheckConstraint(
            "role IN ('customer', 'agent', 'admin', 'support')", name="user_role"
        ),
        CheckConstraint(
            "verification_level IN ('basic', 'verified')", name="verification_level"
        ),
    )

    user_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    full_name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(20))
    email: Mapped[str] = mapped_column(String(160))
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20), server_default="customer")
    verification_level: Mapped[str] = mapped_column(String(20), server_default="basic")
    account_status: Mapped[str] = mapped_column(String(20), server_default="active")
    blocked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    wallet: Mapped["Wallet"] = relationship(back_populates="user")


class Wallet(Base):
    __tablename__ = "wallets"

    wallet_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.user_id"), unique=True)
    currency: Mapped[str] = mapped_column(String(3), server_default="EGP")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    user: Mapped[User] = relationship(back_populates="wallet")


class AccountSession(Base):
    __tablename__ = "account_sessions"

    token_digest: Mapped[bytes] = mapped_column(LargeBinary(32), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.user_id", ondelete="CASCADE")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class TopUp(Base):
    __tablename__ = "top_ups"
    __table_args__ = (
        UniqueConstraint("wallet_id", "reference", name="uq_top_up_reference"),
        CheckConstraint("amount > 0", name="top_up_positive"),
        CheckConstraint("method IN ('card', 'agent_cash')", name="top_up_method"),
        CheckConstraint("status IN ('completed', 'failed')", name="top_up_status"),
    )

    top_up_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    wallet_id: Mapped[int] = mapped_column(ForeignKey("wallets.wallet_id"))
    actor_user_id: Mapped[int] = mapped_column(ForeignKey("users.user_id"))
    reference: Mapped[str] = mapped_column(String(120))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    method: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Hold(Base):
    __tablename__ = "holds"
    __table_args__ = (
        UniqueConstraint(
            "wallet_id", "payment_reference", name="uq_wallet_payment_hold"
        ),
        CheckConstraint("amount > 0", name="hold_positive"),
        CheckConstraint(
            "status IN ('held', 'captured', 'released')", name="hold_status"
        ),
    )

    hold_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    wallet_id: Mapped[int] = mapped_column(ForeignKey("wallets.wallet_id"))
    payment_reference: Mapped[str] = mapped_column(String(120))
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    status: Mapped[str] = mapped_column(String(20), server_default="held")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LedgerEntry(Base):
    __tablename__ = "ledger_entries"
    __table_args__ = (
        UniqueConstraint(
            "wallet_id", "kind", "reference", name="uq_wallet_ledger_movement"
        ),
        CheckConstraint(
            "(kind IN ('top_up', 'commission') AND available_delta > 0 AND held_delta = 0) OR "
            "(kind = 'hold' AND held_delta > 0 AND available_delta = -held_delta) OR "
            "(kind = 'capture' AND available_delta = 0 AND held_delta < 0) OR "
            "(kind = 'release' AND available_delta > 0 AND held_delta = -available_delta)",
            name="ledger_movement_shape",
        ),
    )

    ledger_entry_id: Mapped[int] = mapped_column(
        BigInteger, Identity(), primary_key=True
    )
    wallet_id: Mapped[int] = mapped_column(ForeignKey("wallets.wallet_id"))
    kind: Mapped[str] = mapped_column(String(20))
    reference: Mapped[str] = mapped_column(String(120))
    available_delta: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    held_delta: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class AuditLog(Base):
    __tablename__ = "audit_logs"

    audit_log_id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    actor_user_id: Mapped[int] = mapped_column(ForeignKey("users.user_id"))
    action: Mapped[str] = mapped_column(String(100))
    target_type: Mapped[str] = mapped_column(String(40))
    target_id: Mapped[int] = mapped_column(BigInteger)
    reason: Mapped[str] = mapped_column(String(255))
    ledger_entry_id: Mapped[int | None] = mapped_column(
        ForeignKey("ledger_entries.ledger_entry_id"), unique=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
