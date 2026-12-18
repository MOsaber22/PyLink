from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from threading import Event
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from accounts_wallet.accounts import create_account
from accounts_wallet.errors import Conflict
from accounts_wallet.models import AuditLog, LedgerEntry, User
from accounts_wallet.wallet import top_up
from database import get_session
from main import app
from payment_processing.billers import (
    BillerResult,
    DemoElectroCo,
    Outcome,
    get_biller_gateway,
)
from payment_processing.models import (
    Payment,
    PaymentEvent,
    PaymentSettlement,
    PaymentTransition,
)
from payment_processing.policy import Promotion, get_payment_policy
from payment_processing.service import State, apply_biller_result


def test_repeat_payment_returns_original_and_charges_once(
    postgres_sessions, monkeypatch
):
    class RecordingBiller(DemoElectroCo):
        calls = 0

        def pay(self, **kwargs):
            self.calls += 1
            return super().pay(**kwargs)

    gateway = RecordingBiller()

    def session_override():
        with postgres_sessions() as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_session, session_override)
    monkeypatch.setitem(app.dependency_overrides, get_biller_gateway, lambda: gateway)
    with TestClient(app) as client:
        registration = {
            "full_name": "Payment Customer",
            "phone": "01000000201",
            "email": "payments@example.test",
            "password": "test-password-only",
        }
        assert client.post("/accounts/register", json=registration).status_code == 201
        auth = (registration["email"], registration["password"])
        assert (
            client.post(
                "/wallet/top-ups/card",
                auth=auth,
                json={"amount": "100.00", "reference": "fund"},
            ).status_code
            == 200
        )
        quote = client.post(
            "/payments/quotes",
            auth=auth,
            json={"biller": "electroco", "bill_reference": "test-meter"},
        )
        assert quote.status_code == 201
        body = {"quote_id": quote.json()["quote_id"], "confirmed_total": "52.50"}
        headers = {"Idempotency-Key": "original-payment"}
        first = client.post("/payments", auth=auth, headers=headers, json=body)
        repeat = client.post("/payments", auth=auth, headers=headers, json=body)
        assert first.status_code == repeat.status_code == 200
        assert first.json() == repeat.json()
        assert first.json()["status"] == "Completed"
        assert gateway.calls == 1
        balance = client.get("/wallet", auth=auth).json()
        assert balance["available"] == "47.50"
        assert balance["held"] == "0.00"


class ScenarioBiller(DemoElectroCo):
    def __init__(self):
        self.calls = 0
        self.result = BillerResult(Outcome.CONFIRMED)
        self.on_pay = None

    def pay(self, **kwargs):
        self.calls += 1
        if self.on_pay:
            self.on_pay()
        return self.result


@pytest.fixture
def scenario(postgres_sessions, monkeypatch):
    gateway = ScenarioBiller()

    def seed(role="customer"):
        unique = uuid4()
        email = f"{unique.hex}@example.test"
        with postgres_sessions.begin() as session:
            user = create_account(
                session,
                full_name="Payment Fixture",
                role=role,
                email=email,
                phone=f"010{unique.int % 10**8:08d}",
                password="test-password-only",
            )
            if role == "customer":
                top_up(
                    session,
                    user.wallet.wallet_id,
                    Decimal("500.00"),
                    method="card",
                    reference="fund",
                    actor_user_id=user.user_id,
                    accepted=True,
                )
            return (email, "test-password-only"), user.user_id

    def session_override():
        with postgres_sessions() as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_session, session_override)
    monkeypatch.setitem(app.dependency_overrides, get_biller_gateway, lambda: gateway)
    with TestClient(app) as client:
        yield client, gateway, seed


def make_quote(client, auth, customer_id=None):
    body = {"biller": "electroco", "bill_reference": "meter-42"}
    if customer_id:
        body["customer_id"] = customer_id
    response = client.post("/payments/quotes", json=body, auth=auth)
    assert response.status_code == 201, response.text
    return {
        "quote_id": response.json()["quote_id"],
        "confirmed_total": response.json()["total"],
    }


