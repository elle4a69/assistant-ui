"""Regression tests for SMS booking-agent fixes:
1. Eliminate 10x awaiting_service loop (history recovery, 2h TTL, LLM fallthrough).
2. Full-day contiguous_ranges availability + maxDaysAhead single source of truth.
3. OpenAI SMS model env helper, bounded transient retry, structured error telemetry,
   empty_model_output classification, and per-message attention alerts.
"""

from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import backend.main as main
from backend.booking_tools import BookingToolSuite, LegacyCalendarDiscoveryProvider
from backend.core.database import Base
from backend.models import Message, Thread, ThreadEvent
from backend.services import booking_service, sms_service


HOBART = ZoneInfo("Australia/Hobart")


def _make_db():
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return SessionLocal()


def _all_day_slots():
    return [f"{h:02d}:{m:02d}" for h in range(24) for m in (0, 30)]


def _all_week_24h_working_hours():
    days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    slots = _all_day_slots()
    return [
        {"day": d, "enabled": True, "open": "00:00", "close": "24:00", "slots": slots}
        for d in days
    ]


def _make_thread(db, *, messages, state="open", pending_booking=None, thread_id="reg-thread"):
    thread = Thread(
        id=thread_id,
        customer_phone="+61412345678",
        sms_account_key="primary",
        state=state,
        sla_due_at=datetime.utcnow() + timedelta(hours=1),
        pending_booking=pending_booking,
    )
    db.add(thread)
    for msg in messages:
        msg.thread_id = thread.id
        db.add(msg)
    db.commit()
    return thread


class _StaticResponse:
    def __init__(self, text: str):
        self.output = []
        self.output_text = text


class _RecordingResponses:
    def __init__(self, reply_text: str):
        self.reply_text = reply_text
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return _StaticResponse(self.reply_text)


