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


def _mock_sms_and_calendar(monkeypatch):
    from backend import main as backend_main
    from backend.core import clients as core_clients
    from backend.routes import arrival as arrival_routes
    from backend.routes import booking as booking_routes

    monkeypatch.setattr(
        core_clients.mobilemessage_service,
        "send_sms",
        lambda *a, **kw: {"status": "sent", "message_id": "msg-vg-1"},
    )
    monkeypatch.setattr(
        core_clients.mobilemessage_service,
        "send_mms",
        lambda *a, **kw: {"status": "sent", "message_id": "msg-vg-mms-1"},
    )
    monkeypatch.setattr(
        core_clients.mobilemessage_service,
        "delivery_error",
        lambda *a, **kw: None,
    )
    monkeypatch.setattr(core_clients.calendar_service, "service", None, raising=False)
    monkeypatch.setattr(
        core_clients.calendar_service,
        "delete_booking",
        lambda *a, **kw: False,
        raising=False,
    )
    monkeypatch.setattr(arrival_routes, "booking_availability_error", lambda *a, **kw: None)
    monkeypatch.setattr(backend_main, "booking_availability_error", lambda *a, **kw: None, raising=False)
    monkeypatch.setattr(booking_routes.calendar_service, "service", None, raising=False)


def test_im_ready_arms_voice_guard_regardless_of_show_duration(voice_trigger_env, monkeypatch):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    from backend.models.domain import ArrivalSession, CalendarEvent
    from backend.services.arrival_service import _issue_arrival_invite

    TestingSession, _, admin_client, emp_client, _ = voice_trigger_env
    _mock_sms_and_calendar(monkeypatch)

    now_utc = datetime.utcnow()
    hobart_now = datetime.now(ZoneInfo("Australia/Hobart")).replace(tzinfo=None)
    booking_id = "vg-booking-ready-1"

    with TestingSession() as db:
        session, _ = _issue_arrival_invite(
            db,
            booking_id=booking_id,
            summary="Alex - 45m Session - Mia",
            customer_phone="+61400000111",
            sms_account_key="primary",
            start_time=hobart_now + timedelta(minutes=5),
            end_time=hobart_now + timedelta(minutes=50),
        )
        booking = db.query(CalendarEvent).filter(CalendarEvent.id == booking_id).first()
        booking.show_duration = False
        session.status = "active"
        session.activated_at = now_utc
        session.expires_at = now_utc + timedelta(hours=2)
        db.commit()
        session_id = session.id

    # Initially inactive
    cfg_before = emp_client.get("/api/employee/app-config")
    assert cfg_before.status_code == 200
    assert cfg_before.json()["voiceGuardActive"] is False
    assert cfg_before.json()["voiceGuardUntil"] is None

    # Quick reply slot 3 ("I'm ready") arms voice_guard_until for booking duration even when show_duration=False
    before_send = datetime.utcnow()
    res = admin_client.post(
        f"/api/arrival/admin/sessions/{session_id}/messages",
        json={"text": "I'm ready, come in.", "quickReplySlot": 3},
    )
    after_send = datetime.utcnow()
    assert res.status_code == 200
    body = res.json()
    assert body["voiceGuardUntil"] is not None
    assert body["voiceGuardUntil"].endswith("Z")

    with TestingSession() as db:
        refreshed = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
        assert refreshed.voice_guard_until is not None
        assert refreshed.booking_end_alarm_at is None
        delta_mins = (refreshed.voice_guard_until - before_send).total_seconds() / 60.0
        assert 44.0 <= delta_mins <= 46.0
        assert refreshed.voice_guard_until <= after_send + timedelta(minutes=45, seconds=5)

        events = (
            db.query(EmployeeAppEvent)
            .filter(EmployeeAppEvent.event_type == "config_updated")
            .order_by(EmployeeAppEvent.id.desc())
            .all()
        )
        assert len(events) >= 1
        latest = json.loads(events[0].payload_json)
        assert latest["voiceGuardActive"] is True
        assert latest["voiceGuardUntil"] == body["voiceGuardUntil"]

    cfg_after = emp_client.get("/api/employee/app-config")
    assert cfg_after.status_code == 200
    assert cfg_after.json()["voiceGuardActive"] is True
    assert cfg_after.json()["voiceGuardUntil"] == body["voiceGuardUntil"]


