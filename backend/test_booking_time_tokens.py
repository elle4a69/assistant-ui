"""Tests for natural relative booking time tokens and reminder rendering."""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from backend.core.constants import DEFAULT_BOOKING_REMINDER_TEMPLATE
from backend.knowledge import render_template_variables
from backend.services.booking_service import build_booking_time_tokens


HOBART_TZ = ZoneInfo("Australia/Hobart")


def test_today_morning_tokens():
    now_local = datetime(2026, 4, 15, 7, 30, tzinfo=HOBART_TZ)
    start_dt = datetime(2026, 4, 15, 9, 15, tzinfo=HOBART_TZ)

    tokens = build_booking_time_tokens(start_dt, now_local=now_local)

    assert tokens["clock_time"] == "9:15 AM"
    assert tokens["day"] == "Wednesday"
    assert tokens["date"] == "15 Apr"
    assert tokens["part_of_day"] == "morning"
    assert tokens["when"] == "for this morning at 9:15 AM"
    assert tokens["when_day_part"] == "this morning"
    assert tokens["time"] == "Wednesday, Apr 15 at 09:15 AM"


def test_today_afternoon_tokens():
    now_local = datetime(2026, 4, 15, 10, 0, tzinfo=HOBART_TZ)
    start_dt = datetime(2026, 4, 15, 15, 0, tzinfo=HOBART_TZ)

    tokens = build_booking_time_tokens(start_dt, now_local=now_local)

    assert tokens["clock_time"] == "3:00 PM"
    assert tokens["part_of_day"] == "afternoon"
    assert tokens["when"] == "for this afternoon at 3:00 PM"
    assert tokens["when_day_part"] == "this afternoon"
    assert tokens["time"] == "Wednesday, Apr 15 at 03:00 PM"


def test_today_evening_tokens():
    now_local = datetime(2026, 4, 15, 12, 0, tzinfo=HOBART_TZ)
    start_dt = datetime(2026, 4, 15, 18, 45, tzinfo=HOBART_TZ)

    tokens = build_booking_time_tokens(start_dt, now_local=now_local)

    assert tokens["clock_time"] == "6:45 PM"
    assert tokens["part_of_day"] == "evening"
    assert tokens["when"] == "for this evening at 6:45 PM"
    assert tokens["when_day_part"] == "this evening"


def test_today_night_tokens():
    now_local = datetime(2026, 4, 15, 14, 0, tzinfo=HOBART_TZ)
    start_dt = datetime(2026, 4, 15, 21, 30, tzinfo=HOBART_TZ)

    tokens = build_booking_time_tokens(start_dt, now_local=now_local)

    assert tokens["clock_time"] == "9:30 PM"
    assert tokens["part_of_day"] == "night"
    assert tokens["when"] == "for tonight at 9:30 PM"
    assert tokens["when_day_part"] == "tonight"


def test_tomorrow_thursday_tokens():
    now_local = datetime(2026, 4, 15, 16, 0, tzinfo=HOBART_TZ)  # Wednesday
    start_dt = datetime(2026, 4, 16, 10, 0, tzinfo=HOBART_TZ)  # Thursday

    tokens = build_booking_time_tokens(start_dt, now_local=now_local)

    assert tokens["clock_time"] == "10:00 AM"
    assert tokens["day"] == "Thursday"
    assert tokens["date"] == "16 Apr"
    assert tokens["part_of_day"] == "morning"
    assert tokens["when"] == "for tomorrow Thursday at 10:00 AM"
    assert tokens["when_day_part"] == "tomorrow Thursday morning"


def test_two_plus_days_away_friday_afternoon_tokens():
    now_local = datetime(2026, 4, 15, 16, 0, tzinfo=HOBART_TZ)  # Wednesday
    start_dt = datetime(2026, 4, 17, 15, 0, tzinfo=HOBART_TZ)  # Friday

    tokens = build_booking_time_tokens(start_dt, now_local=now_local)

    assert tokens["clock_time"] == "3:00 PM"
    assert tokens["day"] == "Friday"
    assert tokens["date"] == "17 Apr"
    assert tokens["part_of_day"] == "afternoon"
    assert tokens["when"] == "on Friday afternoon at 3:00 PM"
    assert tokens["when_day_part"] == "on Friday afternoon"


