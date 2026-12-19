"""Comprehensive tests for the Unified Two-Sided User AI Assistant upgrade.

Covers all 11 Level 1 & Level 2 audit requirements plus the 1-hour reminder ETA
awareness and 30-minute ETA request cooldown:
1. Multi-turn date/time context ("tomorrow around 9" + "9pm" -> tomorrow 9 PM).
2. Autonomous Client A move (allow_overlap=True; <15m overlap does not touch Client B).
3. Smart Ripple Phase 1 (>=15m overlap -> commit-before-SMS ordering, ETA-only ask).
4. Smart Ripple Phase 2A (Client B already running late enough -> auto-moved, no pushback).
5. Smart Ripple Phase 2B (pushback anchored to B_orig_start + max(10, overlap - 15),
   accept -> moved, decline -> escalated, 1-hop cascade into Client C -> escalated).
6. Client B already arrived -> escalates to Tori instead of texting Client B.
7. Admin manual takeover pause (<=30 min blocks tick, inbound, ripple, Tori chat send;
   >30 min resumes).
8. Tori chat actions: reschedule_booking (different day), cancel_booking, and
   send_message with active ArrivalSession (sends SMS AND mirrors ArrivalChatMessage).
9. Strict voice-only persona extraction (zero {line_information_url} or business rules).
10. 1-hour reminder ETA awareness & 30-minute ETA request cooldown.
"""

from __future__ import annotations

