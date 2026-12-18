import os
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, func, or_, select
from sqlalchemy.orm import sessionmaker

from accounts_wallet.models import AuditLog, LedgerEntry


@pytest.fixture(scope="module")
def postgres_sessions():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL integration tests")

    schema = f"paylink_test_{uuid4().hex}"
    admin_engine = create_engine(url)
    engine = create_engine(url, connect_args={"options": f"-c search_path={schema}"})
    try:
        with admin_engine.begin() as connection:
            connection.exec_driver_sql(f'CREATE SCHEMA "{schema}"')
        try:
            with engine.begin() as connection:
                config = Config("alembic.ini")
                config.attributes["connection"] = connection
                command.upgrade(config, "head")
            sessions = sessionmaker(engine)
            yield sessions
            with sessions() as session:
                unaudited = session.scalar(
                    select(func.count())
                    .select_from(LedgerEntry)
                    .outerjoin(
                        AuditLog,
                        AuditLog.ledger_entry_id == LedgerEntry.ledger_entry_id,
                    )
                    .where(
                        or_(
                            AuditLog.actor_user_id.is_(None),
                            AuditLog.created_at.is_(None),
                            func.trim(AuditLog.reason) == "",
                        )
                    )
                )
                assert unaudited == 0, (
                    "Every tested wallet movement needs an actor, timestamp, and reason"
                )
        finally:
            engine.dispose()
            with admin_engine.begin() as connection:
                connection.exec_driver_sql(f'DROP SCHEMA "{schema}" CASCADE')
    finally:
        admin_engine.dispose()
