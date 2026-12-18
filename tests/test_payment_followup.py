from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import select

from accounts_wallet.accounts import create_account
from accounts_wallet.models import LedgerEntry, User
from accounts_wallet.wallet import get_balance, top_up
from database import get_session
from main import app
from payment_followup.events import consume_payment_events
from payment_followup.models import Notification, PaymentEventReceipt
from payment_followup.notifications import enqueue_notifications, send_due
from payment_followup.worker import run_reconciliation
from payment_processing.billers import BillerResult, DemoElectroCo, Outcome
from payment_processing.models import Payment
from payment_processing.policy import get_payment_policy
from payment_processing.service import CAIRO, quote_payment, submit_payment

CSV_HEADER = "payment_reference,biller_reference,amount,status\n"


def complete_demo_payment(sessions, gateway=None):
    unique = uuid4()
    email = f"{unique.hex}@example.test"
    gateway = gateway or DemoElectroCo()
    policy = get_payment_policy()
    with sessions() as session:
        user = create_account(
            session,
            full_name="Payment Follow-up",
            role="customer",
            email=email,
            phone=f"010{unique.int % 10**8:08d}",
            password="test-password-only",
        )
        top_up(
            session,
            user.wallet.wallet_id,
            Decimal("100.00"),
            method="card",
            reference="fund",
            actor_user_id=user.user_id,
            accepted=True,
        )
        quote = quote_payment(
            session,
            actor=user,
            customer_id=user.user_id,
            biller="electroco",
            bill_reference="meter-followup",
            policy=policy,
            gateway=gateway,
        )
        result = submit_payment(
            session,
            actor=user,
            quote_id=quote.quote_id,
            confirmed_total=quote.total,
            key="follow-up-payment",
            policy=policy,
            gateway=gateway,
        )
        reference = result.reference
        session.commit()
        return reference, email


def test_sms_outage_retries_three_times_without_changing_completed_payment(
    postgres_sessions,
):
    reference, _email = complete_demo_payment(postgres_sessions)
    now = datetime.now(UTC)
    for _ in range(2):
        with postgres_sessions.begin() as session:
            consume_payment_events(session, "notifications", enqueue_notifications)
    calls = []

    def deliver(notification):
        calls.append(notification.channel)
        return notification.channel != "sms"

    for offset in (0, 15, 75, 375):
        with postgres_sessions.begin() as session:
            send_due(session, now + timedelta(seconds=offset + 1), deliver)
    with postgres_sessions() as session:
        payment = session.scalar(select(Payment).where(Payment.reference == reference))
        jobs = {
            job.channel: job
            for job in session.scalars(
                select(Notification).where(
                    Notification.payment_id == payment.payment_id
                )
            )
        }
        assert payment.status == "Completed"
        assert calls.count("sms") == 4
        assert calls.count("push") == 1
        assert (jobs["sms"].status, jobs["sms"].attempts) == ("undelivered", 4)
        assert (jobs["push"].status, jobs["push"].attempts) == ("delivered", 1)


