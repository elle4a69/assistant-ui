"""Tests for admin-only DELETE /api/messages/{message_id} endpoint."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.core.database as core_db
import backend.main as main
from backend.core.database import Base, get_db
from backend.models.domain import InboundWebhookReceipt, Message, Thread, ThreadEvent


@pytest.fixture
def isolated_delete_env(monkeypatch, tmp_path):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    main.app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(core_db, "engine", engine)
    monkeypatch.setattr(core_db, "SessionLocal", TestingSession)
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main, "SessionLocal", TestingSession)
    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "USER_APP_CONFIG_PATH", str(tmp_path / "user_app_config.json"))
    monkeypatch.setattr(main, "AUTH_USERNAME", "admin")
    monkeypatch.setattr(main, "AUTH_PASSWORD", "super-secret-admin")

    yield TestingSession
    main.app.dependency_overrides.clear()


def _login_admin() -> TestClient:
    client = TestClient(main.app)
    res = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "super-secret-admin"},
    )
    assert res.status_code == 200
    assert res.json() == {
        "authenticated": True,
        "role": "admin",
        "username": "admin",
        "canLogout": True,
    }
    return client


def _login_user(admin_client: TestClient) -> TestClient:
    save_res = admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "staff",
            "userPassword": "staff-password-999",
        },
    )
    assert save_res.status_code == 200

    emp = TestClient(main.app)
    res = emp.post(
        "/api/auth/login",
        json={"username": "staff", "password": "staff-password-999"},
    )
    assert res.status_code == 200
    assert res.json() == {
        "authenticated": True,
        "role": "user",
        "username": "staff",
        "canLogout": False,
    }
    return emp


def test_delete_message_rbac_401_and_403(isolated_delete_env):
    TestingSession = isolated_delete_env
    now = datetime.utcnow()
    with TestingSession() as db:
        db.add(Thread(
            id="t-rbac",
            customer_phone="+61411111111",
            sms_account_key="primary",
            state="auto-reply",
            sla_due_at=now + timedelta(hours=24),
        ))
        db.add(Message(
            id="m-rbac",
            thread_id="t-rbac",
            role="customer",
            text="Hello",
            at=now,
        ))
        db.commit()

    unauth = TestClient(main.app)
    assert unauth.delete("/api/messages/m-rbac").status_code == 401

    admin = _login_admin()
    emp = _login_user(admin)
    assert emp.delete("/api/messages/m-rbac").status_code == 403

    with TestingSession() as db:
        assert db.query(Message).filter(Message.id == "m-rbac").count() == 1


def test_delete_message_roles_404_state_transitions_and_receipt_preservation(isolated_delete_env):
    TestingSession = isolated_delete_env
    now = datetime.utcnow()

    with TestingSession() as db:
        db.add_all([
            Thread(
                id="t-review",
                customer_phone="+61422222222",
                sms_account_key="primary",
                state="needs-review",
                sla_due_at=now + timedelta(hours=24),
            ),
            Thread(
                id="t-taken",
                customer_phone="+61433333333",
                sms_account_key="primary",
                state="taken-over",
                sla_due_at=now + timedelta(hours=24),
            ),
            Thread(
                id="t-resolved",
                customer_phone="+61444444444",
                sms_account_key="primary",
                state="resolved",
                sla_due_at=now + timedelta(hours=24),
            ),
        ])
        db.add_all([
            Message(id="m-cust", thread_id="t-review", role="customer", text="Hi", provider_message_id="rcpt-1", at=now),
            Message(id="m-agent", thread_id="t-review", role="agent", text="Reply", at=now),
            Message(id="m-sys", thread_id="t-review", role="system", text="Sys", at=now),
            Message(id="m-draft-1", thread_id="t-review", role="draft", text="Draft 1", at=now),
            Message(id="m-draft-2", thread_id="t-review", role="draft", text="Draft 2", at=now),
            Message(id="m-taken-draft", thread_id="t-taken", role="draft", text="Taken draft", at=now),
            Message(id="m-resolved-cust", thread_id="t-resolved", role="customer", text="Done", at=now),
        ])
        db.add(InboundWebhookReceipt(
            provider_message_id="rcpt-1",
            from_phone="+61422222222",
            received_at=now,
        ))
        db.commit()

    admin = _login_admin()

    # Nonexistent message returns 404
    assert admin.delete("/api/messages/does-not-exist").status_code == 404

    # Deleting customer, agent, system messages in needs-review thread keeps state as needs-review
    for mid in ("m-cust", "m-agent", "m-sys"):
        res = admin.delete(f"/api/messages/{mid}")
        assert res.status_code == 200
        assert res.json() == {
            "status": "success",
            "deletedMessageId": mid,
            "threadId": "t-review",
            "threadState": "needs-review",
        }

    # Deleting 1 of 2 drafts keeps needs-review
    res_d1 = admin.delete("/api/messages/m-draft-1")
    assert res_d1.status_code == 200
    assert res_d1.json()["threadState"] == "needs-review"

    # Deleting last draft in needs-review transitions to auto-reply
    res_d2 = admin.delete("/api/messages/m-draft-2")
    assert res_d2.status_code == 200
    assert res_d2.json()["threadState"] == "auto-reply"

    # Deleting draft in taken-over thread preserves taken-over
    res_taken = admin.delete("/api/messages/m-taken-draft")
    assert res_taken.status_code == 200
    assert res_taken.json()["threadState"] == "taken-over"

    # Deleting customer message in resolved thread preserves resolved
    res_resolved = admin.delete("/api/messages/m-resolved-cust")
    assert res_resolved.status_code == 200
    assert res_resolved.json()["threadState"] == "resolved"

    with TestingSession() as db:
        # InboundWebhookReceipt is preserved
        assert db.query(InboundWebhookReceipt).filter(
            InboundWebhookReceipt.provider_message_id == "rcpt-1"
        ).count() == 1
        # No ThreadEvent rows were added
        assert db.query(ThreadEvent).count() == 0
        # All 7 deleted messages are gone
        assert db.query(Message).count() == 0
