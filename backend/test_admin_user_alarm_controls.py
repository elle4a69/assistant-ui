"""Unit tests for admin-only remote User App phone alarm trigger and silence endpoints."""

from __future__ import annotations

from datetime import datetime, timedelta
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.core.database as core_db
import backend.main as main
import backend.routes.user as user_routes
from backend.core.database import Base, get_db
from backend.models.domain import ArrivalSession, UserAppEvent


@pytest.fixture
def isolated_env(monkeypatch, tmp_path):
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

    yield TestingSession, tmp_path
    main.app.dependency_overrides.clear()


def _login_admin(client: TestClient) -> None:
    res = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "super-secret-admin"},
    )
    assert res.status_code == 200, res.text


def _enable_and_login_user(admin_client: TestClient, user_client: TestClient) -> None:
    res = admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "staff1",
            "userPassword": "staff-password-123",
        },
    )
    assert res.status_code == 200, res.text
    login_res = user_client.post(
        "/api/auth/login",
        json={"username": "staff1", "password": "staff-password-123"},
    )
    assert login_res.status_code == 200, login_res.text


def test_user_alarm_endpoints_require_admin_auth(isolated_env):
    anon_client = TestClient(main.app)
    assert anon_client.post("/api/admin/user-alarm/trigger").status_code == 401
    assert anon_client.post("/api/admin/user-alarm/silence").status_code == 401

    admin_client = TestClient(main.app)
    _login_admin(admin_client)
    user_client = TestClient(main.app)
    _enable_and_login_user(admin_client, user_client)

    assert user_client.post("/api/admin/user-alarm/trigger").status_code == 403
    assert user_client.post("/api/admin/user-alarm/silence").status_code == 403


def test_admin_trigger_user_phone_alarm_publishes_continuous_sse_event(isolated_env):
    TestingSession, _ = isolated_env
    admin_client = TestClient(main.app)
    _login_admin(admin_client)

    res = admin_client.post("/api/admin/user-alarm/trigger")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True
    assert body["action"] == "triggered"
    assert isinstance(body["alertId"], str) and body["alertId"].startswith("admin_alarm:")
    assert body["message"] == "Admin needs your attention right now."
    assert isinstance(body["activeUserConnections"], int)

    with TestingSession() as db:
        events = db.query(UserAppEvent).order_by(UserAppEvent.id.asc()).all()
        assert len(events) == 1
        evt = events[0]
        assert evt.event_type == "admin_manual_alarm"
        assert evt.alert_id == body["alertId"]
        payload = json.loads(evt.payload_json)
        assert payload["category"] == "admin_alarm"
        assert payload["behavior"] == "continuous_until_ack"
        assert payload["forceMaxAlarmVolume"] is True
        assert payload["allowAck"] is True
        assert payload["title"] == "Admin Alarm"
        assert payload["bodyLines"] == ["Admin needs your attention right now."]
        assert payload["message"] == "Admin needs your attention right now."


