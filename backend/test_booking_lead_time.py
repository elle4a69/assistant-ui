"""Tests for configurable Minimum Booking Advance Notice (minBookingNoticeMinutes)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

import backend.main as main_mod
from backend.booking_tools import BookingToolSuite, LegacyCalendarDiscoveryProvider
from backend.main import AUTH_COOKIE_NAME, _admin_session_token, app, calendar_service
from backend.services.booking_service import (
    DEFAULT_MIN_BOOKING_NOTICE_MINUTES,
    _availability_policy_inputs,
    booking_availability_error,
    build_broad_availability_guidance,
    get_min_booking_notice_minutes,
    load_availability_config,
)

TZ = ZoneInfo("Australia/Hobart")


def _auth_client() -> TestClient:
    client = TestClient(app)
    expires_at = int(datetime.now(timezone.utc).timestamp()) + 3600
    client.cookies.set(AUTH_COOKIE_NAME, _admin_session_token(expires_at))
    return client


def _all_day_working_hours():
    return [
        {"day": day, "enabled": True, "open": "00:00", "close": "23:59"}
        for day in main_mod.DAY_NAMES
    ]


def test_default_min_booking_notice_is_30_minutes(tmp_path, monkeypatch):
    test_avail_path = str(tmp_path / "availability_config.json")
    test_wh_path = str(tmp_path / "working_hours.json")
    monkeypatch.setattr("backend.routes.settings.AVAILABILITY_CONFIG_PATH", test_avail_path)
    monkeypatch.setattr("backend.services.booking_service.AVAILABILITY_CONFIG_PATH", test_avail_path)
    monkeypatch.setattr("backend.services.booking_service.WORKING_HOURS_PATH", test_wh_path)
    monkeypatch.setattr(main_mod, "AVAILABILITY_CONFIG_PATH", test_avail_path)
    monkeypatch.setattr(main_mod, "WORKING_HOURS_PATH", test_wh_path)

    cfg = load_availability_config()
    assert cfg["minBookingNoticeMinutes"] == DEFAULT_MIN_BOOKING_NOTICE_MINUTES == 30
    assert get_min_booking_notice_minutes() == 30
    assert _availability_policy_inputs("2026-08-12")["lead_time_minutes"] == 30

    client = _auth_client()
    res = client.get("/api/settings/availability")
    assert res.status_code == 200
    assert res.json()["minBookingNoticeMinutes"] == 30


def test_save_and_preserve_min_booking_notice_minutes(tmp_path, monkeypatch):
    test_avail_path = str(tmp_path / "availability_config.json")
    test_wh_path = str(tmp_path / "working_hours.json")
    monkeypatch.setattr("backend.routes.settings.AVAILABILITY_CONFIG_PATH", test_avail_path)
    monkeypatch.setattr("backend.services.booking_service.AVAILABILITY_CONFIG_PATH", test_avail_path)
    monkeypatch.setattr("backend.routes.settings.WORKING_HOURS_PATH", test_wh_path)
    monkeypatch.setattr("backend.services.booking_service.WORKING_HOURS_PATH", test_wh_path)
    monkeypatch.setattr(main_mod, "AVAILABILITY_CONFIG_PATH", test_avail_path)
    monkeypatch.setattr(main_mod, "WORKING_HOURS_PATH", test_wh_path)

    client = _auth_client()

    weekly_hours = [
        {"day": "Monday", "enabled": True, "slots": ["09:00", "09:30", "10:00", "10:30"]},
        {"day": "Tuesday", "enabled": False, "slots": []},
        {"day": "Wednesday", "enabled": True, "slots": ["09:00", "09:30"]},
        {"day": "Thursday", "enabled": False, "slots": []},
        {"day": "Friday", "enabled": False, "slots": []},
        {"day": "Saturday", "enabled": False, "slots": []},
        {"day": "Sunday", "enabled": False, "slots": []},
    ]

    # Save custom 45-minute notice
    res = client.post(
        "/api/settings/availability",
        json={"maxDaysAhead": 14, "minBookingNoticeMinutes": 45, "weeklyHours": weekly_hours},
    )
    assert res.status_code == 200
    assert res.json()["minBookingNoticeMinutes"] == 45
    assert load_availability_config()["minBookingNoticeMinutes"] == 45

    # Posting availability without minBookingNoticeMinutes preserves 45
    res_preserve = client.post(
        "/api/settings/availability",
        json={"maxDaysAhead": 21, "weeklyHours": weekly_hours},
    )
    assert res_preserve.status_code == 200
    assert res_preserve.json()["minBookingNoticeMinutes"] == 45
    assert load_availability_config()["minBookingNoticeMinutes"] == 45

    # Posting working-hours preserves 45
    res_wh = client.post(
        "/api/settings/working-hours",
        json={
            "hours": [
                {"day": day, "enabled": True, "open": "09:00", "close": "17:00"}
                for day in main_mod.DAY_NAMES
            ]
        },
    )
    assert res_wh.status_code == 200
    with open(test_avail_path, "r", encoding="utf-8") as handle:
        saved = json.load(handle)
    assert saved["minBookingNoticeMinutes"] == 45

    # Saving 0 disables advance notice
    res_zero = client.post(
        "/api/settings/availability",
        json={"maxDaysAhead": 14, "minBookingNoticeMinutes": 0, "weeklyHours": weekly_hours},
    )
    assert res_zero.status_code == 200
    assert res_zero.json()["minBookingNoticeMinutes"] == 0
    assert load_availability_config()["minBookingNoticeMinutes"] == 0


def test_booking_availability_error_enforces_min_booking_notice(tmp_path, monkeypatch):
    test_avail_path = str(tmp_path / "availability_config.json")
    monkeypatch.setattr("backend.services.booking_service.AVAILABILITY_CONFIG_PATH", test_avail_path)
    monkeypatch.setattr(main_mod, "AVAILABILITY_CONFIG_PATH", test_avail_path)
    monkeypatch.setattr(main_mod, "load_working_hours", _all_day_working_hours)
    monkeypatch.setattr("backend.services.booking_service.load_working_hours", _all_day_working_hours)
    monkeypatch.setattr(calendar_service, "get_busy_slots", lambda start, end, **kw: [])
    monkeypatch.setattr(calendar_service, "get_busy_slots_for_account", lambda start, end, acct, **kw: [])

    now = datetime(2026, 8, 12, 10, 0, tzinfo=TZ)
    monkeypatch.setattr(main_mod, "current_business_time", lambda: now)

    # Default 30 minutes
    assert booking_availability_error(now + timedelta(minutes=15), 30, now=now) == (
        "Bookings must be made at least 30 minutes in advance."
    )
    assert booking_availability_error(now + timedelta(minutes=29), 30, now=now) == (
        "Bookings must be made at least 30 minutes in advance."
    )
    assert booking_availability_error(now + timedelta(minutes=30), 30, now=now) is None
    assert booking_availability_error(now + timedelta(minutes=35), 30, now=now) is None

    # Set to 0 minutes -> immediate booking allowed
    with open(test_avail_path, "w", encoding="utf-8") as handle:
        json.dump({"maxDaysAhead": 14, "minBookingNoticeMinutes": 0, "weeklyHours": []}, handle)
    assert booking_availability_error(now + timedelta(minutes=5), 30, now=now) is None
    assert booking_availability_error(now - timedelta(minutes=1), 30, now=now) == (
        "Bookings cannot be made in the past."
    )


def test_freebusy_excludes_slots_within_min_booking_notice(monkeypatch):
    custom_config = {
        "maxDaysAhead": 1,
        "minBookingNoticeMinutes": 30,
        "weeklyHours": [
            {
                "day": "Monday",
                "enabled": True,
                "slots": ["09:00", "09:30", "10:00", "10:30"],
            },
            {"day": "Tuesday", "enabled": False, "slots": []},
            {"day": "Wednesday", "enabled": False, "slots": []},
            {"day": "Thursday", "enabled": False, "slots": []},
            {"day": "Friday", "enabled": False, "slots": []},
            {"day": "Saturday", "enabled": False, "slots": []},
            {"day": "Sunday", "enabled": False, "slots": []},
        ],
    }
    monkeypatch.setattr(main_mod, "load_availability_config", lambda: custom_config)
    monkeypatch.setattr("backend.routes.booking.load_availability_config", lambda: custom_config)
    monkeypatch.setattr(calendar_service, "get_busy_slots", lambda start, end, **kw: [])

    fake_now = datetime(2026, 8, 10, 9, 10, tzinfo=TZ)  # Monday 09:10 -> earliest 09:40 -> first slot 09:45
    from datetime import datetime as real_datetime

    class MockDatetime(real_datetime):
        @classmethod
        def now(cls, tz=None):
            return fake_now

    monkeypatch.setattr("backend.routes.booking.datetime", MockDatetime)

    client = _auth_client()
    res = client.get("/api/calendar/freebusy?duration=30")
    assert res.status_code == 200
    hobart_starts = [
        datetime.fromisoformat(s["startTime"].replace("Z", "+00:00")).astimezone(TZ).strftime("%H:%M")
        for s in res.json()
    ]
    assert "09:15" not in hobart_starts
    assert "09:30" not in hobart_starts
    assert hobart_starts[0] == "09:45"


def test_booking_tool_suite_respects_min_booking_notice():
    now = datetime(2026, 8, 12, 10, 0, tzinfo=TZ)  # Wednesday 10:00
    provider = LegacyCalendarDiscoveryProvider(
        services_loader=lambda: [{"id": "s1", "name": "Massage", "duration": 30}],
        working_hours_loader=lambda: [
            {"day": "Wednesday", "enabled": True, "open": "09:00", "close": "12:00"}
        ],
        busy_slots_loader=lambda start, end: [],
        timezone_name="Australia/Hobart",
    )
    suite = BookingToolSuite(
        provider=provider,
        timezone_name="Australia/Hobart",
        now_factory=lambda: now,
        min_notice_minutes_loader=lambda: 30,
    )

    # times_today should not return 10:00 or 10:15
    today_res = suite.times_today("s1")
    starts = [slot["start_time"] for slot in today_res["slots"]]
    assert "2026-08-12T10:00:00+10:00" not in starts
    assert "2026-08-12T10:15:00+10:00" not in starts
    assert starts[0] == "2026-08-12T10:30:00+10:00"

    # next_available should start at 10:30
    next_res = suite.next_available("s1")
    assert next_res["next_available"]["start_time"] == "2026-08-12T10:30:00+10:00"

    # check_exact_time for 10:15 should be unavailable, with no earlier alternative and 10:30 as nearest_after
    exact_too_soon = suite.check_exact_time("s1", "2026-08-12T10:15:00+10:00")
    assert exact_too_soon["available"] is False
    assert exact_too_soon["exact_slot"] is None
    assert exact_too_soon["nearest_before"] is None
    assert exact_too_soon["nearest_after"]["start_time"] == "2026-08-12T10:30:00+10:00"

    # check_exact_time for 10:30 should be available
    exact_ok = suite.check_exact_time("s1", "2026-08-12T10:30:00+10:00")
    assert exact_ok["available"] is True
    assert exact_ok["exact_slot"]["start_time"] == "2026-08-12T10:30:00+10:00"


def test_broad_availability_guidance_respects_min_booking_notice(monkeypatch):
    now = datetime(2026, 8, 12, 11, 20, tzinfo=TZ)  # Wednesday 11:20
    working_hours_by_day = {
        "Wednesday": {"day": "Wednesday", "enabled": True, "open": "09:00", "close": "17:00"}
    }
    # With 30-min notice, earliest is 11:50 -> rounds to 12:00 -> no 30-min morning opening left
    monkeypatch.setattr(main_mod, "get_min_booking_notice_minutes", lambda: 30)
    guidance = build_broad_availability_guidance("any availability this morning?", now, [], working_hours_by_day)
    assert "no valid 30-minute opening" in guidance

    # With 0-min notice, earliest is 11:20 -> rounds to 11:30 -> 11:30..12:00 fits in morning
    monkeypatch.setattr(main_mod, "get_min_booking_notice_minutes", lambda: 0)
    guidance_zero = build_broad_availability_guidance("any availability this morning?", now, [], working_hours_by_day)
    assert "has availability" in guidance_zero
