"""Tests for Voice-Activated Offline Deterrence Alert settings, RBAC, and SSE config sync."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.core.database as core_db
import backend.main as main
from backend.core.database import Base, get_db
from backend.models.domain import EmployeeAppEvent
from backend.services.employee_service import (
    DEFAULT_VOICE_TRIGGER_MESSAGE_1,
    DEFAULT_VOICE_TRIGGER_MESSAGE_2,
    DEFAULT_VOICE_TRIGGER_PHRASE,
    build_employee_app_config_response,
    public_employee_settings_view,
)


@pytest.fixture
def voice_trigger_env(monkeypatch, tmp_path):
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
    monkeypatch.setattr(main, "EMPLOYEE_APP_CONFIG_PATH", str(tmp_path / "employee_app_config.json"))
    monkeypatch.setattr(main, "AUTH_USERNAME", "admin")
    monkeypatch.setattr(main, "AUTH_PASSWORD", "admin-pw-test")

    admin_client = TestClient(main.app)
    admin_client.post("/api/auth/login", json={"username": "admin", "password": "admin-pw-test"})
    setup_res = admin_client.post(
        "/api/settings/employee-app",
        json={
            "employeeEnabled": True,
            "employeeUsername": "staff",
            "employeePassword": "staff-pw-test",
        },
    )
    assert setup_res.status_code == 200

    emp_client = TestClient(main.app)
    emp_login = emp_client.post("/api/auth/login", json={"username": "staff", "password": "staff-pw-test"})
    assert emp_login.status_code == 200

    public_client = TestClient(main.app)
    yield TestingSession, tmp_path, admin_client, emp_client, public_client
    main.app.dependency_overrides.clear()


def test_default_voice_trigger_fields_in_views(voice_trigger_env):
    settings_view = public_employee_settings_view()
    assert settings_view["voiceTriggerEnabled"] is False
    assert settings_view["voiceTriggerPhrase"] == DEFAULT_VOICE_TRIGGER_PHRASE
    assert settings_view["voiceTriggerMessage1"] == DEFAULT_VOICE_TRIGGER_MESSAGE_1
    assert settings_view["voiceTriggerMessage2"] == DEFAULT_VOICE_TRIGGER_MESSAGE_2

    app_cfg = build_employee_app_config_response()
    assert app_cfg["voiceTriggerEnabled"] is False
    assert app_cfg["voiceTriggerPhrase"] == DEFAULT_VOICE_TRIGGER_PHRASE
    assert app_cfg["voiceTriggerMessage1"] == DEFAULT_VOICE_TRIGGER_MESSAGE_1
    assert app_cfg["voiceTriggerMessage2"] == DEFAULT_VOICE_TRIGGER_MESSAGE_2


def test_employee_and_admin_voice_trigger_get_put_rbac_and_sse(voice_trigger_env):
    TestingSession, tmp_path, admin_client, emp_client, public_client = voice_trigger_env

    # Unauthenticated public requests must fail closed with 401
    assert public_client.get("/api/employee/voice-trigger-settings").status_code == 401
    assert (
        public_client.put(
            "/api/employee/voice-trigger-settings",
            json={
                "voiceTriggerEnabled": True,
                "voiceTriggerPhrase": "code red",
                "voiceTriggerMessage1": "Alert 1",
                "voiceTriggerMessage2": "Alert 2",
            },
        ).status_code
        == 401
    )

    # Employee GET returns defaults
    emp_get = emp_client.get("/api/employee/voice-trigger-settings")
    assert emp_get.status_code == 200
    emp_get_body = emp_get.json()
    assert emp_get_body["voiceTriggerEnabled"] is False
    assert emp_get_body["voiceTriggerPhrase"] == DEFAULT_VOICE_TRIGGER_PHRASE
    initial_version = emp_get_body["configVersion"]

    # Employee PUT updates config, increments configVersion, and emits config_updated SSE
    emp_put = emp_client.put(
        "/api/employee/voice-trigger-settings",
        json={
            "voiceTriggerEnabled": True,
            "voiceTriggerPhrase": "  help me now  ",
            "voiceTriggerMessage1": "  Police notified of location.  ",
            "voiceTriggerMessage2": "  Stay calm, help is coming.  ",
        },
    )
    assert emp_put.status_code == 200
    put_body = emp_put.json()
    assert put_body == {
        "voiceTriggerEnabled": True,
        "voiceTriggerPhrase": "help me now",
        "voiceTriggerMessage1": "Police notified of location.",
        "voiceTriggerMessage2": "Stay calm, help is coming.",
        "configVersion": initial_version + 1,
    }

    # Persisted on disk in employee_app_config.json
    persisted = json.loads((tmp_path / "employee_app_config.json").read_text(encoding="utf-8"))
    assert persisted["voiceTriggerEnabled"] is True
    assert persisted["voiceTriggerPhrase"] == "help me now"
    assert persisted["voiceTriggerMessage1"] == "Police notified of location."
    assert persisted["voiceTriggerMessage2"] == "Stay calm, help is coming."
    assert persisted["configVersion"] == initial_version + 1

    # SSE config_updated event recorded with configVersion & voiceTriggerEnabled
    with TestingSession() as db:
        events = (
            db.query(EmployeeAppEvent)
            .filter(EmployeeAppEvent.event_type == "config_updated")
            .order_by(EmployeeAppEvent.id.desc())
            .all()
        )
        assert len(events) >= 1
        latest_payload = json.loads(events[0].payload_json)
        assert latest_payload["configVersion"] == initial_version + 1
        assert latest_payload["voiceTriggerEnabled"] is True

    # Admin GET and PUT are also allowed
    admin_get = admin_client.get("/api/employee/voice-trigger-settings")
    assert admin_get.status_code == 200
    assert admin_get.json()["voiceTriggerPhrase"] == "help me now"

    admin_put = admin_client.put(
        "/api/employee/voice-trigger-settings",
        json={
            "voiceTriggerEnabled": False,
            "voiceTriggerPhrase": "safe word",
            "voiceTriggerMessage1": "Msg one",
            "voiceTriggerMessage2": "Msg two",
        },
    )
    assert admin_put.status_code == 200
    assert admin_put.json()["voiceTriggerEnabled"] is False
    assert admin_put.json()["configVersion"] == initial_version + 2


def test_voice_trigger_validation_and_admin_settings_persistence(voice_trigger_env):
    _, tmp_path, admin_client, emp_client, _ = voice_trigger_env

    # Empty or too-short phrase when enabled -> 400
    bad_empty = emp_client.put(
        "/api/employee/voice-trigger-settings",
        json={
            "voiceTriggerEnabled": True,
            "voiceTriggerPhrase": "   ",
            "voiceTriggerMessage1": "Alert 1",
            "voiceTriggerMessage2": "Alert 2",
        },
    )
    assert bad_empty.status_code == 400

    bad_short = emp_client.put(
        "/api/employee/voice-trigger-settings",
        json={
            "voiceTriggerEnabled": True,
            "voiceTriggerPhrase": "ab",
            "voiceTriggerMessage1": "Alert 1",
            "voiceTriggerMessage2": "Alert 2",
        },
    )
    assert bad_short.status_code == 400

    # Empty message1/message2 -> 400
    bad_msg1 = emp_client.put(
        "/api/employee/voice-trigger-settings",
        json={
            "voiceTriggerEnabled": False,
            "voiceTriggerPhrase": "emergency",
            "voiceTriggerMessage1": "   ",
            "voiceTriggerMessage2": "Alert 2",
        },
    )
    assert bad_msg1.status_code == 400

    bad_msg2 = emp_client.put(
        "/api/employee/voice-trigger-settings",
        json={
            "voiceTriggerEnabled": False,
            "voiceTriggerPhrase": "emergency",
            "voiceTriggerMessage1": "Alert 1",
            "voiceTriggerMessage2": "x" * 301,
        },
    )
    assert bad_msg2.status_code == 400

    # Admin POST /api/settings/employee-app validation -> 400
    admin_bad = admin_client.post(
        "/api/settings/employee-app",
        json={
            "employeeEnabled": True,
            "employeeUsername": "staff",
            "voiceTriggerEnabled": True,
            "voiceTriggerPhrase": "hi",
        },
    )
    assert admin_bad.status_code == 400

    # Admin POST /api/settings/employee-app persistence
    admin_ok = admin_client.post(
        "/api/settings/employee-app",
        json={
            "employeeEnabled": True,
            "employeeUsername": "staff",
            "voiceTriggerEnabled": True,
            "voiceTriggerPhrase": "redwood",
            "voiceTriggerMessage1": "Custom msg 1",
            "voiceTriggerMessage2": "Custom msg 2",
        },
    )
    assert admin_ok.status_code == 200
    body = admin_ok.json()
    assert body["voiceTriggerEnabled"] is True
    assert body["voiceTriggerPhrase"] == "redwood"
    assert body["voiceTriggerMessage1"] == "Custom msg 1"
    assert body["voiceTriggerMessage2"] == "Custom msg 2"

    persisted = json.loads((tmp_path / "employee_app_config.json").read_text(encoding="utf-8"))
    assert persisted["voiceTriggerEnabled"] is True
    assert persisted["voiceTriggerPhrase"] == "redwood"
    assert persisted["voiceTriggerMessage1"] == "Custom msg 1"
    assert persisted["voiceTriggerMessage2"] == "Custom msg 2"
