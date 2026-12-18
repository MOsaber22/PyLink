from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from accounts_wallet.accounts import create_account
from accounts_wallet.models import AuditLog, LedgerEntry
from accounts_wallet.wallet import top_up
from biller_integration.aquaco import AquaCo
from biller_integration.electroco import ElectroCo
from biller_integration.gateway import ADAPTERS, CatalogGateway
from biller_integration.models import CallbackReceipt, PaymentStatusCheck
from biller_integration.retry import process_due
from biller_integration.signing import signature
from biller_integration.transport import Transport
from biller_mocks import aquaco, electroco, topupnet
from database import get_session
from main import app
from payment_processing.billers import get_biller_gateway
from payment_processing.models import Payment, PaymentEvent, PaymentTransition

CALLBACK_SECRET = "postgres-integration-callback-test"


@pytest.fixture
def biller_stack(postgres_sessions, monkeypatch):
    monkeypatch.setenv("AQUACO_DELAY_SECONDS", "0")
    monkeypatch.setenv("ELECTROCO_SLOW_SECONDS", "0")
    monkeypatch.setenv("ELECTROCO_SIGNING_SECRET", "local-electroco-signing-test")
    monkeypatch.setenv("TOPUPNET_CALLBACK_DELAY_SECONDS", "0")
    monkeypatch.setenv("TOPUPNET_CALLBACK_SECRET", CALLBACK_SECRET)
    callbacks = []
    requests_seen = []

    async def capture_callback(_url, body, secret, _reference):
        callbacks.append((body, signature(secret, body)))

    monkeypatch.setattr(topupnet, "deliver", capture_callback)

    def seed(role="customer"):
        unique = uuid4()
        email = f"{unique.hex}@example.test"
        with postgres_sessions.begin() as session:
            user = create_account(
                session,
                full_name="Biller Test",
                role=role,
                email=email,
                phone=f"010{unique.int % 10**8:08d}",
                password="test-password-only",
            )
            if role == "customer":
                top_up(
                    session,
                    user.wallet.wallet_id,
                    Decimal("250.00"),
                    method="card",
                    reference="fund-billers",
                    actor_user_id=user.user_id,
                    accepted=True,
                )
            return email, "test-password-only"

    def session_override():
        with postgres_sessions() as session:
            yield session

    with (
        TestClient(electroco.app) as ec,
        TestClient(aquaco.app) as aq,
        TestClient(topupnet.app) as tu,
        TestClient(app) as api,
    ):
        providers = {8011: ec, 8012: aq, 8013: tu}

        def send(request):
            requests_seen.append(request)
            if request.url.port == 8011 and b"offline-meter" in request.content:
                raise httpx.ConnectError("ElectroCo is unavailable", request=request)
            response = providers[request.url.port].request(
                request.method,
                request.url.raw_path.decode(),
                headers=request.headers,
                content=request.content,
            )
            # The read times out after the provider has processed the request.
            if b"slow-" in request.content and request.url.path.endswith(
                ("/payments", "/settlements")
            ):
                assert request.extensions["timeout"]["read"] == 10
                raise httpx.ReadTimeout("simulated 12-second response", request=request)
            return response

        with httpx.Client(transport=httpx.MockTransport(send)) as provider_http:

            def gateway_override():
                with postgres_sessions() as session:
                    yield CatalogGateway(session, provider_http)

            monkeypatch.setitem(app.dependency_overrides, get_session, session_override)
            monkeypatch.setitem(
                app.dependency_overrides, get_biller_gateway, gateway_override
            )
            yield api, seed, callbacks, requests_seen, provider_http


def quote_and_pay(api, auth, biller, number):
    quote = api.post(
        "/payments/quotes", auth=auth, json={"biller": biller, "bill_reference": number}
    )
    assert quote.status_code == 201, quote.text
    body = {
        "quote_id": quote.json()["quote_id"],
        "confirmed_total": quote.json()["total"],
    }
    response = api.post(
        "/payments", auth=auth, json=body, headers={"Idempotency-Key": number}
    )
    assert response.status_code == 200, response.text
    return response.json(), body


def test_one_biller_outage_does_not_stop_other_billers(biller_stack):
    api, seed, _, _, _ = biller_stack
    auth = seed()
    response = api.post(
        "/payments/quotes",
        auth=auth,
        json={
            "biller": "electroco",
            "bill_reference": "offline-meter",
        },
    )
    assert response.status_code == 502
    assert api.get("/wallet", auth=auth).json()["available"] == "250.00"
    payment, _body = quote_and_pay(api, auth, "aquaco", "healthy-water-account")
    assert payment["status"] == "Completed"
    assert api.get("/wallet", auth=auth).json()["available"] == "172.50"