def _configure_sms_env(monkeypatch, now_local: datetime, services, responses_obj):
    monkeypatch.setattr(main, "TRAINING_MODE_ENABLED", False)
    monkeypatch.setattr(main, "match_qa_rule", lambda _body: None)
    monkeypatch.setattr(main, "build_business_context", lambda _body: "")
    monkeypatch.setattr(main, "get_style_examples", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(main, "current_business_time", lambda: now_local)
    monkeypatch.setattr(main, "load_line_services", lambda _account="primary": services)
    monkeypatch.setattr(main, "load_working_hours", lambda: _all_week_24h_working_hours())
    monkeypatch.setattr(
        main,
        "load_availability_config",
        lambda: {
            "maxDaysAhead": 14,
            "minBookingNoticeMinutes": 30,
            "weeklyHours": _all_week_24h_working_hours(),
        },
    )
    monkeypatch.setattr(main.calendar_service, "get_busy_slots", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(main.calendar_service, "get_busy_slots_for_account", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(main.calendar_service, "get_customer_bookings", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(main, "openai_client", SimpleNamespace(responses=responses_obj))
    monkeypatch.setattr(sms_service, "_SMS_MODEL_RETRY_DELAYS", (0.0, 0.0))


# ---------------------------------------------------------------------------
# Fix 2: Full-day contiguous_ranges + maxDaysAhead single source of truth
# ---------------------------------------------------------------------------

def test_times_tomorrow_open_24h_returns_full_contiguous_ranges_small_hours_and_max_days_ahead():
    now_3am = datetime(2026, 8, 13, 3, 15, tzinfo=HOBART)
    services = [{"id": "svc-bbbj", "name": "Deepthroat BBBJ", "duration": 60, "price": 200, "isActive": True}]
    provider = LegacyCalendarDiscoveryProvider(
        services_loader=lambda: services,
        working_hours_loader=_all_week_24h_working_hours,
        busy_slots_loader=lambda _start, _end: [],
        timezone_name="Australia/Hobart",
    )
    suite = BookingToolSuite(
        provider=provider,
        timezone_name="Australia/Hobart",
        now_factory=lambda: now_3am,
        min_notice_minutes_loader=lambda: 30,
        max_days_ahead_loader=lambda: 7,
    )

    tomorrow = suite.times_tomorrow("svc-bbbj")
    assert tomorrow["status"] == "ok"
    assert tomorrow["available"] is True
    assert tomorrow["contiguous_ranges"] == [{"start": "00:00", "end": "24:00"}]
    assert tomorrow["window_start"] == "00:00"
    assert tomorrow["window_end"] == "24:00"
    assert tomorrow["total_count"] > 8
    assert tomorrow["count"] == 8
    assert tomorrow["truncated"] is True
    assert tomorrow["small_hours"] is True
    assert tomorrow["weekday"] == "Friday"

    # Sampled slots should prefer daytime hours (not 00:00..01:45)
    sampled_hours = [datetime.fromisoformat(s["start_time"]).hour for s in tomorrow["slots"]]
    assert min(sampled_hours) >= 6
    assert max(sampled_hours) >= 18

    # Day 7 is within window; Day 8 is rejected by maxDaysAhead=7
    day_7 = suite._times_for_date("svc-bbbj", now_3am.date() + timedelta(days=7), 8)
    assert day_7["available"] is True
    day_8 = suite._times_for_date("svc-bbbj", now_3am.date() + timedelta(days=8), 8)
    assert day_8["available"] is False
    assert day_8["slots"] == []
    assert day_8["count"] == 0
    assert "7 days ahead" in day_8["reason"]

    # next_available after day 8 returns None (capped at maxDaysAhead=7)
    after_day_8 = (now_3am + timedelta(days=8)).isoformat()
    nxt = suite.next_available("svc-bbbj", after=after_day_8)
    assert nxt["next_available"] is None


def test_booking_validator_enforces_max_days_ahead_and_rejects_corrupt_config(monkeypatch):
    now_local = datetime(2026, 8, 13, 10, 0, tzinfo=HOBART)
    monkeypatch.setattr(main, "load_working_hours", _all_week_24h_working_hours)
    monkeypatch.setattr(
        main,
        "load_availability_config",
        lambda: {
            "maxDaysAhead": 7,
            "minBookingNoticeMinutes": 30,
            "weeklyHours": _all_week_24h_working_hours(),
        },
    )
    monkeypatch.setattr(main.calendar_service, "get_busy_slots_for_account", lambda *_args, **_kwargs: [])

    # Day 8 must be rejected with dynamic max_days message (no hardcoded 180 bypass)
    day_8_start = now_local + timedelta(days=8)
    err = booking_service.booking_availability_error(day_8_start, 60, "primary", now=now_local)
    assert err == "Bookings can only be made up to 7 days ahead."

    # Day 5 is allowed
    day_5_start = now_local + timedelta(days=5)
    assert booking_service.booking_availability_error(day_5_start, 60, "primary", now=now_local) is None

    # Policy inputs reflect real maxDaysAhead
    policy = booking_service._availability_policy_inputs(day_5_start.date().isoformat())
    assert policy["booking_horizon_days"] == 7

    # _availability_summary bounded reflects truncated flag
    assert booking_service._availability_summary({"slots": [], "truncated": False}, "Australia/Hobart")["candidate_range"]["bounded"] is False
    assert booking_service._availability_summary({"slots": [], "truncated": True}, "Australia/Hobart")["candidate_range"]["bounded"] is True

    # normalize_max_days_ahead fails closed on corrupt values
    for bad in ("abc", None, True, False, 0, -3, 366, 7.5):
        with pytest.raises(ValueError):
            booking_service.normalize_max_days_ahead(bad)


# ---------------------------------------------------------------------------
# Fix 1: Eliminate 10x awaiting_service loop
# ---------------------------------------------------------------------------

def test_service_confirmed_in_recent_history_resolves_without_reasking(monkeypatch):
    # build_booking_tool_suite() defaults BookingToolSuite.now_factory to wall clock,
    # so anchor this test to today in Hobart so "tomorrow at 9am" is in the future.
    now_local = datetime.now(HOBART).replace(hour=14, minute=0, second=0, microsecond=0)
    now_utc = now_local.astimezone(ZoneInfo("UTC")).replace(tzinfo=None)
    services = [
        {"id": "svc-bbbj", "name": "Deepthroat BBBJ with swallow", "duration": 60, "price": 200, "isActive": True},
    ]
    responses = _RecordingResponses("Yep, 9am tomorrow works for Deepthroat BBBJ with swallow. What's your first name?")
    _configure_sms_env(monkeypatch, now_local, services, responses)

    db = _make_db()
    prior_agent = Message(
        id="m-hist-1",
        role="system",
        text="Yep, Deepthroat BBBJ with swallow is $200 for the hour.",
        at=now_utc - timedelta(minutes=15),
    )
    newest = Message(
        id="m-cust-1",
        role="customer",
        text="tomorrow at 9am",
        provider_message_id="pm-hist-1",
        at=now_utc - timedelta(minutes=1),
    )
    thread = _make_thread(db, messages=[prior_agent, newest], thread_id="hist-recovery-thread")

    main.run_sms_reply_logic(
        db, thread.id, newest.text, newest.provider_message_id, newest.at, dispatch_sms=False,
    )

    db.refresh(thread)
    pending = json.loads(thread.pending_booking)
    # Must resolve the service from thread history and advance to awaiting_customer_name,
    # NOT loop back to "What service would you like..."
    assert pending["state"] == "awaiting_customer_name"
    assert pending["service_id"] == "svc-bbbj"
    system_texts = [m.text for m in db.query(Message).filter(Message.role == "system").all()]
    assert not any(t.startswith("What service would you like") for t in system_texts)
    db.close()


@pytest.mark.parametrize("followup_text", ["Bj babe", "Why do you keep saying that"])
def test_awaiting_service_unmatched_reply_clears_pending_and_falls_through_to_llm(monkeypatch, followup_text):
    now_local = datetime(2026, 8, 13, 14, 0, tzinfo=HOBART)
    now_utc = datetime(2026, 8, 13, 4, 0)
    services = [
        {"id": "svc-bbbj", "name": "Deepthroat BBBJ with swallow", "duration": 60, "price": 200, "isActive": True},
    ]
    responses = _RecordingResponses("All good babe, gotcha - let me lock that in for 9am tomorrow. What's your first name?")
    _configure_sms_env(monkeypatch, now_local, services, responses)

    db = _make_db()
    pending_json = json.dumps({
        "state": "awaiting_service",
        "requested_slot": "2026-08-14T09:00:00+10:00",
        "sms_account_key": "primary",
        "created_at": (now_utc - timedelta(minutes=5)).isoformat(),
    })
    prev_q = Message(
        id="m-q-1",
        role="system",
        text="What service would you like for Friday 14 August at 9:00 AM?",
        at=now_utc - timedelta(minutes=5),
    )
    reply_msg = Message(
        id="m-c-2",
        role="customer",
        text=followup_text,
        provider_message_id=f"pm-{abs(hash(followup_text))}",
        at=now_utc - timedelta(minutes=1),
    )
    thread = _make_thread(
        db,
        messages=[prev_q, reply_msg],
        pending_booking=pending_json,
        thread_id=f"fallthrough-{abs(hash(followup_text))}",
    )

    main.run_sms_reply_logic(
        db, thread.id, reply_msg.text, reply_msg.provider_message_id, reply_msg.at, dispatch_sms=False,
    )

    db.refresh(thread)
    # pending_booking must be cleared (no loop) and LLM must have been called with preserved slot
    assert thread.pending_booking is None
    assert len(responses.calls) == 1
    rendered_input = json.dumps(responses.calls[0]["input"])
    assert "2026-08-14T09:00:00+10:00" in rendered_input
    latest_sys = db.query(Message).filter(Message.role == "system").order_by(Message.at.desc()).first()
    assert latest_sys is not None
    assert not latest_sys.text.startswith("What service would you like")
    db.close()


def test_awaiting_service_expires_after_two_hours(monkeypatch):
    now_local = datetime(2026, 8, 13, 14, 0, tzinfo=HOBART)
    now_utc = datetime(2026, 8, 13, 4, 0)
    services = [{"id": "svc-1", "name": "30 Min GFE", "duration": 30, "price": 150, "isActive": True}]
    responses = _RecordingResponses("Hey babe, how can I help?")
    _configure_sms_env(monkeypatch, now_local, services, responses)

    db = _make_db()
    stale_pending = json.dumps({
        "state": "awaiting_service",
        "requested_slot": "2026-08-14T09:00:00+10:00",
        "sms_account_key": "primary",
        "created_at": (now_utc - timedelta(hours=3)).isoformat(),
    })
    msg = Message(
        id="m-stale-1",
        role="customer",
        text="Hey how are you",
        provider_message_id="pm-stale-1",
        at=now_utc - timedelta(minutes=1),
    )
    thread = _make_thread(db, messages=[msg], pending_booking=stale_pending, thread_id="stale-awaiting-thread")

    main.run_sms_reply_logic(
        db, thread.id, msg.text, msg.provider_message_id, msg.at, dispatch_sms=False,
    )

    db.refresh(thread)
    assert thread.pending_booking is None
    assert len(responses.calls) == 1
    db.close()


# ---------------------------------------------------------------------------
# Fix 3: Retry, structured error telemetry, empty_model_output, per-msg alerts
# ---------------------------------------------------------------------------

def test_transient_openai_error_retries_and_succeeds_on_second_attempt(monkeypatch):
    now_local = datetime(2026, 8, 13, 14, 0, tzinfo=HOBART)
    now_utc = datetime(2026, 8, 13, 4, 0)
    services = [{"id": "svc-1", "name": "30 Min GFE", "duration": 30, "price": 150, "isActive": True}]

    class TransientError(Exception):
        status_code = 503

    class FlakyResponses:
        def __init__(self):
            self.attempts = 0
            self.models = []

        def create(self, **kwargs):
            self.attempts += 1
            self.models.append(kwargs.get("model"))
            if self.attempts == 1:
                raise TransientError("upstream 503 overloaded")
            return _StaticResponse("Hey babe, what service and time were you thinking?")

    flaky = FlakyResponses()
    monkeypatch.setenv("OPENAI_SMS_MODEL", "gpt-5.6-custom-test")
    _configure_sms_env(monkeypatch, now_local, services, flaky)

    db = _make_db()
    msg = Message(
        id="m-retry-1",
        role="customer",
        text="Hey",
        provider_message_id="pm-retry-1",
        at=now_utc - timedelta(minutes=1),
    )
    thread = _make_thread(db, messages=[msg], thread_id="retry-ok-thread")

    main.run_sms_reply_logic(
        db, thread.id, msg.text, msg.provider_message_id, msg.at, dispatch_sms=False,
    )

    assert flaky.attempts == 2
    assert flaky.models == ["gpt-5.6-custom-test", "gpt-5.6-custom-test"]
    reply = db.query(Message).filter(Message.role == "system").one()
    assert reply.text == "Hey babe, what service and time were you thinking?"
    db.close()


def test_permanent_failure_logs_error_meta_and_alerts_even_when_thread_already_needs_review(monkeypatch):
    now_local = datetime(2026, 8, 13, 14, 0, tzinfo=HOBART)
    now_utc = datetime(2026, 8, 13, 4, 0)
    services = [{"id": "svc-1", "name": "30 Min GFE", "duration": 30, "price": 150, "isActive": True}]

    class BadRequestFailure(Exception):
        status_code = 400

    class FailingResponses:
        def __init__(self):
            self.attempts = 0

        def create(self, **_kwargs):
            self.attempts += 1
            raise BadRequestFailure("invalid_request_error: bad schema")

    failing = FailingResponses()
    _configure_sms_env(monkeypatch, now_local, services, failing)

    alerts = []
    monkeypatch.setattr(
        main,
        "send_thread_attention_notification",
        lambda **kwargs: alerts.append(kwargs) or True,
    )

    db = _make_db()
    msg = Message(
        id="m-fail-1",
        role="customer",
        text="Hey are you around",
        provider_message_id="pm-fail-1",
        at=now_utc - timedelta(minutes=1),
    )
    # Thread is ALREADY in needs-review before this message arrives
    thread = _make_thread(db, messages=[msg], state="needs-review", thread_id="already-review-thread")

    main.run_sms_reply_logic(
        db, thread.id, msg.text, msg.provider_message_id, msg.at, dispatch_sms=False,
    )

    # 400 must NOT retry
    assert failing.attempts == 1

    fail_event = db.query(ThreadEvent).filter(ThreadEvent.type == "ai-reply-failed").one()
    fail_meta = json.loads(fail_event.meta)
    assert fail_meta["error_class"] == "BadRequestFailure"
    assert "bad schema" in fail_meta["error_message"]
    assert fail_meta["model_attempts"] == 1

    decision_event = db.query(ThreadEvent).filter(ThreadEvent.type == "booking_decision").one()
    decision_meta = json.loads(decision_event.meta)
    assert decision_meta["result_code"] == "model_unavailable"
    assert decision_meta["error_class"] == "BadRequestFailure"
    assert decision_meta["model_attempts"] == 1

    # Per-message attention alert fires even though thread was already needs-review
    assert len(alerts) == 1
    assert alerts[0]["thread_id"] == thread.id
    assert "ai-reply-failed:" in alerts[0]["source_key"]
    assert "unanswered" in alerts[0]["reason"].lower()
    db.close()


def test_empty_model_output_classified_distinctly(monkeypatch):
    now_local = datetime(2026, 8, 13, 14, 0, tzinfo=HOBART)
    now_utc = datetime(2026, 8, 13, 4, 0)
    services = [{"id": "svc-1", "name": "30 Min GFE", "duration": 30, "price": 150, "isActive": True}]
    responses = _RecordingResponses("")
    _configure_sms_env(monkeypatch, now_local, services, responses)

    alerts = []
    monkeypatch.setattr(
        main,
        "send_thread_attention_notification",
        lambda **kwargs: alerts.append(kwargs) or True,
    )

    db = _make_db()
    msg = Message(
        id="m-empty-1",
        role="customer",
        text="Hey",
        provider_message_id="pm-empty-1",
        at=now_utc - timedelta(minutes=1),
    )
    thread = _make_thread(db, messages=[msg], thread_id="empty-output-thread")

    main.run_sms_reply_logic(
        db, thread.id, msg.text, msg.provider_message_id, msg.at, dispatch_sms=False,
    )

    fail_event = db.query(ThreadEvent).filter(ThreadEvent.type == "ai-reply-failed").one()
    assert json.loads(fail_event.meta)["reason"] == "empty_model_output"
    decision_event = db.query(ThreadEvent).filter(ThreadEvent.type == "booking_decision").one()
    assert json.loads(decision_event.meta)["result_code"] == "empty_model_output"
    assert len(alerts) == 1
    db.close()