def test_admin_trigger_user_phone_alarm_with_custom_message(isolated_env):
    TestingSession, _ = isolated_env
    admin_client = TestClient(main.app)
    _login_admin(admin_client)

    res = admin_client.post(
        "/api/admin/user-alarm/trigger",
        json={"message": "Client is at the front door!"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True
    assert body["action"] == "triggered"
    assert isinstance(body["alertId"], str) and body["alertId"].startswith("admin_alarm:")
    assert body["message"] == "Client is at the front door!"
    assert isinstance(body["activeUserConnections"], int)

    with TestingSession() as db:
        events = db.query(UserAppEvent).order_by(UserAppEvent.id.asc()).all()
        assert len(events) == 1
        evt = events[0]
        assert evt.event_type == "admin_manual_alarm"
        assert evt.alert_id == body["alertId"]
        payload = json.loads(evt.payload_json)
        assert payload["category"] == "admin_alarm"
        assert payload["behavior"] == "continuous_until_ack"
        assert payload["forceMaxAlarmVolume"] is True
        assert payload["allowAck"] is True
        assert payload["title"] == "Admin Alarm"
        assert payload["bodyLines"] == ["Client is at the front door!"]
        assert payload["message"] == "Client is at the front door!"


def test_admin_silence_user_phone_alarm_clears_db_flags_and_publishes_wildcard_silence(
    isolated_env, monkeypatch
):
    TestingSession, _ = isolated_env
    now = datetime.utcnow()

    cleared_push_ids = []
    monkeypatch.setattr(
        user_routes,
        "send_arrival_clear_notifications",
        lambda session_id: cleared_push_ids.append(session_id),
    )

    with TestingSession() as db:
        # 1) Unacknowledged active arrival session with next_alert_at scheduled
        s1 = ArrivalSession(
            id="sess-unacked",
            booking_id="bk-1",
            invite_token_hash="hash-1",
            status="active",
            expires_at=now + timedelta(hours=2),
            activated_at=now - timedelta(minutes=2),
            acknowledged_at=None,
            next_alert_at=now + timedelta(seconds=30),
            followup_alert_active=False,
            booking_end_alarm_active=False,
            alert_count=1,
            created_at=now,
            last_activity_at=now,
        )
        # 2) Session with followup alert active
        s2 = ArrivalSession(
            id="sess-followup",
            booking_id="bk-2",
            invite_token_hash="hash-2",
            status="active",
            expires_at=now + timedelta(hours=2),
            activated_at=now - timedelta(minutes=10),
            acknowledged_at=now - timedelta(minutes=9),
            next_alert_at=None,
            followup_alert_active=True,
            followup_alert_at=now - timedelta(minutes=1),
            booking_end_alarm_active=False,
            alert_count=2,
            created_at=now,
            last_activity_at=now,
        )
        # 3) Session with booking-end alarm active
        s3 = ArrivalSession(
            id="sess-booking-end",
            booking_id="bk-3",
            invite_token_hash="hash-3",
            status="active",
            expires_at=now + timedelta(hours=2),
            activated_at=now - timedelta(minutes=50),
            acknowledged_at=now - timedelta(minutes=49),
            next_alert_at=None,
            followup_alert_active=False,
            booking_end_alarm_active=True,
            booking_end_alarm_at=now - timedelta(seconds=10),
            booking_end_alarm_acked_at=None,
            booking_end_alarm_count=1,
            alert_count=1,
            created_at=now,
            last_activity_at=now,
        )
        # 4) Already-clean session that should not be counted
        s4 = ArrivalSession(
            id="sess-clean",
            booking_id="bk-4",
            invite_token_hash="hash-4",
            status="active",
            expires_at=now + timedelta(hours=2),
            activated_at=now - timedelta(minutes=20),
            acknowledged_at=now - timedelta(minutes=19),
            next_alert_at=None,
            followup_alert_active=False,
            followup_alert_at=None,
            booking_end_alarm_active=False,
            booking_end_alarm_at=None,
            booking_end_alarm_acked_at=now - timedelta(minutes=5),
            alert_count=1,
            created_at=now,
            last_activity_at=now,
        )
        db.add_all([s1, s2, s3, s4])
        db.commit()

    admin_client = TestClient(main.app)
    _login_admin(admin_client)

    res = admin_client.post("/api/admin/user-alarm/silence")
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True
    assert body["action"] == "silenced"
    assert body["clearedSessions"] == 3
    assert isinstance(body["activeUserConnections"], int)
    assert set(cleared_push_ids) == {"sess-unacked", "sess-followup", "sess-booking-end"}

    with TestingSession() as db:
        r1 = db.query(ArrivalSession).filter(ArrivalSession.id == "sess-unacked").one()
        assert r1.acknowledged_at is not None
        assert r1.next_alert_at is None

        r2 = db.query(ArrivalSession).filter(ArrivalSession.id == "sess-followup").one()
        assert r2.followup_alert_active is False
        assert r2.followup_alert_at is None

        r3 = db.query(ArrivalSession).filter(ArrivalSession.id == "sess-booking-end").one()
        assert r3.booking_end_alarm_active is False
        assert r3.booking_end_alarm_at is None
        assert r3.booking_end_alarm_acked_at is not None

        events = (
            db.query(UserAppEvent)
            .filter(UserAppEvent.event_type == "alert_silenced")
            .order_by(UserAppEvent.id.desc())
            .all()
        )
        assert len(events) == 1
        evt = events[0]
        assert evt.alert_id == "*"
        payload = json.loads(evt.payload_json)
        assert payload == {
            "category": "system",
            "behavior": "silence",
            "targetAlertId": "*",
            "title": "Alarms Silenced by Admin",
            "bodyLines": [],
        }


def test_user_alarm_endpoints_fail_closed_when_publish_fails(isolated_env, monkeypatch):
    admin_client = TestClient(main.app)
    _login_admin(admin_client)
    monkeypatch.setattr(user_routes, "publish_user_event", lambda *args, **kwargs: None)

    trigger_res = admin_client.post("/api/admin/user-alarm/trigger")
    assert trigger_res.status_code == 500

    silence_res = admin_client.post("/api/admin/user-alarm/silence")
    assert silence_res.status_code == 500