@pytest.mark.parametrize("version", ["v1", "v2"])
def test_electroco_http_payment_and_idempotent_retry(
    biller_stack, monkeypatch, version
):
    api, seed, _, seen, _ = biller_stack
    monkeypatch.setenv("ELECTROCO_API_VERSION", version)
    auth = seed()
    payment, body = quote_and_pay(api, auth, "electroco", "meter-41")
    assert payment["status"] == "Completed"
    assert payment["quote"]["total"] == "52.50"
    replay = api.post(
        "/payments", auth=auth, json=body, headers={"Idempotency-Key": "meter-41"}
    )
    assert replay.json()["reference"] == payment["reference"]
    payment_calls = [
        request
        for request in seen
        if request.url.path in {"/v1/payments", "/v2/settlements"}
    ]
    assert len(payment_calls) == 1
    if version == "v2":
        assert b'"paymentPiasters":5000' in payment_calls[0].content
        assert all("X-ElectroCo-Signature" in request.headers for request in seen)
    assert api.get("/wallet", auth=auth).json()["available"] == "197.50"


def test_electroco_v2_requires_a_valid_signature(biller_stack):
    with TestClient(electroco.app) as mock:
        assert mock.post("/v2/lookup", json={"meterNumber": "meter"}).status_code == 401
        assert (
            mock.get(
                "/v2/settlements/meter", headers={"X-ElectroCo-Signature": "bad"}
            ).status_code
            == 401
        )


def unknown_transition_time(postgres_sessions, reference):
    with postgres_sessions() as session:
        return session.execute(
            select(PaymentTransition.occurred_at)
            .join(Payment)
            .where(
                Payment.reference == reference,
                PaymentTransition.status == "Unknown",
            )
        ).scalar_one()


def test_electroco_timeout_keeps_hold_then_requeries(biller_stack, postgres_sessions):
    api, seed, _, _, provider_http = biller_stack
    auth = seed()
    payment, _ = quote_and_pay(api, auth, "electroco", "slow-meter-42")
    assert payment["status"] == "Unknown"
    assert api.get("/wallet", auth=auth).json()["held"] == "52.50"
    started_at = unknown_transition_time(postgres_sessions, payment["reference"])
    assert (
        process_due(
            postgres_sessions, provider_http, started_at + timedelta(seconds=59), 10
        )
        == 0
    )
    assert (
        process_due(
            postgres_sessions, provider_http, started_at + timedelta(minutes=1), 10
        )
        == 1
    )
    assert (
        api.get(f"/payments/{payment['reference']}", auth=auth).json()["status"]
        == "Completed"
    )
    assert api.get("/wallet", auth=auth).json()["held"] == "0.00"
    assert (
        process_due(
            postgres_sessions, provider_http, started_at + timedelta(minutes=16), 10
        )
        == 0
    )
    with postgres_sessions() as session:
        job = session.scalar(
            select(PaymentStatusCheck)
            .join(Payment)
            .where(
                Payment.reference == payment["reference"],
            )
        )
        assert job.attempts == 1
        assert job.due_at is None


def test_aquaco_error_releases_the_hold(biller_stack):
    api, seed, _, seen, provider_http = biller_stack
    auth = seed()
    payment, _ = quote_and_pay(api, auth, "aquaco", "refuse-account-43")
    assert payment["status"] == "Refunded"
    assert payment["reason"] == "Invalid water account"
    balance = api.get("/wallet", auth=auth).json()
    assert (balance["available"], balance["held"]) == ("250.00", "0.00")
    assert any(b"<TransactionId>" in request.content for request in seen)
    result = AquaCo(Transport(provider_http, "http://127.0.0.1:8012")).pay(
        "water-account",
        uuid4().hex,
        Decimal("75.01"),
        10,
    )
    assert result.reason == "Amount exceeds balance due"


