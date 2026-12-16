"""Tests for configurable User App audio notification schedule and in-booking quiet policy."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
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
from backend.models.domain import ArrivalSession, CalendarEvent, UserAppEvent
from backend.services.user_service import (
    build_user_active_snapshot,
    get_user_audio_suppression_reason,
    is_user_currently_with_client,
    is_within_scheduled_audio_window,
    publish_user_event,
    save_user_app_config,
)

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

    yield TestingSession, tmp_path
    main.app.dependency_overrides.clear()


def _sample_availability_cfg():
    return {
        "maxDaysAhead": 14,
        "weeklyHours": [
            {
                "day": "Monday",
                "enabled": True,
                "open": "09:00",
                "close": "17:00",
                "slots": [
                    "09:00",
                    "09:30",
                    "10:00",
                    "10:30",
                    "11:00",
                    "11:30",
                    "12:00",
                    "12:30",
                    "13:00",
                    "13:30",
                    "14:00",
                    "14:30",
                    "15:00",
                    "15:30",
                    "16:00",
                    "16:30",
                ],
            },
            {
                "day": "Tuesday",
                "enabled": True,
                "open": "09:00",
                "close": "18:00",
                # Split shift: 09:00-11:00 and 14:00-16:00
                "slots": ["09:00", "09:30", "10:00", "10:30", "14:00", "14:30", "15:00", "15:30"],
            },
            {
                "day": "Wednesday",
                "enabled": True,
                "open": "00:00",
                "close": "02:00",
                "slots": ["00:00", "00:30", "01:00", "01:30"],
            },
            {
                "day": "Thursday",
                "enabled": True,
                "open": "10:00",
                "close": "12:00",
                # Explicit empty slots list means off
                "slots": [],
            },
            {
                "day": "Friday",
                "enabled": True,
                "open": "10:00",
                "close": "12:00",
                # slots is None -> falls back to [open, close]
                "slots": None,
            },
            {"day": "Saturday", "enabled": False, "open": "10:00", "close": "14:00", "slots": ["10:00"]},
            {"day": "Sunday", "enabled": False, "open": "10:00", "close": "14:00", "slots": []},
        ],
    }


def _write_availability(tmp_path, cfg):
    (tmp_path / "availability_config.json").write_text(json.dumps(cfg), encoding="utf-8")


def test_is_within_scheduled_audio_window_boundaries():
    cfg = _sample_availability_cfg()
    # 2026-06-01 is a Monday in Australia/Hobart
    mon_0825 = datetime(2026, 6, 1, 8, 25, tzinfo=HOBART_TZ)
    mon_0830 = datetime(2026, 6, 1, 8, 30, tzinfo=HOBART_TZ)
    mon_1200 = datetime(2026, 6, 1, 12, 0, tzinfo=HOBART_TZ)
    mon_1700 = datetime(2026, 6, 1, 17, 0, tzinfo=HOBART_TZ)
    mon_1701 = datetime(2026, 6, 1, 17, 1, tzinfo=HOBART_TZ)

    assert is_within_scheduled_audio_window(mon_0825, cfg, before_shift_minutes=30) is False
    assert is_within_scheduled_audio_window(mon_0830, cfg, before_shift_minutes=30) is True
    assert is_within_scheduled_audio_window(mon_1200, cfg, before_shift_minutes=30) is True
    assert is_within_scheduled_audio_window(mon_1700, cfg, before_shift_minutes=30) is True
    assert is_within_scheduled_audio_window(mon_1701, cfg, before_shift_minutes=30) is False

    # Disabled day (Saturday 2026-06-06) -> False even during open hours
    sat_1030 = datetime(2026, 6, 6, 10, 30, tzinfo=HOBART_TZ)
    assert is_within_scheduled_audio_window(sat_1030, cfg, before_shift_minutes=30) is False

    # Explicit empty slots (Thursday 2026-06-04) -> False
    thu_1030 = datetime(2026, 6, 4, 10, 30, tzinfo=HOBART_TZ)
    assert is_within_scheduled_audio_window(thu_1030, cfg, before_shift_minutes=30) is False

    # slots is None (Friday 2026-06-05) -> falls back to [open, close]
    fri_0930 = datetime(2026, 6, 5, 9, 30, tzinfo=HOBART_TZ)
    fri_1201 = datetime(2026, 6, 5, 12, 1, tzinfo=HOBART_TZ)
    assert is_within_scheduled_audio_window(fri_0930, cfg, before_shift_minutes=30) is True
    assert is_within_scheduled_audio_window(fri_1201, cfg, before_shift_minutes=30) is False

    # Split shift on Tuesday (2026-06-02): 09:00-11:00 and 14:00-16:00
    tue_1200 = datetime(2026, 6, 2, 12, 0, tzinfo=HOBART_TZ)  # Gap between shifts
    tue_1330 = datetime(2026, 6, 2, 13, 30, tzinfo=HOBART_TZ)  # 30 mins before 2nd shift
    tue_1601 = datetime(2026, 6, 2, 16, 1, tzinfo=HOBART_TZ)  # 1 min after 2nd shift
    assert is_within_scheduled_audio_window(tue_1200, cfg, before_shift_minutes=30) is False
    assert is_within_scheduled_audio_window(tue_1330, cfg, before_shift_minutes=30) is True
    assert is_within_scheduled_audio_window(tue_1601, cfg, before_shift_minutes=30) is False

    # Midnight-crossing lead window: Tuesday 23:35 before Wednesday 00:00 shift
    tue_2325 = datetime(2026, 6, 2, 23, 25, tzinfo=HOBART_TZ)
    tue_2335 = datetime(2026, 6, 2, 23, 35, tzinfo=HOBART_TZ)
    assert is_within_scheduled_audio_window(tue_2325, cfg, before_shift_minutes=30) is False
    assert is_within_scheduled_audio_window(tue_2335, cfg, before_shift_minutes=30) is True


def test_off_hours_suppresses_audible_events_emits_calendar_refresh_and_allows_exempt(
    isolated_env, monkeypatch
):
    TestingSession, tmp_path = isolated_env
    _write_availability(tmp_path, _sample_availability_cfg())

    # Saturday 11:00 Hobart (off day)
    off_hobart = datetime(2026, 6, 6, 11, 0, tzinfo=HOBART_TZ)
    off_utc_naive = off_hobart.astimezone(timezone.utc).replace(tzinfo=None)

    class _FrozenDateTime(datetime):
        @classmethod
        def utcnow(cls):
            return off_utc_naive

    monkeypatch.setattr(user_service, "datetime", _FrozenDateTime)

    # Audible events suppressed
    assert (
        publish_user_event(
            "new_booking",
            {"title": "New Booking", "bookingId": "b-off-1"},
            alert_id="booking:b-off-1",
        )
        is None
    )
    assert (
        publish_user_event(
            "customer_arrival",
            {"title": "Customer Has Arrived"},
            alert_id="arrival:s-off-1",
        )
        is None
    )
    assert (
        publish_user_event(
            "arrival_message",
            {"title": "New Client Message"},
            alert_id="msg:off-1",
        )
        is None
    )

    # Exempt events MUST still go through
    end_id = publish_user_event(
        "booking_end_warning",
        {"title": "Booking Ending Soon (5m)"},
        alert_id="booking_end:s-off-1",
    )
    alarm_id = publish_user_event(
        "admin_manual_alarm",
        {"title": "Admin Alarm"},
        alert_id="admin_alarm:1",
    )
    silence_id = publish_user_event(
        "alert_silenced",
        {"title": "Silenced"},
        alert_id="booking:b-off-1",
    )
    assert end_id is not None
    assert alarm_id is not None
    assert silence_id is not None

    with TestingSession() as db:
        rows = db.query(UserAppEvent).order_by(UserAppEvent.id.asc()).all()
        event_types = [row.event_type for row in rows]
        assert "new_booking" not in event_types
        assert "customer_arrival" not in event_types
        assert "arrival_message" not in event_types
        assert "calendar_refresh" in event_types
        assert "booking_end_warning" in event_types
        assert "admin_manual_alarm" in event_types
        assert "alert_silenced" in event_types

        refresh_row = next(row for row in rows if row.event_type == "calendar_refresh")
        refresh_payload = json.loads(refresh_row.payload_json)
        assert refresh_payload["behavior"] == "none"
        assert refresh_payload["bookingId"] == "b-off-1"
        assert refresh_payload["suppressionReason"] == "scheduled_off_hours"


def test_active_booking_suppresses_audible_events_but_allows_end_warning_and_admin_alarm(
    isolated_env, monkeypatch
):
    TestingSession, tmp_path = isolated_env
    _write_availability(tmp_path, _sample_availability_cfg())

    # Monday 10:30 Hobart (inside scheduled shift 09:00-17:00)
    in_shift_hobart = datetime(2026, 6, 1, 10, 30, tzinfo=HOBART_TZ)
    in_shift_utc_naive = in_shift_hobart.astimezone(timezone.utc).replace(tzinfo=None)
    in_shift_hobart_naive = in_shift_hobart.replace(tzinfo=None)

    with TestingSession() as db:
        booking = CalendarEvent(
            id="b-active-1",
            summary="Alex - 60m (Tori)",
            start_time=in_shift_hobart_naive - timedelta(minutes=15),
            end_time=in_shift_hobart_naive + timedelta(minutes=45),
            status="scheduled",
        )
        sess = ArrivalSession(
            id="s-active-1",
            booking_id="b-active-1",
            invite_token_hash="hash-active-1",
            status="active",
            expires_at=in_shift_utc_naive + timedelta(hours=2),
            activated_at=in_shift_utc_naive - timedelta(minutes=15),
            acknowledged_at=None,
            booking_end_alarm_active=True,
            booking_end_alarm_acked_at=None,
            booking_end_alarm_at=in_shift_utc_naive,
            booking_end_alarm_count=1,
            created_at=in_shift_utc_naive - timedelta(minutes=20),
            last_activity_at=in_shift_utc_naive - timedelta(minutes=1),
        )
        db.add_all([booking, sess])
        db.commit()
        assert is_user_currently_with_client(db, in_shift_utc_naive) is True

    class _FrozenDateTime(datetime):
        @classmethod
        def utcnow(cls):
            return in_shift_utc_naive

    monkeypatch.setattr(user_service, "datetime", _FrozenDateTime)

    assert (
        get_user_audio_suppression_reason("new_booking", now_utc=in_shift_utc_naive)
        == "active_booking_in_progress"
    )
    assert publish_user_event("new_booking", {"title": "New Booking", "bookingId": "b-2"}) is None
    assert publish_user_event("arrival_message", {"title": "Client Msg"}) is None

    # Exempt alarms still pass
    assert publish_user_event("booking_end_warning", {"title": "5m left"}) is not None
    assert publish_user_event("admin_manual_alarm", {"title": "Manual Alarm"}) is not None

    # Snapshot omits suppressed customer_arrival but ALWAYS keeps booking_end_warning
    snapshot = build_user_active_snapshot()
    alert_ids = [item["alertId"] for item in snapshot["activeArrivals"]]
    assert "arrival:s-active-1" not in alert_ids
    assert "booking_end:s-active-1" in alert_ids


def test_disabling_quiet_policy_toggles_allows_all_audio_notifications(isolated_env, monkeypatch):
    TestingSession, tmp_path = isolated_env
    _write_availability(tmp_path, _sample_availability_cfg())

    # Saturday 11:00 Hobart (off day) + active booking in progress
    off_hobart = datetime(2026, 6, 6, 11, 0, tzinfo=HOBART_TZ)
    off_utc_naive = off_hobart.astimezone(timezone.utc).replace(tzinfo=None)
    off_hobart_naive = off_hobart.replace(tzinfo=None)

    with TestingSession() as db:
        db.add(
            CalendarEvent(
                id="b-sat-1",
                summary="Sam - 60m (Tori)",
                start_time=off_hobart_naive - timedelta(minutes=10),
                end_time=off_hobart_naive + timedelta(minutes=50),
                status="scheduled",
            )
        )
        db.commit()

    save_user_app_config(
        {
            "notifyOnlyDuringScheduledHours": False,
            "muteAudioDuringActiveBooking": False,
        }
    )

    class _FrozenDateTime(datetime):
        @classmethod
        def utcnow(cls):
            return off_utc_naive

    monkeypatch.setattr(user_service, "datetime", _FrozenDateTime)

    assert publish_user_event("new_booking", {"title": "New Booking"}) is not None
    assert publish_user_event("arrival_message", {"title": "Client Msg"}) is not None
    assert publish_user_event("customer_arrival", {"title": "Client Arrived"}) is not None


def test_user_app_settings_api_persists_audio_quiet_policy_fields(isolated_env):
    client = TestClient(main.app)
    login_res = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "super-secret-admin"},
    )
    assert login_res.status_code == 200

    # Defaults on initial GET
    get_initial = client.get("/api/settings/user-app")
    assert get_initial.status_code == 200
    initial_data = get_initial.json()
    assert initial_data["notifyOnlyDuringScheduledHours"] is True
    assert initial_data["audioNotifyBeforeShiftMinutes"] == 30
    assert initial_data["muteAudioDuringActiveBooking"] is True

    # Update all 3 fields
    post_res = client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": False,
            "userUsername": "user",
            "notifyOnlyDuringScheduledHours": False,
            "audioNotifyBeforeShiftMinutes": 45,
            "muteAudioDuringActiveBooking": False,
        },
    )
    assert post_res.status_code == 200
    saved_data = post_res.json()
    assert saved_data["notifyOnlyDuringScheduledHours"] is False
    assert saved_data["audioNotifyBeforeShiftMinutes"] == 45
    assert saved_data["muteAudioDuringActiveBooking"] is False

    # Partial update omitting the 3 optional fields preserves existing saved values
    partial_res = client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": False,
            "userUsername": "user",
            "newBookingChimeCount": 3,
        },
    )
    assert partial_res.status_code == 200
    partial_data = partial_res.json()
    assert partial_data["newBookingChimeCount"] == 3
    assert partial_data["notifyOnlyDuringScheduledHours"] is False
    assert partial_data["audioNotifyBeforeShiftMinutes"] == 45
    assert partial_data["muteAudioDuringActiveBooking"] is False

    # GET reflects persisted values
    get_after = client.get("/api/settings/user-app")
    assert get_after.status_code == 200
    after_data = get_after.json()
    assert after_data["notifyOnlyDuringScheduledHours"] is False
    assert after_data["audioNotifyBeforeShiftMinutes"] == 45
    assert after_data["muteAudioDuringActiveBooking"] is False
