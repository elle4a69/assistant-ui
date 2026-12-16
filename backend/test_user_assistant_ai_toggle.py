"""Tests for the User App Assistant AI Responses toggle (`userAssistantAiEnabled`)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.core.database as core_db
import backend.main as main
from backend.core.database import Base, get_db
from backend.models.domain import (
    AppointmentAssistantMessage,
    AppointmentWorkflowCase,
    CalendarEvent,
    Thread,
)
from backend.services.user_service import save_user_app_config


class _StubOpenAIResponses:
    def __init__(self, handler):
        self._handler = handler
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        result = self._handler(kwargs)
        if isinstance(result, Exception):
            raise result
        return SimpleNamespace(output_text=result)


class _StubOpenAIClient:
    def __init__(self, handler):
        self.responses = _StubOpenAIResponses(handler)


class _StubMobileMessage:
    def __init__(self):
        self.sent = []

    def send_sms(self, phone, text_body, idempotency_key=None, account_key="primary"):
        self.sent.append({
            "phone": phone,
            "text": text_body,
            "idempotency_key": idempotency_key,
            "account_key": account_key,
        })
        return {"status": "success", "id": idempotency_key or "msg-1"}

    def delivery_error(self, result):
        if isinstance(result, dict) and result.get("status") == "error":
            return result.get("error") or "Delivery failed"
        return None

    def apply_gateway_dispatch_metadata(self, msg, result):
        msg.delivery_status = "sent"
        msg.gateway_message_id = result.get("id")


@pytest.fixture
def toggle_env(monkeypatch, tmp_path):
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
    monkeypatch.setattr(main.calendar_service, "service", None)
    monkeypatch.setattr(main.calendar_service, "_get_service", lambda: None)
    monkeypatch.setattr(main.calendar_service, "db_session_factory", TestingSession)

    stub_sms = _StubMobileMessage()
    monkeypatch.setattr(main.mobilemessage_service, "send_sms", stub_sms.send_sms)
    monkeypatch.setattr(main.mobilemessage_service, "delivery_error", stub_sms.delivery_error)
    monkeypatch.setattr(
        main.mobilemessage_service,
        "apply_gateway_dispatch_metadata",
        stub_sms.apply_gateway_dispatch_metadata,
    )

    monkeypatch.setattr(main, "publish_user_event", lambda *args, **kwargs: 1)

    save_user_app_config(
        {
            "userEnabled": True,
            "userUsername": "staffuser",
            "userPassword": "staff-password-123",
        },
        auth_password="super-secret-admin",
        auth_username="admin",
    )

    yield TestingSession, stub_sms
    main.app.dependency_overrides.clear()


def _login_user(client: TestClient) -> None:
    resp = client.post(
        "/api/auth/login",
        json={"username": "staffuser", "password": "staff-password-123"},
    )
    assert resp.status_code == 200
    assert resp.json()["role"] == "user"


def _seed_case(db) -> AppointmentWorkflowCase:
    now_hobart = datetime(2026, 6, 15, 11, 0, 0)
    thread = Thread(
        id="thr-toggle-1",
        customer_phone="+61412345678",
        sms_account_key="primary",
        state="active",
        sla_due_at=datetime.utcnow() + timedelta(hours=1),
        auto_reply_enabled=True,
    )
    booking = CalendarEvent(
        id="bk-toggle-1",
        summary="Alex - Consultation",
        start_time=now_hobart,
        end_time=now_hobart + timedelta(minutes=30),
        buffer_minutes=0,
        status="scheduled",
        customer_phone="+61412345678",
        thread_id=thread.id,
        sms_account_key="primary",
    )
    case = AppointmentWorkflowCase(
        id="case-toggle-1",
        booking_id=booking.id,
        thread_id=thread.id,
        sms_account_key="primary",
        state="monitoring",
        monitored_start_time=now_hobart,
        followup_count=0,
        requires_user_attention=False,
    )
    db.add_all([thread, booking, case])
    db.commit()
    return case


def test_user_assistant_ai_default_and_persistence(toggle_env):
    admin_client = TestClient(main.app)
    admin_auth = ("admin", "super-secret-admin")

    # 1. Defaults to True in /api/settings/user-app
    settings_resp = admin_client.get("/api/settings/user-app", auth=admin_auth)
    assert settings_resp.status_code == 200
    assert settings_resp.json()["userAssistantAiEnabled"] is True

    # 2. Defaults to True in /api/user/app-config and /api/appointment-assistant/messages
    user_client = TestClient(main.app)
    _login_user(user_client)

    cfg_resp = user_client.get("/api/user/app-config")
    assert cfg_resp.status_code == 200
    assert cfg_resp.json()["userAssistantAiEnabled"] is True

    thread_resp = user_client.get("/api/appointment-assistant/messages")
    assert thread_resp.status_code == 200
    assert thread_resp.json()["settings"]["userAssistantAiEnabled"] is True

    # 3. Persist False via POST /api/settings/user-app
    save_resp = admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "staffuser",
            "userAssistantAiEnabled": False,
        },
        auth=admin_auth,
    )
    assert save_resp.status_code == 200
    assert save_resp.json()["userAssistantAiEnabled"] is False

    # 4. Partial update omitting userAssistantAiEnabled preserves False
    partial_resp = admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "staffuser",
            "arrivalWindowBeforeMinutes": 20,
        },
        auth=admin_auth,
    )
    assert partial_resp.status_code == 200
    assert partial_resp.json()["userAssistantAiEnabled"] is False

    # Confirm reflected in /api/user/app-config and /api/appointment-assistant/messages
    cfg_after = user_client.get("/api/user/app-config")
    assert cfg_after.status_code == 200
    assert cfg_after.json()["userAssistantAiEnabled"] is False

    thread_after = user_client.get("/api/appointment-assistant/messages")
    assert thread_after.status_code == 200
    assert thread_after.json()["settings"]["userAssistantAiEnabled"] is False


def test_user_assistant_ai_disabled_blocks_user_but_allows_read_and_admin(toggle_env, monkeypatch):
    TestingSession, stub_sms = toggle_env

    db = TestingSession()
    case = _seed_case(db)
    case_id = case.id
    db.close()

    def _ai_handler(kwargs):
        system_prompt = kwargs["input"][0]["content"]
        if "RESPONSE FORMAT (STRICT JSON ONLY" in system_prompt:
            return json.dumps({"reply": "Alex is booked for 11:00 AM.", "action": None})
        return "Hi Alex, just checking in on your ETA for today's booking!"

    stub_ai = _StubOpenAIClient(_ai_handler)
    monkeypatch.setattr(main, "openai_client", stub_ai)

    admin_client = TestClient(main.app)
    admin_auth = ("admin", "super-secret-admin")

    # Turn off User Assistant AI responses
    save_resp = admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "staffuser",
            "userAssistantAiEnabled": False,
        },
        auth=admin_auth,
    )
    assert save_resp.status_code == 200
    assert save_resp.json()["userAssistantAiEnabled"] is False

    user_client = TestClient(main.app)
    _login_user(user_client)

    # 1. GET /api/appointment-assistant/messages as user still returns 200 with userAssistantAiEnabled=False
    get_resp = user_client.get("/api/appointment-assistant/messages")
    assert get_resp.status_code == 200
    assert get_resp.json()["settings"]["userAssistantAiEnabled"] is False

    # 2. POST /api/appointment-assistant/messages as user returns 403, no OpenAI call, no persisted message
    post_resp = user_client.post(
        "/api/appointment-assistant/messages",
        json={"message": "Has Alex arrived yet?"},
    )
    assert post_resp.status_code == 403
    assert "turned off" in post_resp.json()["detail"].lower()
    assert len(stub_ai.responses.calls) == 0

    db = TestingSession()
    assert db.query(AppointmentAssistantMessage).count() == 0
    db.close()

    # 3. POST /api/appointment-assistant/cases/{case_id}/action with send_followup as user returns 403, no OpenAI call
    followup_resp = user_client.post(
        f"/api/appointment-assistant/cases/{case_id}/action",
        json={"action": "send_followup", "note": "Check ETA"},
    )
    assert followup_resp.status_code == 403
    assert len(stub_ai.responses.calls) == 0
    assert len(stub_sms.sent) == 0

    # Non-AI case action (keep_slot) for user remains allowed
    keep_resp = user_client.post(
        f"/api/appointment-assistant/cases/{case_id}/action",
        json={"action": "keep_slot"},
    )
    assert keep_resp.status_code == 200

    # 4. Admin can still POST /api/appointment-assistant/messages and send_followup
    admin_msg_resp = admin_client.post(
        "/api/appointment-assistant/messages",
        json={"message": "Check on Alex"},
        auth=admin_auth,
    )
    assert admin_msg_resp.status_code == 200
    assert admin_msg_resp.json()["assistantMessage"]["text"] == "Alex is booked for 11:00 AM."
    assert len(stub_ai.responses.calls) == 1

    admin_followup_resp = admin_client.post(
        f"/api/appointment-assistant/cases/{case_id}/action",
        json={"action": "send_followup", "note": "Admin follow-up"},
        auth=admin_auth,
    )
    assert admin_followup_resp.status_code == 200
    assert len(stub_ai.responses.calls) == 2
    assert len(stub_sms.sent) == 1