def test_three_unresolved_checks_keep_funds_held_for_reconciliation(
    biller_stack, postgres_sessions
):
    api, seed, _, requests, provider_http = biller_stack
    auth = seed()
    payment, _ = quote_and_pay(api, auth, "electroco", "slow-missing-44")
    reference = payment["reference"]
    electroco.payments.replace(reference, {"status": "missing"})
    started_at = unknown_transition_time(postgres_sessions, reference)
    for offset, expected in ((1, 1), (4, 0), (5, 1), (14, 0), (15, 1), (20, 0)):
        assert (
            process_due(
                postgres_sessions,
                provider_http,
                started_at + timedelta(minutes=offset),
                10,
            )
            == expected
        )
    assert (
        sum(
            request.method == "GET" and request.url.path.endswith(reference)
            for request in requests
        )
        == 3
    )
    assert api.get(f"/payments/{reference}", auth=auth).json()["status"] == "Unknown"
    assert api.get("/wallet", auth=auth).json()["held"] == "52.50"


def test_topupnet_signed_duplicate_callback_only_settles_once(
    biller_stack, postgres_sessions
):
    api, seed, callbacks, _, _ = biller_stack
    auth = seed()
    payment, _ = quote_and_pay(api, auth, "topupnet", "01000000045")
    assert payment["status"] == "SentToBiller"
    assert api.get("/wallet", auth=auth).json()["held"] == "26.00"
    [(body, signed)] = callbacks
    url = "/billers/topupnet/callback"
    assert (
        api.post(
            url, content=body, headers={"X-TopUpNet-Signature": "wrong"}
        ).status_code
        == 401
    )
    headers = {"X-TopUpNet-Signature": signed}
    assert api.post(url, content=body, headers=headers).json() == {
        "status": "processed"
    }
    assert api.post(url, content=body, headers=headers).json() == {
        "status": "duplicate"
    }
    balance = api.get("/wallet", auth=auth).json()
    assert (balance["available"], balance["held"]) == ("224.00", "0.00")
    with postgres_sessions() as session:
        payment_id = session.scalar(
            select(Payment.payment_id).where(Payment.reference == payment["reference"])
        )
        assert (
            session.scalar(
                select(func.count())
                .select_from(CallbackReceipt)
                .where(CallbackReceipt.payment_id == payment_id)
            )
            == 1
        )
        assert (
            session.scalar(
                select(func.count())
                .select_from(LedgerEntry)
                .where(
                    LedgerEntry.reference == payment["reference"],
                    LedgerEntry.kind == "capture",
                )
            )
            == 1
        )
        assert (
            session.scalar(
                select(func.count())
                .select_from(PaymentEvent)
                .join(PaymentTransition)
                .where(
                    PaymentTransition.payment_id == payment_id,
                )
            )
            == 1
        )


def test_catalog_can_add_a_biller_without_changing_payment_core(
    biller_stack, postgres_sessions, monkeypatch
):
    api, seed, _, _, _ = biller_stack
    admin, customer = seed("admin"), seed()
    monkeypatch.setitem(ADAPTERS, "newpower", (ElectroCo, "http://127.0.0.1:8011"))
    biller = {"code": "newpower", "name": "New Power", "adapter": "newpower"}
    assert api.post("/admin/billers", auth=customer, json=biller).status_code == 403
    assert api.post("/admin/billers", auth=admin, json=biller).status_code == 201
    service = {
        "code": "power",
        "name": "Power",
        "service_type": "electricity",
        "required_input": "meter_number",
        "reference_format": "text",
    }
    uri = "/admin/billers/newpower/services"
    assert api.post(uri, auth=admin, json=service).status_code == 201
    assert (
        api.get("/billers/newpower/services").json()[0]["required_input"]
        == "meter_number"
    )
    payment, _ = quote_and_pay(api, customer, "newpower", "meter-46")
    assert payment["status"] == "Completed"
    quote = api.post(
        "/payments/quotes",
        auth=customer,
        json={
            "biller": "newpower",
            "bill_reference": "meter-47",
            "service_code": "power",
        },
    ).json()
    assert (
        api.patch(f"{uri}/power", auth=admin, json={"active": False}).status_code == 200
    )
    unavailable = api.post(
        "/payments",
        auth=customer,
        headers={"Idempotency-Key": "disabled"},
        json={"quote_id": quote["quote_id"], "confirmed_total": quote["total"]},
    )
    assert unavailable.status_code == 404
    assert (
        api.get(f"/payments/{payment['reference']}", auth=customer).status_code == 200
    )
    assert (
        api.patch(
            "/admin/billers/newpower", auth=admin, json={"active": False}
        ).status_code
        == 200
    )
    assert all(item["code"] != "newpower" for item in api.get("/billers").json())
    with postgres_sessions() as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(AuditLog)
                .where(
                    AuditLog.target_type.in_(["biller", "biller_service"]),
                )
            )
            == 4
        )
