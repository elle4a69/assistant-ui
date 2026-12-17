"""1-Click Full Assistant Simulation Runner.

Executes the real `appointment_workflow_service` engine + real OpenAI API
across all 6 core operational scenarios inside a completely isolated in-memory
SQLite sandbox:
  - ZERO real SMS sent (captured by SandboxSmsRecorder)
  - ZERO real Google Calendar calls (captured by SandboxCalendarRecorder)
  - ZERO production DB writes (fresh sqlite:///:memory: engine per run)
  - ZERO user SSE events emitted to real phones (captured by SandboxEventRecorder)
  - Fail-closed HTTP 503 if `openai_client` is unconfigured (zero fake LLM prose)
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import threading
import time
import uuid
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

try:
    from backend.core.clients import openai_client as _default_openai_client
    from backend.core.database import Base
    from backend.core.utils import _dyn
    from backend.models.domain import (
        AppointmentAssistantMessage,
        AppointmentWorkflowCase,
        ArrivalSession,
        CalendarEvent,
        Message,
        Thread,
    )
    import backend.services.appointment_workflow_service as wf_svc
    import backend.services.booking_service as booking_svc
except ImportError:
    from core.clients import openai_client as _default_openai_client
    from core.database import Base
    from core.utils import _dyn
    from models.domain import (
        AppointmentAssistantMessage,
        AppointmentWorkflowCase,
        ArrivalSession,
        CalendarEvent,
        Message,
        Thread,
    )
    import services.appointment_workflow_service as wf_svc
    import services.booking_service as booking_svc


TZ_HOBART = ZoneInfo("Australia/Hobart")
_SIMULATION_RUN_LOCK = threading.Lock()


def _sandbox_working_hours() -> List[Dict[str, Any]]:
    return [
        {"day": day, "enabled": True, "open": "08:00", "close": "23:00"}
        for day in (
            "Monday",
            "Tuesday",
            "Wednesday",
            "Thursday",
            "Friday",
            "Saturday",
            "Sunday",
        )
    ]


def _sandbox_user_app_config() -> Dict[str, Any]:
    return {
        "userEnabled": True,
        "userAssistantAiEnabled": True,
        "appointmentWorkflowEnabled": True,
        "appointmentGraceMinutes": 5,
        "appointmentFollowupIntervalMinutes": 10,
        "appointmentMaxFollowups": 2,
        "appointmentNoShowThresholdMinutes": 25,
        "appointmentIgnoreBufferOnLateReschedule": True,
        "appointmentAutoRescheduleEnabled": True,
        "appointmentEscalateOnConflict": True,
    }


class _SandboxClock:
    """Mutable Hobart/UTC clock for deterministic scenario progression."""

    def __init__(self, initial_hobart: datetime) -> None:
        if initial_hobart.tzinfo is None:
            self._hobart = initial_hobart.replace(tzinfo=TZ_HOBART)
        else:
            self._hobart = initial_hobart.astimezone(TZ_HOBART)

    def set_hobart(self, dt: datetime) -> None:
        if dt.tzinfo is None:
            self._hobart = dt.replace(tzinfo=TZ_HOBART)
        else:
            self._hobart = dt.astimezone(TZ_HOBART)

    def now_hobart(self) -> datetime:
        return self._hobart

    def now_utc(self) -> datetime:
        return self._hobart.astimezone(timezone.utc).replace(tzinfo=None)

    def label(self) -> str:
        return self._hobart.strftime("%I:%M %p").lstrip("0")


class SandboxSmsRecorder:
    """In-memory outbound SMS recorder — never dispatches real SMS."""

    def __init__(self, clock: _SandboxClock) -> None:
        self._clock = clock
        self.sent: List[Dict[str, Any]] = []

    def send_sms(
        self,
        phone: str,
        text_body: str,
        idempotency_key: Optional[str] = None,
        account_key: str = "primary",
    ) -> Dict[str, Any]:
        msg_id = idempotency_key or f"sim-sms-{len(self.sent) + 1}"
        self.sent.append(
            {
                "phone": phone,
                "text": text_body,
                "account_key": account_key,
                "idempotency_key": idempotency_key,
                "at": self._clock.label(),
            }
        )
        return {"status": "success", "id": msg_id}

    def delivery_error(self, result: Any) -> Optional[str]:
        if isinstance(result, dict) and result.get("status") == "error":
            return str(result.get("error") or "Sandbox SMS error")
        return None

    def apply_gateway_dispatch_metadata(self, msg: Any, result: Any) -> None:
        msg.delivery_status = "sent"
        if isinstance(result, dict):
            msg.gateway_message_id = result.get("id")

    def matched_account_key_for_inbound_number(self, _number: Optional[str]) -> str:
        return "primary"


class SandboxCalendarRecorder:
    """In-memory Google Calendar recorder backed ONLY by the sandbox SQLite DB."""

    def __init__(self, session_factory: sessionmaker, clock: _SandboxClock) -> None:
        self._session_factory = session_factory
        self._clock = clock
        self.service = object()  # Truthy so workflow invokes patch/delete hooks
        self._cache: Dict[str, Any] = {}
        self.mutations: List[Dict[str, Any]] = []

    def _get_service(self) -> None:
        return None

    def invalidate_bookings_cache(self) -> None:
        self._cache.clear()

    def patch_booking_event(self, event_id: str, patch_body: Dict[str, Any]) -> Dict[str, Any]:
        self.mutations.append(
            {
                "action": "patch",
                "eventId": event_id,
                "body": patch_body,
                "at": self._clock.label(),
            }
        )
        return {"id": event_id, **patch_body}

    def delete_booking_event(self, event_id: str) -> None:
        self.mutations.append(
            {
                "action": "delete",
                "eventId": event_id,
                "at": self._clock.label(),
            }
        )

    def get_busy_slots_for_account(
        self,
        start: datetime,
        end: datetime,
        account_key: str = "primary",
        require_authoritative: bool = True,
        include_buffers: bool = True,
    ) -> List[Dict[str, datetime]]:
        del require_authoritative
        db = self._session_factory()
        try:
            rows = (
                db.query(CalendarEvent)
                .filter(
                    CalendarEvent.status.notin_(["cancelled", "canceled"]),
                )
                .all()
            )
            slots: List[Dict[str, datetime]] = []
            start_aware = start.replace(tzinfo=TZ_HOBART) if start.tzinfo is None else start.astimezone(TZ_HOBART)
            end_aware = end.replace(tzinfo=TZ_HOBART) if end.tzinfo is None else end.astimezone(TZ_HOBART)
            for row in rows:
                row_acct = row.sms_account_key or "primary"
                if account_key and row_acct != account_key:
                    continue
                ev_start = row.start_time.replace(tzinfo=TZ_HOBART)
                ev_end = row.end_time.replace(tzinfo=TZ_HOBART)
                buf = max(0, int(getattr(row, "buffer_minutes", 0) or 0)) if include_buffers else 0
                ev_eff_end = ev_end + timedelta(minutes=buf)
                if ev_start < end_aware and ev_eff_end > start_aware:
                    slots.append({"start": ev_start, "end": ev_eff_end})
            return slots
        finally:
            db.close()

    def get_busy_slots_authoritative(
        self,
        start: datetime,
        end: datetime,
        include_buffers: bool = True,
    ) -> List[Dict[str, datetime]]:
        return self.get_busy_slots_for_account(
            start, end, account_key="primary", include_buffers=include_buffers
        )

    def get_busy_slots(
        self,
        start: datetime,
        end: datetime,
        include_buffers: bool = True,
    ) -> List[Dict[str, datetime]]:
        return self.get_busy_slots_for_account(
            start, end, account_key="primary", include_buffers=include_buffers
        )


class SandboxEventRecorder:
    """In-memory SSE event recorder — never rings real phones."""

    def __init__(self, clock: _SandboxClock) -> None:
        self._clock = clock
        self.events: List[Dict[str, Any]] = []

    def publish(
        self,
        event_type: str,
        payload: Dict[str, Any],
        alert_id: Optional[str] = None,
    ) -> int:
        self.events.append(
            {
                "eventType": event_type,
                "payload": payload,
                "alertId": alert_id,
                "at": self._clock.label(),
            }
        )
        return len(self.events)


@contextmanager
def _isolated_workflow_sandbox(
    *,
    initial_hobart: datetime,
) -> Iterator[Tuple[sessionmaker, _SandboxClock, SandboxSmsRecorder, SandboxCalendarRecorder, SandboxEventRecorder, List[str]]]:
    """Create a fresh in-memory SQLite DB and swap ONLY side-effect adapters inside
    `appointment_workflow_service` (plus thread-scoped `_dyn` lookup so `backend.main`
    never leaks production adapters into the simulation thread and live traffic on
    other threads is never affected). Always restores originals in `finally`."""
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    clock = _SandboxClock(initial_hobart)
    sms_recorder = SandboxSmsRecorder(clock)
    cal_recorder = SandboxCalendarRecorder(session_factory, clock)
    event_recorder = SandboxEventRecorder(clock)
    cleared_reminders: List[str] = []
    sandbox_cal_lock = threading.RLock()
    sandbox_sms_lock = threading.RLock()

    sim_tid = threading.get_ident()

    orig_wf_mobilemessage = wf_svc.mobilemessage_service
    orig_wf_calendar = wf_svc.calendar_service
    orig_wf_publish = wf_svc.publish_user_event
    orig_wf_clear_reminder = wf_svc._clear_booking_reminder_marker
    orig_wf_load_user_cfg = wf_svc.load_user_app_config
    orig_wf_load_avail = wf_svc.load_availability_config
    orig_wf_load_hours = wf_svc.load_working_hours
    orig_wf_dyn = wf_svc._dyn
    orig_bk_dyn = booking_svc._dyn

    def _sandbox_clear_reminder(booking_id: str) -> None:
        if threading.get_ident() == sim_tid:
            cleared_reminders.append(booking_id)
            return
        orig_wf_clear_reminder(booking_id)

    overrides: Dict[str, Any] = {
        "mobilemessage_service": sms_recorder,
        "calendar_service": cal_recorder,
        "publish_user_event": event_recorder.publish,
        "load_user_app_config": _sandbox_user_app_config,
        "load_availability_config": lambda: {"weeklyHours": []},
        "load_working_hours": _sandbox_working_hours,
        "get_min_booking_notice_minutes": lambda: 0,
        "SessionLocal": session_factory,
        "current_business_time": clock.now_hobart,
        "appointment_workflow_now_utc": clock.now_utc,
        "CALENDAR_MUTATION_LOCK": sandbox_cal_lock,
        "OUTBOUND_SMS_SEND_LOCK": sandbox_sms_lock,
    }

    def _scoped_wf_dyn(name: str, fallback: object = None) -> object:
        if threading.get_ident() == sim_tid and name in overrides:
            return overrides[name]
        return orig_wf_dyn(name, fallback)

    def _scoped_bk_dyn(name: str, fallback: object = None) -> object:
        if threading.get_ident() == sim_tid and name in overrides:
            return overrides[name]
        return orig_bk_dyn(name, fallback)

    try:
        wf_svc.mobilemessage_service = sms_recorder
        wf_svc.calendar_service = cal_recorder
        wf_svc.publish_user_event = event_recorder.publish
        wf_svc._clear_booking_reminder_marker = _sandbox_clear_reminder
        wf_svc.load_user_app_config = _sandbox_user_app_config
        wf_svc.load_availability_config = lambda: {"weeklyHours": []}
        wf_svc.load_working_hours = _sandbox_working_hours
        wf_svc._dyn = _scoped_wf_dyn
        booking_svc._dyn = _scoped_bk_dyn
        yield session_factory, clock, sms_recorder, cal_recorder, event_recorder, cleared_reminders
    finally:
        wf_svc.mobilemessage_service = orig_wf_mobilemessage
        wf_svc.calendar_service = orig_wf_calendar
        wf_svc.publish_user_event = orig_wf_publish
        wf_svc._clear_booking_reminder_marker = orig_wf_clear_reminder
        wf_svc.load_user_app_config = orig_wf_load_user_cfg
        wf_svc.load_availability_config = orig_wf_load_avail
        wf_svc.load_working_hours = orig_wf_load_hours
        wf_svc._dyn = orig_wf_dyn
        booking_svc._dyn = orig_bk_dyn
        engine.dispose()


def _seed_booking(
    db: Session,
    *,
    booking_id: str,
    start_hobart: datetime,
    duration_minutes: int = 30,
    buffer_minutes: int = 0,
    phone: str,
    summary: str,
    now_utc: datetime,
) -> Tuple[CalendarEvent, Thread]:
    thread = Thread(
        id=f"thr-{booking_id}",
        customer_phone=phone,
        sms_account_key="primary",
        state="active",
        sla_due_at=now_utc + timedelta(hours=1),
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


def _add_customer_sms(
    db: Session,
    *,
    thread_id: str,
    body: str,
    at_utc: datetime,
) -> Message:
    msg = Message(
        id=str(uuid.uuid4()),
        thread_id=thread_id,
        role="customer",
        text=body,
        at=at_utc,
    )
    db.add(msg)
    db.commit()
    return msg


def _fmt_slot(start: datetime, end: datetime) -> str:
    s = start.strftime("%a %d %b %I:%M %p").replace(" 0", " ")
    e = end.strftime("%I:%M %p").lstrip("0")
    return f"{s} – {e}"


def _append_new_sms_to_transcript(
    transcript: List[Dict[str, Any]],
    sms_recorder: SandboxSmsRecorder,
    start_idx: int,
    phone_labels: Dict[str, str],
) -> int:
    for item in sms_recorder.sent[start_idx:]:
        recipient = phone_labels.get(item["phone"], item["phone"])
        transcript.append(
            {
                "kind": "ai_sms",
                "speaker": f"Tori (AI SMS -> {recipient})",
                "text": item["text"],
                "at": item["at"],
            }
        )
    return len(sms_recorder.sent)


def _append_new_calendar_to_transcript(
    transcript: List[Dict[str, Any]],
    cal_recorder: SandboxCalendarRecorder,
    start_idx: int,
    booking_labels: Dict[str, str],
) -> int:
    for mut in cal_recorder.mutations[start_idx:]:
        label = booking_labels.get(mut["eventId"], mut["eventId"])
        if mut["action"] == "patch":
            body = mut.get("body") or {}
            start_str = (body.get("start") or {}).get("dateTime", "")
            end_str = (body.get("end") or {}).get("dateTime", "")
            transcript.append(
                {
                    "kind": "calendar",
                    "speaker": "Calendar Move (Sandbox)",
                    "text": f"Patched {label} -> {start_str} to {end_str}",
                    "at": mut["at"],
                }
            )
        else:
            transcript.append(
                {
                    "kind": "calendar",
                    "speaker": "Calendar Cancel (Sandbox)",
                    "text": f"Deleted {label} from calendar",
                    "at": mut["at"],
                }
            )
    return len(cal_recorder.mutations)


def _check(label: str, passed: bool, detail: str) -> Dict[str, Any]:
    return {"label": label, "passed": bool(passed), "detail": detail}


# ---------------------------------------------------------------------------
# Scenario 1: Bird in the Hand (Buffer Absorption)
# ---------------------------------------------------------------------------
def _run_scenario_1_bird_in_hand_buffer() -> Dict[str, Any]:
    scenario_id = "bird_in_hand_buffer"
    title = "Bird in the Hand (Buffer Absorption)"
    summary = "Client A (2:00–2:30 PM, 15m buffer) runs 10 mins late; shifts to 2:10–2:40 PM with 0 SMS to Client B (2:45 PM)."
    base_hobart = datetime(2026, 12, 10, 14, 0, 0)
    transcript: List[Dict[str, Any]] = []
    checks: List[Dict[str, Any]] = []

    with _isolated_workflow_sandbox(initial_hobart=base_hobart) as (
        SessionFactory,
        clock,
        sms_rec,
        cal_rec,
        _ev_rec,
        _cleared,
    ):
        db = SessionFactory()
        try:
            now_utc = clock.now_utc()
            phone_a, phone_b = "+61411000101", "+61411000102"
            phone_labels = {phone_a: "Alex (Client A)", phone_b: "Sam (Client B)"}
            booking_a, thread_a = _seed_booking(
                db,
                booking_id="sim-1a",
                start_hobart=datetime(2026, 12, 10, 14, 0, 0),
                duration_minutes=30,
                buffer_minutes=15,
                phone=phone_a,
                summary="Alex - 30min",
                now_utc=now_utc,
            )
            booking_b, _thread_b = _seed_booking(
                db,
                booking_id="sim-1b",
                start_hobart=datetime(2026, 12, 10, 14, 45, 0),
                duration_minutes=30,
                buffer_minutes=15,
                phone=phone_b,
                summary="Sam - 30min",
                now_utc=now_utc,
            )
            booking_labels = {booking_a.id: "Alex (Client A)", booking_b.id: "Sam (Client B)"}
            case_a = AppointmentWorkflowCase(
                id="sim-case-1a",
                booking_id=booking_a.id,
                thread_id=thread_a.id,
                sms_account_key="primary",
                state="awaiting_client_reply",
                monitored_start_time=booking_a.start_time,
                followup_count=1,
            )
            db.add(case_a)
            db.commit()

            client_text = "Running 10 mins late"
            _add_customer_sms(db, thread_id=thread_a.id, body=client_text, at_utc=now_utc)
            transcript.append(
                {"kind": "client_sms", "speaker": "Alex (Client A)", "text": client_text, "at": clock.label()}
            )

            sms_cursor = len(sms_rec.sent)
            cal_cursor = len(cal_rec.mutations)
            res = wf_svc.handle_client_workflow_reply(
                db,
                thread_id=thread_a.id,
                body=client_text,
                received_at_utc=now_utc,
            )
            _append_new_calendar_to_transcript(transcript, cal_rec, cal_cursor, booking_labels)
            _append_new_sms_to_transcript(transcript, sms_rec, sms_cursor, phone_labels)

            db.refresh(booking_a)
            db.refresh(booking_b)
            sms_to_a = [m for m in sms_rec.sent if m["phone"] == phone_a]
            sms_to_b = [m for m in sms_rec.sent if m["phone"] == phone_b]
            patched_a = any(m["action"] == "patch" and m["eventId"] == booking_a.id for m in cal_rec.mutations)

            checks.append(
                _check(
                    "Client A autonomously moved to 2:10–2:40 PM",
                    res.get("outcome") == "auto_rescheduled"
                    and booking_a.start_time == datetime(2026, 12, 10, 14, 10, 0)
                    and booking_a.end_time == datetime(2026, 12, 10, 14, 40, 0),
                    f"outcome={res.get('outcome')}, slot={_fmt_slot(booking_a.start_time, booking_a.end_time)}",
                )
            )
            checks.append(
                _check(
                    "Sandbox calendar patched for Client A",
                    patched_a,
                    f"patch calls={len([m for m in cal_rec.mutations if m['action'] == 'patch'])}",
                )
            )
            checks.append(
                _check(
                    "Warm Tori-voice confirmation SMS sent to Client A",
                    len(sms_to_a) == 1 and bool(sms_to_a[0]["text"].strip()),
                    f"sent={len(sms_to_a)} SMS to Client A",
                )
            )
            checks.append(
                _check(
                    "Client B (2:45 PM) received 0 SMS",
                    len(sms_to_b) == 0,
                    f"sent={len(sms_to_b)} SMS to Client B",
                )
            )
        finally:
            db.close()

    passed = all(c["passed"] for c in checks)
    return {
        "id": scenario_id,
        "title": title,
        "summary": summary,
        "passed": passed,
        "checks": checks,
        "transcript": transcript,
    }


# ---------------------------------------------------------------------------
# Scenario 2: Bird in the Hand + Smart Ripple (Client B Also Late)
# ---------------------------------------------------------------------------
def _run_scenario_2_ripple_client_b_late() -> Dict[str, Any]:
    scenario_id = "bird_in_hand_ripple_late"
    title = "Bird in the Hand + Smart Ripple (Client B Also Late)"
    summary = "Client A runs 25 mins late -> Phase 1 asks Client B for ETA -> Client B is 20 mins late -> Client B autonomously moved to 2:50 PM with zero escalation."
    base_hobart = datetime(2026, 12, 10, 14, 0, 0)
    transcript: List[Dict[str, Any]] = []
    checks: List[Dict[str, Any]] = []

    with _isolated_workflow_sandbox(initial_hobart=base_hobart) as (
        SessionFactory,
        clock,
        sms_rec,
        cal_rec,
        ev_rec,
        _cleared,
    ):
        db = SessionFactory()
        try:
            now_utc = clock.now_utc()
            phone_a, phone_b = "+61411000201", "+61411000202"
            phone_labels = {phone_a: "Liam (Client A)", phone_b: "Noah (Client B)"}
            booking_a, thread_a = _seed_booking(
                db,
                booking_id="sim-2a",
                start_hobart=datetime(2026, 12, 10, 14, 0, 0),
                duration_minutes=30,
                buffer_minutes=0,
                phone=phone_a,
                summary="Liam - 30min",
                now_utc=now_utc,
            )
            booking_b, thread_b = _seed_booking(
                db,
                booking_id="sim-2b",
                start_hobart=datetime(2026, 12, 10, 14, 30, 0),
                duration_minutes=30,
                buffer_minutes=0,
                phone=phone_b,
                summary="Noah - 30min",
                now_utc=now_utc,
            )
            booking_labels = {booking_a.id: "Liam (Client A)", booking_b.id: "Noah (Client B)"}
            case_a = AppointmentWorkflowCase(
                id="sim-case-2a",
                booking_id=booking_a.id,
                thread_id=thread_a.id,
                sms_account_key="primary",
                state="awaiting_client_reply",
                monitored_start_time=booking_a.start_time,
                followup_count=1,
            )
            db.add(case_a)
            db.commit()

            # Step 1: Client A runs 25 mins late
            msg_a = "Stuck in traffic, 25 mins late"
            _add_customer_sms(db, thread_id=thread_a.id, body=msg_a, at_utc=now_utc)
            transcript.append(
                {"kind": "client_sms", "speaker": "Liam (Client A)", "text": msg_a, "at": clock.label()}
            )
            sms_cursor = len(sms_rec.sent)
            cal_cursor = len(cal_rec.mutations)
            res_a = wf_svc.handle_client_workflow_reply(
                db,
                thread_id=thread_a.id,
                body=msg_a,
                received_at_utc=now_utc,
            )
            _append_new_calendar_to_transcript(transcript, cal_rec, cal_cursor, booking_labels)
            _append_new_sms_to_transcript(transcript, sms_rec, sms_cursor, phone_labels)

            db.refresh(booking_a)
            case_b = (
                db.query(AppointmentWorkflowCase)
                .filter(AppointmentWorkflowCase.booking_id == booking_b.id)
                .first()
            )
            case_b_ctx = json.loads(case_b.context_json or "{}") if case_b else {}
            phase1_ripple = case_b_ctx.get("ripple") if isinstance(case_b_ctx, dict) else {}
            phase1_sms_b = [m for m in sms_rec.sent if m["phone"] == phone_b]

            checks.append(
                _check(
                    "Client A autonomously moved to 2:25–2:55 PM",
                    res_a.get("outcome") == "auto_rescheduled"
                    and booking_a.start_time == datetime(2026, 12, 10, 14, 25, 0)
                    and booking_a.end_time == datetime(2026, 12, 10, 14, 55, 0),
                    f"outcome={res_a.get('outcome')}, slot={_fmt_slot(booking_a.start_time, booking_a.end_time)}",
                )
            )
            checks.append(
                _check(
                    "Smart Ripple Phase 1 sent ETA-only check-in to Client B",
                    case_b is not None
                    and isinstance(phase1_ripple, dict)
                    and phase1_ripple.get("phase") == "eta_check"
                    and len(phase1_sms_b) == 1,
                    f"phase={phase1_ripple.get('phase') if isinstance(phase1_ripple, dict) else None}, sms_to_b={len(phase1_sms_b)}",
                )
            )

            # Step 2: Client B replies they are also 20 mins late
            clock.set_hobart(datetime(2026, 12, 10, 14, 2, 0))
            now_utc_2 = clock.now_utc()
            msg_b = "Running 20 mins late myself"
            _add_customer_sms(db, thread_id=thread_b.id, body=msg_b, at_utc=now_utc_2)
            transcript.append(
                {"kind": "client_sms", "speaker": "Noah (Client B)", "text": msg_b, "at": clock.label()}
            )
            sms_cursor = len(sms_rec.sent)
            cal_cursor = len(cal_rec.mutations)
            res_b = wf_svc.handle_client_workflow_reply(
                db,
                thread_id=thread_b.id,
                body=msg_b,
                received_at_utc=now_utc_2,
            )
            _append_new_calendar_to_transcript(transcript, cal_rec, cal_cursor, booking_labels)
            _append_new_sms_to_transcript(transcript, sms_rec, sms_cursor, phone_labels)

            db.refresh(booking_b)
            confirm_sms_b = [m for m in sms_rec.sent[sms_cursor:] if m["phone"] == phone_b]
            alert_events = [e for e in ev_rec.events if e["eventType"] == "appointment_assistant_alert"]

            checks.append(
                _check(
                    "Client B autonomously moved to 2:50 PM with warm confirmation",
                    res_b.get("outcome") == "ripple_auto_moved_eta"
                    and booking_b.start_time == datetime(2026, 12, 10, 14, 50, 0)
                    and len(confirm_sms_b) == 1,
                    f"outcome={res_b.get('outcome')}, slot={_fmt_slot(booking_b.start_time, booking_b.end_time)}, confirm_sms={len(confirm_sms_b)}",
                )
            )
            checks.append(
                _check(
                    "Zero loud escalations to Tori",
                    len(alert_events) == 0,
                    f"appointment_assistant_alert count={len(alert_events)}",
                )
            )
        finally:
            db.close()

    passed = all(c["passed"] for c in checks)
    return {
        "id": scenario_id,
        "title": title,
        "summary": summary,
        "passed": passed,
        "checks": checks,
        "transcript": transcript,
    }


# ---------------------------------------------------------------------------
# Scenario 3: Bird in the Hand + Smart Ripple (Client B On Time -> Minimal Pushback)
# ---------------------------------------------------------------------------
def _run_scenario_3_ripple_client_b_ontime() -> Dict[str, Any]:
    scenario_id = "bird_in_hand_ripple_ontime"
    title = "Bird in the Hand + Smart Ripple (Client B On Time -> Minimal Pushback)"
    summary = "Client A runs 30 mins late -> Client B is on time -> Phase 2 requests minimal 15m pushback (2:45 PM, not 30m) -> Client B accepts -> moved to 2:45 PM."
    base_hobart = datetime(2026, 12, 10, 14, 0, 0)
    transcript: List[Dict[str, Any]] = []
    checks: List[Dict[str, Any]] = []

    with _isolated_workflow_sandbox(initial_hobart=base_hobart) as (
        SessionFactory,
        clock,
        sms_rec,
        cal_rec,
        _ev_rec,
        _cleared,
    ):
        db = SessionFactory()
        try:
            now_utc = clock.now_utc()
            phone_a, phone_b = "+61411000301", "+61411000302"
            phone_labels = {phone_a: "Ethan (Client A)", phone_b: "Chloe (Client B)"}
            booking_a, thread_a = _seed_booking(
                db,
                booking_id="sim-3a",
                start_hobart=datetime(2026, 12, 10, 14, 0, 0),
                duration_minutes=30,
                buffer_minutes=0,
                phone=phone_a,
                summary="Ethan - 30min",
                now_utc=now_utc,
            )
            booking_b, thread_b = _seed_booking(
                db,
                booking_id="sim-3b",
                start_hobart=datetime(2026, 12, 10, 14, 30, 0),
                duration_minutes=30,
                buffer_minutes=0,
                phone=phone_b,
                summary="Chloe - 30min",
                now_utc=now_utc,
            )
            booking_labels = {booking_a.id: "Ethan (Client A)", booking_b.id: "Chloe (Client B)"}
            case_a = AppointmentWorkflowCase(
                id="sim-case-3a",
                booking_id=booking_a.id,
                thread_id=thread_a.id,
                sms_account_key="primary",
                state="awaiting_client_reply",
                monitored_start_time=booking_a.start_time,
                followup_count=1,
            )
            db.add(case_a)
            db.commit()

            # Step 1: Client A runs 30 mins late
            msg_a = "Running 30 mins late"
            _add_customer_sms(db, thread_id=thread_a.id, body=msg_a, at_utc=now_utc)
            transcript.append(
                {"kind": "client_sms", "speaker": "Ethan (Client A)", "text": msg_a, "at": clock.label()}
            )
            sms_cursor = len(sms_rec.sent)
            cal_cursor = len(cal_rec.mutations)
            res_a = wf_svc.handle_client_workflow_reply(
                db,
                thread_id=thread_a.id,
                body=msg_a,
                received_at_utc=now_utc,
            )
            _append_new_calendar_to_transcript(transcript, cal_rec, cal_cursor, booking_labels)
            _append_new_sms_to_transcript(transcript, sms_rec, sms_cursor, phone_labels)
            db.refresh(booking_a)

            checks.append(
                _check(
                    "Client A moved to 2:30–3:00 PM and Phase 1 asked Client B for ETA",
                    res_a.get("outcome") == "auto_rescheduled"
                    and booking_a.start_time == datetime(2026, 12, 10, 14, 30, 0)
                    and any(m["phone"] == phone_b for m in sms_rec.sent),
                    f"outcome={res_a.get('outcome')}, slot={_fmt_slot(booking_a.start_time, booking_a.end_time)}",
                )
            )

            # Step 2: Client B replies on time -> Phase 2 requests minimal 15-min pushback (2:45 PM)
            clock.set_hobart(datetime(2026, 12, 10, 14, 1, 0))
            now_utc_2 = clock.now_utc()
            msg_b1 = "I'm on time, leaving now"
            _add_customer_sms(db, thread_id=thread_b.id, body=msg_b1, at_utc=now_utc_2)
            transcript.append(
                {"kind": "client_sms", "speaker": "Chloe (Client B)", "text": msg_b1, "at": clock.label()}
            )
            sms_cursor = len(sms_rec.sent)
            res_b1 = wf_svc.handle_client_workflow_reply(
                db,
                thread_id=thread_b.id,
                body=msg_b1,
                received_at_utc=now_utc_2,
            )
            _append_new_sms_to_transcript(transcript, sms_rec, sms_cursor, phone_labels)

            case_b = (
                db.query(AppointmentWorkflowCase)
                .filter(AppointmentWorkflowCase.booking_id == booking_b.id)
                .first()
            )
            case_b_ctx = json.loads(case_b.context_json or "{}") if case_b else {}
            ripple_state = case_b_ctx.get("ripple") if isinstance(case_b_ctx, dict) else {}
            checks.append(
                _check(
                    "Phase 2 requested minimal 15-minute pushback (2:45 PM, not 3:00 PM)",
                    res_b1.get("outcome") == "ripple_pushback_requested"
                    and case_b is not None
                    and case_b.proposed_start_time == datetime(2026, 12, 10, 14, 45, 0)
                    and isinstance(ripple_state, dict)
                    and ripple_state.get("phase") == "pushback_pending",
                    f"outcome={res_b1.get('outcome')}, proposed={case_b.proposed_start_time if case_b else None}",
                )
            )

            # Step 3: Client B accepts 2:45 PM
            clock.set_hobart(datetime(2026, 12, 10, 14, 2, 0))
            now_utc_3 = clock.now_utc()
            msg_b2 = "Yeah 2:45 is fine"
            _add_customer_sms(db, thread_id=thread_b.id, body=msg_b2, at_utc=now_utc_3)
            transcript.append(
                {"kind": "client_sms", "speaker": "Chloe (Client B)", "text": msg_b2, "at": clock.label()}
            )
            sms_cursor = len(sms_rec.sent)
            cal_cursor = len(cal_rec.mutations)
            res_b2 = wf_svc.handle_client_workflow_reply(
                db,
                thread_id=thread_b.id,
                body=msg_b2,
                received_at_utc=now_utc_3,
            )
            _append_new_calendar_to_transcript(transcript, cal_rec, cal_cursor, booking_labels)
            _append_new_sms_to_transcript(transcript, sms_rec, sms_cursor, phone_labels)
            db.refresh(booking_b)

            checks.append(
                _check(
                    "Client B autonomously moved to 2:45–3:15 PM",
                    res_b2.get("outcome") == "ripple_pushback_accepted"
                    and booking_b.start_time == datetime(2026, 12, 10, 14, 45, 0)
                    and booking_b.end_time == datetime(2026, 12, 10, 15, 15, 0),
                    f"outcome={res_b2.get('outcome')}, slot={_fmt_slot(booking_b.start_time, booking_b.end_time)}",
                )
            )
        finally:
            db.close()

    passed = all(c["passed"] for c in checks)
    return {
        "id": scenario_id,
        "title": title,
        "summary": summary,
        "passed": passed,
        "checks": checks,
        "transcript": transcript,
    }


# ---------------------------------------------------------------------------
# Scenario 4: Multi-Turn Date Memory ("tomorrow around 9" + "9pm")
# ---------------------------------------------------------------------------
def _run_scenario_4_multi_turn_date_memory() -> Dict[str, Any]:
    scenario_id = "multi_turn_date_memory"
    title = 'Multi-Turn Date Memory ("tomorrow around 9" + "9pm")'
    summary = 'Prior SMS thread mentions "It\'s tomorrow around 9" -> client replies "9pm" -> booking moved to tomorrow 9:00 PM (not today).'
    base_hobart = datetime(2026, 12, 10, 14, 5, 0)
    transcript: List[Dict[str, Any]] = []
    checks: List[Dict[str, Any]] = []

    with _isolated_workflow_sandbox(initial_hobart=base_hobart) as (
        SessionFactory,
        clock,
        sms_rec,
        cal_rec,
        _ev_rec,
        _cleared,
    ):
        db = SessionFactory()
        try:
            now_utc = clock.now_utc()
            phone = "+61411000401"
            phone_labels = {phone: "Jordan"}
            booking, thread = _seed_booking(
                db,
                booking_id="sim-4",
                start_hobart=datetime(2026, 12, 10, 14, 0, 0),
                duration_minutes=30,
                buffer_minutes=0,
                phone=phone,
                summary="Jordan - 30min",
                now_utc=now_utc,
            )
            booking_labels = {booking.id: "Jordan"}
            case = AppointmentWorkflowCase(
                id="sim-case-4",
                booking_id=booking.id,
                thread_id=thread.id,
                sms_account_key="primary",
                state="awaiting_client_reply",
                monitored_start_time=booking.start_time,
                followup_count=1,
            )
            db.add(case)
            # Prior conversation turns
            db.add(
                Message(
                    id=str(uuid.uuid4()),
                    thread_id=thread.id,
                    role="customer",
                    text="It's tomorrow around 9",
                    at=now_utc - timedelta(minutes=3),
                )
            )
            db.add(
                Message(
                    id=str(uuid.uuid4()),
                    thread_id=thread.id,
                    role="agent",
                    text="Did you mean 9am or 9pm tomorrow?",
                    at=now_utc - timedelta(minutes=2),
                )
            )
            db.commit()

            transcript.append(
                {"kind": "client_sms", "speaker": "Jordan (Prior SMS)", "text": "It's tomorrow around 9", "at": "2:02 PM"}
            )
            transcript.append(
                {"kind": "ai_sms", "speaker": "Tori (Prior SMS)", "text": "Did you mean 9am or 9pm tomorrow?", "at": "2:03 PM"}
            )

            reply_text = "9pm"
            _add_customer_sms(db, thread_id=thread.id, body=reply_text, at_utc=now_utc)
            transcript.append(
                {"kind": "client_sms", "speaker": "Jordan", "text": reply_text, "at": clock.label()}
            )
            sms_cursor = len(sms_rec.sent)
            cal_cursor = len(cal_rec.mutations)
            res = wf_svc.handle_client_workflow_reply(
                db,
                thread_id=thread.id,
                body=reply_text,
                received_at_utc=now_utc,
            )
            _append_new_calendar_to_transcript(transcript, cal_rec, cal_cursor, booking_labels)
            _append_new_sms_to_transcript(transcript, sms_rec, sms_cursor, phone_labels)
            db.refresh(booking)

            expected_start = datetime(2026, 12, 11, 21, 0, 0)
            checks.append(
                _check(
                    "Booking moved to tomorrow (Fri 11 Dec) at 9:00 PM (not today)",
                    res.get("outcome") == "auto_rescheduled" and booking.start_time == expected_start,
                    f"outcome={res.get('outcome')}, new_slot={_fmt_slot(booking.start_time, booking.end_time)}",
                )
            )
            checks.append(
                _check(
                    "Confirmation SMS sent to Jordan",
                    len(sms_rec.sent) == 1,
                    f"sent={len(sms_rec.sent)} SMS",
                )
            )
        finally:
            db.close()

    passed = all(c["passed"] for c in checks)
    return {
        "id": scenario_id,
        "title": title,
        "summary": summary,
        "passed": passed,
        "checks": checks,
        "transcript": transcript,
    }


# ---------------------------------------------------------------------------
# Scenario 5: 25-Minute Silent No-Show Auto-Cancel
# ---------------------------------------------------------------------------
def _run_scenario_5_silent_noshow_autocancel() -> Dict[str, Any]:
    scenario_id = "silent_noshow_autocancel"
    title = "25-Minute Silent No-Show Auto-Cancel"
    summary = "Booking 26 mins past start with no reply/arrival -> auto-cancelled on calendar, ArrivalSession closed, calendar_refresh emitted, quiet Assistant FYI (0 loud alerts)."
    base_hobart = datetime(2026, 12, 10, 14, 26, 0)
    transcript: List[Dict[str, Any]] = []
    checks: List[Dict[str, Any]] = []

    with _isolated_workflow_sandbox(initial_hobart=base_hobart) as (
        SessionFactory,
        clock,
        sms_rec,
        cal_rec,
        ev_rec,
        _cleared,
    ):
        db = SessionFactory()
        try:
            now_utc = clock.now_utc()
            phone = "+61411000501"
            booking, thread = _seed_booking(
                db,
                booking_id="sim-5",
                start_hobart=datetime(2026, 12, 10, 14, 0, 0),
                duration_minutes=30,
                buffer_minutes=0,
                phone=phone,
                summary="Taylor - 30min",
                now_utc=now_utc,
            )
            booking_labels = {booking.id: "Taylor"}
            arrival_sess = ArrivalSession(
                id="sim-arr-5",
                booking_id=booking.id,
                thread_id=thread.id,
                sms_account_key="primary",
                invite_token_hash="sim-arr-hash-5",
                status="invited",
                expires_at=now_utc + timedelta(hours=2),
                activated_at=None,
                created_at=now_utc - timedelta(hours=1),
                last_activity_at=now_utc - timedelta(hours=1),
            )
            case = AppointmentWorkflowCase(
                id="sim-case-5",
                booking_id=booking.id,
                thread_id=thread.id,
                sms_account_key="primary",
                state="awaiting_client_reply",
                monitored_start_time=booking.start_time,
                followup_count=2,
                last_client_contact_at=now_utc - timedelta(minutes=11),
                created_at=now_utc - timedelta(minutes=21),
            )
            db.add(arrival_sess)
            db.add(case)
            db.commit()

            cal_cursor = len(cal_rec.mutations)
            wf_svc.process_appointment_workflow_tick(now_utc=now_utc)
            _append_new_calendar_to_transcript(transcript, cal_rec, cal_cursor, booking_labels)

            db.expire_all()
            db.refresh(booking)
            db.refresh(arrival_sess)
            db.refresh(case)
            assistant_msgs = (
                db.query(AppointmentAssistantMessage)
                .filter(AppointmentAssistantMessage.booking_id == booking.id)
                .order_by(AppointmentAssistantMessage.created_at.asc())
                .all()
            )
            for am in assistant_msgs:
                transcript.append(
                    {
                        "kind": "assistant_reply",
                        "speaker": "Appointment Assistant (Quiet Note)",
                        "text": am.text,
                        "at": clock.label(),
                    }
                )

            deleted_cal = any(m["action"] == "delete" and m["eventId"] == booking.id for m in cal_rec.mutations)
            cal_refresh_emitted = any(e["eventType"] == "calendar_refresh" for e in ev_rec.events)
            alert_events = [e for e in ev_rec.events if e["eventType"] == "appointment_assistant_alert"]
            quiet_note = any((not m.requires_alert) for m in assistant_msgs)

            checks.append(
                _check(
                    "Booking auto-cancelled (status == 'cancelled')",
                    booking.status == "cancelled" and case.state == "resolved_no_show",
                    f"booking.status={booking.status}, case.state={case.state}",
                )
            )
            checks.append(
                _check(
                    "Sandbox delete_booking_event called",
                    deleted_cal,
                    f"delete calls={len([m for m in cal_rec.mutations if m['action'] == 'delete'])}",
                )
            )
            checks.append(
                _check(
                    "Open ArrivalSession closed",
                    arrival_sess.status == "closed",
                    f"arrival_session.status={arrival_sess.status}",
                )
            )
            checks.append(
                _check(
                    "calendar_refresh event published",
                    cal_refresh_emitted,
                    f"events={[e['eventType'] for e in ev_rec.events]}",
                )
            )
            checks.append(
                _check(
                    "Quiet Assistant note posted (requires_alert=False, 0 loud alerts)",
                    quiet_note and len(alert_events) == 0,
                    f"assistant_msgs={len(assistant_msgs)}, loud_alerts={len(alert_events)}",
                )
            )
        finally:
            db.close()

    passed = all(c["passed"] for c in checks)
    return {
        "id": scenario_id,
        "title": title,
        "summary": summary,
        "passed": passed,
        "checks": checks,
        "transcript": transcript,
    }


# ---------------------------------------------------------------------------
# Scenario 6: Tori Chat Cancel + 30m ETA Cooldown + Admin Takeover Pause
# ---------------------------------------------------------------------------
def _run_scenario_6_tori_cancel_cooldown_admin_pause() -> Dict[str, Any]:
    scenario_id = "tori_cancel_cooldown_and_admin_pause"
    title = "Tori Chat Cancel + 30m ETA Cooldown + Admin Takeover Pause"
    summary = "Tori cancels Michael via chat -> apologetic SMS sent; 20m-old 1-hour reminder blocks duplicate follow-up; 5m-old Admin manual SMS pauses automated outreach."
    base_hobart = datetime(2026, 12, 10, 14, 10, 0)
    transcript: List[Dict[str, Any]] = []
    checks: List[Dict[str, Any]] = []

    with _isolated_workflow_sandbox(initial_hobart=base_hobart) as (
        SessionFactory,
        clock,
        sms_rec,
        cal_rec,
        _ev_rec,
        _cleared,
    ):
        db = SessionFactory()
        try:
            now_utc = clock.now_utc()
            phone_michael = "+61411000601"
            phone_lucas = "+61411000602"
            phone_owen = "+61411000603"
            phone_labels = {
                phone_michael: "Michael",
                phone_lucas: "Lucas",
                phone_owen: "Owen",
            }

            # Part A: Tori chat cancel for Michael
            booking_m, _thread_m = _seed_booking(
                db,
                booking_id="sim-6a",
                start_hobart=datetime(2026, 12, 10, 15, 0, 0),
                duration_minutes=60,
                buffer_minutes=0,
                phone=phone_michael,
                summary="Michael - 60min",
                now_utc=now_utc,
            )
            booking_labels = {booking_m.id: "Michael"}
            tori_prompt = "Can you notify Michael that something's come up and I'll get back to him when I can"
            transcript.append(
                {"kind": "tori_chat", "speaker": "Tori (Assistant Chat)", "text": tori_prompt, "at": clock.label()}
            )
            sms_cursor = len(sms_rec.sent)
            cal_cursor = len(cal_rec.mutations)
            res_cancel = wf_svc.handle_user_enquiry_message(
                db,
                message=tori_prompt,
                booking_id=booking_m.id,
                sender_role="user",
            )
            _append_new_calendar_to_transcript(transcript, cal_rec, cal_cursor, booking_labels)
            _append_new_sms_to_transcript(transcript, sms_rec, sms_cursor, phone_labels)
            assistant_reply = ((res_cancel.get("assistantMessage") or {}).get("text") or "").strip()
            if assistant_reply:
                transcript.append(
                    {
                        "kind": "assistant_reply",
                        "speaker": "Appointment Assistant",
                        "text": assistant_reply,
                        "at": clock.label(),
                    }
                )
            db.refresh(booking_m)
            sms_to_michael = [m for m in sms_rec.sent if m["phone"] == phone_michael]
            deleted_m = any(m["action"] == "delete" and m["eventId"] == booking_m.id for m in cal_rec.mutations)

            checks.append(
                _check(
                    "Tori chat executed cancel_booking & deleted Michael from calendar",
                    booking_m.status == "cancelled" and deleted_m,
                    f"status={booking_m.status}, calendar_deleted={deleted_m}",
                )
            )
            checks.append(
                _check(
                    "Apologetic Tori-voice cancellation SMS sent to Michael",
                    len(sms_to_michael) == 1 and bool(sms_to_michael[0]["text"].strip()),
                    f"sent={len(sms_to_michael)} SMS to Michael",
                )
            )

            # Part B: 30m ETA Cooldown (1-hour reminder sent 20 mins ago)
            booking_l, thread_l = _seed_booking(
                db,
                booking_id="sim-6b",
                start_hobart=datetime(2026, 12, 10, 14, 0, 0),
                duration_minutes=30,
                buffer_minutes=0,
                phone=phone_lucas,
                summary="Lucas - 30min",
                now_utc=now_utc,
            )
            db.add(
                Message(
                    id=str(uuid.uuid4()),
                    thread_id=thread_l.id,
                    role="agent",
                    text="Hey Lucas, how are you traveling time wise for your 2pm booking with me?",
                    provider_message_id="booking-reminder:sim-6b",
                    at=now_utc - timedelta(minutes=20),
                )
            )
            db.commit()
            eta_status = wf_svc._get_last_eta_request_status(
                db,
                booking=booking_l,
                case=None,
                thread_id=thread_l.id,
                now_utc=now_utc,
            )
            tori_followup_prompt = "Can you send Lucas a quick ETA follow-up?"
            transcript.append(
                {"kind": "tori_chat", "speaker": "Tori (Assistant Chat)", "text": tori_followup_prompt, "at": clock.label()}
            )
            sms_before_l = len(sms_rec.sent)
            res_cooldown = wf_svc.handle_user_enquiry_message(
                db,
                message=tori_followup_prompt,
                booking_id=booking_l.id,
                sender_role="user",
            )
            cooldown_reply = ((res_cooldown.get("assistantMessage") or {}).get("text") or "").strip()
            if cooldown_reply:
                transcript.append(
                    {
                        "kind": "assistant_reply",
                        "speaker": "Appointment Assistant (Cooldown Guard)",
                        "text": cooldown_reply,
                        "at": clock.label(),
                    }
                )
            sms_to_lucas = [m for m in sms_rec.sent[sms_before_l:] if m["phone"] == phone_lucas]

            checks.append(
                _check(
                    "30m ETA cooldown active & duplicate follow-up SMS blocked (0 sent)",
                    eta_status.get("etaCooldownActive") is True and len(sms_to_lucas) == 0,
                    f"etaCooldownActive={eta_status.get('etaCooldownActive')}, minsSince={eta_status.get('minutesSinceLastEtaRequest')}, sms_to_lucas={len(sms_to_lucas)}",
                )
            )

            # Part C: Admin Takeover Pause (manual SMS sent 5 mins ago)
            booking_o, thread_o = _seed_booking(
                db,
                booking_id="sim-6c",
                start_hobart=datetime(2026, 12, 10, 14, 0, 0),
                duration_minutes=30,
                buffer_minutes=0,
                phone=phone_owen,
                summary="Owen - 30min",
                now_utc=now_utc,
            )
            db.add(
                Message(
                    id=str(uuid.uuid4()),
                    thread_id=thread_o.id,
                    role="agent",
                    text="Hey Owen, I'll call you in 2 mins.",
                    provider_message_id="manual-reply:sim-admin-takeover-1",
                    at=now_utc - timedelta(minutes=5),
                )
            )
            db.commit()
            paused, _paused_at = wf_svc.is_admin_takeover_paused(
                db,
                thread_o.id,
                now_utc=now_utc,
            )
            sms_before_o = len(sms_rec.sent)
            wf_svc.process_appointment_workflow_tick(now_utc=now_utc)
            sms_to_owen = [m for m in sms_rec.sent[sms_before_o:] if m["phone"] == phone_owen]

            checks.append(
                _check(
                    "Admin manual SMS triggers takeover pause & workflow skips outreach",
                    paused is True and len(sms_to_owen) == 0,
                    f"is_admin_takeover_paused={paused}, sms_to_owen={len(sms_to_owen)}",
                )
            )
        finally:
            db.close()

    passed = all(c["passed"] for c in checks)
    return {
        "id": scenario_id,
        "title": title,
        "summary": summary,
        "passed": passed,
        "checks": checks,
        "transcript": transcript,
    }


_SCENARIO_RUNNERS: Tuple[Tuple[str, str, Callable[[], Dict[str, Any]]], ...] = (
    ("bird_in_hand_buffer", "Bird in the Hand (Buffer Absorption)", _run_scenario_1_bird_in_hand_buffer),
    ("bird_in_hand_ripple_late", "Bird in the Hand + Smart Ripple (Client B Also Late)", _run_scenario_2_ripple_client_b_late),
    ("bird_in_hand_ripple_ontime", "Bird in the Hand + Smart Ripple (Client B On Time -> Minimal Pushback)", _run_scenario_3_ripple_client_b_ontime),
    ("multi_turn_date_memory", 'Multi-Turn Date Memory ("tomorrow around 9" + "9pm")', _run_scenario_4_multi_turn_date_memory),
    ("silent_noshow_autocancel", "25-Minute Silent No-Show Auto-Cancel", _run_scenario_5_silent_noshow_autocancel),
    ("tori_cancel_cooldown_and_admin_pause", "Tori Chat Cancel + 30m ETA Cooldown + Admin Takeover Pause", _run_scenario_6_tori_cancel_cooldown_admin_pause),
)


def run_assistant_simulation() -> Dict[str, Any]:
    """Run all 6 live AI Assistant scenarios sequentially inside an isolated sandbox.

    Fails closed with HTTP 503 if `openai_client` is unconfigured.
    """
    ai_client = _dyn("openai_client", _default_openai_client)
    if ai_client is None:
        raise HTTPException(
            status_code=503,
            detail="OpenAI is not configured; cannot run live Assistant simulation.",
        )

    started = time.perf_counter()
    scenarios: List[Dict[str, Any]] = []

    with _SIMULATION_RUN_LOCK:
        for scenario_id, title, runner in _SCENARIO_RUNNERS:
            try:
                result = runner()
                scenarios.append(result)
            except Exception as exc:
                scenarios.append(
                    {
                        "id": scenario_id,
                        "title": title,
                        "summary": f"Scenario raised an unhandled error: {type(exc).__name__}",
                        "passed": False,
                        "checks": [
                            _check(
                                "Scenario execution completed without unhandled error",
                                False,
                                f"{type(exc).__name__}: {exc}",
                            )
                        ],
                        "transcript": [],
                    }
                )

    duration_ms = int(round((time.perf_counter() - started) * 1000))
    passed_count = sum(1 for s in scenarios if s.get("passed"))
    total_count = len(scenarios)
    return {
        "ok": True,
        "overallPassed": passed_count == total_count and total_count > 0,
        "passedCount": passed_count,
        "totalCount": total_count,
        "durationMs": duration_ms,
        "scenarios": scenarios,
    }


__all__ = [
    "_SIMULATION_RUN_LOCK",
    "SandboxSmsRecorder",
    "SandboxCalendarRecorder",
    "SandboxEventRecorder",
    "run_assistant_simulation",
]
