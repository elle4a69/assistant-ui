"""Tests for Admin Notification Test & Verification Panel and live phone SSE/ack tracking."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.core.database as core_db
import backend.main as main
import backend.services.user_service as user_service
from backend.core.database import Base, get_db
from backend.models.domain import UserAppEvent, UserNotificationTestRun
from backend.services.user_service import save_user_app_config, stream_user_events

HOBART_TZ = ZoneInfo("Australia/Hobart")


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
    monkeypatch.setattr(main, "AVAILABILITY_CONFIG_PATH", str(tmp_path / "availability_config.json"))
    monkeypatch.setattr(main, "WORKING_HOURS_PATH", str(tmp_path / "working_hours.json"))
    monkeypatch.setattr(main.calendar_service, "service", None)
    monkeypatch.setattr(main, "AUTH_USERNAME", "admin")
    monkeypatch.setattr(main, "AUTH_PASSWORD", "super-secret-admin")

    save_user_app_config(
        {
            "userEnabled": True,
            "userUsername": "tori",
            "userPassword": "tori-password-123",
            "newBookingChimeCount": 3,
            "notifyOnlyDuringScheduledHours": True,
            "audioNotifyBeforeShiftMinutes": 30,
            "muteAudioDuringActiveBooking": True,
        }
    )

    yield TestingSession, tmp_path
    main.app.dependency_overrides.clear()


def _write_off_hours_availability(tmp_path):
    cfg = {
        "maxDaysAhead": 14,
        "weeklyHours": [
            {"day": day, "enabled": False, "open": "09:00", "close": "17:00", "slots": []}
            for day in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
        ],
    }
    (tmp_path / "availability_config.json").write_text(json.dumps(cfg), encoding="utf-8")


def _login_client(username: str, password: str) -> TestClient:
    client = TestClient(main.app)
    resp = client.post("/api/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return client


def test_admin_triggers_single_and_all_notifications_persisted_with_ack_endpoint(isolated_env):
    TestingSession, tmp_path = isolated_env
    _write_off_hours_availability(tmp_path)
    admin = _login_client("admin", "super-secret-admin")

    # Single trigger with bypassQuietRules=True
    single_resp = admin.post(
        "/api/admin/test-notifications/trigger",
        json={
            "triggers": ["new_booking"],
            "simulateInBooking": False,
            "bypassQuietRules": True,
        },
    )
    assert single_resp.status_code == 200, single_resp.text
    single_body = single_resp.json()
    assert single_body["ok"] is True
    assert len(single_body["runs"]) == 1
    run = single_body["runs"][0]
    assert run["eventType"] == "new_booking"
    assert run["status"] == "sent"
    assert run["alertId"] == f"test-notif:{run['id']}"
    assert isinstance(run["userAppEventId"], int)

    # All 5 supported triggers at once
    all_resp = admin.post(
        "/api/admin/test-notifications/trigger",
        json={
            "triggers": [
                "new_booking",
                "customer_arrival",
                "booking_end_warning",
                "arrival_message",
                "appointment_assistant_alert",
            ],
            "simulateInBooking": False,
            "bypassQuietRules": True,
        },
    )
    assert all_resp.status_code == 200, all_resp.text
    all_body = all_resp.json()
    assert len(all_body["runs"]) == 5

    with TestingSession() as db:
        db_runs = db.query(UserNotificationTestRun).all()
        assert len(db_runs) == 6
        for db_run in db_runs:
            assert db_run.status == "sent"
            assert db_run.user_app_event_id is not None
            ev = db.query(UserAppEvent).filter(UserAppEvent.id == db_run.user_app_event_id).first()
            assert ev is not None
            assert ev.event_type == db_run.event_type
            assert ev.alert_id == db_run.alert_id
            payload = json.loads(ev.payload_json)
            assert payload["ackEndpoint"] == f"/api/user/test-notification-receipt/{db_run.id}/ack"
            assert payload["title"].startswith("[TEST]")
            assert payload["forceMaxAlarmVolume"] is True
            if db_run.event_type == "new_booking":
                assert payload["burstCount"] == 3
                assert payload["behavior"] == "burst"
            elif db_run.event_type == "booking_end_warning":
                assert payload["maxDurationMs"] == 30000
                assert payload["behavior"] == "continuous_until_ack"

    # Status endpoint returns recent runs newest first
    status_resp = admin.get("/api/admin/test-notifications/status")
    assert status_resp.status_code == 200, status_resp.text
    status_body = status_resp.json()
    assert len(status_body["runs"]) == 6
    assert "activeUserConnections" in status_body
    assert "userOnline" in status_body


def test_simulate_in_booking_suppresses_normal_alerts_but_allows_booking_end_warning(isolated_env):
    TestingSession, tmp_path = isolated_env
    _write_off_hours_availability(tmp_path)
    admin = _login_client("admin", "super-secret-admin")

    resp = admin.post(
        "/api/admin/test-notifications/trigger",
        json={
            "triggers": ["new_booking", "customer_arrival", "booking_end_warning"],
            "simulateInBooking": True,
            "bypassQuietRules": False,
        },
    )
    assert resp.status_code == 200, resp.text
    by_type = {r["eventType"]: r for r in resp.json()["runs"]}

    assert by_type["new_booking"]["status"] == "suppressed"
    assert by_type["new_booking"]["suppressionReason"] == "active_booking_in_progress"
    assert by_type["new_booking"]["userAppEventId"] is None

    assert by_type["customer_arrival"]["status"] == "suppressed"
    assert by_type["customer_arrival"]["suppressionReason"] == "active_booking_in_progress"
    assert by_type["customer_arrival"]["userAppEventId"] is None

    assert by_type["booking_end_warning"]["status"] == "sent"
    assert by_type["booking_end_warning"]["suppressionReason"] is None
    assert isinstance(by_type["booking_end_warning"]["userAppEventId"], int)


def test_bypass_quiet_rules_delivers_new_booking_outside_scheduled_hours(isolated_env, monkeypatch):
    TestingSession, tmp_path = isolated_env
    _write_off_hours_availability(tmp_path)

    # Freeze time to Saturday 23:00 Hobart (definitely off-hours)
    off_hobart = datetime(2026, 6, 6, 23, 0, tzinfo=HOBART_TZ)
    off_utc_naive = off_hobart.astimezone(timezone.utc).replace(tzinfo=None)

    class _FrozenDateTime(datetime):
        @classmethod
        def utcnow(cls):
            return off_utc_naive

    monkeypatch.setattr(user_service, "datetime", _FrozenDateTime)

    admin = _login_client("admin", "super-secret-admin")

    # Without bypassQuietRules -> suppressed by scheduled_off_hours
    suppressed_resp = admin.post(
        "/api/admin/test-notifications/trigger",
        json={
            "triggers": ["new_booking"],
            "simulateInBooking": False,
            "bypassQuietRules": False,
        },
    )
    assert suppressed_resp.status_code == 200
    sup_run = suppressed_resp.json()["runs"][0]
    assert sup_run["status"] == "suppressed"
    assert sup_run["suppressionReason"] == "scheduled_off_hours"

    # With bypassQuietRules=True -> delivered (status="sent")
    bypass_resp = admin.post(
        "/api/admin/test-notifications/trigger",
        json={
            "triggers": ["new_booking"],
            "simulateInBooking": False,
            "bypassQuietRules": True,
        },
    )
    assert bypass_resp.status_code == 200
    ok_run = bypass_resp.json()["runs"][0]
    assert ok_run["status"] == "sent"
    assert ok_run["suppressionReason"] is None
    assert isinstance(ok_run["userAppEventId"], int)


def test_sse_delivery_hook_marks_delivered_to_phone(isolated_env):
    TestingSession, tmp_path = isolated_env
    _write_off_hours_availability(tmp_path)
    admin = _login_client("admin", "super-secret-admin")

    trigger_resp = admin.post(
        "/api/admin/test-notifications/trigger",
        json={
            "triggers": ["customer_arrival"],
            "simulateInBooking": False,
            "bypassQuietRules": True,
        },
    )
    assert trigger_resp.status_code == 200
    run = trigger_resp.json()["runs"][0]
    test_id = run["id"]
    event_id = run["userAppEventId"]
    assert run["status"] == "sent"
    assert run["deliveredAt"] is None

    async def _consume_sse():
        frames = []
        async for frame in stream_user_events(
            request=None,
            last_event_id=max(0, event_id - 1),
            stream_timeout_seconds=0.3,
        ):
            frames.append(frame)
            if f"test-notif:{test_id}" in frame:
                break
        return frames

    frames = asyncio.run(_consume_sse())
    assert any(f"test-notif:{test_id}" in f for f in frames)

    with TestingSession() as db:
        refreshed = db.query(UserNotificationTestRun).filter(UserNotificationTestRun.id == test_id).first()
        assert refreshed is not None
        assert refreshed.status == "delivered_to_phone"
        assert refreshed.delivered_at is not None


def test_user_role_ack_marks_acknowledged_and_publishes_alert_silenced(isolated_env):
    TestingSession, tmp_path = isolated_env
    _write_off_hours_availability(tmp_path)
    admin = _login_client("admin", "super-secret-admin")
    user = _login_client("tori", "tori-password-123")

    trigger_resp = admin.post(
        "/api/admin/test-notifications/trigger",
        json={
            "triggers": ["customer_arrival"],
            "simulateInBooking": False,
            "bypassQuietRules": True,
        },
    )
    assert trigger_resp.status_code == 200
    run = trigger_resp.json()["runs"][0]
    test_id = run["id"]
    alert_id = run["alertId"]

    ack_resp = user.post(f"/api/user/test-notification-receipt/{test_id}/ack")
    assert ack_resp.status_code == 200, ack_resp.text
    ack_body = ack_resp.json()
    assert ack_body["ok"] is True
    assert ack_body["run"]["status"] == "acknowledged_on_phone"
    assert ack_body["run"]["acknowledgedAt"] is not None
    assert ack_body["run"]["deliveredAt"] is not None

    with TestingSession() as db:
        silenced = (
            db.query(UserAppEvent)
            .filter(
                UserAppEvent.event_type == "alert_silenced",
                UserAppEvent.alert_id == alert_id,
            )
            .first()
        )
        assert silenced is not None
        payload = json.loads(silenced.payload_json)
        assert payload["targetAlertId"] == alert_id
        assert payload["behavior"] == "silence"


def test_user_role_blocked_from_admin_test_notification_endpoints(isolated_env):
    TestingSession, tmp_path = isolated_env
    user = _login_client("tori", "tori-password-123")

    trigger_resp = user.post(
        "/api/admin/test-notifications/trigger",
        json={"triggers": ["new_booking"], "simulateInBooking": False, "bypassQuietRules": True},
    )
    assert trigger_resp.status_code == 403

    status_resp = user.get("/api/admin/test-notifications/status")
    assert status_resp.status_code == 403

    guided_resp = user.post("/api/admin/test-notifications/guided/start")
    assert guided_resp.status_code == 403


def test_guided_phone_test_start_and_full_auto_advance_sequence(isolated_env):
    TestingSession, tmp_path = isolated_env
    _write_off_hours_availability(tmp_path)
    admin = _login_client("admin", "super-secret-admin")
    user = _login_client("tori", "tori-password-123")

    start_resp = admin.post("/api/admin/test-notifications/guided/start")
    assert start_resp.status_code == 200, start_resp.text
    start_body = start_resp.json()
    assert start_body["ok"] is True
    sequence_id = start_body["sequenceId"]
    assert sequence_id
    runs = start_body["runs"]
    assert len(runs) == 4
    assert [r["eventType"] for r in runs] == [
        "test_notification_invite",
        "new_booking",
        "customer_arrival",
        "booking_end_warning",
    ]
    assert [r["stepIndex"] for r in runs] == [0, 1, 2, 3]
    assert all(r["stepTotal"] == 3 for r in runs)
    assert all(r["sequenceId"] == sequence_id for r in runs)
    assert runs[0]["status"] == "sent"
    assert isinstance(runs[0]["userAppEventId"], int)
    assert [r["status"] for r in runs[1:]] == ["queued", "queued", "queued"]

    # User polls pending endpoint -> receives Step 0 invite and marks it delivered_to_phone
    pending_resp = user.get("/api/user/test-notifications/pending")
    assert pending_resp.status_code == 200, pending_resp.text
    pending_runs = pending_resp.json()["runs"]
    assert len(pending_runs) == 1
    assert pending_runs[0]["id"] == runs[0]["id"]
    assert pending_runs[0]["eventType"] == "test_notification_invite"
    assert pending_runs[0]["status"] == "delivered_to_phone"
    assert pending_runs[0]["deliveredAt"] is not None

    # Step 0 accepted -> auto-activates Step 1 (new_booking)
    ack0 = user.post(
        f"/api/user/test-notification-receipt/{runs[0]['id']}/ack",
        json={"ackMode": "accepted"},
    )
    assert ack0.status_code == 200, ack0.text
    ack0_body = ack0.json()
    assert ack0_body["ok"] is True
    assert ack0_body["run"]["status"] == "acknowledged_on_phone"
    assert ack0_body["run"]["ackMode"] == "accepted"
    assert ack0_body["nextStep"] is not None
    assert ack0_body["nextStep"]["id"] == runs[1]["id"]
    assert ack0_body["nextStep"]["eventType"] == "new_booking"
    assert ack0_body["nextStep"]["status"] == "sent"
    assert isinstance(ack0_body["nextStep"]["userAppEventId"], int)

    # Step 1 confirmed popup_and_audio -> auto-activates Step 2 (customer_arrival)
    ack1 = user.post(
        f"/api/user/test-notification-receipt/{runs[1]['id']}/ack",
        json={"ackMode": "popup_and_audio"},
    )
    assert ack1.status_code == 200, ack1.text
    ack1_body = ack1.json()
    assert ack1_body["run"]["ackMode"] == "popup_and_audio"
    assert ack1_body["run"]["status"] == "acknowledged_on_phone"
    assert ack1_body["nextStep"] is not None
    assert ack1_body["nextStep"]["id"] == runs[2]["id"]
    assert ack1_body["nextStep"]["eventType"] == "customer_arrival"
    assert ack1_body["nextStep"]["status"] == "sent"

    # Step 2 confirmed popup_only -> auto-activates Step 3 (booking_end_warning)
    ack2 = user.post(
        f"/api/user/test-notification-receipt/{runs[2]['id']}/ack",
        json={"ackMode": "popup_only"},
    )
    assert ack2.status_code == 200, ack2.text
    ack2_body = ack2.json()
    assert ack2_body["run"]["ackMode"] == "popup_only"
    assert ack2_body["run"]["status"] == "acknowledged_on_phone"
    assert ack2_body["nextStep"] is not None
    assert ack2_body["nextStep"]["id"] == runs[3]["id"]
    assert ack2_body["nextStep"]["eventType"] == "booking_end_warning"
    assert ack2_body["nextStep"]["status"] == "sent"

    # Step 3 confirmed popup_and_audio -> sequence completes (nextStep is None)
    ack3 = user.post(
        f"/api/user/test-notification-receipt/{runs[3]['id']}/ack",
        json={"ackMode": "popup_and_audio"},
    )
    assert ack3.status_code == 200, ack3.text
    ack3_body = ack3.json()
    assert ack3_body["run"]["ackMode"] == "popup_and_audio"
    assert ack3_body["run"]["status"] == "acknowledged_on_phone"
    assert ack3_body["nextStep"] is None

    # No pending test notifications remain
    pending_after = user.get("/api/user/test-notifications/pending")
    assert pending_after.status_code == 200
    assert pending_after.json()["runs"] == []

    # Admin status reflects exact ackMode results for all 4 steps
    status_resp = admin.get("/api/admin/test-notifications/status")
    assert status_resp.status_code == 200
    by_id = {r["id"]: r for r in status_resp.json()["runs"]}
    assert by_id[runs[0]["id"]]["ackMode"] == "accepted"
    assert by_id[runs[1]["id"]]["ackMode"] == "popup_and_audio"
    assert by_id[runs[2]["id"]]["ackMode"] == "popup_only"
    assert by_id[runs[3]["id"]]["ackMode"] == "popup_and_audio"


def test_guided_phone_test_decline_cancels_remaining_steps_without_firing(isolated_env):
    TestingSession, tmp_path = isolated_env
    _write_off_hours_availability(tmp_path)
    admin = _login_client("admin", "super-secret-admin")
    user = _login_client("tori", "tori-password-123")

    start_resp = admin.post("/api/admin/test-notifications/guided/start")
    assert start_resp.status_code == 200
    runs = start_resp.json()["runs"]

    decline_resp = user.post(
        f"/api/user/test-notification-receipt/{runs[0]['id']}/ack",
        json={"ackMode": "declined"},
    )
    assert decline_resp.status_code == 200, decline_resp.text
    decline_body = decline_resp.json()
    assert decline_body["ok"] is True
    assert decline_body["run"]["status"] == "declined_by_user"
    assert decline_body["run"]["ackMode"] == "declined"
    assert decline_body["nextStep"] is None

    with TestingSession() as db:
        remaining = (
            db.query(UserNotificationTestRun)
            .filter(
                UserNotificationTestRun.sequence_id == runs[0]["sequenceId"],
                UserNotificationTestRun.step_index > 0,
            )
            .all()
        )
        assert len(remaining) == 3
        assert all(r.status == "cancelled_by_decline" for r in remaining)
        assert all(r.user_app_event_id is None for r in remaining)
        fired_steps = (
            db.query(UserAppEvent)
            .filter(UserAppEvent.event_type.in_(("new_booking", "customer_arrival", "booking_end_warning")))
            .all()
        )
        assert fired_steps == []


def test_native_empty_json_ack_remains_backward_compatible(isolated_env):
    TestingSession, tmp_path = isolated_env
    _write_off_hours_availability(tmp_path)
    admin = _login_client("admin", "super-secret-admin")
    user = _login_client("tori", "tori-password-123")

    trigger_resp = admin.post(
        "/api/admin/test-notifications/trigger",
        json={"triggers": ["new_booking"], "simulateInBooking": False, "bypassQuietRules": True},
    )
    assert trigger_resp.status_code == 200
    run = trigger_resp.json()["runs"][0]

    ack_resp = user.post(
        f"/api/user/test-notification-receipt/{run['id']}/ack",
        json={},
    )
    assert ack_resp.status_code == 200, ack_resp.text
    body = ack_resp.json()
    assert body["ok"] is True
    assert body["run"]["status"] == "acknowledged_on_phone"
    assert body["run"]["ackMode"] is None
    assert body["nextStep"] is None