def test_reminder_rendering_and_naive_vs_utc_handling():
    now_local = datetime(2026, 4, 15, 14, 0, tzinfo=HOBART_TZ)
    # Naive local datetime (as stored in CalendarEvent.start_time)
    naive_start = datetime(2026, 4, 15, 15, 0)
    naive_tokens = build_booking_time_tokens(naive_start, now_local=now_local)
    rendered = render_template_variables(DEFAULT_BOOKING_REMINDER_TEMPLATE, naive_tokens)

    assert rendered == "Just a reminder for your 3:00 PM booking with me this afternoon."
    assert naive_tokens["time"] == "Wednesday, Apr 15 at 03:00 PM"

    # UTC-aware datetime corresponding to 15:00 Hobart (+10:00) -> 05:00 UTC
    utc_start = datetime(2026, 4, 15, 5, 0, tzinfo=timezone.utc)
    utc_tokens = build_booking_time_tokens(utc_start, now_local=now_local)
    assert utc_tokens == naive_tokens


def test_same_day_naive_tonight_tokens_with_now_local():
    tokens = build_booking_time_tokens(
        datetime(2026, 12, 9, 21, 0),
        now_local=datetime(2026, 12, 9, 20, 0),
    )

    assert tokens["when_day_part"] == "tonight"


def test_process_due_booking_reminders_uses_business_time_not_utc(tmp_path, monkeypatch):
    import sys
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from backend.core.database import Base
    from backend.models import CalendarEvent
    from backend.services import booking_service

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine)

    with TestingSession() as db:
        db.add(
            CalendarEvent(
                id="past-night",
                summary="Carl - Dinner (Tori)",
                start_time=datetime(2026, 12, 9, 22, 15),
                end_time=datetime(2026, 12, 9, 23, 15),
                status="scheduled",
                customer_phone="+61411111111",
                sms_account_key="primary",
            )
        )
        db.add(
            CalendarEvent(
                id="upcoming-morning",
                summary="Ben - Coffee (Tori)",
                start_time=datetime(2026, 12, 10, 9, 0),
                end_time=datetime(2026, 12, 10, 10, 0),
                created_at=datetime(2026, 12, 9, 12, 0),
                status="scheduled",
                customer_phone="+61422222222",
                sms_account_key="primary",
            )
        )
        db.commit()

    sent_sms: list[dict] = []
    sent_path = str(tmp_path / "sent_reminders.json")
    reminder_config = lambda: {
        "enabled": True,
        "minutesBefore": 60,
        "template": DEFAULT_BOOKING_REMINDER_TEMPLATE,
    }
    business_now = lambda: datetime(2026, 12, 10, 8, 15, tzinfo=HOBART_TZ)

    targets = [booking_service]
    for mod_name in ("backend.main", "main"):
        mod = sys.modules.get(mod_name)
        if mod is not None:
            targets.append(mod)

    for target in targets:
        monkeypatch.setattr(target, "SessionLocal", TestingSession, raising=False)
        monkeypatch.setattr(target, "BOOKING_REMINDER_SENT_PATH", sent_path, raising=False)
        monkeypatch.setattr(target, "load_booking_reminder_config", reminder_config, raising=False)
        monkeypatch.setattr(target, "current_business_time", business_now, raising=False)

    monkeypatch.setattr(
        booking_service.mobilemessage_service,
        "send_sms",
        lambda to, body, **kwargs: sent_sms.append({"to": to, "body": body, **kwargs}) or {"id": "msg-1"},
    )
    monkeypatch.setattr(
        booking_service.mobilemessage_service,
        "delivery_error",
        lambda _result: None,
    )

    booking_service.process_due_booking_reminders()

    assert len(sent_sms) == 1
    assert sent_sms[0]["to"] == "+61422222222"
    assert sent_sms[0]["idempotency_key"] == "booking-reminder:upcoming-morning"
    assert "this morning" in sent_sms[0]["body"]