def test_voice_guard_preserved_on_session_expiry_and_cleared_by_alert_worker(voice_trigger_env):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    from backend.models.domain import ArrivalSession
    from backend.services.arrival_service import (
        _issue_arrival_invite,
        expire_arrival_sessions_if_due,
        process_due_arrival_alerts,
    )

    TestingSession, _, _, emp_client, _ = voice_trigger_env
    now_utc = datetime.utcnow()
    hobart_now = datetime.now(ZoneInfo("Australia/Hobart")).replace(tzinfo=None)
    booking_id = "vg-booking-expire-1"

    with TestingSession() as db:
        session, _ = _issue_arrival_invite(
            db,
            booking_id=booking_id,
            summary="Sam - 60m Session - Mia",
            customer_phone="+61400000112",
            sms_account_key="primary",
            start_time=hobart_now - timedelta(minutes=10),
            end_time=hobart_now + timedelta(minutes=50),
        )
        guard_until = now_utc + timedelta(minutes=45)
        session.status = "active"
        session.activated_at = now_utc - timedelta(minutes=15)
        session.expires_at = now_utc - timedelta(minutes=1)
        session.voice_guard_until = guard_until
        db.commit()
        session_id = session.id

    # expire_arrival_sessions_if_due must preserve voice_guard_until
    with TestingSession() as db:
        expired_ids = expire_arrival_sessions_if_due(db, now=now_utc, session_ids=[session_id])
        assert session_id in expired_ids
        refreshed = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
        assert refreshed.status == "expired"
        assert refreshed.voice_guard_until == guard_until

    # Still active in app-config
    cfg_active = emp_client.get("/api/employee/app-config")
    assert cfg_active.status_code == 200
    assert cfg_active.json()["voiceGuardActive"] is True

    # Move voice_guard_until into the past and run process_due_arrival_alerts
    with TestingSession() as db:
        sess = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
        sess.voice_guard_until = datetime.utcnow() - timedelta(seconds=5)
        db.commit()
        before_event_count = db.query(EmployeeAppEvent).filter(EmployeeAppEvent.event_type == "config_updated").count()

    process_due_arrival_alerts()

    with TestingSession() as db:
        refreshed = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
        assert refreshed.voice_guard_until is None
        events = (
            db.query(EmployeeAppEvent)
            .filter(EmployeeAppEvent.event_type == "config_updated")
            .order_by(EmployeeAppEvent.id.desc())
            .all()
        )
        assert len(events) == before_event_count + 1
        latest = json.loads(events[0].payload_json)
        assert latest["voiceGuardActive"] is False
        assert latest["voiceGuardUntil"] is None


def test_voice_guard_cleared_on_cancel_reschedule_and_admin_booking_mutations(voice_trigger_env, monkeypatch):
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo

    from backend.models.domain import ArrivalSession
    from backend.services.arrival_service import _issue_arrival_invite

    TestingSession, _, admin_client, _, public_client = voice_trigger_env
    _mock_sms_and_calendar(monkeypatch)

    now_utc = datetime.utcnow()
    hobart_now = datetime.now(ZoneInfo("Australia/Hobart")).replace(tzinfo=None)

    def _seed_guarded_session(booking_id: str, phone: str):
        with TestingSession() as db:
            session, invite_token = _issue_arrival_invite(
                db,
                booking_id=booking_id,
                summary="Pat - 60m Session - Mia",
                customer_phone=phone,
                sms_account_key="primary",
                start_time=hobart_now + timedelta(hours=2),
                end_time=hobart_now + timedelta(hours=3),
            )
            session.voice_guard_until = now_utc + timedelta(minutes=60)
            db.commit()
            return session.id, invite_token

    # 1. Self-service reschedule clears voice_guard_until and emits config_updated
    sid_resched, tok_resched = _seed_guarded_session("vg-resched-1", "+61400000121")
    new_start_iso = (
        (datetime.now(ZoneInfo("Australia/Hobart")) + timedelta(hours=4))
        .replace(microsecond=0)
        .isoformat()
    )
    res_resched = public_client.post(
        "/api/arrival/reschedule",
        json={"inviteToken": tok_resched, "startTime": new_start_iso},
    )
    assert res_resched.status_code == 200
    with TestingSession() as db:
        assert db.query(ArrivalSession).filter(ArrivalSession.id == sid_resched).first().voice_guard_until is None
        latest = json.loads(
            db.query(EmployeeAppEvent)
            .filter(EmployeeAppEvent.event_type == "config_updated")
            .order_by(EmployeeAppEvent.id.desc())
            .first()
            .payload_json
        )
        assert latest["voiceGuardActive"] is False

    # 2. Self-service cancel clears voice_guard_until and emits config_updated
    sid_cancel, tok_cancel = _seed_guarded_session("vg-cancel-1", "+61400000122")
    res_cancel = public_client.post("/api/arrival/cancel", json={"inviteToken": tok_cancel})
    assert res_cancel.status_code == 200
    with TestingSession() as db:
        assert db.query(ArrivalSession).filter(ArrivalSession.id == sid_cancel).first().voice_guard_until is None
        latest = json.loads(
            db.query(EmployeeAppEvent)
            .filter(EmployeeAppEvent.event_type == "config_updated")
            .order_by(EmployeeAppEvent.id.desc())
            .first()
            .payload_json
        )
        assert latest["voiceGuardActive"] is False

    # 3. Admin PUT cancel clears voice_guard_until and emits config_updated
    sid_put, _ = _seed_guarded_session("vg-put-cancel-1", "+61400000123")
    res_put = admin_client.put(
        "/api/calendar/bookings/vg-put-cancel-1",
        json={"status": "cancelled"},
    )
    assert res_put.status_code == 200
    with TestingSession() as db:
        assert db.query(ArrivalSession).filter(ArrivalSession.id == sid_put).first().voice_guard_until is None
        latest = json.loads(
            db.query(EmployeeAppEvent)
            .filter(EmployeeAppEvent.event_type == "config_updated")
            .order_by(EmployeeAppEvent.id.desc())
            .first()
            .payload_json
        )
        assert latest["voiceGuardActive"] is False

    # 4. Admin DELETE clears voice_guard_until and emits config_updated
    sid_del, _ = _seed_guarded_session("vg-delete-1", "+61400000124")
    res_del = admin_client.delete("/api/calendar/bookings/vg-delete-1")
    assert res_del.status_code == 200
    with TestingSession() as db:
        assert db.query(ArrivalSession).filter(ArrivalSession.id == sid_del).first().voice_guard_until is None
        latest = json.loads(
            db.query(EmployeeAppEvent)
            .filter(EmployeeAppEvent.event_type == "config_updated")
            .order_by(EmployeeAppEvent.id.desc())
            .first()
            .payload_json
        )
        assert latest["voiceGuardActive"] is False
