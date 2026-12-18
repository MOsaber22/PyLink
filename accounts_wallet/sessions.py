import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from accounts_wallet.models import AccountSession, User

SESSION_LIFETIME = timedelta(hours=1)


def token_digest(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


def issue_session(session: Session, user_id: int) -> tuple[str, datetime]:
    token = secrets.token_urlsafe(32)
    expires_at = datetime.now(UTC) + SESSION_LIFETIME
    session.add(
        AccountSession(
            token_digest=token_digest(token),
            user_id=user_id,
            expires_at=expires_at,
        )
    )
    return token, expires_at


def authenticate_session(session: Session, token: str) -> User | None:
    return session.scalar(
        select(User)
        .join(AccountSession)
        .where(
            AccountSession.token_digest == token_digest(token),
            AccountSession.expires_at > datetime.now(UTC),
        )
    )


def revoke_session(session: Session, token: str) -> None:
    session.execute(
        delete(AccountSession).where(AccountSession.token_digest == token_digest(token))
    )