def test_concurrent_retry_sees_committed_hold_and_never_calls_biller_twice(scenario):
    client, gateway, seed = scenario
    auth, _ = seed()
    body = make_quote(client, auth)
    headers = {"Idempotency-Key": "concurrent"}
    started, finish = Event(), Event()

    def pause_biller():
        started.set()
        assert finish.wait(timeout=10)

    gateway.on_pay = pause_biller
    with ThreadPoolExecutor(1) as pool:
        original = pool.submit(
            client.post, "/payments", auth=auth, json=body, headers=headers
        )
        try:
            assert started.wait(timeout=10)
            balance = client.get("/wallet", auth=auth).json()
            assert (balance["available"], balance["held"]) == ("447.50", "52.50")
            duplicate = client.post("/payments", auth=auth, json=body, headers=headers)
            assert duplicate.json()["status"] == "SentToBiller"
        finally:
            finish.set()
        result = original.result(timeout=10)
    assert result.json()["status"] == "Completed"
    assert result.json()["reference"] == duplicate.json()["reference"]
    assert gateway.calls == 1


def test_timeout_keeps_hold_and_definitive_refusal_releases_once(
    scenario, postgres_sessions
):
    client, gateway, seed = scenario
    auth, _ = seed()
    support, _ = seed("support")

    def timeout():
        raise TimeoutError

    gateway.on_pay = timeout
    body = make_quote(client, auth)
    response = client.post(
        "/payments", json=body, auth=auth, headers={"Idempotency-Key": "timeout"}
    )
    assert response.json()["status"] == "Unknown"
    reference = response.json()["reference"]
    assert client.get("/wallet", auth=auth).json()["held"] == "52.50"
    with postgres_sessions.begin() as session:
        refusal = BillerResult(Outcome.REFUSED, reason="Biller rejected the meter")
        assert apply_biller_result(session, reference, refusal).status == State.REFUNDED
        assert apply_biller_result(session, reference, refusal).status == State.REFUNDED
        with pytest.raises(Conflict):
            apply_biller_result(session, reference, BillerResult(Outcome.CONFIRMED))
    assert client.get("/wallet", auth=auth).json()["available"] == "500.00"
    lookup = client.get(f"/support/payments/{reference}", auth=support)
    assert lookup.status_code == 200, lookup.text
    assert [row["status"] for row in lookup.json()["history"]] == [
        "Initiated",
        "FundsHeld",
        "SentToBiller",
        "Unknown",
        "Failed",
        "Refunded",
    ]
    assert [entry["kind"] for entry in lookup.json()["wallet_movements"]] == [
        "hold",
        "release",
    ]
    assert client.get(f"/support/payments/{reference}", auth=auth).status_code == 403


