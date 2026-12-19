"""Tests for admin-only DELETE /api/threads/{thread_id} endpoint."""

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
from backend.models.domain import (
    ArrivalSession,
    BlockedContact,
    CalendarEvent,
    InboundWebhookReceipt,
    Message,
    Note,
    Thread,
    ThreadEvent,
)


@pytest.fixture
def isolated_delete_thread_env(monkeypatch, tmp_path):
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


def test_delete_thread_rbac_401_403_and_404(isolated_delete_thread_env):
    TestingSession = isolated_delete_thread_env
    now = datetime.utcnow()
    with TestingSession() as db:
        db.add(Thread(
            id="t-rbac-del",
            customer_phone="+61411111111",
            sms_account_key="primary",
            state="auto-reply",
            sla_due_at=now + timedelta(hours=24),
        ))
        db.commit()

    unauth = TestClient(main.app)
    assert unauth.delete("/api/threads/t-rbac-del").status_code == 401

    admin = _login_admin()
    emp = _login_user(admin)
    assert emp.delete("/api/threads/t-rbac-del").status_code == 403

    assert admin.delete("/api/threads/nonexistent-thread").status_code == 404

    with TestingSession() as db:
        assert db.query(Thread).filter(Thread.id == "t-rbac-del").count() == 1


def test_delete_thread_cascades_messages_notes_events_and_preserves_bookings_arrivals_receipts_blocks(
    isolated_delete_thread_env,
):
    TestingSession = isolated_delete_thread_env
    now = datetime.utcnow()

    with TestingSession() as db:
        db.add(Thread(
            id="t-del-1",
            customer_phone="+61422333444",
            sms_account_key="primary",
            state="needs-review",
            sla_due_at=now + timedelta(hours=24),
        ))
        db.add_all([
            Message(id="m-1", thread_id="t-del-1", role="customer", text="Hi", provider_message_id="rcpt-t1", at=now),
            Message(id="m-2", thread_id="t-del-1", role="draft", text="Draft", at=now),
        ])
        db.add(Note(id="n-1", thread_id="t-del-1", agent_id="admin", text="Internal note", at=now))
        db.add(ThreadEvent(id="e-1", thread_id="t-del-1", type="escalation", agent_id="system", at=now))
        db.add(CalendarEvent(
            id="cal-1",
            summary="Client - Massage (Tori)",
            customer_phone="+61422333444",
            sms_account_key="primary",
            thread_id="t-del-1",
            start_time=now + timedelta(days=1),
            end_time=now + timedelta(days=1, hours=1),
            status="scheduled",
        ))
        db.add(ArrivalSession(
            id="arr-1",
            booking_id="cal-1",
            thread_id="t-del-1",
            sms_account_key="primary",
            invite_token_hash="hash-arr-1",
            status="invited",
            expires_at=now + timedelta(days=2),
        ))
        db.add(InboundWebhookReceipt(
            provider_message_id="rcpt-t1",
            from_phone="+61422333444",
            received_at=now,
        ))
        db.add(BlockedContact(
            id="blk-1",
            sms_account_key="primary",
            customer_phone="+61422333444",
            blocked_at=now,
        ))
        db.commit()

    admin = _login_admin()
    res = admin.delete("/api/threads/t-del-1")
    assert res.status_code == 200
    assert res.json() == {"status": "success", "deletedThreadId": "t-del-1"}

    with TestingSession() as db:
        assert db.query(Thread).filter(Thread.id == "t-del-1").count() == 0
        assert db.query(Message).filter(Message.thread_id == "t-del-1").count() == 0
        assert db.query(Note).filter(Note.thread_id == "t-del-1").count() == 0
        assert db.query(ThreadEvent).filter(ThreadEvent.thread_id == "t-del-1").count() == 0

        cal = db.query(CalendarEvent).filter(CalendarEvent.id == "cal-1").one()
        assert cal.thread_id is None

        arr = db.query(ArrivalSession).filter(ArrivalSession.id == "arr-1").one()
        assert arr.thread_id is None

        assert db.query(InboundWebhookReceipt).filter(
            InboundWebhookReceipt.provider_message_id == "rcpt-t1"
        ).count() == 1
        assert db.query(BlockedContact).filter(BlockedContact.id == "blk-1").count() == 1
