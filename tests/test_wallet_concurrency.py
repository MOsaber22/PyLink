import os
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from accounts_wallet.accounts import create_account
from accounts_wallet.errors import Conflict
from accounts_wallet.models import AuditLog, LedgerEntry
from accounts_wallet.wallet import (
    InsufficientFunds,
    capture_funds,
    get_balance,
    hold_funds,
    release_funds,
    top_up,
)
from database import get_session
from main import app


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
            yield sessionmaker(engine)
        finally:
            engine.dispose()
            with admin_engine.begin() as connection:
                connection.exec_driver_sql(f'DROP SCHEMA "{schema}" CASCADE')
    finally:
        admin_engine.dispose()


def test_concurrent_payment_attempts_cannot_overdraw_one_wallet(postgres_sessions):
    with postgres_sessions.begin() as session:
        user = create_account(
            session,
            full_name="Concurrency Test",
            phone="01000000001",
            email="concurrency@example.test",
            password="test-password-only",
        )
        customer_id = user.user_id
        wallet_id = user.wallet.wallet_id
        top_up(
            session,
            user.wallet.wallet_id,
            Decimal("100.00"),
            method="card",
            reference="fund-concurrency-test",
            actor_user_id=user.user_id,
            accepted=True,
        )

    ready = Barrier(2, timeout=10)

    def attempt(reference):
        try:
            with postgres_sessions.begin() as session:
                session.execute(select(func.pg_backend_pid())).scalar_one()
                ready.wait()
                hold_funds(
                    session,
                    wallet_id,
                    reference,
                    Decimal("80.00"),
                    actor_user_id=customer_id,
                )
        except InsufficientFunds:
            return None
        with postgres_sessions.begin() as session:
            capture_funds(session, wallet_id, reference, actor_user_id=customer_id)
        return reference

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, ["payment-one", "payment-two"], timeout=20))

    assert results.count(None) == 1
    winning_reference = next(result for result in results if result is not None)
    with postgres_sessions() as session:
        balance = get_balance(session, wallet_id)
        assert balance.available == Decimal("20.00")
        assert balance.held == Decimal("0.00")
        entries = session.scalars(
            select(LedgerEntry).where(LedgerEntry.wallet_id == wallet_id)
        ).all()
        assert sorted(entry.kind for entry in entries) == ["capture", "hold", "top_up"]
        assert {entry.reference for entry in entries if entry.kind != "top_up"} == {
            winning_reference
        }
        for entry in entries:
            audit = session.scalar(
                select(AuditLog).where(
                    AuditLog.ledger_entry_id == entry.ledger_entry_id
                )
            )
            assert audit.actor_user_id == customer_id
            assert audit.created_at is not None
            assert audit.reason


def test_release_is_idempotent_and_prevents_later_capture(postgres_sessions):
    with postgres_sessions.begin() as session:
        user = create_account(
            session,
            full_name="Release Test",
            phone="01000000002",
            email="release@example.test",
            password="test-password-only",
        )
        user_id = user.user_id
        wallet_id = user.wallet.wallet_id
        top_up(
            session,
            wallet_id,
            Decimal("50.50"),
            method="card",
            reference="release-funding",
            actor_user_id=user_id,
            accepted=True,
        )
        hold_funds(
            session,
            wallet_id,
            "release-payment",
            Decimal("50.50"),
            actor_user_id=user_id,
        )
        assert get_balance(session, wallet_id).held == Decimal("50.50")
    with postgres_sessions.begin() as session:
        release_funds(session, wallet_id, "release-payment", actor_user_id=user_id)
        release_funds(session, wallet_id, "release-payment", actor_user_id=user_id)
        with pytest.raises(Conflict, match="already released"):
            capture_funds(session, wallet_id, "release-payment", actor_user_id=user_id)
        balance = get_balance(session, wallet_id)
        assert balance.available == Decimal("50.50")
        assert balance.held == Decimal("0.00")


def test_account_and_wallet_api_with_postgres(postgres_sessions):
    with postgres_sessions.begin() as session:
        for role, phone in (("admin", "01000000003"), ("agent", "01000000004")):
            create_account(
                session,
                full_name=f"Test {role}",
                phone=phone,
                email=f"{role}@example.test",
                password="test-password-only",
                role=role,
            )

    def override_session():
        with postgres_sessions() as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    try:
        with TestClient(app) as client:
            registration = {
                "full_name": "API Customer",
                "phone": "01000000005",
                "email": "customer@example.test",
                "password": "test-password-only",
            }
            assert client.get("/wallet").status_code == 401
            assert (
                client.post(
                    "/accounts/register", json={**registration, "role": "admin"}
                ).status_code
                == 422
            )
            reply = client.post("/accounts/register", json=registration)
            assert reply.status_code == 201
            assert reply.json()["verification_level"] == "basic"
            assert "password_hash" not in reply.json()
            assert (
                client.post("/accounts/register", json=registration).status_code == 409
            )

            customer_id = reply.json()["user_id"]
            customer = (registration["email"], registration["password"])
            verify_url = f"/accounts/{customer_id}/verify"
            reason = {"reason": "Checked simulated identity documents"}
            assert (
                client.post(verify_url, auth=customer, json=reason).status_code == 403
            )
            verified = client.post(
                verify_url, auth=("admin@example.test", customer[1]), json=reason
            )
            assert verified.json()["verification_level"] == "verified"

            card_url = "/wallet/top-ups/card"
            top_up_request = {"reference": "card-one", "amount": "21.05"}
            reply = client.post(card_url, auth=customer, json=top_up_request)
            assert reply.status_code == 200
            assert reply.json()["amount"] == "21.05"
            retry = client.post(card_url, auth=customer, json=top_up_request)
            assert retry.json()["top_up_id"] == reply.json()["top_up_id"]
            changed = client.post(
                card_url, auth=customer, json={**top_up_request, "amount": "1.00"}
            )
            assert changed.status_code == 409
            declined = client.post(
                card_url,
                auth=customer,
                json={
                    **top_up_request,
                    "reference": "declined",
                    "simulate_failure": True,
                },
            )
            assert declined.json()["status"] == "failed"

            cash_url = f"/wallet/{customer_id}/top-ups/agent-cash"
            cash_request = {"reference": "cash-one", "amount": "10.00"}
            assert (
                client.post(cash_url, auth=customer, json=cash_request).status_code
                == 403
            )
            cash = client.post(
                cash_url, auth=("agent@example.test", customer[1]), json=cash_request
            )
            assert cash.json()["status"] == "completed"
            history = client.get("/wallet/transactions", auth=customer).json()
            assert [entry["reference"] for entry in history] == ["cash-one", "card-one"]
            assert client.get("/wallet", auth=customer).json()["available"] == "31.05"
    finally:
        app.dependency_overrides.pop(get_session, None)