def test_agent_commission_and_fee_recorded_once_on_confirmation(
    scenario, postgres_sessions
):
    client, gateway, seed = scenario
    customer, customer_id = seed()
    agent, agent_id = seed("agent")
    gateway.result = BillerResult(Outcome.ACCEPTED, reference="biller-pending")
    body = make_quote(client, agent, customer_id)
    headers = {"Idempotency-Key": "agent-payment"}
    assert (
        client.post("/payments", json=body, auth=agent, headers=headers).status_code
        == 409
    )
    quote_url = f"/payments/quotes/{body['quote_id']}"
    assert client.get(quote_url, auth=customer).json()["total"] == "52.50"
    approval = {"confirmed_total": body["confirmed_total"]}
    assert (
        client.post(f"{quote_url}/approve", json=approval, auth=agent).status_code
        == 404
    )
    assert (
        client.post(f"{quote_url}/approve", json=approval, auth=customer).status_code
        == 200
    )
    pending = client.post("/payments", json=body, auth=agent, headers=headers)
    assert pending.json()["status"] == "SentToBiller"
    assert client.get("/wallet", auth=agent).json()["available"] == "0.00"
    reference = pending.json()["reference"]
    with postgres_sessions.begin() as session:
        result = BillerResult(Outcome.CONFIRMED, reference="biller-paid")
        payment = apply_biller_result(session, reference, result)
        apply_biller_result(session, reference, result)
        settlement = session.get(PaymentSettlement, payment.payment_id)
        assert (settlement.fee_income, settlement.agent_commission) == (
            Decimal("2.50"),
            Decimal("1.00"),
        )
        assert (
            session.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(
                    AuditLog.target_type == "payment",
                    AuditLog.target_id == payment.payment_id,
                    AuditLog.action == "recognize_fee",
                )
            )
            == 1
        )
        entry = session.scalar(
            select(LedgerEntry).where(
                LedgerEntry.reference == reference,
                LedgerEntry.kind == "commission",
            )
        )
        assert (
            session.scalar(
                select(AuditLog.actor_user_id).where(
                    AuditLog.ledger_entry_id == entry.ledger_entry_id,
                )
            )
            == agent_id
        )
    assert client.get("/wallet", auth=agent).json()["available"] == "1.00"
    assert client.get("/wallet", auth=customer).json()["available"] == "447.50"
    with postgres_sessions() as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(Payment)
                .where(Payment.reference == reference)
            )
            == 1
        )
        event_statuses = session.scalars(
            select(PaymentTransition.status)
            .join(PaymentEvent)
            .join(Payment)
            .where(Payment.reference == reference)
        ).all()
        assert event_statuses == [State.COMPLETED]


def test_limits_velocity_and_conflicting_retry(
    scenario, postgres_sessions, monkeypatch
):
    client, gateway, seed = scenario
    auth, user_id = seed()
    policy = get_payment_policy()
    monkeypatch.setitem(app.dependency_overrides, get_payment_policy, lambda: policy)
    body = make_quote(client, auth)

    def submit(quote, key):
        return client.post(
            "/payments", auth=auth, json=quote, headers={"Idempotency-Key": key}
        )

    policy.minimum_payment = Decimal("51.00")
    assert "Single payment" in submit(body, "single").json()["reason"]
    policy.minimum_payment = Decimal("5.00")
    policy.daily_limits.basic = Decimal("49.00")
    assert "daily limit" in submit(make_quote(client, auth), "daily").json()["reason"]
    policy.daily_limits.basic = Decimal("5000.00")
    policy.velocity_count = 2
    assert (
        "velocity limit"
        in submit(make_quote(client, auth), "velocity").json()["reason"]
    )
    assert submit(body, "single").json()["status"] == "Rejected"
    assert submit({**body, "confirmed_total": "51.00"}, "single").status_code == 409
    assert gateway.calls == 0
    with postgres_sessions() as session:
        assert session.get(User, user_id).blocked_until > datetime.now(UTC)


def test_fee_strategies_and_promotion_boundary():
    policy = get_payment_policy()
    now = datetime.now(UTC)
    for service, amount, fee in (
        ("water", "50.00", "2.50"),
        ("mobile", "50.00", "1.00"),
        ("mobile", "150.50", "2.26"),
        ("internet", "200.00", "2.00"),
        ("internet", "200.01", "4.00"),
    ):
        assert policy.calculate_fee(
            biller="electroco",
            service=service,
            amount=Decimal(amount),
            now=now,
        ) == Decimal(fee)
    policy.promotion = Promotion(
        biller="electroco", starts_at=now, ends_at=now + timedelta(days=1)
    )
    for biller, at, fee in (
        ("electroco", now, "0.00"),
        ("aquaco", now, "2.50"),
        ("electroco", now + timedelta(days=1), "2.50"),
    ):
        assert policy.calculate_fee(
            biller=biller,
            service="electricity",
            amount=Decimal("50.00"),
            now=at,
        ) == Decimal(fee)
