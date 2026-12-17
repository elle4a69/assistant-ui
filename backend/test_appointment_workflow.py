"""Comprehensive test suite for the Autonomous Appointment Management Workflow.

Covers:
1. Buffer-ignoring late reschedule (include_buffers=False) succeeding when only buffer overlaps,
   vs conflict detection + alternative slots when a confirmed booking overlaps.
2. Continuous monitoring reset after auto-reschedule (state="monitoring", followup_count=0,
   monitored_start_time=new_start).
3. Grace period -> outreach -> follow-up interval -> no-show threshold + atomic lease deduplication.
4. Inbound SMS intercept (active case skips auto-responder, late "I'm here" resolves case,
   blocked contact & human takeover respected).
5. Fail-closed OpenAI outage (zero client SMS sent, error recorded in audit log & Assistant thread).
6. User-role RBAC & phone scrubbing on /api/appointment-assistant/* and audit trail endpoint.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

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
    AppointmentAuditLog,
    AppointmentWorkflowCase,
    ArrivalSession,
    BlockedContact,
    CalendarEvent,
    Message,
    Thread,
    ThreadEvent,
)
from backend.services.appointment_workflow_service import (
    TORI_FIRST_PERSON_SMS_PERSONA,
    _acquire_case_lease,
    handle_client_workflow_reply,
    process_appointment_workflow_tick,
    record_audit_log,
    post_assistant_message,
)
from backend.services.arrival_service import hobart_naive_to_utc_naive, to_hobart_naive
from backend.services.user_service import save_user_app_config

TZ_HOBART = ZoneInfo("Australia/Hobart")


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
    def __init__(self, *, fail_error: str | None = None):
        self.sent = []
        self.fail_error = fail_error

    def send_sms(self, phone, text_body, idempotency_key=None, account_key="primary"):
        self.sent.append({
            "phone": phone,
            "text": text_body,
            "idempotency_key": idempotency_key,
            "account_key": account_key,
        })
        if self.fail_error:
            return {"status": "error", "error": self.fail_error}
        return {"status": "success", "id": idempotency_key or "msg-1"}

    def delivery_error(self, result):
        if isinstance(result, dict) and result.get("status") == "error":
            return result.get("error") or "Delivery failed"
        return None

    def apply_gateway_dispatch_metadata(self, msg, result):
        msg.delivery_status = "sent"
        msg.gateway_message_id = result.get("id")


def _all_days_working_hours():
    return [
        {"day": d, "enabled": True, "open": "08:00", "close": "22:00"}
        for d in ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    ]


@pytest.fixture
def wf_env(monkeypatch, tmp_path):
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
    monkeypatch.setattr(main, "load_working_hours", _all_days_working_hours)
    monkeypatch.setattr(main, "load_availability_config", lambda: {"weeklyHours": []})
    monkeypatch.setattr(main.calendar_service, "service", None)
    monkeypatch.setattr(main.calendar_service, "_get_service", lambda: None)
    monkeypatch.setattr(main.calendar_service, "db_session_factory", TestingSession)
    monkeypatch.setattr(main, "AUTH_USERNAME", "admin")
    monkeypatch.setattr(main, "AUTH_PASSWORD", "super-secret-admin")

    # Enable appointment workflow in user_app_config
    save_user_app_config({
        "userEnabled": True,
        "userUsername": "staffuser",
        "userPassword": "staff-password-123",
        "appointmentWorkflowEnabled": True,
        "appointmentGraceMinutes": 5,
        "appointmentFollowupIntervalMinutes": 10,
        "appointmentMaxFollowups": 2,
        "appointmentNoShowThresholdMinutes": 25,
        "appointmentIgnoreBufferOnLateReschedule": True,
        "appointmentAutoRescheduleEnabled": True,
        "appointmentEscalateOnConflict": True,
    })

    stub_sms = _StubMobileMessage()
    monkeypatch.setattr(main.mobilemessage_service, "send_sms", stub_sms.send_sms)
    monkeypatch.setattr(main.mobilemessage_service, "matched_account_key_for_inbound_number", lambda _num: "primary")

    published_events = []
    monkeypatch.setattr(
        main,
        "publish_user_event",
        lambda event_type, payload, alert_id=None: published_events.append((event_type, payload, alert_id)) or len(published_events),
    )

    yield TestingSession, tmp_path, stub_sms, published_events
    main.app.dependency_overrides.clear()


def _seed_booking_and_thread(
    db,
    *,
    booking_id: str,
    start_hobart: datetime,
    duration_minutes: int = 30,
    buffer_minutes: int = 0,
    phone: str = "+61412345678",
    summary: str = "Alex - Relaxation",
    thread_state: str = "active",
    create_thread: bool = True,
):
    thread = None
    if create_thread and phone:
        thread = Thread(
            id=f"thr-{booking_id}",
            customer_phone=phone,
            sms_account_key="primary",
            state=thread_state,
            sla_due_at=datetime.utcnow() + timedelta(hours=1),
            auto_reply_enabled=True,
        )
        db.add(thread)
    booking = CalendarEvent(
        id=booking_id,
        summary=summary,
        start_time=start_hobart,
        end_time=start_hobart + timedelta(minutes=duration_minutes),
        buffer_minutes=buffer_minutes,
        status="scheduled",
        customer_phone=phone or None,
        thread_id=thread.id if thread else None,
        sms_account_key="primary",
    )
    db.add(booking)
    db.commit()
    return booking, thread


# ---------------------------------------------------------------------------
# 1 & 2. Buffer-ignoring late reschedule + Continuous monitoring reset vs
#        Confirmed-booking conflict detection & alternative slots
# ---------------------------------------------------------------------------
def test_buffer_ignoring_late_reschedule_and_continuous_monitoring_reset(wf_env, monkeypatch):
    TestingSession, _, stub_sms, published_events = wf_env
    # Booking 1: 14:00-14:30 with 15m buffer (effective end 14:45).
    # Booking 2 (confirmed): 14:50-15:20.
    # Client is 10 mins late at 14:06 -> asks to start at 14:15 (14:15-14:45).
    # With buffer included: 14:15-15:00 overlaps Booking 2 (14:50-15:20).
    # With buffer IGNORED (appointmentIgnoreBufferOnLateReschedule=True): 14:15-14:45 fits cleanly before 14:50!
    base_day = datetime(2026, 12, 10, 14, 0, 0)
    now_hobart_aware = datetime(2026, 12, 10, 14, 6, 0, tzinfo=TZ_HOBART)
    now_utc = now_hobart_aware.astimezone(timezone.utc).replace(tzinfo=None)

    monkeypatch.setattr(main, "current_business_time", lambda: now_hobart_aware)
    monkeypatch.setattr(main, "appointment_workflow_now_utc", lambda: now_utc, raising=False)

    db = TestingSession()
    booking1, thread1 = _seed_booking_and_thread(
        db,
        booking_id="bk-buf-1",
        start_hobart=base_day,
        duration_minutes=30,
        buffer_minutes=15,
        summary="Alex - 30min",
    )
    _seed_booking_and_thread(
        db,
        booking_id="bk-buf-2",
        start_hobart=datetime(2026, 12, 10, 14, 50, 0),
        duration_minutes=30,
        buffer_minutes=15,
        phone="+61499888777",
        summary="Sam - 30min",
    )
    case = AppointmentWorkflowCase(
        id="case-buf-1",
        booking_id=booking1.id,
        thread_id=thread1.id,
        sms_account_key="primary",
        state="awaiting_client_reply",
        monitored_start_time=booking1.start_time,
        followup_count=1,
    )
    db.add(case)
    db.commit()

    stub_ai = _StubOpenAIClient(
        lambda _kw: json.dumps({
            "intent": "running_late",
            "eta_minutes_from_now": 9,
            "requested_start_iso": "2026-12-10T14:15:00+11:00",
            "summary_for_staff": "Client running 15 mins late, ETA 2:15 PM.",
            "reply_to_client": "No problem, I have moved your booking to 2:15 PM.",
        })
    )
    monkeypatch.setattr(main, "openai_client", stub_ai)

    res = handle_client_workflow_reply(
        db,
        thread_id=thread1.id,
        body="Sorry running late, will be there at 2:15",
        received_at_utc=now_utc,
    )
    assert res["handled"] is True
    assert res["outcome"] == "auto_rescheduled"

    db.refresh(booking1)
    db.refresh(case)
    assert booking1.start_time == datetime(2026, 12, 10, 14, 15, 0)
    assert booking1.end_time == datetime(2026, 12, 10, 14, 45, 0)
    # Continuous monitoring reset assertions
    assert case.state == "monitoring"
    assert case.followup_count == 0
    assert case.monitored_start_time == datetime(2026, 12, 10, 14, 15, 0)
    assert case.eta_communicated_at is None
    assert len(stub_sms.sent) == 1
    assert any(ev[0] == "calendar_refresh" for ev in published_events)
    # Routine autonomous reschedules post a silent FYI (requires_alert=False), not a loud alert
    assert not any(ev[0] == "appointment_assistant_alert" for ev in published_events)
    fyi_msgs = db.query(AppointmentAssistantMessage).filter_by(booking_id=booking1.id).all()
    assert any("Auto-rescheduled" in m.text and not m.requires_alert for m in fyi_msgs)
    db.close()


def test_confirmed_booking_conflict_offers_alternatives_and_escalates(wf_env, monkeypatch):
    TestingSession, _, stub_sms, published_events = wf_env
    base_day = datetime(2026, 12, 10, 14, 0, 0)
    now_hobart_aware = datetime(2026, 12, 10, 14, 6, 0, tzinfo=TZ_HOBART)
    now_utc = now_hobart_aware.astimezone(timezone.utc).replace(tzinfo=None)

    monkeypatch.setattr(main, "current_business_time", lambda: now_hobart_aware)
    monkeypatch.setattr(main, "appointment_workflow_now_utc", lambda: now_utc, raising=False)

    db = TestingSession()
    booking1, thread1 = _seed_booking_and_thread(
        db,
        booking_id="bk-conf-1",
        start_hobart=base_day,
        duration_minutes=30,
        buffer_minutes=0,
        summary="Alex - 30min",
    )
    # Confirmed booking 14:30-15:00 directly blocks requested 14:20-14:50
    _seed_booking_and_thread(
        db,
        booking_id="bk-conf-2",
        start_hobart=datetime(2026, 12, 10, 14, 30, 0),
        duration_minutes=30,
        buffer_minutes=0,
        phone="+61499888777",
        summary="Sam - 30min",
    )
    case = AppointmentWorkflowCase(
        id="case-conf-1",
        booking_id=booking1.id,
        thread_id=thread1.id,
        sms_account_key="primary",
        state="awaiting_client_reply",
        monitored_start_time=booking1.start_time,
        followup_count=1,
    )
    db.add(case)
    db.commit()

    call_idx = {"n": 0}

    def _ai_handler(_kw):
        call_idx["n"] += 1
        if call_idx["n"] == 1:
            return json.dumps({
                "intent": "running_late",
                "eta_minutes_from_now": 14,
                "requested_start_iso": "2026-12-10T14:20:00+11:00",
                "summary_for_staff": "Client wants 2:20 PM.",
                "reply_to_client": "All good, I moved you to 2:20 PM.",
            })
        return "Hey Sam, still on track for 2:30? What's your rough ETA?"

    monkeypatch.setattr(main, "openai_client", _StubOpenAIClient(_ai_handler))

    res = handle_client_workflow_reply(
        db,
        thread_id=thread1.id,
        body="Can I come at 2:20?",
        received_at_utc=now_utc,
    )
    assert res["handled"] is True
    assert res["outcome"] == "auto_rescheduled"
    assert res["ripple"]["triggered"] is True
    assert res["ripple"]["phase"] == "eta_check"

    db.refresh(booking1)
    db.refresh(case)
    # Client A moved autonomously ("Bird in the Hand") to 2:20-2:50 PM
    assert booking1.start_time == datetime(2026, 12, 10, 14, 20, 0)
    assert booking1.end_time == datetime(2026, 12, 10, 14, 50, 0)
    assert case.state == "monitoring"
    # Client B (bk-conf-2) now has an active ripple case in eta_check phase
    case_b = db.query(AppointmentWorkflowCase).filter_by(booking_id="bk-conf-2").one()
    assert case_b.state == "awaiting_client_reply"
    ripple_meta = json.loads(case_b.context_json)["ripple"]
    assert ripple_meta["phase"] == "eta_check"
    assert ripple_meta["origOverlapMinutes"] == 20
    # 1 SMS to Client A confirming 2:20 PM + 1 Phase 1 ETA check SMS to Client B
    assert len(stub_sms.sent) == 2
    assert stub_sms.sent[0]["phone"] == "+61412345678"
    assert stub_sms.sent[1]["phone"] == "+61499888777"
    db.close()


# ---------------------------------------------------------------------------
# 3. Grace period -> outreach -> follow-up interval -> no-show + atomic lease
# ---------------------------------------------------------------------------
def test_monitoring_cadence_grace_followup_noshow_and_atomic_lease(wf_env, monkeypatch):
    TestingSession, _, stub_sms, published_events = wf_env
    start_hobart = datetime(2026, 12, 10, 15, 0, 0)
    start_utc = hobart_naive_to_utc_naive(start_hobart)

    db = TestingSession()
    booking, _ = _seed_booking_and_thread(
        db,
        booking_id="bk-cadence-1",
        start_hobart=start_hobart,
        duration_minutes=30,
        summary="Taylor - 30min",
    )
    db.close()

    monkeypatch.setattr(
        main,
        "openai_client",
        _StubOpenAIClient(lambda _kw: "Hi Taylor, just checking if you're still on your way?"),
    )

    # +3 min (before 5m grace): nothing sent
    assert process_appointment_workflow_tick(now_utc=start_utc + timedelta(minutes=3)) == 0
    assert len(stub_sms.sent) == 0

    # +6 min (past 5m grace): outreach #1 sent
    assert process_appointment_workflow_tick(now_utc=start_utc + timedelta(minutes=6)) == 1
    assert len(stub_sms.sent) == 1

    # Verify atomic lease deduplication: pre-hold lease -> tick skips it
    db = TestingSession()
    case = db.query(AppointmentWorkflowCase).filter_by(booking_id="bk-cadence-1").one()
    assert case.followup_count == 1
    assert case.state == "awaiting_client_reply"
    t_followup_due = start_utc + timedelta(minutes=17)
    assert _acquire_case_lease(db, case.id, t_followup_due, lease_seconds=60) is True
    # Second concurrent attempt fails atomically
    assert _acquire_case_lease(db, case.id, t_followup_due, lease_seconds=60) is False
    db.close()

    # Tick while lease held -> skipped
    assert process_appointment_workflow_tick(now_utc=t_followup_due) == 0
    assert len(stub_sms.sent) == 1

    # After lease expires (+18 min, past 10m follow-up interval) -> outreach #2 sent
    assert process_appointment_workflow_tick(now_utc=t_followup_due + timedelta(seconds=65)) == 1
    assert len(stub_sms.sent) == 2

    # Seed an open (non-arrived) ArrivalSession and stub calendar delete to verify
    # auto-cancellation on no-show when we haven't heard from the client at all.
    deleted_event_ids = []
    cache_invalidated = []

    class _StubCalendarForNoShow:
        service = object()

        def delete_booking_event(self, event_id: str):
            deleted_event_ids.append(event_id)

        def invalidate_bookings_cache(self):
            cache_invalidated.append(True)

    monkeypatch.setattr(main, "calendar_service", _StubCalendarForNoShow())

    db = TestingSession()
    open_session = ArrivalSession(
        id="sess-cadence-1",
        invite_token_hash="tok-cadence-1",
        booking_id="bk-cadence-1",
        status="pending",
        created_at=start_utc - timedelta(minutes=10),
        expires_at=start_utc + timedelta(hours=2),
    )
    db.add(open_session)
    db.commit()
    db.close()

    # At +26 min (past 25m no-show threshold, no arrival & no client reply):
    # auto-cancels booking, closes open ArrivalSession, publishes calendar_refresh,
    # and posts a quiet informational message (requires_alert=False, zero alert popups).
    assert process_appointment_workflow_tick(now_utc=start_utc + timedelta(minutes=26)) == 1
    db = TestingSession()
    case = db.query(AppointmentWorkflowCase).filter_by(booking_id="bk-cadence-1").one()
    booking_after = db.query(CalendarEvent).filter_by(id="bk-cadence-1").one()
    session_after = db.query(ArrivalSession).filter_by(id="sess-cadence-1").one()
    no_show_msgs = (
        db.query(AppointmentAssistantMessage)
        .filter_by(booking_id="bk-cadence-1")
        .order_by(AppointmentAssistantMessage.created_at.desc())
        .all()
    )
    assert case.state == "resolved_no_show"
    assert case.requires_user_attention is False
    assert case.closed_at is not None
    assert booking_after.status == "cancelled"
    assert deleted_event_ids == ["bk-cadence-1"]
    assert len(cache_invalidated) >= 1
    assert session_after.status == "closed"
    assert session_after.closed_at is not None
    assert any(
        ev[0] == "calendar_refresh" and ev[1].get("bookingId") == "bk-cadence-1"
        for ev in published_events
    )
    assert not any(ev[0] == "appointment_assistant_alert" for ev in published_events)
    latest_msg = no_show_msgs[0]
    assert latest_msg.requires_alert is False
    assert "automatically cancelled" in latest_msg.text.lower()
    latest_meta = json.loads(latest_msg.metadata_json or "{}")
    assert latest_meta.get("caseState") == "resolved_no_show"
    assert latest_meta.get("autoCancelled") is True
    assert latest_meta.get("severity") == "info"
    assert latest_meta.get("actionRequired") is False
    db.close()


def test_noshow_auto_cancel_fails_closed_on_calendar_error_and_respects_client_reply(wf_env, monkeypatch):
    TestingSession, _, _, published_events = wf_env
    start_hobart = datetime(2026, 12, 10, 15, 0, 0)
    start_utc = hobart_naive_to_utc_naive(start_hobart)

    # Part A: Calendar 500 error during no-show auto-cancel fails closed (booking stays scheduled)
    db = TestingSession()
    _seed_booking_and_thread(
        db,
        booking_id="bk-noshow-err",
        start_hobart=start_hobart,
        duration_minutes=30,
        summary="Jordan - 30min",
        phone="+61400111222",
    )
    db.close()

    class _FailingCalendar:
        service = object()
        invalidated = 0

        def delete_booking_event(self, event_id: str):
            raise RuntimeError("Calendar API 503 unavailable")

        def invalidate_bookings_cache(self):
            self.invalidated += 1

    failing_cal = _FailingCalendar()
    monkeypatch.setattr(main, "calendar_service", failing_cal)

    assert process_appointment_workflow_tick(now_utc=start_utc + timedelta(minutes=26)) == 0
    db = TestingSession()
    booking_err = db.query(CalendarEvent).filter_by(id="bk-noshow-err").one()
    case_err = db.query(AppointmentWorkflowCase).filter_by(booking_id="bk-noshow-err").one()
    err_audit = (
        db.query(AppointmentAuditLog)
        .filter_by(booking_id="bk-noshow-err", event_type="no_show_auto_cancel_error")
        .first()
    )
    assert booking_err.status == "scheduled"
    assert case_err.state != "resolved_no_show"
    assert failing_cal.invalidated >= 1
    assert err_audit is not None
    assert not any(ev[0] == "appointment_assistant_alert" for ev in published_events)
    db.close()

    # Part B: Client replied during monitoring -> quiet resolved_no_show WITHOUT auto-cancelling
    db = TestingSession()
    _, thread_replied = _seed_booking_and_thread(
        db,
        booking_id="bk-noshow-replied",
        start_hobart=start_hobart,
        duration_minutes=30,
        summary="Casey - 30min",
        phone="+61400333444",
    )
    db.add(
        Message(
            id="msg-client-reply-1",
            thread_id=thread_replied.id,
            role="customer",
            text="Stuck in traffic, sorry!",
            at=start_utc + timedelta(minutes=8),
        )
    )
    db.commit()
    db.close()

    deleted_ids = []

    class _TrackingCalendar:
        service = object()

        def delete_booking_event(self, event_id: str):
            deleted_ids.append(event_id)

        def invalidate_bookings_cache(self):
            pass

    monkeypatch.setattr(main, "calendar_service", _TrackingCalendar())

    # Mark error booking cancelled so tick only processes bk-noshow-replied
    db = TestingSession()
    db.query(CalendarEvent).filter_by(id="bk-noshow-err").update({"status": "cancelled"})
    db.commit()
    db.close()

    assert process_appointment_workflow_tick(now_utc=start_utc + timedelta(minutes=26)) == 1
    db = TestingSession()
    booking_rep = db.query(CalendarEvent).filter_by(id="bk-noshow-replied").one()
    case_rep = db.query(AppointmentWorkflowCase).filter_by(booking_id="bk-noshow-replied").one()
    rep_msg = (
        db.query(AppointmentAssistantMessage)
        .filter_by(booking_id="bk-noshow-replied")
        .order_by(AppointmentAssistantMessage.created_at.desc())
        .first()
    )
    assert booking_rep.status == "scheduled"
    assert deleted_ids == []
    assert case_rep.state == "resolved_no_show"
    assert case_rep.requires_user_attention is False
    assert rep_msg is not None
    assert rep_msg.requires_alert is False
    rep_meta = json.loads(rep_msg.metadata_json or "{}")
    assert rep_meta.get("severity") == "info"
    assert rep_meta.get("actionRequired") is False
    assert not any(ev[0] == "appointment_assistant_alert" for ev in published_events)
    db.close()


# ---------------------------------------------------------------------------
# 4. Inbound SMS intercept: active case skips auto-responder, "I'm here"
#    resolves case, blocked contact & human takeover respected
# ---------------------------------------------------------------------------
def test_inbound_sms_intercept_arrival_takeover_and_blocked(wf_env, monkeypatch):
    TestingSession, _, stub_sms, _ = wf_env
    now_hobart_aware = datetime(2026, 12, 10, 16, 10, 0, tzinfo=TZ_HOBART)
    now_utc = now_hobart_aware.astimezone(timezone.utc).replace(tzinfo=None)
    monkeypatch.setattr(main, "current_business_time", lambda: now_hobart_aware)
    monkeypatch.setattr(main, "appointment_workflow_now_utc", lambda: now_utc, raising=False)

    # Prevent generic SMS responder from running if accidentally reached
    generic_ai_called = {"count": 0}
    monkeypatch.setattr(
        main,
        "run_sms_reply_logic",
        lambda *a, **kw: (generic_ai_called.__setitem__("count", generic_ai_called["count"] + 1) or (False, False)),
    )

    db = TestingSession()
    booking, thread = _seed_booking_and_thread(
        db,
        booking_id="bk-hook-1",
        start_hobart=datetime(2026, 12, 10, 16, 0, 0),
        duration_minutes=30,
        phone="+61411222333",
        summary="Jordan - 30min",
    )
    case = AppointmentWorkflowCase(
        id="case-hook-1",
        booking_id=booking.id,
        thread_id=thread.id,
        sms_account_key="primary",
        state="awaiting_client_reply",
        monitored_start_time=booking.start_time,
        followup_count=1,
    )
    db.add(case)
    db.commit()
    thread_id = thread.id
    db.close()

    # 4a. Human takeover: inbound reply must NOT send auto-SMS to client
    db = TestingSession()
    thr = db.query(Thread).filter_by(id=thread_id).one()
    thr.state = "taken-over"
    db.commit()
    res_to = handle_client_workflow_reply(
        db, thread_id=thread_id, body="Running 10 mins late", received_at_utc=now_utc
    )
    assert res_to["outcome"] == "taken_over_notified"
    assert len(stub_sms.sent) == 0
    thr.state = "active"
    db.commit()
    db.close()

    # 4b. Webhook inbound SMS with active case routes to workflow & skips generic AI
    monkeypatch.setattr(
        main,
        "openai_client",
        _StubOpenAIClient(
            lambda _kw: json.dumps({
                "intent": "running_late",
                "eta_minutes_from_now": 5,
                "requested_start_iso": "2026-12-10T16:15:00+11:00",
                "summary_for_staff": "5 mins away.",
                "reply_to_client": "Got it, moved you to 4:15 PM.",
            })
        ),
    )
    client = TestClient(main.app)
    resp = client.post(
        "/webhooks/sms",
        json={
            "from": "+61411222333",
            "to": "+61400000001",
            "body": "5 mins away!",
            "message_id": "mm-wf-1",
            "isSimulation": True,
        },
        auth=("admin", "super-secret-admin"),
    )
    assert resp.status_code == 200
    assert resp.json().get("auto_reply_skipped") == "appointment-workflow-active"
    assert generic_ai_called["count"] == 0

    # 4c. Late "I'm here" resolves active case as resolved_arrived
    resp2 = client.post(
        "/webhooks/sms",
        json={
            "from": "+61411222333",
            "to": "+61400000001",
            "body": "I'm here outside now",
            "message_id": "mm-wf-2",
            "isSimulation": True,
        },
        auth=("admin", "super-secret-admin"),
    )
    assert resp2.status_code == 200
    assert resp2.json().get("auto_reply_skipped") in ("customer-arrived", "appointment-workflow-active")
    db = TestingSession()
    refreshed_case = db.query(AppointmentWorkflowCase).filter_by(id="case-hook-1").one()
    assert refreshed_case.state == "resolved_arrived"
    assert refreshed_case.closed_at is not None

    # 4d. Blocked contact is never sent automated outreach during monitoring tick
    b_blocked, _ = _seed_booking_and_thread(
        db,
        booking_id="bk-blocked-1",
        start_hobart=datetime(2026, 12, 10, 16, 0, 0),
        duration_minutes=30,
        phone="+61455666777",
        summary="Blocked Client",
    )
    db.add(BlockedContact(id=str(uuid.uuid4()), sms_account_key="primary", customer_phone="+61455666777"))
    db.commit()
    db.close()

    sent_before = len(stub_sms.sent)
    process_appointment_workflow_tick(now_utc=now_utc)
    assert len(stub_sms.sent) == sent_before


# ---------------------------------------------------------------------------
# 5. Fail-closed OpenAI outage: zero client SMS, error in audit & Assistant
# ---------------------------------------------------------------------------
def test_fail_closed_openai_outage_sends_zero_sms(wf_env, monkeypatch):
    TestingSession, _, stub_sms, published_events = wf_env
    start_hobart = datetime(2026, 12, 10, 17, 0, 0)
    start_utc = hobart_naive_to_utc_naive(start_hobart)

    db = TestingSession()
    _seed_booking_and_thread(
        db,
        booking_id="bk-fail-1",
        start_hobart=start_hobart,
        duration_minutes=30,
        phone="+61422333444",
        summary="Casey - 30min",
    )
    db.close()

    # Simulate OpenAI outage
    monkeypatch.setattr(
        main,
        "openai_client",
        _StubOpenAIClient(lambda _kw: RuntimeError("OpenAI 503 upstream unavailable")),
    )

    processed = process_appointment_workflow_tick(now_utc=start_utc + timedelta(minutes=7))
    assert processed == 1
    assert len(stub_sms.sent) == 0  # Zero template/fallback SMS sent!

    db = TestingSession()
    case = db.query(AppointmentWorkflowCase).filter_by(booking_id="bk-fail-1").one()
    assert case.state == "failed"
    assert case.requires_user_attention is True

    audits = db.query(AppointmentAuditLog).filter_by(booking_id="bk-fail-1").all()
    assert any(a.event_type == "error" for a in audits)

    msgs = db.query(AppointmentAssistantMessage).filter_by(booking_id="bk-fail-1").all()
    assert any("No client SMS was sent" in m.text for m in msgs)
    assert any(ev[0] == "appointment_assistant_alert" for ev in published_events)
    db.close()

    # POST /api/appointment-assistant/messages must also fail closed with HTTP 503 on OpenAI outage
    client = TestClient(main.app)
    enq_resp = client.post(
        "/api/appointment-assistant/messages",
        json={"message": "What happened with Casey?", "bookingId": "bk-fail-1"},
        auth=("admin", "super-secret-admin"),
    )
    assert enq_resp.status_code == 503
    assert "unavailable" in enq_resp.json()["detail"].lower()


# ---------------------------------------------------------------------------
# 6. User-role RBAC & phone scrubbing on /api/appointment-assistant/*
# ---------------------------------------------------------------------------
def test_user_role_rbac_and_phone_scrubbing_on_assistant_endpoints(wf_env, monkeypatch):
    TestingSession, _, _, _ = wf_env
    now_hobart = datetime(2026, 12, 10, 18, 0, 0)
    now_utc = hobart_naive_to_utc_naive(now_hobart)
    monkeypatch.setattr(main, "appointment_workflow_now_utc", lambda: now_utc, raising=False)
    monkeypatch.setattr(
        main,
        "openai_client",
        _StubOpenAIClient(
            lambda _kw: json.dumps({
                "reply": "Alex (+61412345678) is 10 mins away.",
                "action": None,
            })
        ),
    )

    db = TestingSession()
    booking, thread = _seed_booking_and_thread(
        db,
        booking_id="bk-rbac-1",
        start_hobart=now_hobart,
        duration_minutes=30,
        phone="+61412345678",
        summary="Alex 0412345678 - 30min",
    )
    case = AppointmentWorkflowCase(
        id="case-rbac-1",
        booking_id=booking.id,
        thread_id=thread.id,
        sms_account_key="primary",
        state="awaiting_user_decision",
        monitored_start_time=booking.start_time,
        followup_count=1,
        requires_user_attention=True,
        context_json=json.dumps({"last_client_reply": "Call me on 0412 345 678"}),
    )
    db.add(case)
    record_audit_log(
        db,
        booking_id=booking.id,
        case_id=case.id,
        event_type="outreach_sent",
        actor="system",
        summary="Sent SMS to +61 412 345 678 for Alex",
    )
    post_assistant_message(
        db,
        sender="assistant",
        text_body="Client 0412345678 replied running late.",
        case_id=case.id,
        booking_id=booking.id,
        requires_alert=True,
        alert_title="Late Client 0412345678",
    )
    db.commit()
    db.close()

    client = TestClient(main.app)
    # Log in as non-admin `user`
    login_resp = client.post(
        "/api/auth/login",
        json={"username": "staffuser", "password": "staff-password-123"},
    )
    assert login_resp.status_code == 200
    assert login_resp.json()["role"] == "user"

    # GET /api/appointment-assistant/messages
    get_resp = client.get("/api/appointment-assistant/messages?limit=50")
    assert get_resp.status_code == 200
    body_str = json.dumps(get_resp.json())
    assert "0412345678" not in body_str
    assert "412 345 678" not in body_str
    assert "61412345678" not in body_str
    assert len(get_resp.json()["activeAlerts"]) == 1
    assert get_resp.json()["settings"]["appointmentWorkflowEnabled"] is True

    # POST /api/appointment-assistant/messages (enquiry)
    post_resp = client.post(
        "/api/appointment-assistant/messages",
        json={"message": "Any update on Alex 0412345678?", "bookingId": "bk-rbac-1"},
    )
    assert post_resp.status_code == 200
    post_str = json.dumps(post_resp.json())
    assert "0412345678" not in post_str
    assert "61412345678" not in post_str

    # GET /api/appointment-assistant/bookings/{id}/audit
    audit_resp = client.get("/api/appointment-assistant/bookings/bk-rbac-1/audit")
    assert audit_resp.status_code == 200
    audit_str = json.dumps(audit_resp.json())
    assert "412 345 678" not in audit_str
    assert len(audit_resp.json()["logs"]) >= 1

    # POST /api/appointment-assistant/alerts/ack
    ack_resp = client.post("/api/appointment-assistant/alerts/ack", json={"ackAll": True})
    assert ack_resp.status_code == 200
    assert ack_resp.json()["ok"] is True
    assert ack_resp.json()["ackedCount"] >= 1

    # POST /api/appointment-assistant/cases/{case_id}/action (dismiss)
    act_resp = client.post(
        "/api/appointment-assistant/cases/case-rbac-1/action",
        json={"action": "dismiss", "note": "Handled on phone"},
    )
    assert act_resp.status_code == 200
    assert act_resp.json()["ok"] is True
    assert act_resp.json()["case"]["state"] == "resolved_dismissed"


# ---------------------------------------------------------------------------
# 7. Enquiry timing snapshots (overdue before upcoming) & conversation history
# ---------------------------------------------------------------------------
def test_enquiry_context_flags_overdue_booking_before_upcoming_and_includes_history(wf_env, monkeypatch):
    TestingSession, _, stub_sms, _ = wf_env
    now_hobart = datetime(2026, 12, 10, 17, 18, 0)
    now_utc = hobart_naive_to_utc_naive(now_hobart)
    monkeypatch.setattr(main, "appointment_workflow_now_utc", lambda: now_utc, raising=False)

    db = TestingSession()
    phil, _ = _seed_booking_and_thread(
        db,
        booking_id="bk-phil-ctx",
        start_hobart=datetime(2026, 12, 10, 17, 15, 0),
        duration_minutes=15,
        phone="+61411111222",
        summary="Phil - 15min",
    )
    sam, _ = _seed_booking_and_thread(
        db,
        booking_id="bk-sam-ctx",
        start_hobart=datetime(2026, 12, 10, 17, 45, 0),
        duration_minutes=15,
        phone="+61433333444",
        summary="Sam - 15min",
    )
    db.add(ArrivalSession(
        id="arr-phil-ctx",
        booking_id=phil.id,
        invite_token_hash="tok-phil-ctx",
        status="invited",
        activated_at=None,
        created_at=now_utc - timedelta(minutes=20),
        expires_at=now_utc + timedelta(hours=2),
    ))
    db.add(ArrivalSession(
        id="arr-sam-ctx",
        booking_id=sam.id,
        invite_token_hash="tok-sam-ctx",
        status="invited",
        activated_at=None,
        created_at=now_utc - timedelta(minutes=15),
        expires_at=now_utc + timedelta(hours=2),
    ))
    post_assistant_message(
        db,
        sender="user",
        text_body="Any bookings coming up soon?",
        created_at=now_utc - timedelta(minutes=5),
    )
    post_assistant_message(
        db,
        sender="assistant",
        text_body="Phil is scheduled at 5:15 PM (phone +61411111222) and Sam at 5:45 PM.",
        created_at=now_utc - timedelta(minutes=4),
    )
    db.commit()
    db.close()

    stub_ai = _StubOpenAIClient(
        lambda _kw: json.dumps({
            "reply": "Phil (5:15 PM) is 3 minutes overdue and hasn't checked in yet. Would you like me to message him? Sam is next at 5:45 PM.",
            "action": None,
        })
    )
    monkeypatch.setattr(main, "openai_client", stub_ai)

    client = TestClient(main.app)
    resp = client.post(
        "/api/appointment-assistant/messages",
        json={"message": "Who is next?"},
        auth=("admin", "super-secret-admin"),
    )
    assert resp.status_code == 200
    assert len(stub_sms.sent) == 0
    assert len(stub_ai.responses.calls) == 1

    user_prompt_str = stub_ai.responses.calls[0]["input"][1]["content"]
    assert "61411111222" not in user_prompt_str
    assert "61433333444" not in user_prompt_str
    payload = json.loads(user_prompt_str)

    assert payload["overdueNotCheckedInCount"] == 1
    assert payload["upcomingCount"] == 1
    assert payload["workflowEnabled"] is True
    assert payload["graceMinutes"] == 5

    by_id = {b["bookingId"]: b for b in payload["bookings"]}
    assert by_id["bk-phil-ctx"]["timingStatus"] == "overdue_not_checked_in"
    assert by_id["bk-phil-ctx"]["minutesOverdue"] == 3
    assert by_id["bk-phil-ctx"]["isCheckedIn"] is False
    assert by_id["bk-phil-ctx"]["hasCustomerPhone"] is True
    assert by_id["bk-phil-ctx"]["autoFollowupDueInMinutes"] == 2

    assert by_id["bk-sam-ctx"]["timingStatus"] == "upcoming"
    assert by_id["bk-sam-ctx"]["minutesUntilStart"] == 27
    assert by_id["bk-sam-ctx"]["minutesOverdue"] == 0
    assert by_id["bk-sam-ctx"]["autoFollowupDueInMinutes"] is None

    history = payload["recentConversation"]
    assert len(history) == 2
    assert history[0]["sender"] == "user"
    assert history[0]["text"] == "Any bookings coming up soon?"
    assert history[1]["sender"] == "assistant"
    assert "61411111222" not in history[1]["text"]


# ---------------------------------------------------------------------------
# 8. Chat-triggered follow-up during 0-5 min grace window creates case & sends SMS
# ---------------------------------------------------------------------------
def test_enquiry_chat_triggered_followup_creates_case_and_sends_sms(wf_env, monkeypatch):
    TestingSession, _, stub_sms, _ = wf_env
    now_hobart = datetime(2026, 12, 10, 17, 18, 0)
    now_utc = hobart_naive_to_utc_naive(now_hobart)
    monkeypatch.setattr(main, "appointment_workflow_now_utc", lambda: now_utc, raising=False)

    db = TestingSession()
    phil, _ = _seed_booking_and_thread(
        db,
        booking_id="bk-phil-fu",
        start_hobart=datetime(2026, 12, 10, 17, 15, 0),
        duration_minutes=15,
        phone="+61411111222",
        summary="Phil - 15min",
    )
    db.add(ArrivalSession(
        id="arr-phil-fu",
        booking_id=phil.id,
        invite_token_hash="tok-phil-fu",
        status="invited",
        activated_at=None,
        created_at=now_utc - timedelta(minutes=20),
        expires_at=now_utc + timedelta(hours=2),
    ))
    db.commit()
    assert db.query(AppointmentWorkflowCase).filter_by(booking_id=phil.id).first() is None
    db.close()

    call_idx = {"n": 0}

    def _ai_handler(_kw):
        call_idx["n"] += 1
        if call_idx["n"] == 1:
            return json.dumps({
                "reply": "Sure, reaching out to Phil now to check on his ETA.",
                "action": {
                    "type": "send_followup",
                    "bookingId": "bk-phil-fu",
                    "note": "Staff confirmed follow-up in chat",
                },
            })
        return "Hi Phil, just checking if you're still on your way for your 5:15 PM appointment?"

    monkeypatch.setattr(main, "openai_client", _StubOpenAIClient(_ai_handler))

    client = TestClient(main.app)
    resp = client.post(
        "/api/appointment-assistant/messages",
        json={"message": "Yes, please message Phil"},
        auth=("admin", "super-secret-admin"),
    )
    assert resp.status_code == 200
    data = resp.json()

    # SMS actually dispatched to Phil
    assert len(stub_sms.sent) == 1
    assert stub_sms.sent[0]["phone"] == "+61411111222"
    assert "Phil" in stub_sms.sent[0]["text"]

    # Workflow case was created on demand and updated
    db = TestingSession()
    case = db.query(AppointmentWorkflowCase).filter_by(booking_id="bk-phil-fu").one()
    assert case.state == "awaiting_client_reply"
    assert case.followup_count == 1
    assert case.last_client_contact_at is not None

    audits = db.query(AppointmentAuditLog).filter_by(booking_id="bk-phil-fu").all()
    assert any(a.event_type == "manual_followup_sent" for a in audits)
    db.close()

    # Response returns the updated cases and confirms SMS sent
    assert any(c["bookingId"] == "bk-phil-fu" and c["state"] == "awaiting_client_reply" for c in data["cases"])
    assert "Sent follow-up SMS" in data["assistantMessage"]["text"]
    assert data["assistantMessage"]["metadata"]["executedAction"] == "send_followup"


# ---------------------------------------------------------------------------
# 9. Regression: Strict first-person Tori persona across all client-facing SMS prompts
# ---------------------------------------------------------------------------
def test_client_facing_sms_prompts_enforce_first_person_tori_persona(wf_env, monkeypatch):
    TestingSession, _, stub_sms, _ = wf_env
    now_hobart = datetime(2026, 12, 10, 14, 7, 0)
    now_utc = hobart_naive_to_utc_naive(now_hobart)
    monkeypatch.setattr(main, "appointment_workflow_now_utc", lambda: now_utc, raising=False)

    db = TestingSession()
    # Booking 1: overdue by 7 mins -> triggers proactive late check-in
    b1, thread1 = _seed_booking_and_thread(
        db,
        booking_id="bk-tori-1",
        start_hobart=datetime(2026, 12, 10, 14, 0, 0),
        duration_minutes=30,
        phone="+61455111222",
        summary="Alex - 30min",
    )
    # Booking 2: confirmed booking at 14:30-15:00 to force a conflict on 14:25 (+30min -> 14:55)
    _seed_booking_and_thread(
        db,
        booking_id="bk-tori-2",
        start_hobart=datetime(2026, 12, 10, 14, 30, 0),
        duration_minutes=30,
        phone="+61455333444",
        summary="Jordan - 30min",
    )
    b1_id = b1.id
    thread1_id = thread1.id
    db.close()

    captured_system_prompts: list[str] = []

    def _ai_handler(kw):
        sys_text = kw["input"][0]["content"]
        captured_system_prompts.append(sys_text)
        # Call 1: proactive late check-in SMS
        if len(captured_system_prompts) == 1:
            return "Hey Alex, still on your way for 2pm? What's your rough ETA?"
        # Call 2: client reply classification (JSON) -> triggers autonomous move + ripple Phase 1
        if len(captured_system_prompts) == 2:
            return json.dumps({
                "intent": "running_late",
                "eta_minutes_from_now": 18,
                "requested_start_iso": None,
                "summary_for_staff": "Alex is running 18 minutes late.",
                "reply_to_client": "No stress, I moved you to 2:25pm.",
            })
        # Call 3: Smart Ripple Phase 1 ETA check SMS to Client B (Jordan)
        if len(captured_system_prompts) == 3:
            return "Hey Jordan, still good for 2:30? What's your rough ETA?"
        # Call 4: manual follow-up SMS
        return "Hey Alex, how are you going with your ETA?"

    monkeypatch.setattr(main, "openai_client", _StubOpenAIClient(_ai_handler))

    # 1. Trigger proactive late check-in
    assert process_appointment_workflow_tick(now_utc=now_utc) == 1

    # 2 & 3. Trigger client reply classification + conflict negotiation SMS
    db = TestingSession()
    res = handle_client_workflow_reply(
        db,
        thread_id=thread1_id,
        body="Sorry, running about 18 mins late!",
        received_at_utc=now_utc + timedelta(minutes=1),
    )
    assert res["handled"] is True
    case = db.query(AppointmentWorkflowCase).filter_by(booking_id=b1_id).one()
    case_id = case.id
    db.close()

    # 4. Trigger manual follow-up SMS via staff action endpoint
    client = TestClient(main.app)
    resp = client.post(
        f"/api/appointment-assistant/cases/{case_id}/action",
        json={"action": "send_followup", "note": "Check ETA again"},
        auth=("admin", "super-secret-admin"),
    )
    assert resp.status_code == 200

    assert len(captured_system_prompts) == 4
    for idx, sys_prompt in enumerate(captured_system_prompts):
        assert TORI_FIRST_PERSON_SMS_PERSONA in sys_prompt, f"Prompt #{idx + 1} missing TORI_FIRST_PERSON_SMS_PERSONA"
        assert "first person as Tori" in sys_prompt
        assert "appointment receptionist" not in sys_prompt.lower()
        assert "you are a polite, concise appointment receptionist" not in sys_prompt.lower()
        assert "conversation and business rules" not in sys_prompt.lower()
        assert "line_information_url" not in sys_prompt.lower()

    # Prompt #2 (client reply classifier) must keep summary_for_staff staff-facing
    assert "summary_for_staff" in captured_system_prompts[1]
    assert "reply_to_client" in captured_system_prompts[1]


def test_overdue_outreach_skips_duplicate_when_provider_message_id_already_exists(wf_env, monkeypatch):
    """If a previous run already recorded provider_message_id == idempotency_key, skip gateway dispatch and advance case cleanly."""
    TestingSession, _, stub_sms, _ = wf_env
    start_hobart = datetime(2026, 12, 10, 14, 0, 0)
    start_utc = hobart_naive_to_utc_naive(start_hobart)
    now_utc = start_utc + timedelta(minutes=12)

    db = TestingSession()
    booking, thread = _seed_booking_and_thread(
        db,
        booking_id="bk-dup-msg",
        start_hobart=start_hobart,
        duration_minutes=30,
        phone="+61412000111",
        summary="Justin - 30min",
    )
    case = AppointmentWorkflowCase(
        id="case-dup-msg",
        booking_id=booking.id,
        thread_id=thread.id,
        sms_account_key="primary",
        state="monitoring",
        monitored_start_time=booking.start_time,
        followup_count=0,
    )
    db.add(case)
    # Simulate Message already committed right before a deploy/restart before case.followup_count was incremented
    db.add(
        Message(
            id=str(uuid.uuid4()),
            thread_id=thread.id,
            role="agent",
            text="Hey Justin, still on your way for 2pm?",
            provider_message_id="appt-wf:case-dup-msg:followup:1",
            at=now_utc - timedelta(minutes=1),
        )
    )
    db.commit()
    db.close()

    ai_calls = {"count": 0}
    def _fail_if_called(_kw):
        ai_calls["count"] += 1
        raise AssertionError("OpenAI should not be called when outreach message already exists")

    monkeypatch.setattr(main, "openai_client", _StubOpenAIClient(_fail_if_called))

    processed = process_appointment_workflow_tick(now_utc=now_utc)
    assert processed == 1
    assert ai_calls["count"] == 0
    assert len(stub_sms.sent) == 0

    db = TestingSession()
    refreshed = db.query(AppointmentWorkflowCase).filter_by(id="case-dup-msg").one()
    assert refreshed.state == "awaiting_client_reply"
    assert refreshed.followup_count == 1
    assert refreshed.last_client_contact_at is not None
    assert refreshed.requires_user_attention is False
    db.close()


def test_overdue_outreach_handles_android_gateway_409_duplicate_id_without_pausing(wf_env, monkeypatch):
    """When Android SMS Gateway returns HTTP 409 duplicate ID on retry, workflow treats it as accepted and does not pause."""
    from unittest.mock import Mock
    import backend.mobilemessage_service as mm_svc

    TestingSession, _, _, _ = wf_env
    start_hobart = datetime(2026, 12, 10, 14, 0, 0)
    start_utc = hobart_naive_to_utc_naive(start_hobart)
    now_utc = start_utc + timedelta(minutes=12)

    db = TestingSession()
    booking, _thread = _seed_booking_and_thread(
        db,
        booking_id="bk-409-dup",
        start_hobart=start_hobart,
        duration_minutes=30,
        phone="+61412000222",
        summary="Justin - 30min",
    )
    booking_id = booking.id
    db.close()

    monkeypatch.setattr(
        main,
        "openai_client",
        _StubOpenAIClient(lambda _kw: "Hey Justin, still on your way for 2pm?"),
    )
    # Route through real mobilemessage_service with mocked HTTP 409 duplicate-ID response
    monkeypatch.setattr(main, "mobilemessage_service", mm_svc, raising=False)
    monkeypatch.setattr(
        mm_svc,
        "load_config",
        lambda: {
            "outboundProvider": "android_gateway",
            "androidGatewayEnabled": True,
            "androidGatewayUrl": "https://sms-gateway-hub.fly.dev",
            "androidGatewayUsername": "agw_user",
            "androidGatewayPassword": "agw_pass",
        },
    )
    conflict_resp = Mock()
    conflict_resp.status_code = 409
    conflict_resp.text = '{"message":"message with the same ID already exists"}'
    conflict_resp.json.return_value = {"message": "message with the same ID already exists"}
    monkeypatch.setattr(mm_svc.requests, "post", Mock(return_value=conflict_resp))

    processed = process_appointment_workflow_tick(now_utc=now_utc)
    assert processed == 1

    db = TestingSession()
    case = db.query(AppointmentWorkflowCase).filter_by(booking_id=booking_id).one()
    assert case.state == "awaiting_client_reply"
    assert case.followup_count == 1
    assert case.requires_user_attention is False
    db.close()
