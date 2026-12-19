"""Focused tests for persistent Scheduled Assistant Tasks.

Covers:
1. Staff chats "Cancel Davo's booking in 25 minutes" -> emits schedule_task (delayMinutes=25),
   persists ScheduledAssistantTask(status="pending") without cancelling immediately.
2. Before due time, process_due_scheduled_assistant_tasks does nothing; once 25 minutes pass,
   it cancels the booking (booking.status == "cancelled", calls delete_booking_event), sends
   cancellation SMS, marks task executed, and posts quiet chat confirmation (even when
   appointmentWorkflowEnabled is False).
3. Conditional onlyIfNotArrived=True: if client arrives before due time, task is marked skipped
   and booking stays intact.
4. Staff chats "Cancel that scheduled task" -> emits cancel_scheduled_task, marks task cancelled,
   and due tick does not execute it.
5. Calendar failure during due execution fails closed (status="failed", warning alert posted,
   booking stays uncancelled).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.core.database as core_db
import backend.main as main
from backend.core.database import Base, get_db
from backend.models.domain import (
    AppointmentAssistantMessage,
    AppointmentAuditLog,
    ArrivalSession,
    CalendarEvent,
    ScheduledAssistantTask,
    Thread,
)
from backend.services.appointment_workflow_service import (
    handle_user_enquiry_message,
    process_appointment_workflow_tick,
    process_due_scheduled_assistant_tasks,
)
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


class _StubCalendarService:
    def __init__(self, *, fail_delete: bool = False):
        self.service = object()  # truthy so delete_booking_event is invoked
        self.fail_delete = fail_delete
        self.deleted_ids = []
        self.invalidated = 0

    def delete_booking_event(self, booking_id: str):
        if self.fail_delete:
            raise RuntimeError("Google Calendar 503 Backend Error")
        self.deleted_ids.append(booking_id)

    def invalidate_bookings_cache(self):
        self.invalidated += 1


@pytest.fixture
def sched_env(monkeypatch, tmp_path):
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
    monkeypatch.setattr(main, "AUTH_USERNAME", "admin")
    monkeypatch.setattr(main, "AUTH_PASSWORD", "test-admin-secret-pw")

    save_user_app_config({
        "userEnabled": True,
        "userUsername": "tori",
        "userPassword": "tori-password-123",
        "userAssistantAiEnabled": True,
        "appointmentWorkflowEnabled": False,  # Verify scheduled tasks run even when autonomous workflow is OFF
        "appointmentGraceMinutes": 5,
        "appointmentFollowupIntervalMinutes": 10,
        "appointmentMaxFollowups": 2,
        "appointmentNoShowThresholdMinutes": 25,
    })

    stub_sms = _StubMobileMessage()
    monkeypatch.setattr(main.mobilemessage_service, "send_sms", stub_sms.send_sms)
    monkeypatch.setattr(main.mobilemessage_service, "delivery_error", stub_sms.delivery_error)
    monkeypatch.setattr(main.mobilemessage_service, "apply_gateway_dispatch_metadata", stub_sms.apply_gateway_dispatch_metadata)

    stub_cal = _StubCalendarService()
    monkeypatch.setattr(main, "calendar_service", stub_cal)

    published_events = []
    monkeypatch.setattr(
        main,
        "publish_user_event",
        lambda event_type, payload, alert_id=None: published_events.append((event_type, payload, alert_id)) or len(published_events),
    )

    yield TestingSession, stub_sms, stub_cal, published_events
    main.app.dependency_overrides.clear()


def _seed_booking(
    db,
    *,
    booking_id: str,
    start_hobart: datetime,
    duration_minutes: int = 30,
    phone: str = "+61412345678",
    summary: str = "Davo - 30min",
):
    thread = Thread(
        id=f"thr-{booking_id}",
        customer_phone=phone,
        sms_account_key="primary",
        state="auto-reply",
        sla_due_at=datetime.utcnow() + timedelta(hours=1),
        auto_reply_enabled=True,
    )
    db.add(thread)
    booking = CalendarEvent(
        id=booking_id,
        summary=summary,
        customer_phone=phone,
        sms_account_key="primary",
        thread_id=thread.id,
        start_time=start_hobart,
        end_time=start_hobart + timedelta(minutes=duration_minutes),
        status="scheduled",
        buffer_minutes=15,
    )
    db.add(booking)
    db.commit()
    return booking, thread


def test_schedule_cancel_in_25_minutes_and_execute_when_due(sched_env, monkeypatch):
    """Tests 1 & 2: scheduling a delayed cancel does not cancel immediately; executes when due."""
    TestingSession, stub_sms, stub_cal, published_events = sched_env
    now_utc = datetime.utcnow().replace(microsecond=0)
    now_hobart = now_utc.replace(tzinfo=timezone.utc).astimezone(TZ_HOBART).replace(tzinfo=None)

    db = TestingSession()
    try:
        booking, _ = _seed_booking(
            db,
            booking_id="bk-davo-1",
            start_hobart=now_hobart + timedelta(minutes=10),
            summary="Davo - 30min",
        )

        def ai_handler(kwargs):
            # Enquiry call expects JSON; post-commit cancellation SMS expects plain text
            system_text = kwargs["input"][0]["content"]
            if "RESPONSE FORMAT (STRICT JSON ONLY" in system_text:
                return json.dumps({
                    "reply": "Sure, I've scheduled Davo's booking to be cancelled in 25 minutes.",
                    "action": {
                        "type": "schedule_task",
                        "bookingId": "bk-davo-1",
                        "scheduledAction": "cancel_booking",
                        "delayMinutes": 25,
                        "onlyIfNotArrived": False,
                        "notifyClient": True,
                        "note": "Running too late - call 0412 345 678 if needed",
                    },
                })
            return "Hey Davo, sorry I've had to cancel our booking today. Let me know when you'd like to rebook!"

        monkeypatch.setattr(main, "openai_client", _StubOpenAIClient(ai_handler))

        res = handle_user_enquiry_message(
            db,
            message="Cancel Davo's booking in 25 minutes",
            sender_role="user",
        )

        # Booking must NOT be cancelled immediately
        db.refresh(booking)
        assert booking.status == "scheduled"
        assert stub_cal.deleted_ids == []
        assert stub_sms.sent == []

        # ScheduledAssistantTask must be persisted as pending with phone scrubbed
        tasks = db.query(ScheduledAssistantTask).all()
        assert len(tasks) == 1
        task = tasks[0]
        assert task.booking_id == "bk-davo-1"
        assert task.action_type == "cancel_booking"
        assert task.status == "pending"
        assert task.only_if_not_arrived is False
        assert task.notify_client is True
        assert "0412 345 678" not in (task.note or "")
        assert "Scheduled:" in res["assistantMessage"]["text"]

        # Audit log recorded
        audit = (
            db.query(AppointmentAuditLog)
            .filter(AppointmentAuditLog.event_type == "scheduled_task_created")
            .first()
        )
        assert audit is not None

        # Before due time (+10 min): tick does nothing
        before_due = task.run_at_utc - timedelta(minutes=5)
        assert process_due_scheduled_assistant_tasks(db, now_utc=before_due) == 0
        db.refresh(task)
        db.refresh(booking)
        assert task.status == "pending"
        assert booking.status == "scheduled"

        # Once due time passes (+25 min): process_appointment_workflow_tick executes it
        # even though appointmentWorkflowEnabled is False!
        at_due = task.run_at_utc + timedelta(seconds=5)
        processed = process_appointment_workflow_tick(now_utc=at_due)
        assert processed == 1

        db.expire_all()
        task = db.query(ScheduledAssistantTask).filter(ScheduledAssistantTask.id == task.id).first()
        booking = db.query(CalendarEvent).filter(CalendarEvent.id == "bk-davo-1").first()
        assert booking.status == "cancelled"
        assert stub_cal.deleted_ids == ["bk-davo-1"]
        assert len(stub_sms.sent) == 1
        assert stub_sms.sent[0]["phone"] == "+61412345678"
        assert task.status == "executed"
        assert task.executed_at is not None

        # Quiet confirmation posted in chat (requires_alert=False)
        confirm_msgs = (
            db.query(AppointmentAssistantMessage)
            .filter(AppointmentAssistantMessage.booking_id == "bk-davo-1")
            .order_by(AppointmentAssistantMessage.created_at.desc())
            .all()
        )
        assert any(
            "Completed scheduled task: cancelled" in m.text and m.requires_alert is False
            for m in confirm_msgs
        )
    finally:
        db.close()


def test_conditional_only_if_not_arrived_skips_when_client_arrives(sched_env, monkeypatch):
    """Test 3: onlyIfNotArrived=True skips task and keeps booking intact when client arrives."""
    TestingSession, stub_sms, stub_cal, _ = sched_env
    now_utc = datetime.utcnow().replace(microsecond=0)
    now_hobart = now_utc.replace(tzinfo=timezone.utc).astimezone(TZ_HOBART).replace(tzinfo=None)

    db = TestingSession()
    try:
        booking, thread = _seed_booking(
            db,
            booking_id="bk-michael-1",
            start_hobart=now_hobart + timedelta(minutes=5),
            summary="Michael - 60min",
            phone="+61499888777",
        )
        task = ScheduledAssistantTask(
            id="task-michael-1",
            booking_id=booking.id,
            action_type="cancel_booking",
            run_at_utc=now_utc + timedelta(minutes=20),
            only_if_not_arrived=True,
            notify_client=True,
            note="No show after 20 minutes",
            requested_by_role="user",
            status="pending",
            created_at=now_utc,
        )
        db.add(task)

        # Client checks in via ArrivalSession before due time
        arrival = ArrivalSession(
            id="arr-michael-1",
            booking_id=booking.id,
            thread_id=thread.id,
            sms_account_key="primary",
            invite_token_hash="hash-michael-1",
            status="activated",
            expires_at=now_utc + timedelta(hours=2),
            activated_at=now_utc + timedelta(minutes=10),
        )
        db.add(arrival)
        db.commit()

        processed = process_due_scheduled_assistant_tasks(db, now_utc=now_utc + timedelta(minutes=21))
        assert processed == 1

        db.refresh(task)
        db.refresh(booking)
        assert task.status == "skipped"
        assert "already arrived" in (task.result_summary or "").lower()
        assert booking.status == "scheduled"
        assert stub_cal.deleted_ids == []
        assert stub_sms.sent == []

        # Quiet FYI posted in chat
        fyi_msgs = (
            db.query(AppointmentAssistantMessage)
            .filter(AppointmentAssistantMessage.booking_id == booking.id)
            .all()
        )
        assert any("already arrived" in m.text.lower() and m.requires_alert is False for m in fyi_msgs)
    finally:
        db.close()


def test_cancel_scheduled_task_via_chat_prevents_execution(sched_env, monkeypatch):
    """Test 4: staff chats 'Cancel that scheduled task' -> marks task cancelled and due tick skips it."""
    TestingSession, stub_sms, stub_cal, _ = sched_env
    now_utc = datetime.utcnow().replace(microsecond=0)
    now_hobart = now_utc.replace(tzinfo=timezone.utc).astimezone(TZ_HOBART).replace(tzinfo=None)

    db = TestingSession()
    try:
        booking, _ = _seed_booking(
            db,
            booking_id="bk-chris-1",
            start_hobart=now_hobart + timedelta(hours=1),
            summary="Chris - 30min",
            phone="+61411222333",
        )
        task = ScheduledAssistantTask(
            id="task-chris-1",
            booking_id=booking.id,
            action_type="cancel_booking",
            run_at_utc=now_utc + timedelta(minutes=30),
            only_if_not_arrived=False,
            notify_client=True,
            note="Cancel Chris",
            requested_by_role="user",
            status="pending",
            created_at=now_utc,
        )
        db.add(task)
        db.commit()

        captured_payloads = []

        def ai_handler(kwargs):
            captured_payloads.append(json.loads(kwargs["input"][1]["content"]))
            return json.dumps({
                "reply": "Done, I've cancelled that scheduled task for Chris.",
                "action": {
                    "type": "cancel_scheduled_task",
                    "taskId": "task-chris-1",
                },
            })

        monkeypatch.setattr(main, "openai_client", _StubOpenAIClient(ai_handler))

        handle_user_enquiry_message(
            db,
            message="Cancel that scheduled task",
            sender_role="user",
        )

        # Verify pendingScheduledTasks was passed to the Assistant
        assert len(captured_payloads) == 1
        pending = captured_payloads[0]["pendingScheduledTasks"]
        assert len(pending) == 1
        assert pending[0]["taskId"] == "task-chris-1"
        assert pending[0]["bookingId"] == "bk-chris-1"
        assert pending[0]["actionType"] == "cancel_booking"

        db.refresh(task)
        assert task.status == "cancelled"
        assert task.result_summary == "Cancelled by staff"
        assert task.executed_at is not None

        # Due tick must not execute the cancelled task
        processed = process_due_scheduled_assistant_tasks(db, now_utc=now_utc + timedelta(minutes=35))
        assert processed == 0
        db.refresh(booking)
        assert booking.status == "scheduled"
        assert stub_cal.deleted_ids == []
        assert stub_sms.sent == []
    finally:
        db.close()


def test_calendar_failure_during_due_execution_fails_closed(sched_env, monkeypatch):
    """Test 5: Calendar failure marks task failed, posts warning alert, and leaves booking uncancelled."""
    TestingSession, stub_sms, stub_cal, published_events = sched_env
    stub_cal.fail_delete = True

    now_utc = datetime.utcnow().replace(microsecond=0)
    now_hobart = now_utc.replace(tzinfo=timezone.utc).astimezone(TZ_HOBART).replace(tzinfo=None)

    db = TestingSession()
    try:
        booking, _ = _seed_booking(
            db,
            booking_id="bk-fail-1",
            start_hobart=now_hobart + timedelta(minutes=15),
            summary="Sam - 45min",
            phone="+61455666777",
        )
        task = ScheduledAssistantTask(
            id="task-fail-1",
            booking_id=booking.id,
            action_type="cancel_booking",
            run_at_utc=now_utc + timedelta(minutes=5),
            only_if_not_arrived=False,
            notify_client=True,
            note="Cancel Sam",
            requested_by_role="user",
            status="pending",
            created_at=now_utc,
        )
        db.add(task)
        db.commit()

        processed = process_due_scheduled_assistant_tasks(db, now_utc=now_utc + timedelta(minutes=6))
        assert processed == 1

        db.expire_all()
        task = db.query(ScheduledAssistantTask).filter(ScheduledAssistantTask.id == "task-fail-1").first()
        booking = db.query(CalendarEvent).filter(CalendarEvent.id == "bk-fail-1").first()

        # Fails closed: task is failed, booking remains scheduled, no SMS sent
        assert task.status == "failed"
        assert task.executed_at is not None
        assert "calendar" in (task.result_summary or "").lower()
        assert booking.status == "scheduled"
        assert stub_sms.sent == []

        # Warning alert posted in chat and SSE alert emitted
        alert_msgs = (
            db.query(AppointmentAssistantMessage)
            .filter(
                AppointmentAssistantMessage.booking_id == "bk-fail-1",
                AppointmentAssistantMessage.requires_alert.is_(True),
            )
            .all()
        )
        assert len(alert_msgs) == 1
        meta = json.loads(alert_msgs[0].metadata_json or "{}")
        assert meta.get("severity") == "warning"
        assert any(ev[0] == "appointment_assistant_alert" for ev in published_events)

        # Audit log recorded
        audit = (
            db.query(AppointmentAuditLog)
            .filter(
                AppointmentAuditLog.booking_id == "bk-fail-1",
                AppointmentAuditLog.event_type == "scheduled_task_failed",
            )
            .first()
        )
        assert audit is not None
    finally:
        db.close()
