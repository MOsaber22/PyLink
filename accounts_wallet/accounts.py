from pwdlib import PasswordHash
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from accounts_wallet.errors import Conflict, NotFound
from accounts_wallet.models import AuditLog, User, Wallet

PASSWORD_HASH = PasswordHash.recommended()
DUMMY_PASSWORD_HASH = PASSWORD_HASH.hash("paylink-missing-account")
ACCOUNT_ROLES = ("customer", "agent", "admin", "support")


def create_account(
    session: Session,
    *,
    full_name: str,
    phone: str,
    email: str,
    password: str,
    role: str = "customer",
) -> User:
    if role not in ACCOUNT_ROLES:
        raise ValueError("Unknown account role")

    user = User(
        full_name=full_name.strip(),
        phone=phone.strip(),
        email=email.strip().lower(),
        password_hash=PASSWORD_HASH.hash(password),
        role=role,
        wallet=Wallet(),
    )
    try:
        with session.begin_nested():
            session.add(user)
            session.flush()
    except IntegrityError as exc:
        constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if constraint in {"uq_users_email", "uq_users_phone"}:
            raise Conflict("That email or phone number is already registered") from exc
        raise
    return user


def authenticate(session: Session, email: str, password: str) -> User | None:
    user = session.scalar(select(User).where(User.email == email.strip().lower()))
    stored_hash = user.password_hash if user else DUMMY_PASSWORD_HASH
    if not PASSWORD_HASH.verify(password, stored_hash):
        return None
    return user


def verify_customer(
    session: Session, user_id: int, *, actor_user_id: int, reason: str
) -> User:
    user = session.scalar(select(User).where(User.user_id == user_id).with_for_update())
    if user is None or user.role != "customer":
        raise NotFound("Customer not found")
    if user.verification_level != "verified":
        user.verification_level = "verified"
        session.add(
            AuditLog(
                actor_user_id=actor_user_id,
                action="verify_customer",
                target_type="user",
                target_id=user_id,
                reason=reason,
            )
        )
    return user