def test_settlement_flags_refunded_payment_and_does_not_charge_again(
    postgres_sessions, monkeypatch
):
    class RefusingBiller(DemoElectroCo):
        def pay(self, **kwargs):
            return BillerResult(Outcome.REFUSED, "refused-bill", "Invalid bill number")

    reference, email = complete_demo_payment(postgres_sessions, RefusingBiller())
    support = setup_support(postgres_sessions, monkeypatch)
    customer = (email, "test-password-only")
    csv_text = CSV_HEADER + f"{reference},refused-bill,50.00,confirmed\n"
    url = settlement_url()

    with TestClient(app) as client:
        assert (
            client.post(
                url,
                content=csv_text,
                auth=customer,
                headers={"Content-Type": "text/csv"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                url,
                content="invalid",
                auth=support,
                headers={"Content-Type": "text/csv"},
            ).status_code
            == 422
        )
        assert (
            client.post(
                url,
                content=csv_text,
                auth=support,
                headers={"Content-Type": "application/json"},
            ).status_code
            == 415
        )
        first = client.post(
            url, content=csv_text, auth=support, headers={"Content-Type": "text/csv"}
        )
        assert first.status_code == 201, first.text
        batch_id = first.json()["batch_id"]
        duplicate = client.post(
            url, content=csv_text, auth=support, headers={"Content-Type": "text/csv"}
        )
        assert duplicate.status_code == 200
        assert duplicate.json()["batch_id"] == batch_id
        run_reconciliation(postgres_sessions)
        report = client.get(f"/support/reconciliation/imports/{batch_id}", auth=support)
        assert report.status_code == 200
        assert report.json()["issues"] == [
            {
                "code": "state_mismatch",
                "payment_reference": reference,
                "payment_status": "Refunded",
                "biller_reference": "refused-bill",
                "biller_status": "confirmed",
            }
        ]
        assert report.json()["completed_at"]
        assert (
            client.get("/support/reconciliation/imports", auth=support).status_code
            == 200
        )
        wallet = client.get("/wallet", auth=customer).json()
        assert (wallet["available"], wallet["held"]) == ("100.00", "0.00")
        with postgres_sessions.begin() as session:
            consume_payment_events(session, "notifications", enqueue_notifications)
            send_due(session, datetime.now(UTC) + timedelta(seconds=2))
        notices = client.get(f"/support/notifications/{reference}", auth=support).json()
        assert {item["channel"] for item in notices} == {"sms", "push"}
        assert all("Invalid bill number" in item["message"] for item in notices)
        assert client.get("/notifications", auth=customer).status_code == 200


def test_trusted_settlement_resolves_unknown_and_missing_file_entry_keeps_hold(
    postgres_sessions,
    monkeypatch,
):
    class TimeoutBiller(DemoElectroCo):
        def pay(self, **kwargs):
            raise TimeoutError

    reference, _email = complete_demo_payment(postgres_sessions, TimeoutBiller())
    missing, missing_email = complete_demo_payment(postgres_sessions, TimeoutBiller())
    support = setup_support(postgres_sessions, monkeypatch)
    run_reconciliation(postgres_sessions)
    with TestClient(app) as client:
        pending = client.get("/support/reconciliation/pending", auth=support).json()
        assert {item["reference"] for item in pending} >= {reference, missing}
        csv_text = CSV_HEADER + f"{reference},settled-unknown,50.00,confirmed\n"
        result = client.post(
            settlement_url() + "&complete_statement=true",
            auth=support,
            content=csv_text,
            headers={"Content-Type": "text/csv"},
        )
        assert result.status_code == 201, result.text
        run_reconciliation(postgres_sessions)
        run_reconciliation(postgres_sessions)
        report = client.get(
            f"/support/reconciliation/imports/{result.json()['batch_id']}",
            auth=support,
        ).json()
        assert report["resolved"] == 1
        assert any(
            issue["payment_reference"] == missing and issue["code"] == "internal_only"
            for issue in report["issues"]
        )
        pending = client.get("/support/reconciliation/pending", auth=support).json()
        assert {item["reference"] for item in pending} == {missing}

    with postgres_sessions.begin() as session:
        payment = session.scalar(select(Payment).where(Payment.reference == reference))
        assert payment.status == "Completed"
        assert get_balance(session, payment.wallet_id).available == Decimal("47.50")
        missing_user = session.scalar(select(User).where(User.email == missing_email))
        assert get_balance(session, missing_user.wallet.wallet_id).held == Decimal(
            "52.50"
        )
        captures = list(
            session.scalars(
                select(LedgerEntry).where(
                    LedgerEntry.reference == reference,
                    LedgerEntry.kind == "capture",
                )
            )
        )
        assert len(captures) == 1
        consume_payment_events(session, "notifications", enqueue_notifications)
        consumers = set(session.scalars(select(PaymentEventReceipt.consumer)))
        assert consumers == {"notifications", "reconciliation"}


def setup_support(postgres_sessions, monkeypatch):
    unique = uuid4()
    email = f"{unique.hex}@example.test"
    with postgres_sessions.begin() as session:
        create_account(
            session,
            full_name="Support Fixture",
            email=email,
            role="support",
            phone=f"010{unique.int % 10**8:08d}",
            password="test-password-only",
        )

    def session_override():
        with postgres_sessions() as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_session, session_override)
    return email, "test-password-only"


def settlement_url():
    today = datetime.now(UTC).astimezone(CAIRO).date()
    return f"/support/reconciliation/imports?biller=electroco&settlement_date={today}"


def test_support_can_trace_the_payment_money_movements(postgres_sessions, monkeypatch):
    reference, email = complete_demo_payment(postgres_sessions)
    support = setup_support(postgres_sessions, monkeypatch)
    url = f"/support/payments/{reference}/audit"
    with TestClient(app) as client:
        assert client.get(url, auth=(email, "test-password-only")).status_code == 403
        result = client.get(url, auth=support)
        assert result.status_code == 200, result.text
        assert {record["action"] for record in result.json()} == {"hold", "capture", "recognize_fee"}
        assert all(
            record["actor_user_id"] and record["created_at"] and record["reason"]
            for record in result.json()
        )
