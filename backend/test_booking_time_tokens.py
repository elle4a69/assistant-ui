"""Tests for natural relative booking time tokens and reminder rendering."""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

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