def test_create_manual_booking_publishes_new_booking_event_with_formatted_time(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    import backend.core.database as core_db
    import backend.main as main
    import backend.routes.booking as booking_routes
    from backend.core.database import Base, get_db
    from backend.services.booking_service import parse_business_datetime

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    published_events: list[dict] = []
    start_iso = "2027-01-08T01:00:00Z"
    expected_time = parse_business_datetime(start_iso).strftime("%a %d %b, %I:%M %p")

    main.app.dependency_overrides[get_db] = override_get_db
    try:
        monkeypatch.setattr(core_db, "engine", engine)
        monkeypatch.setattr(core_db, "SessionLocal", TestingSession)
        monkeypatch.setattr(main, "engine", engine)
        monkeypatch.setattr(main, "SessionLocal", TestingSession)
        monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))
        monkeypatch.setattr(main, "PROMPTS_DIR", str(tmp_path / "prompts"))
        monkeypatch.setattr(main, "booking_availability_error", lambda *_args, **_kwargs: None)
        monkeypatch.setattr(booking_routes, "booking_availability_error", lambda *_args, **_kwargs: None)
        monkeypatch.setattr(
            main.calendar_service,
            "create_booking",
            lambda **_kwargs: "booking-evt-1",
        )
        monkeypatch.setattr(
            main.mobilemessage_service,
            "send_sms",
            lambda *_args, **_kwargs: {"status": "success"},
        )
        monkeypatch.setattr(main.mobilemessage_service, "delivery_error", lambda _result: None)
        monkeypatch.setattr(
            booking_routes,
            "load_line_services",
            lambda *_args, **_kwargs: [
                {"id": "svc-1", "name": "Consultation", "duration": 60, "price": 150}
            ],
        )
        monkeypatch.setattr(booking_routes, "load_service_addons", lambda: [])
        monkeypatch.setattr(
            booking_routes,
            "load_user_app_config",
            lambda: {"newBookingChimeCount": 2},
        )
        monkeypatch.setattr(
            booking_routes,
            "_queue_booking_notification",
            lambda *_args, **_kwargs: None,
        )
        monkeypatch.setattr(
            booking_routes,
            "publish_user_event",
            lambda **kwargs: published_events.append(kwargs),
        )

        client = TestClient(main.app)
        response = client.post(
            "/api/calendar/bookings",
            json={
                "serviceId": "svc-1",
                "name": "Alex Client",
                "phone": "+61412345678",
                "startTime": start_iso,
            },
        )
    finally:
        main.app.dependency_overrides.clear()

    assert response.status_code == 200, response.text
    assert len(published_events) == 1
    event = published_events[0]
    assert event["event_type"] == "new_booking"
    assert event["alert_id"] == "booking:booking-evt-1"
    body_lines = event["payload"]["bodyLines"]
    assert body_lines
    assert expected_time in body_lines


@pytest.mark.parametrize(
    ("booking_id", "created_at_utc", "expected_sent"),
    [
        # Start time is 2026-12-10 09:00 Australia/Hobart (AEDT = UTC+11 -> 2026-12-09 22:00 UTC)
        ("lead-1h", datetime(2026, 12, 9, 21, 0), False),
        ("lead-1h59m", datetime(2026, 12, 9, 20, 1), False),
        ("lead-2h", datetime(2026, 12, 9, 20, 0), True),
    ],
)
def test_process_due_booking_reminders_lead_time_threshold(
    tmp_path,
    monkeypatch,
    booking_id,
    created_at_utc,
    expected_sent,
):
    import sys
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from backend.core.database import Base
    from backend.models import CalendarEvent
    from backend.services import booking_service

    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine)

    with TestingSession() as db:
        db.add(
            CalendarEvent(
                id=booking_id,
                summary="Ben - Coffee (Tori)",
                start_time=datetime(2026, 12, 10, 9, 0),
                end_time=datetime(2026, 12, 10, 10, 0),
                created_at=created_at_utc,
                status="scheduled",
                customer_phone="+61422222222",
                sms_account_key="primary",
            )
        )
        db.commit()

    sent_sms: list[dict] = []
    sent_path = str(tmp_path / "sent_reminders.json")
    reminder_config = lambda: {
        "enabled": True,
        "minutesBefore": 60,
        "template": DEFAULT_BOOKING_REMINDER_TEMPLATE,
    }
    business_now = lambda: datetime(2026, 12, 10, 8, 15, tzinfo=HOBART_TZ)

    targets = [booking_service]
    for mod_name in ("backend.main", "main"):
        mod = sys.modules.get(mod_name)
        if mod is not None:
            targets.append(mod)

    for target in targets:
        monkeypatch.setattr(target, "SessionLocal", TestingSession, raising=False)
        monkeypatch.setattr(target, "BOOKING_REMINDER_SENT_PATH", sent_path, raising=False)
        monkeypatch.setattr(target, "load_booking_reminder_config", reminder_config, raising=False)
        monkeypatch.setattr(target, "current_business_time", business_now, raising=False)

    monkeypatch.setattr(
        booking_service.mobilemessage_service,
        "send_sms",
        lambda to, body, **kwargs: sent_sms.append({"to": to, "body": body, **kwargs}) or {"id": "msg-1"},
    )
    monkeypatch.setattr(
        booking_service.mobilemessage_service,
        "delivery_error",
        lambda _result: None,
    )

    booking_service.process_due_booking_reminders()

    if expected_sent:
        assert len(sent_sms) == 1
        assert sent_sms[0]["idempotency_key"] == f"booking-reminder:{booking_id}"
    else:
        assert sent_sms == []