import json
import re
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
    ArrivalChatMessage,
    ArrivalSession,
    CalendarEvent,
    Message,
    Thread,
    ThreadEvent,
)
from backend.services.appointment_workflow_service import (
    TORI_FIRST_PERSON_SMS_PERSONA,
    _build_tori_sms_system_prompt,
    execute_user_case_action,
    handle_client_workflow_reply,
    handle_user_enquiry_message,
    has_active_appointment_workflow_case,
    is_admin_takeover_paused,
    process_appointment_workflow_tick,
)
from backend.services.arrival_service import hobart_naive_to_utc_naive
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
    def __init__(self, *, fail_error: str | None = None, on_send=None):
        self.sent = []
        self.fail_error = fail_error
        self.on_send = on_send

    def send_sms(self, phone, text_body, idempotency_key=None, account_key="primary"):
        if callable(self.on_send):
            self.on_send(phone, text_body, idempotency_key, account_key)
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
def upg_env(monkeypatch, tmp_path):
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

    save_user_app_config({
        "userEnabled": True,
        "userUsername": "tori",
        "userPassword": "tori-password-123",
        "userAssistantAiEnabled": True,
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
    monkeypatch.setattr(main.mobilemessage_service, "delivery_error", stub_sms.delivery_error)
    monkeypatch.setattr(main.mobilemessage_service, "apply_gateway_dispatch_metadata", stub_sms.apply_gateway_dispatch_metadata)

    published_events = []
    monkeypatch.setattr(
        main,
        "publish_user_event",
        lambda event_type, payload, alert_id=None: published_events.append((event_type, payload, alert_id)) or len(published_events),
    )

    yield TestingSession, tmp_path, stub_sms, published_events
    main.app.dependency_overrides.clear()


def _seed_booking(
    db,
    *,
    booking_id: str,
    start_hobart: datetime,
    duration_minutes: int = 30,
    buffer_minutes: int = 15,
    phone: str = "+61412345678",
    summary: str = "Alex - 30min",
    thread_state: str = "active",
):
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
        customer_phone=phone,
        thread_id=thread.id,
        sms_account_key="primary",
    )
    db.add(booking)
    db.commit()
    return booking, thread


# ---------------------------------------------------------------------------
# 1. Multi-turn date context ("tomorrow around 9" + "9pm" -> tomorrow 9 PM)
# ---------------------------------------------------------------------------
def test_multi_turn_date_context_moves_to_tomorrow_not_today(upg_env, monkeypatch):
    TestingSession, _, stub_sms, _ = upg_env
    now_hobart = datetime(2026, 12, 10, 14, 10, 0, tzinfo=TZ_HOBART)
    now_utc = now_hobart.astimezone(timezone.utc).replace(tzinfo=None)
    monkeypatch.setattr(main, "appointment_workflow_now_utc", lambda: now_utc, raising=False)

    db = TestingSession()
    booking, thread = _seed_booking(
        db,
        booking_id="bk-mt-1",
        start_hobart=datetime(2026, 12, 10, 14, 0, 0),
        duration_minutes=30,
        summary="Liam - 30min",
    )
    # Seed prior SMS turns in thread establishing "tomorrow around 9"
    db.add(Message(
        id=str(uuid.uuid4()),
        thread_id=thread.id,
        role="customer",
        text="Sorry can we do tomorrow around 9 instead?",
        at=now_utc - timedelta(minutes=3),
    ))
    db.add(Message(
        id=str(uuid.uuid4()),
        thread_id=thread.id,
        role="agent",
        text="9am or 9pm?",
        at=now_utc - timedelta(minutes=2),
    ))
    case = AppointmentWorkflowCase(
        id="case-mt-1",
        booking_id=booking.id,
        thread_id=thread.id,
        sms_account_key="primary",
        state="awaiting_client_reply",
        monitored_start_time=booking.start_time,
        followup_count=1,
    )
    db.add(case)
    db.commit()

    captured_user_prompts = []

    def _ai_handler(kw):
        captured_user_prompts.append(kw["input"][1]["content"])
        return json.dumps({
            "intent": "reschedule",
            "eta_minutes_from_now": None,
            "requested_start_iso": "2026-12-11T21:00:00+11:00",
            "summary_for_staff": "Liam moved to tomorrow 9:00 PM.",
            "reply_to_client": "Too easy, locked you in for tomorrow at 9pm.",
        })

    monkeypatch.setattr(main, "openai_client", _StubOpenAIClient(_ai_handler))

    res = handle_client_workflow_reply(
        db,
        thread_id=thread.id,
        body="9pm",
        received_at_utc=now_utc,
    )
    assert res["handled"] is True
    assert res["outcome"] == "auto_rescheduled"
    assert len(captured_user_prompts) == 1
    assert "tomorrow around 9" in captured_user_prompts[0]
    assert "9am or 9pm?" in captured_user_prompts[0]

    db.refresh(booking)
    # Moved to TOMORROW (Dec 11) 9:00 PM, NOT today (Dec 10)
    assert booking.start_time == datetime(2026, 12, 11, 21, 0, 0)
    assert booking.end_time == datetime(2026, 12, 11, 21, 30, 0)
    assert len(stub_sms.sent) == 1
    db.close()


def test_later_time_change_supersedes_pending_cancellation_prompt(upg_env, monkeypatch):
    TestingSession, _, stub_sms, _ = upg_env
    now_hobart = datetime(2026, 12, 10, 14, 10, 0, tzinfo=TZ_HOBART)
    now_utc = now_hobart.astimezone(timezone.utc).replace(tzinfo=None)
    monkeypatch.setattr(main, "appointment_workflow_now_utc", lambda: now_utc, raising=False)

    db = TestingSession()
    booking, thread = _seed_booking(
        db,
        booking_id="bk-cancel-then-time",
        start_hobart=datetime(2026, 12, 10, 15, 0, 0),
        summary="Mia - 30min",
    )
    case = AppointmentWorkflowCase(
        id="case-cancel-then-time",
        booking_id=booking.id,
        thread_id=thread.id,
        sms_account_key="primary",
        state="awaiting_client_reply",
        monitored_start_time=booking.start_time,
        followup_count=1,
    )
    db.add(case)
    db.commit()

    responses = iter([
        {
            "intent": "cancel",
            "eta_minutes_from_now": None,
            "requested_start_iso": None,
            "summary_for_staff": "Mia asked to cancel.",
            "reply_to_client": "",
        },
        {
            "intent": "reschedule",
            "eta_minutes_from_now": None,
            "requested_start_iso": "2026-12-10T16:00:00+11:00",
            "summary_for_staff": "Mia instead requested 4:00 PM.",
            "reply_to_client": "No worries, I've moved you to 4pm.",
        },
    ])
    monkeypatch.setattr(
        main,
        "openai_client",
        _StubOpenAIClient(lambda _kw: json.dumps(next(responses))),
    )

    cancel_result = handle_client_workflow_reply(
        db, thread_id=thread.id, body="Please cancel", received_at_utc=now_utc
    )
    assert cancel_result["outcome"] == "awaiting_user_decision"
    cancellation_prompt = (
        db.query(AppointmentAssistantMessage)
        .filter_by(case_id=case.id, requires_alert=True)
        .one()
    )
    assert cancellation_prompt.alert_acked_at is None
    assert "cancel" in cancellation_prompt.text.lower()

    reschedule_result = handle_client_workflow_reply(
        db,
        thread_id=thread.id,
        body="Actually, can we make it 4pm?",
        received_at_utc=now_utc + timedelta(minutes=1),
    )
    assert reschedule_result["outcome"] == "auto_rescheduled"

    db.refresh(booking)
    db.refresh(case)
    db.refresh(cancellation_prompt)
    assert booking.status == "scheduled"
    assert booking.start_time == datetime(2026, 12, 10, 16, 0, 0)
    assert case.state == "monitoring"
    assert case.requires_user_attention is False
    assert cancellation_prompt.alert_acked_at == now_utc + timedelta(minutes=1)
    assert db.query(AppointmentAssistantMessage).filter(
        AppointmentAssistantMessage.case_id == case.id,
        AppointmentAssistantMessage.requires_alert.is_(True),
        AppointmentAssistantMessage.alert_acked_at.is_(None),
    ).count() == 0
    assert len(stub_sms.sent) == 1
    assert "moved" in stub_sms.sent[0]["text"].lower()
    assert "cancel" not in stub_sms.sent[0]["text"].lower()
    db.close()


def test_eta_reply_cannot_revive_booking_cancelled_outside_workflow(upg_env, monkeypatch):
    TestingSession, _, stub_sms, _ = upg_env
    now_hobart = datetime(2026, 12, 10, 14, 10, 0, tzinfo=TZ_HOBART)
    now_utc = now_hobart.astimezone(timezone.utc).replace(tzinfo=None)
    monkeypatch.setattr(main, "appointment_workflow_now_utc", lambda: now_utc, raising=False)

    db = TestingSession()
    booking, thread = _seed_booking(
        db,
        booking_id="bk-cancelled-then-eta",
        start_hobart=datetime(2026, 12, 10, 15, 0, 0),
        summary="Noah - 30min",
    )
    case = AppointmentWorkflowCase(
        id="case-cancelled-then-eta",
        booking_id=booking.id,
        thread_id=thread.id,
        sms_account_key="primary",
        state="awaiting_client_reply",
        monitored_start_time=booking.start_time,
        followup_count=1,
    )
    db.add(case)
    db.commit()

    ai_calls = {"count": 0}

    def _cancel_classifier(_kw):
        ai_calls["count"] += 1
        return json.dumps({
            "intent": "cancel",
            "eta_minutes_from_now": None,
            "requested_start_iso": None,
            "summary_for_staff": "Noah asked to cancel.",
            "reply_to_client": "",
        })

    monkeypatch.setattr(main, "openai_client", _StubOpenAIClient(_cancel_classifier))
    first = handle_client_workflow_reply(
        db, thread_id=thread.id, body="I need to cancel", received_at_utc=now_utc
    )
    assert first["outcome"] == "awaiting_user_decision"

    # Simulate a cancellation recorded by another booking surface while the
    # workflow's decision prompt is still open.
    booking.status = "cancelled"
    db.commit()
    later = handle_client_workflow_reply(
        db,
        thread_id=thread.id,
        body="ETA 15 minutes, can we start then?",
        received_at_utc=now_utc + timedelta(minutes=2),
    )
    assert later["outcome"] == "booking_already_cancelled"
    assert ai_calls["count"] == 1

    db.refresh(booking)
    db.refresh(case)
    assert booking.status == "cancelled"
    assert booking.start_time == datetime(2026, 12, 10, 15, 0, 0)
    assert case.state == "resolved_cancelled"
    assert case.closed_at == now_utc + timedelta(minutes=2)
    assert db.query(AppointmentAssistantMessage).filter(
        AppointmentAssistantMessage.case_id == case.id,
        AppointmentAssistantMessage.requires_alert.is_(True),
        AppointmentAssistantMessage.alert_acked_at.is_(None),
    ).count() == 0
    latest = (
        db.query(AppointmentAssistantMessage)
        .filter(AppointmentAssistantMessage.case_id == case.id)
        .order_by(AppointmentAssistantMessage.created_at.desc())
        .first()
    )
    assert "remains cancelled" in latest.text.lower()
    assert stub_sms.sent == []
    db.close()


# ---------------------------------------------------------------------------
# 2. Autonomous Client A late move: <15m physical overlap does not touch Client B
# ---------------------------------------------------------------------------
def test_autonomous_move_under_15m_overlap_ignores_client_b(upg_env, monkeypatch):
    TestingSession, _, stub_sms, published_events = upg_env
    now_hobart = datetime(2026, 12, 10, 14, 6, 0, tzinfo=TZ_HOBART)
    now_utc = now_hobart.astimezone(timezone.utc).replace(tzinfo=None)
    monkeypatch.setattr(main, "appointment_workflow_now_utc", lambda: now_utc, raising=False)

    db = TestingSession()
    # Client A: 14:00-14:30 -> moves to 14:10-14:40 (overlaps Client B 14:30-15:00 by only 10 mins < 15m!)
    bk_a, thr_a = _seed_booking(
        db,
        booking_id="bk-under-a",
        start_hobart=datetime(2026, 12, 10, 14, 0, 0),
        duration_minutes=30,
        phone="+61411000111",
        summary="Alex - 30min",
    )
    bk_b, _ = _seed_booking(
        db,
        booking_id="bk-under-b",
        start_hobart=datetime(2026, 12, 10, 14, 30, 0),
        duration_minutes=30,
        phone="+61422000222",
        summary="Sam - 30min",
    )
    db.add(AppointmentWorkflowCase(
        id="case-under-a",
        booking_id=bk_a.id,
        thread_id=thr_a.id,
        sms_account_key="primary",
        state="awaiting_client_reply",
        monitored_start_time=bk_a.start_time,
        followup_count=1,
    ))
    db.commit()

    monkeypatch.setattr(
        main,
        "openai_client",
        _StubOpenAIClient(lambda _kw: json.dumps({
            "intent": "running_late",
            "eta_minutes_from_now": 4,
            "requested_start_iso": "2026-12-10T14:10:00+11:00",
            "summary_for_staff": "Alex will be there at 2:10 PM.",
            "reply_to_client": "All good, see you at 2:10.",
        })),
    )

    res = handle_client_workflow_reply(db, thread_id=thr_a.id, body="Be there 2:10", received_at_utc=now_utc)
    assert res["outcome"] == "auto_rescheduled"
    assert res["ripple"]["triggered"] is False
    assert res["ripple"]["reason"] == "under_threshold"

    # Only Client A received SMS; Client B untouched
    assert len(stub_sms.sent) == 1
    assert stub_sms.sent[0]["phone"] == "+61411000111"
    assert db.query(AppointmentWorkflowCase).filter_by(booking_id=bk_b.id).first() is None
    assert not any(ev[0] == "appointment_assistant_alert" for ev in published_events)
    db.close()


# ---------------------------------------------------------------------------
# 3. Smart Ripple Phase 1: commit-before-SMS ordering + ETA-only ask
# ---------------------------------------------------------------------------
def test_smart_ripple_phase1_commits_case_b_before_sending_sms(upg_env, monkeypatch):
    TestingSession, _, stub_sms, _ = upg_env
    now_hobart = datetime(2026, 12, 10, 14, 6, 0, tzinfo=TZ_HOBART)
    now_utc = now_hobart.astimezone(timezone.utc).replace(tzinfo=None)
    monkeypatch.setattr(main, "appointment_workflow_now_utc", lambda: now_utc, raising=False)

    db = TestingSession()
    # Client A: 14:00-14:30 -> moves to 14:30-15:00 (30m overlap with Client B 14:30-15:00)
    bk_a, thr_a = _seed_booking(
        db,
        booking_id="bk-rip1-a",
        start_hobart=datetime(2026, 12, 10, 14, 0, 0),
        duration_minutes=30,
        phone="+61411000111",
        summary="Alex - 30min",
    )
    bk_b, thr_b = _seed_booking(
        db,
        booking_id="bk-rip1-b",
        start_hobart=datetime(2026, 12, 10, 14, 30, 0),
        duration_minutes=30,
        phone="+61422000222",
        summary="Sam - 30min",
    )
    db.add(AppointmentWorkflowCase(
        id="case-rip1-a",
        booking_id=bk_a.id,
        thread_id=thr_a.id,
        sms_account_key="primary",
        state="awaiting_client_reply",
        monitored_start_time=bk_a.start_time,
        followup_count=1,
    ))
    db.commit()

    # Hook inside send_sms to prove case_b is ALREADY committed & interceptable BEFORE Client B's SMS goes out
    commit_before_sms_verified = {"ok": False}

    def _on_send(phone, _text, _idem, _acct):
        if phone == "+61422000222":
            check_db = TestingSession()
            try:
                assert has_active_appointment_workflow_case(check_db, thr_b.id) is True
                cb = check_db.query(AppointmentWorkflowCase).filter_by(booking_id=bk_b.id).one()
                assert cb.state == "awaiting_client_reply"
                assert json.loads(cb.context_json)["ripple"]["phase"] == "eta_check"
                commit_before_sms_verified["ok"] = True
            finally:
                check_db.close()

    stub_sms.on_send = _on_send

    call_n = {"n": 0}
    ripple_sys_prompts = []

    def _ai_handler(kw):
        call_n["n"] += 1
        if call_n["n"] == 1:
            return json.dumps({
                "intent": "running_late",
                "eta_minutes_from_now": 24,
                "requested_start_iso": "2026-12-10T14:30:00+11:00",
                "summary_for_staff": "Alex running late, ETA 2:30 PM.",
                "reply_to_client": "No worries, moved you to 2:30.",
            })
        ripple_sys_prompts.append(kw["input"][0]["content"])
        return "Hey Sam, still good for 2:30? What's your rough ETA?"

    monkeypatch.setattr(main, "openai_client", _StubOpenAIClient(_ai_handler))

    res = handle_client_workflow_reply(db, thread_id=thr_a.id, body="Be there 2:30", received_at_utc=now_utc)
    assert res["outcome"] == "auto_rescheduled"
    assert res["ripple"]["triggered"] is True
    assert commit_before_sms_verified["ok"] is True
    assert len(ripple_sys_prompts) == 1
    assert "Do NOT ask them to move or push back" in ripple_sys_prompts[0] or "do NOT ask them to move or push back" in ripple_sys_prompts[0]
    db.close()


# ---------------------------------------------------------------------------
# 4. Smart Ripple Phase 2A: Client B already running late enough -> auto-moved
# ---------------------------------------------------------------------------
def test_smart_ripple_phase2a_client_b_already_late_auto_moved(upg_env, monkeypatch):
    TestingSession, _, stub_sms, published_events = upg_env
    now_hobart = datetime(2026, 12, 10, 14, 15, 0, tzinfo=TZ_HOBART)
    now_utc = now_hobart.astimezone(timezone.utc).replace(tzinfo=None)
    monkeypatch.setattr(main, "appointment_workflow_now_utc", lambda: now_utc, raising=False)

    db = TestingSession()
    bk_a, _ = _seed_booking(
        db,
        booking_id="bk-p2a-a",
        start_hobart=datetime(2026, 12, 10, 14, 30, 0),
        duration_minutes=30,
        phone="+61411000111",
        summary="Alex - 30min",
    )
    bk_b, thr_b = _seed_booking(
        db,
        booking_id="bk-p2a-b",
        start_hobart=datetime(2026, 12, 10, 14, 30, 0),
        duration_minutes=30,
        phone="+61422000222",
        summary="Sam - 30min",
    )
    case_b = AppointmentWorkflowCase(
        id="case-p2a-b",
        booking_id=bk_b.id,
        thread_id=thr_b.id,
        sms_account_key="primary",
        state="awaiting_client_reply",
        monitored_start_time=bk_b.start_time,
        followup_count=1,
        context_json=json.dumps({
            "ripple": {
                "phase": "eta_check",
                "sourceBookingId": bk_a.id,
                "origStartIso": "2026-12-10T14:30:00+11:00",
                "origOverlapMinutes": 30,
                "targetPushbackMinutes": 15,
                "depth": 1,
            }
        }),
    )
    db.add(case_b)
    db.commit()

    monkeypatch.setattr(
        main,
        "openai_client",
        _StubOpenAIClient(lambda _kw: json.dumps({
            "intent": "running_late",
            "eta_minutes_from_now": 35,
            "requested_start_iso": "2026-12-10T14:50:00+11:00",
            "summary_for_staff": "Sam running 20 mins late, ETA 2:50 PM.",
            "reply_to_client": "Too easy, I've moved you to 2:50.",
        })),
    )

    res = handle_client_workflow_reply(db, thread_id=thr_b.id, body="Running 20 mins late, be there 2:50", received_at_utc=now_utc)
    assert res["outcome"] == "ripple_auto_moved_eta"

    db.refresh(bk_b)
    db.refresh(case_b)
    assert bk_b.start_time == datetime(2026, 12, 10, 14, 50, 0)
    assert bk_b.end_time == datetime(2026, 12, 10, 15, 20, 0)
    assert "ripple" not in json.loads(case_b.context_json)
    assert len(stub_sms.sent) == 1
    assert not any(ev[0] == "appointment_assistant_alert" for ev in published_events)
    db.close()


# ---------------------------------------------------------------------------
# 5. Smart Ripple Phase 2B: anchored to B_orig_start, accept, decline, 1-hop C
# ---------------------------------------------------------------------------
def test_smart_ripple_phase2b_anchored_pushback_accept_and_1hop_escalation(upg_env, monkeypatch):
    TestingSession, _, stub_sms, published_events = upg_env
    now_hobart = datetime(2026, 12, 10, 14, 15, 0, tzinfo=TZ_HOBART)
    now_utc = now_hobart.astimezone(timezone.utc).replace(tzinfo=None)
    monkeypatch.setattr(main, "appointment_workflow_now_utc", lambda: now_utc, raising=False)

    db = TestingSession()
    # A moved to 14:30-15:00; B originally 14:30-15:00 (30m overlap -> targetPushback = max(10, 30-15) = 15m -> 14:45!)
    # C is at 15:00-15:30 -> when B moves to 14:45-15:15, B overlaps C by 15m -> MUST escalate to Tori (1-hop cap)!
    bk_a, _ = _seed_booking(db, booking_id="bk-p2b-a", start_hobart=datetime(2026, 12, 10, 14, 30, 0), duration_minutes=30, phone="+61411000111", summary="Alex - 30min")
    bk_b, thr_b = _seed_booking(db, booking_id="bk-p2b-b", start_hobart=datetime(2026, 12, 10, 14, 30, 0), duration_minutes=30, phone="+61422000222", summary="Sam - 30min")
    bk_c, _ = _seed_booking(db, booking_id="bk-p2b-c", start_hobart=datetime(2026, 12, 10, 15, 0, 0), duration_minutes=30, phone="+61433000333", summary="Chris - 30min")

    case_b = AppointmentWorkflowCase(
        id="case-p2b-b",
        booking_id=bk_b.id,
        thread_id=thr_b.id,
        sms_account_key="primary",
        state="awaiting_client_reply",
        monitored_start_time=bk_b.start_time,
        followup_count=1,
        context_json=json.dumps({
            "ripple": {
                "phase": "eta_check",
                "sourceBookingId": bk_a.id,
                "origStartIso": "2026-12-10T14:30:00+11:00",
                "origOverlapMinutes": 30,
                "targetPushbackMinutes": 15,
                "depth": 1,
            }
        }),
    )
    db.add(case_b)
    db.commit()

    # Step 1: Client B says slightly late (2:35 PM -> still 25m overlap >= 15m).
    # Pushback MUST be anchored to B_orig_start (14:30) + 15m = 14:45, NOT 14:35 + 15m = 14:50!
    step = {"n": 0}

    def _ai_handler(_kw):
        step["n"] += 1
        if step["n"] == 1:
            return json.dumps({
                "intent": "running_late",
                "eta_minutes_from_now": 20,
                "requested_start_iso": "2026-12-10T14:35:00+11:00",
                "summary_for_staff": "Sam says 2:35 PM.",
                "reply_to_client": "",
            })
        if step["n"] == 2:
            return "Hey Sam, any chance you could push back 15 mins to 2:45?"
        return json.dumps({
            "intent": "accept_pushback",
            "eta_minutes_from_now": None,
            "requested_start_iso": None,
            "summary_for_staff": "Sam agreed to 2:45 PM.",
            "reply_to_client": "Legend, thanks! Locked you in for 2:45.",
        })

    monkeypatch.setattr(main, "openai_client", _StubOpenAIClient(_ai_handler))

    res1 = handle_client_workflow_reply(db, thread_id=thr_b.id, body="Be there 2:35", received_at_utc=now_utc)
    assert res1["outcome"] == "ripple_pushback_requested"
    assert res1["proposedStartTime"].startswith("2026-12-10T14:45:00")  # Anchored to B_orig_start!
    assert res1["targetPushbackMinutes"] == 15

    # Step 2: Client B accepts pushback -> moved to 14:45-15:15 -> overlaps C (15:00-15:30) by 15m -> escalates to Tori!
    res2 = handle_client_workflow_reply(db, thread_id=thr_b.id, body="Yeah 2:45 is fine", received_at_utc=now_utc + timedelta(minutes=1))
    assert res2["outcome"] == "ripple_pushback_accepted"
    assert res2["ripple"]["triggered"] is False
    assert res2["ripple"]["reason"] == "max_depth_escalated"

    db.refresh(bk_b)
    assert bk_b.start_time == datetime(2026, 12, 10, 14, 45, 0)
    assert bk_b.end_time == datetime(2026, 12, 10, 15, 15, 0)
    # Client C was NEVER texted!
    assert all(s["phone"] != "+61433000333" for s in stub_sms.sent)
    assert any(ev[0] == "appointment_assistant_alert" for ev in published_events)
    db.close()


def test_smart_ripple_phase2b_decline_escalates_to_tori(upg_env, monkeypatch):
    TestingSession, _, stub_sms, published_events = upg_env
    now_hobart = datetime(2026, 12, 10, 14, 20, 0, tzinfo=TZ_HOBART)
    now_utc = now_hobart.astimezone(timezone.utc).replace(tzinfo=None)
    monkeypatch.setattr(main, "appointment_workflow_now_utc", lambda: now_utc, raising=False)

    db = TestingSession()
    bk_b, thr_b = _seed_booking(db, booking_id="bk-dec-b", start_hobart=datetime(2026, 12, 10, 14, 30, 0), duration_minutes=30, phone="+61422000222", summary="Sam - 30min")
    case_b = AppointmentWorkflowCase(
        id="case-dec-b",
        booking_id=bk_b.id,
        thread_id=thr_b.id,
        sms_account_key="primary",
        state="awaiting_client_reply",
        monitored_start_time=bk_b.start_time,
        followup_count=1,
        context_json=json.dumps({
            "ripple": {
                "phase": "pushback_pending",
                "sourceBookingId": "bk-dec-a",
                "origStartIso": "2026-12-10T14:30:00+11:00",
                "pushedStartIso": "2026-12-10T14:45:00+11:00",
                "targetPushbackMinutes": 15,
                "depth": 1,
            }
        }),
    )
    db.add(case_b)
    db.commit()

    monkeypatch.setattr(
        main,
        "openai_client",
        _StubOpenAIClient(lambda _kw: json.dumps({
            "intent": "decline_pushback",
            "eta_minutes_from_now": None,
            "requested_start_iso": None,
            "summary_for_staff": "Sam can't push back due to work.",
            "reply_to_client": "",
        })),
    )

    res = handle_client_workflow_reply(db, thread_id=thr_b.id, body="Sorry I can't push back, have to be back at work", received_at_utc=now_utc)
    assert res["outcome"] == "ripple_pushback_declined"
    db.refresh(case_b)
    assert case_b.state == "awaiting_user_decision"
    assert case_b.requires_user_attention is True
    assert len(stub_sms.sent) == 0
    assert any(ev[0] == "appointment_assistant_alert" for ev in published_events)
    db.close()


# ---------------------------------------------------------------------------
# 6. Client B already arrived -> escalates to Tori instead of texting Client B
# ---------------------------------------------------------------------------
def test_smart_ripple_skips_client_b_when_already_arrived(upg_env, monkeypatch):
    TestingSession, _, stub_sms, published_events = upg_env
    now_hobart = datetime(2026, 12, 10, 14, 6, 0, tzinfo=TZ_HOBART)
    now_utc = now_hobart.astimezone(timezone.utc).replace(tzinfo=None)
    monkeypatch.setattr(main, "appointment_workflow_now_utc", lambda: now_utc, raising=False)

    db = TestingSession()
    bk_a, thr_a = _seed_booking(db, booking_id="bk-arr-a", start_hobart=datetime(2026, 12, 10, 14, 0, 0), duration_minutes=30, phone="+61411000111", summary="Alex - 30min")
    bk_b, _ = _seed_booking(db, booking_id="bk-arr-b", start_hobart=datetime(2026, 12, 10, 14, 30, 0), duration_minutes=30, phone="+61422000222", summary="Sam - 30min")
    db.add(ArrivalSession(
        id="arr-sess-b",
        booking_id=bk_b.id,
        invite_token_hash="tok-arr-b",
        status="active",
        activated_at=now_utc - timedelta(minutes=2),
        created_at=now_utc - timedelta(minutes=20),
        expires_at=now_utc + timedelta(hours=2),
    ))
    db.add(AppointmentWorkflowCase(
        id="case-arr-a",
        booking_id=bk_a.id,
        thread_id=thr_a.id,
        sms_account_key="primary",
        state="awaiting_client_reply",
        monitored_start_time=bk_a.start_time,
        followup_count=1,
    ))
    db.commit()

    monkeypatch.setattr(
        main,
        "openai_client",
        _StubOpenAIClient(lambda _kw: json.dumps({
            "intent": "running_late",
            "eta_minutes_from_now": 24,
            "requested_start_iso": "2026-12-10T14:30:00+11:00",
            "summary_for_staff": "Alex ETA 2:30 PM.",
            "reply_to_client": "All good, moved you to 2:30.",
        })),
    )

    res = handle_client_workflow_reply(db, thread_id=thr_a.id, body="Be there 2:30", received_at_utc=now_utc)
    assert res["outcome"] == "auto_rescheduled"
    assert res["ripple"]["triggered"] is False
    assert "already arrived" in res["ripple"]["reason"].lower()
    # Client B was NOT texted!
    assert all(s["phone"] != "+61422000222" for s in stub_sms.sent)
    assert any(ev[0] == "appointment_assistant_alert" for ev in published_events)
    db.close()


# ---------------------------------------------------------------------------
# 7. Admin manual takeover pause (<=30 min blocks all 4 paths; >30 min resumes)
# ---------------------------------------------------------------------------
def test_admin_manual_takeover_pause_blocks_and_resumes_after_30_mins(upg_env, monkeypatch):
    TestingSession, _, stub_sms, _ = upg_env
    start_hobart = datetime(2026, 12, 10, 15, 0, 0)
    start_utc = hobart_naive_to_utc_naive(start_hobart)
    now_paused = start_utc + timedelta(minutes=10)
    monkeypatch.setattr(main, "appointment_workflow_now_utc", lambda: now_paused, raising=False)

    db = TestingSession()
    bk, thr = _seed_booking(db, booking_id="bk-adm-1", start_hobart=start_hobart, duration_minutes=30, phone="+61411222333", summary="Jordan - 30min")
    # Admin sent a manual reply 5 minutes ago
    db.add(Message(
        id=str(uuid.uuid4()),
        thread_id=thr.id,
        role="agent",
        text="Hey Jordan, just sorting your room now",
        provider_message_id="manual-reply:req-123",
        at=now_paused - timedelta(minutes=5),
    ))
    db.commit()

    paused, _ = is_admin_takeover_paused(db, thr.id, now_paused)
    assert paused is True

    # 7a. Tick skips outreach SMS while paused
    assert process_appointment_workflow_tick(now_utc=now_paused) == 0
    assert len(stub_sms.sent) == 0

    # 7b. Inbound client reply pauses workflow (no auto-SMS, no auto-reschedule)
    res_in = handle_client_workflow_reply(db, thread_id=thr.id, body="Running 10 mins late", received_at_utc=now_paused)
    assert res_in["outcome"] == "admin_takeover_paused"
    assert len(stub_sms.sent) == 0

    # 7c. Explicit Tori chat send_message AND explicit manual case action button succeed even while admin takeover pause is active
    chat_call_count = {"n": 0}
    def _chat_or_sms_reply(_kw):
        chat_call_count["n"] += 1
        if chat_call_count["n"] == 1:
            return json.dumps({
                "reply": "Sure, texting Jordan now.",
                "action": {"type": "send_message", "bookingId": bk.id, "messageIntent": "Check ETA"},
            })
        return "Hey Jordan, just checking in on your rough ETA?"

    monkeypatch.setattr(
        main,
        "openai_client",
        _StubOpenAIClient(_chat_or_sms_reply),
    )
    chat_res = handle_user_enquiry_message(db, message="Text Jordan", booking_id=bk.id, sender_role="user")
    assert len(stub_sms.sent) == 1
    assert stub_sms.sent[0]["phone"] == "+61411222333"
    assert "admin is currently messaging" not in chat_res["assistantMessage"]["text"].lower()

    # Explicit manual button click (execute_user_case_action) also executes immediately
    case_jordan = db.query(AppointmentWorkflowCase).filter_by(booking_id=bk.id).one()
    btn_res = execute_user_case_action(
        db,
        case_id=case_jordan.id,
        action="send_followup",
        note="Manual follow-up from button",
        actor_role="user",
    )
    assert btn_res["case"]["id"] == case_jordan.id
    assert len(stub_sms.sent) == 2
    assert stub_sms.sent[1]["phone"] == "+61411222333"

    # 7d. Ripple Phase 1 skips texting Client B if Admin is messaging Client B
    bk_a, thr_a = _seed_booking(db, booking_id="bk-adm-a", start_hobart=datetime(2026, 12, 10, 14, 30, 0), duration_minutes=30, phone="+61499000111", summary="Alex - 30min")
    db.add(AppointmentWorkflowCase(
        id="case-adm-a",
        booking_id=bk_a.id,
        thread_id=thr_a.id,
        sms_account_key="primary",
        state="awaiting_client_reply",
        monitored_start_time=bk_a.start_time,
        followup_count=1,
    ))
    db.commit()
    monkeypatch.setattr(
        main,
        "openai_client",
        _StubOpenAIClient(lambda _kw: json.dumps({
            "intent": "running_late",
            "eta_minutes_from_now": 20,
            "requested_start_iso": "2026-12-10T15:00:00+11:00",
            "summary_for_staff": "Alex ETA 3:00 PM.",
            "reply_to_client": "All good, moved you to 3pm.",
        })),
    )
    sent_before_rip = len(stub_sms.sent)
    res_rip = handle_client_workflow_reply(db, thread_id=thr_a.id, body="Be there 3pm", received_at_utc=now_paused)
    assert res_rip["ripple"]["triggered"] is False
    assert "admin" in res_rip["ripple"]["reason"].lower()
    assert all(s["phone"] != "+61411222333" for s in stub_sms.sent[sent_before_rip:])

    # 7e. After 31 minutes, pause expires and resumes normally
    now_resumed = now_paused + timedelta(minutes=26)  # 31 mins after manual reply
    paused_after, _ = is_admin_takeover_paused(db, thr.id, now_resumed)
    assert paused_after is False
    db.close()


# ---------------------------------------------------------------------------
# 8. Tori chat actions: reschedule_booking, cancel_booking, send_message + ArrivalSession
# ---------------------------------------------------------------------------
def test_tori_chat_reschedule_cancel_and_arrival_session_mirror(upg_env, monkeypatch):
    TestingSession, _, stub_sms, published_events = upg_env
    now_hobart = datetime(2026, 12, 10, 14, 0, 0, tzinfo=TZ_HOBART)
    now_utc = now_hobart.astimezone(timezone.utc).replace(tzinfo=None)
    monkeypatch.setattr(main, "appointment_workflow_now_utc", lambda: now_utc, raising=False)

    db = TestingSession()
    bk1, _ = _seed_booking(db, booking_id="bk-chat-1", start_hobart=datetime(2026, 12, 10, 15, 0, 0), duration_minutes=30, phone="+61411111111", summary="Ben - 30min")
    bk2, _ = _seed_booking(db, booking_id="bk-chat-2", start_hobart=datetime(2026, 12, 10, 16, 0, 0), duration_minutes=30, phone="+61422222222", summary="Dan - 30min")
    active_sess = ArrivalSession(
        id="arr-chat-1",
        booking_id=bk1.id,
        invite_token_hash="tok-chat-1",
        status="active",
        activated_at=now_utc - timedelta(minutes=1),
        created_at=now_utc - timedelta(minutes=10),
        expires_at=now_utc + timedelta(hours=2),
    )
    db.add(active_sess)
    db.commit()

    # 8a. send_message with active ArrivalSession -> sends SMS AND writes ArrivalChatMessage (no nonexistent SSE)
    step = {"n": 0}

    def _ai_send(_kw):
        step["n"] += 1
        if step["n"] == 1:
            return json.dumps({
                "reply": "Sent that to Ben.",
                "action": {"type": "send_message", "bookingId": bk1.id, "messageIntent": "Give me 5 mins"},
            })
        return "Just give me 5 mins babe, nearly ready for you."

    monkeypatch.setattr(main, "openai_client", _StubOpenAIClient(_ai_send))
    res_msg = handle_user_enquiry_message(db, message="Tell Ben give me 5 mins", sender_role="user")
    assert res_msg["assistantMessage"]["metadata"]["executedAction"] == "send_message"
    assert len(stub_sms.sent) == 1
    assert stub_sms.sent[0]["phone"] == "+61411111111"
    chat_rows = db.query(ArrivalChatMessage).filter_by(session_id=active_sess.id, sender="provider").all()
    assert len(chat_rows) == 1
    assert "5 mins" in chat_rows[0].text
    assert not any(ev[0] == "arrival_chat_message" for ev in published_events)

    # 8b. reschedule_booking to a different day (tomorrow 9 PM)
    step["n"] = 0

    def _ai_resched(_kw):
        step["n"] += 1
        if step["n"] == 1:
            return json.dumps({
                "reply": "Moved Ben to tomorrow at 9:00 PM.",
                "action": {
                    "type": "reschedule_booking",
                    "bookingId": bk1.id,
                    "newStartIso": "2026-12-11T21:00:00+11:00",
                    "notifyClient": True,
                },
            })
        return "All sorted, moved you to tomorrow at 9pm."

    monkeypatch.setattr(main, "openai_client", _StubOpenAIClient(_ai_resched))
    res_rs = handle_user_enquiry_message(db, message="Move Ben to tomorrow 9pm and let him know", sender_role="user")
    assert res_rs["assistantMessage"]["metadata"]["executedAction"] == "reschedule_booking"
    db.refresh(bk1)
    assert bk1.start_time == datetime(2026, 12, 11, 21, 0, 0)
    assert len(stub_sms.sent) == 2

    # 8c. cancel_booking with notifyClient=True
    step["n"] = 0

    def _ai_cancel(_kw):
        step["n"] += 1
        if step["n"] == 1:
            return json.dumps({
                "reply": "Cancelled Dan's 4:00 PM booking.",
                "action": {"type": "cancel_booking", "bookingId": bk2.id, "notifyClient": True},
            })
        return "Hey Dan, sorry I've had to cancel our 4pm today."

    monkeypatch.setattr(main, "openai_client", _StubOpenAIClient(_ai_cancel))
    res_can = handle_user_enquiry_message(db, message="Cancel Dan and let him know", sender_role="user")
    assert res_can["assistantMessage"]["metadata"]["executedAction"] == "cancel_booking"
    db.refresh(bk2)
    assert bk2.status == "cancelled"
    assert len(stub_sms.sent) == 3
    db.close()


# ---------------------------------------------------------------------------
# 9. Strict voice-only persona extraction
# ---------------------------------------------------------------------------
def test_strict_voice_only_persona_extraction():
    prompt = _build_tori_sms_system_prompt("Ask the client for their rough ETA.")
    assert TORI_FIRST_PERSON_SMS_PERSONA in prompt
    assert "How you text:" in prompt
    assert "Conversation and business rules:" not in prompt
    assert "line_information_url" not in prompt
    assert "bio page" not in prompt.lower()
    assert "5-turn" not in prompt.lower()
    # Zero {template} placeholders remain
    assert re.search(r"\{[^{}]*\}", prompt) is None


# ---------------------------------------------------------------------------
# 10. 1-Hour Reminder ETA Awareness & 30-Minute ETA Request Cooldown
# ---------------------------------------------------------------------------
def test_one_hour_reminder_eta_awareness_and_30min_cooldown(upg_env, monkeypatch):
    TestingSession, _, stub_sms, _ = upg_env
    now_hobart = datetime(2026, 12, 10, 15, 20, 0, tzinfo=TZ_HOBART)
    now_utc = now_hobart.astimezone(timezone.utc).replace(tzinfo=None)
    monkeypatch.setattr(main, "appointment_workflow_now_utc", lambda: now_utc, raising=False)

    db = TestingSession()
    bk, thr = _seed_booking(
        db,
        booking_id="bk-rem-1",
        start_hobart=datetime(2026, 12, 10, 16, 0, 0),
        duration_minutes=30,
        phone="+61455000999",
        summary="Jake - 30min",
    )
    # 1-hour reminder sent 20 minutes ago with NO reply yet
    reminder_at = now_utc - timedelta(minutes=20)
    db.add(Message(
        id=str(uuid.uuid4()),
        thread_id=thr.id,
        role="agent",
        text="How are you traveling time wise for your 4:00 PM booking with me today",
        provider_message_id="booking-reminder:bk-rem-1",
        at=reminder_at,
    ))
    db.commit()

    captured_payloads = []

    def _ai_try_followup(kw):
        captured_payloads.append(json.loads(kw["input"][1]["content"]))
        return json.dumps({
            "reply": "Trying to follow up with Jake.",
            "action": {"type": "send_followup", "bookingId": bk.id},
        })

    monkeypatch.setattr(main, "openai_client", _StubOpenAIClient(_ai_try_followup))

    # 10a. At 20 mins elapsed with no reply -> etaCooldownActive=True, etaReminderReplied=False, send_followup blocked!
    res_blocked = handle_user_enquiry_message(db, message="How far away is Jake?", sender_role="user")
    snap = next(b for b in captured_payloads[-1]["bookings"] if b["bookingId"] == bk.id)
    assert snap["etaCooldownActive"] is True
    assert snap["etaReminderReplied"] is False
    assert snap["lastClientReplyAfterEtaRequest"] is None
    assert snap["minutesSinceLastEtaRequest"] == 20
    assert len(stub_sms.sent) == 0
    assert res_blocked["assistantMessage"]["metadata"]["actionBlocked"] == "eta_cooldown_active"

    # 10b. Client replies to the 1-hour reminder -> snapshot surfaces reply
    db.add(Message(
        id=str(uuid.uuid4()),
        thread_id=thr.id,
        role="customer",
        text="On my way, 15 mins",
        at=now_utc - timedelta(minutes=5),
    ))
    db.commit()

    monkeypatch.setattr(
        main,
        "openai_client",
        _StubOpenAIClient(lambda kw: (
            captured_payloads.append(json.loads(kw["input"][1]["content"])) or
            json.dumps({"reply": "Jake replied 'On my way, 15 mins'.", "action": None})
        )),
    )
    handle_user_enquiry_message(db, message="Any word from Jake?", sender_role="user")
    snap2 = next(b for b in captured_payloads[-1]["bookings"] if b["bookingId"] == bk.id)
    assert snap2["etaReminderReplied"] is True
    assert snap2["lastClientReplyAfterEtaRequest"] == "On my way, 15 mins"

    # 10c. After 31 minutes with no reply (new booking) -> etaCooldownActive=False and send_followup allowed
    bk2, thr2 = _seed_booking(
        db,
        booking_id="bk-rem-2",
        start_hobart=datetime(2026, 12, 10, 15, 50, 0),
        duration_minutes=30,
        phone="+61455000888",
        summary="Mark - 30min",
    )
    db.add(Message(
        id=str(uuid.uuid4()),
        thread_id=thr2.id,
        role="agent",
        text="How are you traveling time wise for your 3:50 PM booking with me today",
        provider_message_id="booking-reminder:bk-rem-2",
        at=now_utc - timedelta(minutes=31),
    ))
    db.commit()

    call_idx = {"n": 0}

    def _ai_allow(kw):
        call_idx["n"] += 1
        if call_idx["n"] == 1:
            captured_payloads.append(json.loads(kw["input"][1]["content"]))
            return json.dumps({
                "reply": "Reaching out to Mark now.",
                "action": {"type": "send_followup", "bookingId": bk2.id},
            })
        return "Hey Mark, still good for 3:50?"

    monkeypatch.setattr(main, "openai_client", _StubOpenAIClient(_ai_allow))
    res_ok = handle_user_enquiry_message(db, message="Message Mark", sender_role="user")
    snap3 = next(b for b in captured_payloads[-1]["bookings"] if b["bookingId"] == bk2.id)
    assert snap3["etaCooldownActive"] is False
    assert snap3["minutesSinceLastEtaRequest"] == 31
    assert res_ok["assistantMessage"]["metadata"]["executedAction"] == "send_followup"
    assert len(stub_sms.sent) == 1
    assert stub_sms.sent[0]["phone"] == "+61455000888"
    db.close()


# ---------------------------------------------------------------------------
# 11. Assistant cancel_booking: delete_booking_event, GCal 404 tolerance,
#     ArrivalSession cleanup, prompt guidance, and cancellation SMS
# ---------------------------------------------------------------------------
def test_cancel_booking_uses_delete_booking_event_tolerates_404_closes_arrival_session_and_notifies(
    upg_env, monkeypatch
):
    TestingSession, _, stub_sms, _ = upg_env
    now_hobart = datetime(2026, 12, 10, 14, 0, 0, tzinfo=TZ_HOBART)
    now_utc = now_hobart.astimezone(timezone.utc).replace(tzinfo=None)
    monkeypatch.setattr(main, "appointment_workflow_now_utc", lambda: now_utc, raising=False)

    db = TestingSession()
    bk, thr = _seed_booking(
        db,
        booking_id="bk-cancel-gcal-404",
        start_hobart=datetime(2026, 12, 10, 15, 0, 0),
        duration_minutes=60,
        phone="+61466111222",
        summary="Liam - 1hr",
    )
    arr_session = ArrivalSession(
        id="sess-cancel-gcal-404",
        booking_id=bk.id,
        thread_id=thr.id,
        sms_account_key="primary",
        invite_token_hash="hash-cancel-gcal-404",
        status="active",
        expires_at=now_utc + timedelta(hours=6),
        activated_at=now_utc - timedelta(minutes=5),
        next_alert_at=now_utc + timedelta(minutes=2),
        followup_alert_active=True,
        booking_end_alarm_active=True,
        created_at=now_utc - timedelta(minutes=10),
        last_activity_at=now_utc - timedelta(minutes=5),
    )
    db.add(arr_session)
    db.commit()

    delete_calls = []
    cache_invalidated = []
    published_events = []

    class _FakeGCal404(Exception):
        resp = SimpleNamespace(status=404)

    class _StubCalendarService:
        service = object()

        def delete_booking_event(self, event_id: str):
            delete_calls.append(event_id)
            raise _FakeGCal404("Already deleted in Google Calendar")

        def invalidate_bookings_cache(self):
            cache_invalidated.append(True)

    monkeypatch.setattr(main, "calendar_service", _StubCalendarService())
    monkeypatch.setattr(
        main,
        "publish_user_event",
        lambda event_type, payload=None: published_events.append((event_type, payload)),
    )

    captured_system_prompts = []
    call_idx = {"n": 0}

    def _ai_cancel_flow(kw):
        call_idx["n"] += 1
        if call_idx["n"] == 1:
            captured_system_prompts.append(kw["input"][0]["content"])
            return json.dumps({
                "reply": "I've cancelled Liam's 3pm booking and let him know.",
                "action": {
                    "type": "cancel_booking",
                    "bookingId": bk.id,
                    "notifyClient": True,
                    "note": "Something's come up and I'll get back to him when I'm able to see him.",
                },
            })
        return "Hey Liam, so sorry — something's come up so I have to cancel our 3pm. I'll get back to you when I'm free to see you!"

    monkeypatch.setattr(main, "openai_client", _StubOpenAIClient(_ai_cancel_flow))

    res = handle_user_enquiry_message(
        db,
        message="Cancel Liam and notify him that something's come up and I'll get back to him when I'm able to see him",
        sender_role="user",
    )

    # Prompt explicitly guides cancel_booking + notifyClient=true when calling off an appointment
    assert len(captured_system_prompts) == 1
    sys_prompt = captured_system_prompts[0]
    assert 'cancel_booking' in sys_prompt
    assert '"notifyClient": true' in sys_prompt
    assert "something's come up" in sys_prompt
    assert "cancel and let them know" in sys_prompt
    assert "NEVER emit `send_message` alone" in sys_prompt

    # delete_booking_event was called, 404 tolerated, cache invalidated, calendar_refresh published
    assert delete_calls == [bk.id]
    assert cache_invalidated == [True]
    assert any(ev == "calendar_refresh" and (p or {}).get("bookingId") == bk.id for ev, p in published_events)

    # Booking marked cancelled and ArrivalSession cleanly closed
    db.refresh(bk)
    db.refresh(arr_session)
    assert bk.status == "cancelled"
    assert arr_session.status == "closed"
    assert arr_session.closed_at == now_utc
    assert arr_session.next_alert_at is None
    assert arr_session.followup_alert_active is False
    assert arr_session.booking_end_alarm_active is False

    # Cancellation SMS sent
    assert res["assistantMessage"]["metadata"]["executedAction"] == "cancel_booking"
    assert len(stub_sms.sent) == 1
    assert stub_sms.sent[0]["phone"] == "+61466111222"
    assert "cancel" in stub_sms.sent[0]["text"].lower() or "something's come up" in stub_sms.sent[0]["text"].lower()
    db.close()


# ---------------------------------------------------------------------------
# 13. Relative lateness ("Running 20 mins late myself") before booking start
# ---------------------------------------------------------------------------
def test_relative_lateness_before_booking_start_anchors_to_booking_time_not_now(upg_env, monkeypatch):
    """Client B booked for 2:30 PM replying 'Running 20 mins late myself' at 2:02 PM
    MUST resolve to 2:50 PM (booking.start + 20m), never 2:22 PM (now + 20m), even if
    the classifier returns eta_minutes_from_now=20 without requested_start_iso OR
    erroneously computes requested_start_iso = now + 20m (14:22)."""
    TestingSession, _, stub_sms, _ = upg_env
    now_hobart = datetime(2026, 12, 10, 14, 2, 0, tzinfo=TZ_HOBART)
    now_utc = now_hobart.astimezone(timezone.utc).replace(tzinfo=None)
    monkeypatch.setattr(main, "appointment_workflow_now_utc", lambda: now_utc, raising=False)

    scenarios = [
        (
            "eta_only",
            {
                "intent": "running_late",
                "eta_minutes_from_now": 20,
                "requested_start_iso": None,
                "summary_for_staff": "Sam running 20 mins late.",
                "reply_to_client": "Too easy, moved you to 2:50.",
            },
            False,
        ),
        (
            "bad_iso_with_eta",
            {
                "intent": "running_late",
                "eta_minutes_from_now": 20,
                "requested_start_iso": "2026-12-10T14:22:00+11:00",
                "summary_for_staff": "Sam running 20 mins late.",
                "reply_to_client": "Too easy, moved you to 2:22.",
            },
            True,
        ),
        (
            "bad_iso_no_eta",
            {
                "intent": "running_late",
                "eta_minutes_from_now": None,
                "requested_start_iso": "2026-12-10T14:22:00+11:00",
                "summary_for_staff": "Sam running 20 mins late.",
                "reply_to_client": "Too easy, moved you to 2:22.",
            },
            True,
        ),
    ]

    for idx, (tag, classifier_payload, expects_regen_sms) in enumerate(scenarios):
        stub_sms.sent.clear()
        db = TestingSession()
        # Client A moved to 14:25-14:55 (overlaps Client B 14:30-15:00 by 25m -> targetPushback = 10m -> 14:40)
        bk_a, _ = _seed_booking(
            db,
            booking_id=f"bk-rel-a-{idx}",
            start_hobart=datetime(2026, 12, 10, 14, 25, 0),
            duration_minutes=30,
            phone=f"+6141100{idx}111",
            summary="Alex - 30min",
        )
        bk_b, thr_b = _seed_booking(
            db,
            booking_id=f"bk-rel-b-{idx}",
            start_hobart=datetime(2026, 12, 10, 14, 30, 0),
            duration_minutes=30,
            phone=f"+6142200{idx}222",
            summary="Sam - 30min",
        )
        case_b = AppointmentWorkflowCase(
            id=f"case-rel-b-{idx}",
            booking_id=bk_b.id,
            thread_id=thr_b.id,
            sms_account_key="primary",
            state="awaiting_client_reply",
            monitored_start_time=bk_b.start_time,
            followup_count=1,
            context_json=json.dumps({
                "ripple": {
                    "phase": "eta_check",
                    "sourceBookingId": bk_a.id,
                    "origStartIso": "2026-12-10T14:30:00+11:00",
                    "origOverlapMinutes": 25,
                    "targetPushbackMinutes": 10,
                    "depth": 1,
                }
            }),
        )
        db.add(case_b)
        db.commit()

        captured_prompts = []
        call_num = {"n": 0}

        def _ai_handler(kw, _payload=classifier_payload):
            call_num["n"] += 1
            captured_prompts.append(kw["input"][0]["content"])
            if call_num["n"] == 1:
                return json.dumps(_payload)
            return "Too easy, I've moved you to 2:50 PM!"

        monkeypatch.setattr(main, "openai_client", _StubOpenAIClient(_ai_handler))

        res = handle_client_workflow_reply(
            db,
            thread_id=thr_b.id,
            body="Running 20 mins late myself",
            received_at_utc=now_utc,
        )

        # Classifier prompt explicitly distinguishes relative lateness from travel ETA
        assert "running X minutes late" in captured_prompts[0]
        assert "14:50" in captured_prompts[0]
        assert "X minutes away" in captured_prompts[0]

        assert res["outcome"] == "ripple_auto_moved_eta", f"{tag}: got {res}"
        db.refresh(bk_b)
        assert bk_b.start_time == datetime(2026, 12, 10, 14, 50, 0), f"{tag}: got {bk_b.start_time}"
        assert bk_b.end_time == datetime(2026, 12, 10, 15, 20, 0), f"{tag}: got {bk_b.end_time}"
        assert len(stub_sms.sent) == 1
        assert "2:22" not in stub_sms.sent[0]["text"], f"{tag}: stale 2:22 leaked into SMS"
        assert "2:50" in stub_sms.sent[0]["text"], f"{tag}: expected 2:50 in SMS, got {stub_sms.sent[0]['text']}"
        if expects_regen_sms:
            assert call_num["n"] == 2
        db.close()
