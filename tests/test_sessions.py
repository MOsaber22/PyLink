from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import update

from accounts_wallet.accounts import create_account
from accounts_wallet.models import AccountSession
from database import get_session
from main import app


def test_customer_can_use_expiring_bearer_session(postgres_sessions, monkeypatch):
    email = "session@example.test"
    password = "local-test-password"
    with postgres_sessions.begin() as session:
        create_account(
            session,
            email=email,
            password=password,
            phone="01000000401",
            full_name="Session Test",
        )

    def session_override():
        with postgres_sessions() as session:
            yield session

    monkeypatch.setitem(app.dependency_overrides, get_session, session_override)
    with TestClient(app) as client:
        issued = client.post("/accounts/session", auth=(email, password))
        assert issued.status_code == 201, issued.text
        assert issued.json()["token_type"] == "bearer"
        assert issued.headers["cache-control"] == "no-store"
        headers = {"Authorization": f"Bearer {issued.json()['access_token']}"}
        assert client.get("/accounts/me", headers=headers).json()["email"] == email
        assert client.get("/wallet", headers=headers).status_code == 200
        assert client.delete("/accounts/session", headers=headers).status_code == 204
        assert client.get("/accounts/me", headers=headers).status_code == 401
        access = client.post("/accounts/session", auth=(email, password)).json()[
            "access_token"
        ]
        with postgres_sessions.begin() as session:
            session.execute(
                update(AccountSession).values(
                    expires_at=datetime.now(UTC) - timedelta(seconds=1)
                )
            )
        assert (
            client.get(
                "/accounts/me", headers={"Authorization": f"Bearer {access}"}
            ).status_code
            == 401
        )
