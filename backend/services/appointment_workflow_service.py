"""Autonomous Appointment Management Workflow service.

Handles:
1. Deterministic appointment monitoring (grace period, follow-up cadence, no-show threshold,
   atomic SQL lease deduplication, arrival detection, and context-aware outreach).
2. Dynamic late-arrival rescheduling (buffer-ignoring when configured) and conflict resolution
   with strict non-nested lock ordering (`CALENDAR_MUTATION_LOCK` never nested with
   `OUTBOUND_SMS_SEND_LOCK` or OpenAI calls) and fail-closed OpenAI/Calendar/SMS handling.
3. Natural-language staff enquiries, quick actions, alert acknowledgement, and phone-scrubbed
   audit trail / Assistant thread serialization.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
import logging
import os
import re
import uuid
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import or_, text
from sqlalchemy.orm import Session

try:
    from backend.core.config import BOOKING_REMINDER_LOCK, DAY_NAMES
    from backend.core.clients import calendar_service, mobilemessage_service, openai_client
    from backend.core.database import SessionLocal
    from backend.core.state import CALENDAR_MUTATION_LOCK, OUTBOUND_SMS_SEND_LOCK
    from backend.core.utils import _dyn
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
    from backend.services.arrival_service import (
        _parse_summary_parts,
        format_hobart_iso,
        hobart_naive_to_utc_naive,
        is_clear_customer_arrival,
        to_hobart_naive,
    )
    from backend.services.booking_service import (
        _read_sent_booking_reminders,
        _write_sent_booking_reminders,
        booking_availability_error,
        current_business_time,
        has_overlapping_other_booking,
        load_availability_config,
        load_working_hours,
        parse_business_datetime,
        subtract_busy_interval,
    )
    from backend.services.sms_service import find_thread_by_phone, is_contact_blocked
    from backend.services.user_service import (
        load_user_app_config,
        publish_user_event,
        redact_phone_numbers,
        sanitize_user_payload,
    )
except ImportError:
    from core.config import BOOKING_REMINDER_LOCK, DAY_NAMES
    from core.clients import calendar_service, mobilemessage_service, openai_client
    from core.database import SessionLocal
    from core.state import CALENDAR_MUTATION_LOCK, OUTBOUND_SMS_SEND_LOCK
    from core.utils import _dyn
    from models.domain import (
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
    from services.arrival_service import (
        _parse_summary_parts,
        format_hobart_iso,
        hobart_naive_to_utc_naive,
        is_clear_customer_arrival,
        to_hobart_naive,
    )
    from services.booking_service import (
        _read_sent_booking_reminders,
        _write_sent_booking_reminders,
        booking_availability_error,
        current_business_time,
        has_overlapping_other_booking,
        load_availability_config,
        load_working_hours,
        parse_business_datetime,
        subtract_busy_interval,
    )
    from services.sms_service import find_thread_by_phone, is_contact_blocked
    from services.user_service import (
        load_user_app_config,
        publish_user_event,
        redact_phone_numbers,
        sanitize_user_payload,
    )

logger = logging.getLogger(__name__)

TZ_HOBART = ZoneInfo("Australia/Hobart")
APPOINTMENT_WORKFLOW_POLL_SECONDS = 15
CASE_LEASE_SECONDS = 45


class UserAssistantDisabledError(PermissionError):
    """Raised when User App Assistant AI responses are turned off by admin."""

ACTIVE_WORKFLOW_STATES = frozenset({
    "monitoring",
    "awaiting_client_reply",
    "negotiating",
    "awaiting_user_decision",
    "failed",
})

TERMINAL_WORKFLOW_STATES = frozenset({
    "resolved_arrived",
    "resolved_no_show",
    "resolved_cancelled",
    "resolved_dismissed",
})

SUPPORTED_CASE_ACTIONS = frozenset({
    "approve_reschedule",
    "reject_reschedule",
    "send_followup",
    "keep_slot",
    "cancel_booking",
    "dismiss",
})

_ETA_HINT_RE = re.compile(
    r"\b(late|running\s+late|delayed|traffic|mins?|minutes?|be\s+there|on\s+my\s+way|omw|arriving|eta|sorry)\b",
    re.IGNORECASE,
)

TORI_FIRST_PERSON_SMS_PERSONA = (
    "You are Tori, a sole operator texting your client directly. "
    "ALWAYS write in the first person as Tori ('I', 'me', 'my', 'you'). "
    "NEVER refer to Tori in the third person, and NEVER use 'Tori', 'she', 'her', "
    "'they', 'we', 'us', 'our', 'the provider', 'on behalf of', or speak as a receptionist or assistant."
)


def _now_utc() -> datetime:
    fn = _dyn("appointment_workflow_now_utc", None)
    if callable(fn):
        return fn()
    return datetime.utcnow()


def _format_utc_iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_json_dict(raw: Optional[str]) -> Dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def _scrub_text(value: Optional[str]) -> str:
    return redact_phone_numbers(str(value or "")).strip()


def _extract_workflow_settings(cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    resolved = cfg if cfg is not None else _dyn("load_user_app_config", load_user_app_config)()
    return {
        "appointmentWorkflowEnabled": bool(resolved.get("appointmentWorkflowEnabled", False)),
        "userAssistantAiEnabled": bool(resolved.get("userAssistantAiEnabled", True)),
        "appointmentGraceMinutes": int(resolved.get("appointmentGraceMinutes", 5)),
        "appointmentFollowupIntervalMinutes": int(resolved.get("appointmentFollowupIntervalMinutes", 10)),
        "appointmentMaxFollowups": int(resolved.get("appointmentMaxFollowups", 2)),
        "appointmentNoShowThresholdMinutes": int(resolved.get("appointmentNoShowThresholdMinutes", 25)),
        "appointmentIgnoreBufferOnLateReschedule": bool(
            resolved.get("appointmentIgnoreBufferOnLateReschedule", True)
        ),
        "appointmentAutoRescheduleEnabled": bool(resolved.get("appointmentAutoRescheduleEnabled", True)),
        "appointmentEscalateOnConflict": bool(resolved.get("appointmentEscalateOnConflict", True)),
    }


def _clear_booking_reminder_marker(booking_id: str) -> None:
    reminder_lock = _dyn("BOOKING_REMINDER_LOCK", BOOKING_REMINDER_LOCK)
    with reminder_lock:
        sent = _read_sent_booking_reminders()
        if booking_id in sent:
            sent.discard(booking_id)
            _write_sent_booking_reminders(sent)


def _extract_response_text(response: Any) -> str:
    direct = getattr(response, "output_text", None)
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    output = getattr(response, "output", None)
    if isinstance(output, list):
        parts: List[str] = []
        for item in output:
            content = getattr(item, "content", None)
            if isinstance(content, list):
                for block in content:
                    text_val = getattr(block, "text", None)
                    if isinstance(text_val, str) and text_val.strip():
                        parts.append(text_val.strip())
            elif isinstance(item, dict):
                for block in item.get("content", []) or []:
                    if isinstance(block, dict) and isinstance(block.get("text"), str):
                        parts.append(block["text"].strip())
        joined = "\n".join(p for p in parts if p).strip()
        if joined:
            return joined
    raise RuntimeError("OpenAI returned an empty response.")


def _parse_json_object(raw_text: str) -> Dict[str, Any]:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned).strip()
    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError("Expected JSON object from OpenAI.")
    return parsed


def _call_workflow_openai(*, system_prompt: str, user_prompt: str, expect_json: bool = False) -> Any:
    """Call OpenAI outside all locks. Fail closed when unconfigured or on error."""
    ai_client = _dyn("openai_client", openai_client)
    if ai_client is None:
        raise RuntimeError("OpenAI client is not configured.")
    model = os.getenv("APPOINTMENT_ASSISTANT_MODEL", "gpt-5.6-terra")
    response = ai_client.responses.create(
        model=model,
        input=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    )
    text_out = _extract_response_text(response)
    if expect_json:
        return _parse_json_object(text_out)
    return text_out


def record_audit_log(
    db: Session,
    *,
    booking_id: str,
    case_id: Optional[str] = None,
    event_type: str,
    actor: str = "system",
    summary: str,
    details: Optional[Dict[str, Any]] = None,
    created_at: Optional[datetime] = None,
) -> AppointmentAuditLog:
    """Persist a phone-scrubbed immutable audit log row."""
    scrubbed_summary = _scrub_text(summary)
    scrubbed_details = sanitize_user_payload(dict(details or {})) if details is not None else None
    row = AppointmentAuditLog(
        id=str(uuid.uuid4()),
        booking_id=str(booking_id),
        case_id=case_id,
        event_type=str(event_type),
        actor=str(actor or "system"),
        summary=scrubbed_summary,
        details_json=json.dumps(scrubbed_details, ensure_ascii=False) if scrubbed_details is not None else None,
        created_at=created_at or _now_utc(),
    )
    db.add(row)
    return row


def post_assistant_message(
    db: Session,
    *,
    sender: str,
    text_body: str,
    case_id: Optional[str] = None,
    booking_id: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
    requires_alert: bool = False,
    alert_title: Optional[str] = None,
    severity: str = "info",
    action_required: bool = False,
    created_at: Optional[datetime] = None,
) -> Tuple[AppointmentAssistantMessage, Optional[Dict[str, Any]]]:
    """Add a phone-scrubbed AppointmentAssistantMessage and return an optional SSE event payload to emit after commit."""
    scrubbed_text = _scrub_text(text_body)
    meta_dict = sanitize_user_payload(dict(metadata or {}))
    if requires_alert:
        meta_dict.setdefault("alertTitle", _scrub_text(alert_title or "Appointment Assistant Update"))
        meta_dict.setdefault("severity", severity)
        meta_dict.setdefault("actionRequired", bool(action_required))
    msg = AppointmentAssistantMessage(
        id=str(uuid.uuid4()),
        case_id=case_id,
        booking_id=booking_id,
        sender=sender,
        text=scrubbed_text,
        metadata_json=json.dumps(meta_dict, ensure_ascii=False) if meta_dict else None,
        requires_alert=bool(requires_alert),
        alert_acked_at=None,
        created_at=created_at or _now_utc(),
    )
    db.add(msg)
    event_spec: Optional[Dict[str, Any]] = None
    if requires_alert:
        event_spec = {
            "alert_id": f"appointment-assistant:{msg.id}",
            "payload": {
                "category": "appointment_assistant",
                "title": meta_dict.get("alertTitle") or "Appointment Assistant Alert",
                "message": scrubbed_text,
                "caseId": case_id,
                "bookingId": booking_id,
                "severity": severity,
                "actionRequired": bool(action_required),
                "behavior": "burst",
                "burstCount": 1,
                "deepLinkPath": "/assistant",
            },
        }
    return msg, event_spec


def _emit_alert_event(event_spec: Optional[Dict[str, Any]]) -> None:
    if not event_spec:
        return
    pub_fn = _dyn("publish_user_event", publish_user_event)
    pub_fn(
        "appointment_assistant_alert",
        event_spec["payload"],
        alert_id=event_spec["alert_id"],
    )


def _acquire_case_lease(
    db: Session,
    case_id: str,
    now_utc: datetime,
    lease_seconds: int = CASE_LEASE_SECONDS,
) -> bool:
    """Atomically claim a short-lived processing lease on an AppointmentWorkflowCase."""
    lease_until = now_utc + timedelta(seconds=lease_seconds)
    result = db.execute(
        text(
            "UPDATE appointment_workflow_cases "
            "SET lease_until = :lease_until, updated_at = :now "
            "WHERE id = :id AND (lease_until IS NULL OR lease_until <= :now)"
        ),
        {"id": case_id, "lease_until": lease_until, "now": now_utc},
    )
    db.commit()
    return int(result.rowcount or 0) == 1


def _release_case_lease(db: Session, case_id: str) -> None:
    try:
        db.execute(
            text(
                "UPDATE appointment_workflow_cases "
                "SET lease_until = NULL "
                "WHERE id = :id"
            ),
            {"id": case_id},
        )
        db.commit()
    except Exception:
        db.rollback()


def _send_workflow_sms(
    db: Session,
    *,
    phone: str,
    text_body: str,
    account_key: str,
    thread_id: Optional[str],
    idempotency_key: str,
) -> Tuple[bool, Optional[str]]:
    """Dispatch outbound SMS under OUTBOUND_SMS_SEND_LOCK; fail closed on delivery failure."""
    mm = _dyn("mobilemessage_service", mobilemessage_service)
    sms_lock = _dyn("OUTBOUND_SMS_SEND_LOCK", OUTBOUND_SMS_SEND_LOCK)
    with sms_lock:
        result = mm.send_sms(
            phone,
            text_body,
            idempotency_key=idempotency_key,
            account_key=account_key,
        )
    failure = mm.delivery_error(result)
    if failure:
        return False, _scrub_text(failure)
    if thread_id:
        msg = Message(
            id=str(uuid.uuid4()),
            thread_id=thread_id,
            role="agent",
            text=text_body,
            provider_message_id=idempotency_key,
            at=_now_utc(),
        )
        if hasattr(mm, "apply_gateway_dispatch_metadata"):
            mm.apply_gateway_dispatch_metadata(msg, result)
        db.add(msg)
        db.commit()
    return True, None


def _resolve_booking_thread(db: Session, booking: CalendarEvent) -> Optional[Thread]:
    if booking.thread_id:
        thread = db.query(Thread).filter(Thread.id == booking.thread_id).first()
        if thread:
            return thread
    if booking.customer_phone:
        finder = _dyn("find_thread_by_phone", find_thread_by_phone)
        return finder(db, booking.customer_phone, booking.sms_account_key or "primary")
    return None


def _booking_has_arrived(db: Session, booking: CalendarEvent, thread_id: Optional[str]) -> bool:
    """Return True if an active/activated ArrivalSession or recent customer-arrived ThreadEvent exists."""
    active_session = (
        db.query(ArrivalSession)
        .filter(
            ArrivalSession.booking_id == booking.id,
            or_(
                ArrivalSession.status == "active",
                ArrivalSession.activated_at.isnot(None),
            ),
        )
        .first()
    )
    if active_session is not None:
        return True

    resolved_thread_id = thread_id or booking.thread_id
    if resolved_thread_id:
        window_start_utc = hobart_naive_to_utc_naive(booking.start_time) - timedelta(hours=2)
        arrived_event = (
            db.query(ThreadEvent)
            .filter(
                ThreadEvent.thread_id == resolved_thread_id,
                ThreadEvent.type == "customer-arrived",
                ThreadEvent.at >= window_start_utc,
            )
            .first()
        )
        if arrived_event is not None:
            return True
    return False


def has_active_appointment_workflow_case(db: Session, thread_id: Optional[str]) -> bool:
    """Return True if the thread currently has an open appointment workflow case."""
    if not thread_id:
        return False
    row = (
        db.query(AppointmentWorkflowCase.id)
        .filter(
            AppointmentWorkflowCase.thread_id == thread_id,
            AppointmentWorkflowCase.state.in_(list(ACTIVE_WORKFLOW_STATES)),
            AppointmentWorkflowCase.closed_at.is_(None),
        )
        .first()
    )
    return row is not None


def resolve_case_on_arrival(
    db: Session,
    *,
    booking_id: Optional[str] = None,
    thread_id: Optional[str] = None,
    actor: str = "system",
) -> int:
    """Resolve any open appointment workflow case(s) for a booking or thread as resolved_arrived."""
    filters = []
    if booking_id:
        filters.append(AppointmentWorkflowCase.booking_id == str(booking_id))
    if thread_id:
        filters.append(AppointmentWorkflowCase.thread_id == str(thread_id))
    if not filters:
        return 0

    cases = (
        db.query(AppointmentWorkflowCase)
        .filter(
            or_(*filters),
            AppointmentWorkflowCase.state.in_(list(ACTIVE_WORKFLOW_STATES)),
            AppointmentWorkflowCase.closed_at.is_(None),
        )
        .all()
    )
    if not cases:
        return 0

    now_utc = _now_utc()
    resolved = 0
    for case in cases:
        case.state = "resolved_arrived"
        case.requires_user_attention = False
        case.next_followup_at = None
        case.lease_until = None
        case.closed_at = now_utc
        case.updated_at = now_utc
        booking = db.query(CalendarEvent).filter(CalendarEvent.id == case.booking_id).first()
        label = _scrub_text(booking.summary if booking else f"Booking {case.booking_id}")
        record_audit_log(
            db,
            booking_id=case.booking_id,
            case_id=case.id,
            event_type="resolved_arrived",
            actor=actor,
            summary=f"Client arrived for {label}; autonomous follow-up closed.",
            created_at=now_utc,
        )
        post_assistant_message(
            db,
            sender="assistant",
            text_body=f"Client has arrived for {label}. Monitoring closed.",
            case_id=case.id,
            booking_id=case.booking_id,
            metadata={"caseState": "resolved_arrived"},
            requires_alert=False,
            created_at=now_utc,
        )
        resolved += 1

    db.commit()
    return resolved


def serialize_workflow_case(
    db: Session,
    case: AppointmentWorkflowCase,
    *,
    cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    booking = db.query(CalendarEvent).filter(CalendarEvent.id == case.booking_id).first()
    ctx = _parse_json_dict(case.context_json)
    summary_raw = booking.summary if booking and booking.summary else "Appointment"
    client_name, service_name, _ = _parse_summary_parts(summary_raw)
    settings_view = _extract_workflow_settings(cfg)
    start_dt = booking.start_time if booking else case.monitored_start_time
    end_dt = booking.end_time if booking else None

    eta_minutes = ctx.get("eta_minutes")
    if eta_minutes is None and case.eta_time and case.monitored_start_time:
        delta_m = int(round((case.eta_time - case.monitored_start_time).total_seconds() / 60.0))
        if delta_m >= 0:
            eta_minutes = delta_m

    return {
        "id": case.id,
        "bookingId": case.booking_id,
        "bookingSummary": _scrub_text(summary_raw),
        "clientName": _scrub_text(client_name) if client_name else None,
        "serviceName": _scrub_text(service_name) if service_name else None,
        "startTime": format_hobart_iso(start_dt),
        "endTime": format_hobart_iso(end_dt),
        "state": case.state,
        "etaMinutes": eta_minutes,
        "etaAt": format_hobart_iso(case.eta_time),
        "proposedStartTime": format_hobart_iso(case.proposed_start_time),
        "proposedEndTime": format_hobart_iso(case.proposed_end_time),
        "followupCount": int(case.followup_count or 0),
        "maxFollowups": int(settings_view["appointmentMaxFollowups"]),
        "lastFollowupAt": _format_utc_iso(case.last_client_contact_at),
        "lastClientReply": _scrub_text(ctx.get("last_client_reply")) if ctx.get("last_client_reply") else None,
        "lastClientReplyAt": ctx.get("last_client_reply_at"),
        "conflictReason": _scrub_text(ctx.get("conflict_reason")) if ctx.get("conflict_reason") else None,
        "requiresUserDecision": bool(case.requires_user_attention),
        "updatedAt": _format_utc_iso(case.updated_at or _now_utc()),
        "createdAt": _format_utc_iso(case.created_at or _now_utc()),
    }


def serialize_assistant_message(db: Session, row: AppointmentAssistantMessage) -> Dict[str, Any]:
    booking = (
        db.query(CalendarEvent).filter(CalendarEvent.id == row.booking_id).first()
        if row.booking_id
        else None
    )
    sender = (row.sender or "assistant").lower()
    if sender == "assistant":
        role = "assistant"
    elif sender == "system":
        role = "system"
    else:
        role = "user"
    meta = _parse_json_dict(row.metadata_json)
    return {
        "id": row.id,
        "role": role,
        "senderRole": sender,
        "text": _scrub_text(row.text),
        "bookingId": row.booking_id,
        "caseId": row.case_id,
        "bookingSummary": _scrub_text(booking.summary) if booking and booking.summary else None,
        "metadata": sanitize_user_payload(meta) if meta else None,
        "createdAt": _format_utc_iso(row.created_at or _now_utc()),
    }


def serialize_active_alerts(db: Session) -> List[Dict[str, Any]]:
    rows = (
        db.query(AppointmentAssistantMessage)
        .filter(
            AppointmentAssistantMessage.requires_alert.is_(True),
            AppointmentAssistantMessage.alert_acked_at.is_(None),
        )
        .order_by(AppointmentAssistantMessage.created_at.desc())
        .limit(50)
        .all()
    )
    alerts: List[Dict[str, Any]] = []
    for row in rows:
        meta = _parse_json_dict(row.metadata_json)
        alerts.append({
            "id": row.id,
            "caseId": row.case_id,
            "bookingId": row.booking_id,
            "title": _scrub_text(meta.get("alertTitle") or "Appointment Assistant Alert"),
            "message": _scrub_text(row.text),
            "severity": str(meta.get("severity") or "warning"),
            "actionRequired": bool(meta.get("actionRequired", False)),
            "ackedAt": _format_utc_iso(row.alert_acked_at),
            "createdAt": _format_utc_iso(row.created_at or _now_utc()),
        })
    return alerts


def serialize_audit_log(row: AppointmentAuditLog) -> Dict[str, Any]:
    details = _parse_json_dict(row.details_json)
    return {
        "id": row.id,
        "bookingId": row.booking_id,
        "caseId": row.case_id,
        "eventType": row.event_type,
        "actor": row.actor,
        "summary": _scrub_text(row.summary),
        "details": sanitize_user_payload(details) if details else None,
        "createdAt": _format_utc_iso(row.created_at or _now_utc()),
    }


def get_assistant_thread_state(db: Session, *, limit: int = 100) -> Dict[str, Any]:
    clamped_limit = max(1, min(500, int(limit or 100)))
    cfg = _dyn("load_user_app_config", load_user_app_config)()
    msg_rows = (
        db.query(AppointmentAssistantMessage)
        .order_by(AppointmentAssistantMessage.created_at.desc())
        .limit(clamped_limit)
        .all()
    )
    msg_rows.reverse()

    case_rows = (
        db.query(AppointmentWorkflowCase)
        .order_by(
            AppointmentWorkflowCase.requires_user_attention.desc(),
            AppointmentWorkflowCase.updated_at.desc(),
        )
        .limit(50)
        .all()
    )
    return {
        "messages": [serialize_assistant_message(db, row) for row in msg_rows],
        "cases": [serialize_workflow_case(db, case, cfg=cfg) for case in case_rows],
        "activeAlerts": serialize_active_alerts(db),
        "settings": _extract_workflow_settings(cfg),
    }


def _find_alternative_slots(
    db: Session,
    booking: CalendarEvent,
    desired_start_aware: datetime,
    duration_minutes: int,
    account_key: str,
    *,
    include_buffers: bool,
    now_utc: datetime,
    max_slots: int = 3,
) -> List[Tuple[datetime, datetime]]:
    """Find up to `max_slots` conflict-free alternative slots on the same day."""
    day_name = DAY_NAMES[desired_start_aware.weekday()]
    hours_loader = _dyn("load_working_hours", load_working_hours)
    working_hours = {
        entry["day"]: entry
        for entry in (hours_loader() or [])
        if isinstance(entry, dict) and entry.get("day")
    }
    avail_loader = _dyn("load_availability_config", load_availability_config)
    avail_cfg = avail_loader() if callable(avail_loader) else {}
    weekly_hours = {
        entry["day"]: entry
        for entry in (avail_cfg.get("weeklyHours", []) or [])
        if isinstance(entry, dict) and entry.get("day")
    }
    day_config = weekly_hours.get(day_name) or working_hours.get(day_name)
    if not day_config or not day_config.get("enabled", True):
        return []

    day_start = desired_start_aware.replace(hour=0, minute=0, second=0, microsecond=0)
    try:
        close_hour, close_minute = map(int, str(day_config.get("close", "21:00")).split(":"))
    except (TypeError, ValueError):
        close_hour, close_minute = 21, 0
    day_close = day_start.replace(hour=close_hour, minute=close_minute)

    # Round scan start up to next 15-minute boundary
    scan_start = desired_start_aware.replace(second=0, microsecond=0)
    rem = scan_start.minute % 15
    if rem:
        scan_start += timedelta(minutes=(15 - rem))
    if scan_start >= day_close:
        return []

    cs = _dyn("calendar_service", calendar_service)
    authoritative_loader = getattr(cs, "get_busy_slots_for_account", None)
    try:
        if callable(authoritative_loader):
            busy_slots = authoritative_loader(
                scan_start,
                day_close,
                account_key,
                require_authoritative=True,
                include_buffers=include_buffers,
            )
        else:
            loader = getattr(cs, "get_busy_slots_authoritative", cs.get_busy_slots)
            busy_slots = loader(scan_start, day_close, include_buffers=include_buffers)
    except Exception as exc:
        logger.warning(
            "Calendar availability lookup failed while finding alternative slots for booking %s: %s",
            booking.id,
            type(exc).__name__,
        )
        return []

    old_start_aware = booking.start_time.replace(tzinfo=TZ_HOBART)
    old_end_aware = booking.end_time.replace(tzinfo=TZ_HOBART)
    old_buf = max(0, int(getattr(booking, "buffer_minutes", 0) or 0))
    exclude_end = old_end_aware + timedelta(minutes=old_buf) if include_buffers else old_end_aware
    if not has_overlapping_other_booking(
        booking.id, old_start_aware, exclude_end, db=db, include_buffers=include_buffers
    ):
        busy_slots = subtract_busy_interval(busy_slots, old_start_aware, exclude_end)

    buf = old_buf if include_buffers else 0
    results: List[Tuple[datetime, datetime]] = []
    cursor = scan_start
    while cursor + timedelta(minutes=duration_minutes) <= day_close and len(results) < max_slots:
        candidate_end = cursor + timedelta(minutes=duration_minutes)
        effective_end = candidate_end + timedelta(minutes=buf)
        overlaps = any(cursor < b["end"] and effective_end > b["start"] for b in busy_slots)
        if not overlaps:
            avail_fn = _dyn("booking_availability_error", booking_availability_error)
            err = avail_fn(
                cursor,
                duration_minutes,
                account_key,
                now=now_utc.replace(tzinfo=timezone.utc).astimezone(TZ_HOBART),
                buffer_minutes=old_buf,
                include_buffers=include_buffers,
                exclude_booking_id=booking.id,
                exclude_interval=(old_start_aware, exclude_end),
                db=db,
            )
            if err is None:
                results.append((cursor, candidate_end))
        cursor += timedelta(minutes=15)
    return results


def _execute_reschedule_under_lock(
    db: Session,
    *,
    booking: CalendarEvent,
    case: AppointmentWorkflowCase,
    new_start_aware: datetime,
    duration_minutes: int,
    include_buffers: bool,
    now_utc: datetime,
) -> Tuple[bool, Optional[str]]:
    """Acquire CALENDAR_MUTATION_LOCK (non-nested), verify availability, patch Google Calendar
    fail-closed, update local CalendarEvent + ArrivalSession + AppointmentWorkflowCase."""
    cal_lock = _dyn("CALENDAR_MUTATION_LOCK", CALENDAR_MUTATION_LOCK)
    account_key = booking.sms_account_key or case.sms_account_key or "primary"
    old_start_aware = booking.start_time.replace(tzinfo=TZ_HOBART)
    old_end_aware = booking.end_time.replace(tzinfo=TZ_HOBART)
    old_buffer = max(0, int(getattr(booking, "buffer_minutes", 0) or 0))
    exclude_end = old_end_aware + timedelta(minutes=old_buffer) if include_buffers else old_end_aware
    new_end_aware = new_start_aware + timedelta(minutes=duration_minutes)

    with cal_lock:
        cs = _dyn("calendar_service", calendar_service)
        if hasattr(cs, "_cache"):
            cs._cache.clear()

        avail_fn = _dyn("booking_availability_error", booking_availability_error)
        avail_err = avail_fn(
            new_start_aware,
            duration_minutes,
            account_key,
            now=now_utc.replace(tzinfo=timezone.utc).astimezone(TZ_HOBART),
            buffer_minutes=old_buffer,
            include_buffers=include_buffers,
            exclude_booking_id=booking.id,
            exclude_interval=(old_start_aware, exclude_end),
            db=db,
        )
        if avail_err:
            return False, avail_err

        if getattr(cs, "service", None):
            patch_body = {
                "start": {"dateTime": new_start_aware.isoformat()},
                "end": {"dateTime": new_end_aware.isoformat()},
            }
            try:
                if hasattr(cs, "patch_booking_event"):
                    cs.patch_booking_event(booking.id, patch_body)
                else:
                    calendar_id = os.getenv("CALENDAR_ID", "primary")
                    cs.service.events().patch(
                        calendarId=calendar_id,
                        eventId=booking.id,
                        body=patch_body,
                    ).execute()
            except Exception as exc:
                db.rollback()
                logger.warning("Google Calendar patch failed during workflow reschedule: %s", type(exc).__name__)
                return False, "Calendar provider could not reschedule this booking."
            finally:
                if hasattr(cs, "invalidate_bookings_cache"):
                    cs.invalidate_bookings_cache()
                elif hasattr(cs, "_cache"):
                    cs._cache.clear()
        elif hasattr(cs, "invalidate_bookings_cache"):
            cs.invalidate_bookings_cache()
        elif hasattr(cs, "_cache"):
            cs._cache.clear()

        new_start_naive = new_start_aware.replace(tzinfo=None)
        new_end_naive = new_end_aware.replace(tzinfo=None)
        booking.start_time = new_start_naive
        booking.end_time = new_end_naive
        booking.status = "scheduled"
        booking.reschedule_count = int(booking.reschedule_count or 0) + 1

        # Reset ArrivalSession timers if one exists for this booking
        session = (
            db.query(ArrivalSession)
            .filter(ArrivalSession.booking_id == booking.id)
            .order_by(ArrivalSession.created_at.desc())
            .first()
        )
        if session is not None and session.status != "closed":
            new_end_utc = hobart_naive_to_utc_naive(new_end_naive)
            session.status = "invited"
            session.activated_at = None
            session.acknowledged_at = None
            session.last_alert_at = None
            session.next_alert_at = None
            session.followup_alert_at = None
            session.followup_reason = None
            session.followup_alert_active = False
            session.booking_end_alarm_at = None
            session.booking_end_alarm_active = False
            session.booking_end_alarm_acked_at = None
            session.booking_end_alarm_count = 0
            for _deferred_attr in (
                "deferred_loud_alert_at",
                "deferred_wait_msg_due_at",
                "deferred_ai_reply_due_at",
                "provider_manual_reply_at",
            ):
                if hasattr(session, _deferred_attr):
                    setattr(session, _deferred_attr, None)
            session.expires_at = min(
                max(new_end_utc + timedelta(hours=6), now_utc + timedelta(hours=1)),
                now_utc + timedelta(days=30),
            )
            session.last_activity_at = now_utc
            db.add(
                ArrivalChatMessage(
                    id=str(uuid.uuid4()),
                    session_id=session.id,
                    sender="system",
                    text=f"Booking rescheduled to {new_start_aware.strftime('%a %d %b, %I:%M %p')}.",
                    created_at=now_utc,
                )
            )

        # Continuous monitoring reset: monitor the new start time from scratch
        ctx = _parse_json_dict(case.context_json)
        ctx.pop("conflict_reason", None)
        ctx.pop("alternative_slots", None)
        case.state = "monitoring"
        case.monitored_start_time = new_start_naive
        case.followup_count = 0
        case.eta_time = new_start_naive
        case.eta_communicated_at = None
        case.next_followup_at = None
        case.proposed_start_time = None
        case.proposed_end_time = None
        case.requires_user_attention = False
        case.closed_at = None
        case.updated_at = now_utc
        case.context_json = json.dumps(ctx, ensure_ascii=False)

        db.commit()
        db.refresh(booking)
        db.refresh(case)
        return True, None


def _find_recent_client_eta_message(
    db: Session,
    booking: CalendarEvent,
    thread_id: Optional[str],
    now_utc: datetime,
) -> Optional[Tuple[str, Optional[str], datetime]]:
    """Return (text, message_id, created_at_utc) if the client already sent a recent ETA message."""
    window_start_utc = hobart_naive_to_utc_naive(booking.start_time) - timedelta(minutes=45)
    if thread_id:
        recent_sms = (
            db.query(Message)
            .filter(
                Message.thread_id == thread_id,
                Message.role == "customer",
                Message.at >= window_start_utc,
                Message.at <= now_utc,
            )
            .order_by(Message.at.desc())
            .first()
        )
        if recent_sms and recent_sms.text and _ETA_HINT_RE.search(recent_sms.text):
            return recent_sms.text, recent_sms.id, recent_sms.at

    session = (
        db.query(ArrivalSession)
        .filter(ArrivalSession.booking_id == booking.id)
        .order_by(ArrivalSession.created_at.desc())
        .first()
    )
    if session:
        recent_chat = (
            db.query(ArrivalChatMessage)
            .filter(
                ArrivalChatMessage.session_id == session.id,
                ArrivalChatMessage.sender == "client",
                ArrivalChatMessage.created_at >= window_start_utc,
            )
            .order_by(ArrivalChatMessage.created_at.desc())
            .first()
        )
        if recent_chat and recent_chat.text and _ETA_HINT_RE.search(recent_chat.text):
            return recent_chat.text, recent_chat.id, recent_chat.created_at
    return None


def _fail_case_closed(
    db: Session,
    *,
    case: AppointmentWorkflowCase,
    booking: CalendarEvent,
    error_reason: str,
    stage: str,
    now_utc: datetime,
) -> None:
    """Fail closed: send zero client SMS, mark case failed, log audit, post Assistant alert."""
    label = _scrub_text(booking.summary or f"Booking {booking.id}")
    scrubbed_err = _scrub_text(error_reason)
    ctx = _parse_json_dict(case.context_json)
    ctx["last_error"] = scrubbed_err
    ctx["last_error_stage"] = stage
    case.state = "failed"
    case.requires_user_attention = True
    case.context_json = json.dumps(ctx, ensure_ascii=False)
    case.updated_at = now_utc

    record_audit_log(
        db,
        booking_id=booking.id,
        case_id=case.id,
        event_type="error",
        actor="system",
        summary=f"Workflow failed closed during {stage} for {label}: {scrubbed_err}",
        details={"stage": stage, "error": scrubbed_err},
        created_at=now_utc,
    )
    _, event_spec = post_assistant_message(
        db,
        sender="assistant",
        text_body=(
            f"Automated workflow paused for {label} ({stage} failed: {scrubbed_err}). "
            "No client SMS was sent. Please review and take manual action."
        ),
        case_id=case.id,
        booking_id=booking.id,
        metadata={
            "caseState": "failed",
            "actions": [
                {"action": "send_followup", "label": "Retry Follow-Up", "caseId": case.id, "bookingId": booking.id, "style": "primary"},
                {"action": "dismiss", "label": "Dismiss", "caseId": case.id, "bookingId": booking.id, "style": "secondary"},
            ],
        },
        requires_alert=True,
        alert_title="Appointment Assistant Error",
        severity="urgent",
        action_required=True,
        created_at=now_utc,
    )
    db.commit()
    _emit_alert_event(event_spec)


def process_appointment_workflow_tick(now_utc: Optional[datetime] = None) -> int:
    """Run one deterministic monitoring pass over due scheduled bookings.

    Returns the number of bookings actively processed in this tick.
    """
    cfg = _dyn("load_user_app_config", load_user_app_config)()
    if not cfg.get("appointmentWorkflowEnabled"):
        return 0

    now = now_utc or _now_utc()
    now_hobart = to_hobart_naive(now.replace(tzinfo=timezone.utc))
    grace_minutes = int(cfg.get("appointmentGraceMinutes", 5))
    followup_interval = int(cfg.get("appointmentFollowupIntervalMinutes", 10))
    max_followups = int(cfg.get("appointmentMaxFollowups", 2))
    no_show_threshold = int(cfg.get("appointmentNoShowThresholdMinutes", 25))

    db_factory = _dyn("SessionLocal", SessionLocal)
    db: Session = db_factory()
    processed = 0
    try:
        candidates = (
            db.query(CalendarEvent)
            .filter(
                CalendarEvent.status == "scheduled",
                CalendarEvent.start_time >= now_hobart - timedelta(hours=2),
                CalendarEvent.start_time <= now_hobart + timedelta(hours=2),
            )
            .order_by(CalendarEvent.start_time.asc())
            .all()
        )

        for booking in candidates:
            start_utc = hobart_naive_to_utc_naive(booking.start_time)
            elapsed_minutes = (now - start_utc).total_seconds() / 60.0
            if elapsed_minutes < grace_minutes or elapsed_minutes > (no_show_threshold + 5):
                continue

            thread = _resolve_booking_thread(db, booking)
            thread_id = thread.id if thread else booking.thread_id
            account_key = booking.sms_account_key or (thread.sms_account_key if thread else "primary") or "primary"

            case = (
                db.query(AppointmentWorkflowCase)
                .filter(AppointmentWorkflowCase.booking_id == booking.id)
                .first()
            )
            if case is not None and case.state in TERMINAL_WORKFLOW_STATES:
                continue

            # Skip and close if customer has already arrived
            if _booking_has_arrived(db, booking, thread_id):
                if case is not None:
                    resolve_case_on_arrival(db, booking_id=booking.id, thread_id=thread_id)
                    processed += 1
                continue

            if case is None:
                case = AppointmentWorkflowCase(
                    id=str(uuid.uuid4()),
                    booking_id=booking.id,
                    thread_id=thread_id,
                    sms_account_key=account_key,
                    state="monitoring",
                    monitored_start_time=booking.start_time,
                    followup_count=0,
                    requires_user_attention=False,
                    created_at=now,
                    updated_at=now,
                )
                db.add(case)
                db.commit()
                db.refresh(case)
            elif thread_id and not case.thread_id:
                case.thread_id = thread_id
                db.commit()

            if not _acquire_case_lease(db, case.id, now):
                continue

            try:
                db.refresh(case)
                db.refresh(booking)
                if case.state in TERMINAL_WORKFLOW_STATES:
                    continue

                label = _scrub_text(booking.summary or f"Booking {booking.id}")

                # 1. No-show threshold
                if elapsed_minutes >= no_show_threshold:
                    case.state = "resolved_no_show"
                    case.requires_user_attention = True
                    case.next_followup_at = None
                    case.closed_at = now
                    case.updated_at = now
                    record_audit_log(
                        db,
                        booking_id=booking.id,
                        case_id=case.id,
                        event_type="no_show_flagged",
                        actor="system",
                        summary=f"Marked {label} as potential no-show after {int(elapsed_minutes)} min past start.",
                        details={"elapsedMinutes": round(elapsed_minutes, 1), "followupCount": case.followup_count},
                        created_at=now,
                    )
                    _, event_spec = post_assistant_message(
                        db,
                        sender="assistant",
                        text_body=(
                            f"{label} is now {int(elapsed_minutes)} minutes past start with no arrival confirmed. "
                            "Flagged as a no-show."
                        ),
                        case_id=case.id,
                        booking_id=booking.id,
                        metadata={
                            "caseState": "resolved_no_show",
                            "actions": [
                                {"action": "cancel_booking", "label": "Cancel Booking", "caseId": case.id, "bookingId": booking.id, "style": "danger"},
                                {"action": "dismiss", "label": "Dismiss", "caseId": case.id, "bookingId": booking.id, "style": "secondary"},
                            ],
                        },
                        requires_alert=True,
                        alert_title="Potential No-Show",
                        severity="urgent",
                        action_required=True,
                        created_at=now,
                    )
                    db.commit()
                    _emit_alert_event(event_spec)
                    processed += 1
                    continue

                # 2. Missing phone number -> escalate directly to Assistant thread
                if not (booking.customer_phone or "").strip():
                    if case.state != "awaiting_user_decision":
                        ctx = _parse_json_dict(case.context_json)
                        ctx["conflict_reason"] = "No customer phone number on file for automated outreach."
                        case.state = "awaiting_user_decision"
                        case.requires_user_attention = True
                        case.context_json = json.dumps(ctx, ensure_ascii=False)
                        case.updated_at = now
                        record_audit_log(
                            db,
                            booking_id=booking.id,
                            case_id=case.id,
                            event_type="escalated_no_phone",
                            actor="system",
                            summary=f"Cannot send automated SMS for {label}: no customer phone on file.",
                            created_at=now,
                        )
                        _, event_spec = post_assistant_message(
                            db,
                            sender="assistant",
                            text_body=(
                                f"{label} is {int(elapsed_minutes)} minutes past start, but no phone number is on file. "
                                "Please check in manually."
                            ),
                            case_id=case.id,
                            booking_id=booking.id,
                            metadata={"caseState": "awaiting_user_decision"},
                            requires_alert=True,
                            alert_title="Manual Check-In Needed",
                            severity="warning",
                            action_required=True,
                            created_at=now,
                        )
                        db.commit()
                        _emit_alert_event(event_spec)
                        processed += 1
                    continue

                # 3. Skip states awaiting manual action or already failed
                if case.state in ("awaiting_user_decision", "failed"):
                    continue

                # 4. Respect human takeover & blocked contacts
                if thread is not None and thread.state == "taken-over":
                    ctx = _parse_json_dict(case.context_json)
                    ctx["conflict_reason"] = "Thread is under human takeover; automated SMS skipped."
                    case.state = "awaiting_user_decision"
                    case.requires_user_attention = True
                    case.context_json = json.dumps(ctx, ensure_ascii=False)
                    case.updated_at = now
                    record_audit_log(
                        db,
                        booking_id=booking.id,
                        case_id=case.id,
                        event_type="human_takeover_escalated",
                        actor="system",
                        summary=f"Skipped automated outreach for {label} because thread is taken over.",
                        created_at=now,
                    )
                    _, event_spec = post_assistant_message(
                        db,
                        sender="assistant",
                        text_body=f"{label} is overdue, but the SMS thread is under manual takeover. Please follow up directly.",
                        case_id=case.id,
                        booking_id=booking.id,
                        metadata={"caseState": "awaiting_user_decision"},
                        requires_alert=True,
                        alert_title="Overdue Appointment (Manual Takeover)",
                        severity="warning",
                        action_required=True,
                        created_at=now,
                    )
                    db.commit()
                    _emit_alert_event(event_spec)
                    processed += 1
                    continue

                if is_contact_blocked(db, account_key, booking.customer_phone):
                    case.state = "awaiting_user_decision"
                    case.requires_user_attention = True
                    case.updated_at = now
                    record_audit_log(
                        db,
                        booking_id=booking.id,
                        case_id=case.id,
                        event_type="blocked_contact_escalated",
                        actor="system",
                        summary=f"Skipped automated outreach for {label}: contact is blocked.",
                        created_at=now,
                    )
                    _, event_spec = post_assistant_message(
                        db,
                        sender="assistant",
                        text_body=f"{label} is overdue, but the contact is blocked from automated SMS.",
                        case_id=case.id,
                        booking_id=booking.id,
                        metadata={"caseState": "awaiting_user_decision"},
                        requires_alert=True,
                        alert_title="Blocked Contact Overdue",
                        severity="warning",
                        action_required=True,
                        created_at=now,
                    )
                    db.commit()
                    _emit_alert_event(event_spec)
                    processed += 1
                    continue

                # 5. Context-aware check before first outreach: avoid duplicating an already-communicated ETA
                if case.followup_count == 0 and case.eta_communicated_at is None:
                    recent_eta = _find_recent_client_eta_message(db, booking, thread_id, now)
                    if recent_eta is not None and thread_id:
                        eta_text, eta_msg_id, eta_at = recent_eta
                        case.eta_communicated_at = eta_at
                        db.commit()
                        handle_client_workflow_reply(
                            db,
                            thread_id=thread_id,
                            body=eta_text,
                            message_id=eta_msg_id,
                            received_at_utc=eta_at,
                        )
                        processed += 1
                        continue

                # 6. Outreach / follow-up cadence
                should_send = False
                if case.followup_count == 0:
                    should_send = True
                elif (
                    case.followup_count < max_followups
                    and case.next_followup_at is not None
                    and now >= case.next_followup_at
                ):
                    should_send = True

                if not should_send:
                    continue

                attempt_num = int(case.followup_count or 0) + 1
                client_name, service_name, _ = _parse_summary_parts(booking.summary or "")
                start_label = booking.start_time.strftime("%I:%M %p").lstrip("0")
                sys_prompt = (
                    f"{TORI_FIRST_PERSON_SMS_PERSONA} "
                    "Draft a polite, concise SMS check-in for a client who is slightly late for their appointment. "
                    "Keep it under 180 characters, friendly, natural, and ask if they are still on their way "
                    "and for their ETA. Return ONLY the SMS text with no quotes or preamble."
                )
                usr_prompt = (
                    f"Client: {client_name or 'Client'}\n"
                    f"Service: {service_name or 'Appointment'}\n"
                    f"Scheduled start: {start_label}\n"
                    f"Minutes past start: {int(elapsed_minutes)}\n"
                    f"Follow-up number: {attempt_num} of {max_followups}"
                )
                try:
                    sms_text = _call_workflow_openai(
                        system_prompt=sys_prompt,
                        user_prompt=usr_prompt,
                        expect_json=False,
                    )
                except Exception as exc:
                    _fail_case_closed(
                        db,
                        case=case,
                        booking=booking,
                        error_reason=str(exc),
                        stage="outreach_generation",
                        now_utc=now,
                    )
                    processed += 1
                    continue

                idempotency_key = f"appt-wf:{case.id}:followup:{attempt_num}"
                ok, err_msg = _send_workflow_sms(
                    db,
                    phone=booking.customer_phone,
                    text_body=sms_text,
                    account_key=account_key,
                    thread_id=thread_id,
                    idempotency_key=idempotency_key,
                )
                if not ok:
                    _fail_case_closed(
                        db,
                        case=case,
                        booking=booking,
                        error_reason=err_msg or "SMS delivery failed",
                        stage="outreach_sms",
                        now_utc=now,
                    )
                    processed += 1
                    continue

                case.followup_count = attempt_num
                case.state = "awaiting_client_reply"
                case.last_client_contact_at = now
                case.next_followup_at = (
                    now + timedelta(minutes=followup_interval)
                    if attempt_num < max_followups
                    else None
                )
                case.updated_at = now
                event_type = "outreach_sent" if attempt_num == 1 else "followup_sent"
                record_audit_log(
                    db,
                    booking_id=booking.id,
                    case_id=case.id,
                    event_type=event_type,
                    actor="system",
                    summary=f"Sent check-in SMS #{attempt_num} for {label} ({int(elapsed_minutes)} min past start).",
                    details={"attempt": attempt_num, "elapsedMinutes": round(elapsed_minutes, 1)},
                    created_at=now,
                )
                post_assistant_message(
                    db,
                    sender="assistant",
                    text_body=f"Sent check-in SMS #{attempt_num} for {label} ({int(elapsed_minutes)} min past start). Waiting for client reply.",
                    case_id=case.id,
                    booking_id=booking.id,
                    metadata={"caseState": "awaiting_client_reply", "attempt": attempt_num},
                    requires_alert=False,
                    created_at=now,
                )
                db.commit()
                processed += 1
            finally:
                _release_case_lease(db, case.id)
    except Exception:
        db.rollback()
        logger.exception("Appointment workflow monitoring tick failed")
    finally:
        db.close()
    return processed


async def appointment_workflow_worker() -> None:
    """Background 15-second worker for autonomous appointment monitoring."""
    while True:
        await asyncio.to_thread(process_appointment_workflow_tick)
        await asyncio.sleep(APPOINTMENT_WORKFLOW_POLL_SECONDS)


def handle_client_workflow_reply(
    db: Session,
    *,
    thread_id: str,
    body: str,
    message_id: Optional[str] = None,
    received_at_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Process an inbound client SMS for a thread with an active AppointmentWorkflowCase."""
    now_utc = received_at_utc or _now_utc()
    case = (
        db.query(AppointmentWorkflowCase)
        .filter(
            AppointmentWorkflowCase.thread_id == thread_id,
            AppointmentWorkflowCase.state.in_(list(ACTIVE_WORKFLOW_STATES)),
            AppointmentWorkflowCase.closed_at.is_(None),
        )
        .order_by(AppointmentWorkflowCase.updated_at.desc())
        .first()
    )
    if case is None:
        return {"handled": False}

    booking = db.query(CalendarEvent).filter(CalendarEvent.id == case.booking_id).first()
    if booking is None:
        return {"handled": False}

    thread = db.query(Thread).filter(Thread.id == thread_id).first()
    label = _scrub_text(booking.summary or f"Booking {booking.id}")

    # 1. Arrival check first!
    if is_clear_customer_arrival(body or ""):
        resolve_case_on_arrival(db, booking_id=booking.id, thread_id=thread_id, actor="client")
        return {"handled": True, "outcome": "resolved_arrived", "caseId": case.id}

    # Record client reply into case context (phone-scrubbed)
    ctx = _parse_json_dict(case.context_json)
    ctx["last_client_reply"] = _scrub_text(body)
    ctx["last_client_reply_at"] = _format_utc_iso(now_utc)
    case.context_json = json.dumps(ctx, ensure_ascii=False)
    case.updated_at = now_utc

    # 2. Respect human takeover: never auto-reply to client
    if thread is not None and thread.state == "taken-over":
        case.requires_user_attention = True
        record_audit_log(
            db,
            booking_id=booking.id,
            case_id=case.id,
            event_type="client_reply_under_takeover",
            actor="client",
            summary=f"Client replied for {label} while thread is taken over: {_scrub_text(body)[:180]}",
            created_at=now_utc,
        )
        _, event_spec = post_assistant_message(
            db,
            sender="assistant",
            text_body=f"Client replied for {label} (manual takeover active, no auto-SMS sent): \"{_scrub_text(body)}\"",
            case_id=case.id,
            booking_id=booking.id,
            metadata={"caseState": case.state},
            requires_alert=True,
            alert_title="Client Reply (Takeover Active)",
            severity="warning",
            action_required=True,
            created_at=now_utc,
        )
        db.commit()
        _emit_alert_event(event_spec)
        return {"handled": True, "outcome": "taken_over_notified", "caseId": case.id}

    cfg = _dyn("load_user_app_config", load_user_app_config)()
    account_key = booking.sms_account_key or case.sms_account_key or "primary"
    now_hobart_aware = now_utc.replace(tzinfo=timezone.utc).astimezone(TZ_HOBART)
    duration_minutes = max(15, int((booking.end_time - booking.start_time).total_seconds() // 60))

    # 3. Classify reply via OpenAI outside all locks (fail closed on outage)
    system_prompt = (
        "You analyze a client's SMS reply about an overdue appointment and return STRICT JSON only:\n"
        '{\n'
        '  "intent": "running_late" | "accept_alternative" | "cancel" | "arrived" | "unclear",\n'
        '  "eta_minutes_from_now": integer or null,\n'
        '  "requested_start_iso": ISO-8601 Australia/Hobart datetime string or null,\n'
        '  "summary_for_staff": short staff summary without phone numbers,\n'
        '  "reply_to_client": short polite first-person SMS reply from Tori (<=180 chars) confirming or clarifying\n'
        '}\n'
        f"For `reply_to_client` ONLY: {TORI_FIRST_PERSON_SMS_PERSONA}\n"
        "Keep `summary_for_staff` concise and staff-facing without phone numbers.\n"
        "If the client says e.g. '15 mins away' or 'running 15 min late', set intent='running_late' "
        "and eta_minutes_from_now=15. If they give a clock time (e.g. '2:30'), set requested_start_iso "
        "using today's Australia/Hobart date."
    )
    user_prompt = (
        f"Current Australia/Hobart time: {now_hobart_aware.isoformat()}\n"
        f"Booking: {label}\n"
        f"Current booked slot: {format_hobart_iso(booking.start_time)} to {format_hobart_iso(booking.end_time)} ({duration_minutes} mins)\n"
        f"Proposed alternative (if any): {format_hobart_iso(case.proposed_start_time)}\n"
        f"Client SMS: {body}"
    )
    try:
        parsed = _call_workflow_openai(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            expect_json=True,
        )
    except Exception as exc:
        _fail_case_closed(
            db,
            case=case,
            booking=booking,
            error_reason=str(exc),
            stage="client_reply_analysis",
            now_utc=now_utc,
        )
        return {"handled": True, "outcome": "failed", "caseId": case.id}

    intent = str(parsed.get("intent") or "unclear").strip().lower()
    summary_for_staff = _scrub_text(parsed.get("summary_for_staff") or f"Client replied: {body}")
    reply_to_client = str(parsed.get("reply_to_client") or "").strip()

    if intent == "arrived":
        resolve_case_on_arrival(db, booking_id=booking.id, thread_id=thread_id, actor="client")
        return {"handled": True, "outcome": "resolved_arrived", "caseId": case.id}

    if intent == "cancel":
        case.state = "awaiting_user_decision"
        case.requires_user_attention = True
        case.updated_at = now_utc
        record_audit_log(
            db,
            booking_id=booking.id,
            case_id=case.id,
            event_type="client_requested_cancel",
            actor="client",
            summary=summary_for_staff,
            created_at=now_utc,
        )
        _, event_spec = post_assistant_message(
            db,
            sender="assistant",
            text_body=f"{label}: {summary_for_staff}. Would you like to cancel this booking?",
            case_id=case.id,
            booking_id=booking.id,
            metadata={
                "caseState": "awaiting_user_decision",
                "actions": [
                    {"action": "cancel_booking", "label": "Cancel Booking", "caseId": case.id, "bookingId": booking.id, "style": "danger"},
                    {"action": "keep_slot", "label": "Keep Slot", "caseId": case.id, "bookingId": booking.id, "style": "secondary"},
                ],
            },
            requires_alert=True,
            alert_title="Client Requested Cancellation",
            severity="urgent",
            action_required=True,
            created_at=now_utc,
        )
        db.commit()
        _emit_alert_event(event_spec)
        return {"handled": True, "outcome": "awaiting_user_decision", "caseId": case.id}

    # 4. Handle running_late / accept_alternative with ETA or requested start time
    eta_mins_raw = parsed.get("eta_minutes_from_now")
    req_iso = parsed.get("requested_start_iso")
    revised_start_aware: Optional[datetime] = None
    if req_iso:
        try:
            revised_start_aware = parse_business_datetime(str(req_iso))
        except Exception:
            revised_start_aware = None
    if revised_start_aware is None and eta_mins_raw is not None:
        try:
            eta_mins = max(1, int(eta_mins_raw))
            revised_start_aware = (now_hobart_aware + timedelta(minutes=eta_mins)).replace(second=0, microsecond=0)
            ctx["eta_minutes"] = eta_mins
        except (TypeError, ValueError):
            revised_start_aware = None
    if revised_start_aware is None and intent == "accept_alternative" and case.proposed_start_time is not None:
        revised_start_aware = case.proposed_start_time.replace(tzinfo=TZ_HOBART)

    if intent in ("running_late", "accept_alternative") and revised_start_aware is not None:
        # Use the workflow clock for the processing-time floor as well as for
        # monitoring.  Mixing in the host wall clock makes replayed inbound
        # events jump to an unrelated date and can bypass real slot conflicts.
        biz_now = _now_utc().replace(tzinfo=timezone.utc).astimezone(TZ_HOBART)
        min_start = max(now_hobart_aware, biz_now).replace(second=0, microsecond=0)
        if revised_start_aware < min_start:
            revised_start_aware = min_start + timedelta(minutes=1)
        revised_end_aware = revised_start_aware + timedelta(minutes=duration_minutes)

        include_buffers = not bool(cfg.get("appointmentIgnoreBufferOnLateReschedule", True))
        auto_reschedule = bool(cfg.get("appointmentAutoRescheduleEnabled", True))

        case.eta_time = revised_start_aware.replace(tzinfo=None)
        case.eta_communicated_at = now_utc
        case.context_json = json.dumps(ctx, ensure_ascii=False)
        db.commit()

        if auto_reschedule:
            ok_resched, conflict_err = _execute_reschedule_under_lock(
                db,
                booking=booking,
                case=case,
                new_start_aware=revised_start_aware,
                duration_minutes=duration_minutes,
                include_buffers=include_buffers,
                now_utc=now_utc,
            )
            if ok_resched:
                # Released CALENDAR_MUTATION_LOCK -> clear reminder, emit refresh, send SMS under OUTBOUND_SMS_SEND_LOCK
                _clear_booking_reminder_marker(booking.id)
                pub_fn = _dyn("publish_user_event", publish_user_event)
                pub_fn(
                    "calendar_refresh",
                    {"bookingId": booking.id, "reason": "auto_rescheduled"},
                )

                confirm_sms = reply_to_client
                if confirm_sms and (booking.customer_phone or "").strip():
                    sms_ok, sms_err = _send_workflow_sms(
                        db,
                        phone=booking.customer_phone,
                        text_body=confirm_sms,
                        account_key=account_key,
                        thread_id=thread_id,
                        idempotency_key=f"appt-wf:{case.id}:resched:{int(now_utc.timestamp())}",
                    )
                    if not sms_ok:
                        record_audit_log(
                            db,
                            booking_id=booking.id,
                            case_id=case.id,
                            event_type="sms_delivery_failed",
                            actor="system",
                            summary=f"Rescheduled {label} but confirmation SMS failed: {sms_err}",
                            created_at=now_utc,
                        )

                new_time_str = revised_start_aware.strftime("%I:%M %p").lstrip("0")
                record_audit_log(
                    db,
                    booking_id=booking.id,
                    case_id=case.id,
                    event_type="auto_rescheduled",
                    actor="system",
                    summary=f"Auto-rescheduled {label} to {new_time_str} (ignore_buffer={not include_buffers}).",
                    details={
                        "newStartTime": revised_start_aware.isoformat(),
                        "newEndTime": revised_end_aware.isoformat(),
                        "includeBuffers": include_buffers,
                    },
                    created_at=now_utc,
                )
                _, event_spec = post_assistant_message(
                    db,
                    sender="assistant",
                    text_body=(
                        f"Auto-rescheduled {label} to {new_time_str} based on client ETA. "
                        "Continuous monitoring reset for the updated start time."
                    ),
                    case_id=case.id,
                    booking_id=booking.id,
                    metadata={
                        "caseState": "monitoring",
                        "proposedStartTime": revised_start_aware.isoformat(),
                        "proposedEndTime": revised_end_aware.isoformat(),
                    },
                    requires_alert=True,
                    alert_title="Appointment Auto-Rescheduled",
                    severity="info",
                    action_required=False,
                    created_at=now_utc,
                )
                db.commit()
                _emit_alert_event(event_spec)
                return {
                    "handled": True,
                    "outcome": "auto_rescheduled",
                    "caseId": case.id,
                    "newStartTime": revised_start_aware.isoformat(),
                }

            # Conflict detected: find alternative conflict-free slots without disturbing confirmed bookings
            alternatives = _find_alternative_slots(
                db,
                booking,
                revised_start_aware,
                duration_minutes,
                account_key,
                include_buffers=include_buffers,
                now_utc=now_utc,
            )
            ctx = _parse_json_dict(case.context_json)
            ctx["conflict_reason"] = _scrub_text(conflict_err or "Requested time conflicts with another booking.")
            ctx["alternative_slots"] = [
                {"start": s.isoformat(), "end": e.isoformat()} for s, e in alternatives
            ]
            case.context_json = json.dumps(ctx, ensure_ascii=False)
            if alternatives:
                case.proposed_start_time = alternatives[0][0].replace(tzinfo=None)
                case.proposed_end_time = alternatives[0][1].replace(tzinfo=None)

            escalate = bool(cfg.get("appointmentEscalateOnConflict", True))
            case.state = "awaiting_user_decision" if escalate or not alternatives else "negotiating"
            case.requires_user_attention = bool(escalate or not alternatives)
            case.updated_at = now_utc

            if alternatives and (booking.customer_phone or "").strip():
                alt_labels = ", ".join(s.strftime("%I:%M %p").lstrip("0") for s, _ in alternatives)
                try:
                    neg_sms = _call_workflow_openai(
                        system_prompt=(
                            f"{TORI_FIRST_PERSON_SMS_PERSONA} "
                            "Draft a polite, concise SMS (<=200 chars) explaining that the requested late time "
                            "conflicts with another confirmed booking, and offer the exact alternative times listed. "
                            "Return ONLY the SMS text."
                        ),
                        user_prompt=(
                            f"Booking: {label}\n"
                            f"Requested time: {revised_start_aware.strftime('%I:%M %p').lstrip('0')}\n"
                            f"Available alternative times today: {alt_labels}"
                        ),
                        expect_json=False,
                    )
                except Exception as exc:
                    _fail_case_closed(
                        db,
                        case=case,
                        booking=booking,
                        error_reason=str(exc),
                        stage="conflict_negotiation_generation",
                        now_utc=now_utc,
                    )
                    return {"handled": True, "outcome": "failed", "caseId": case.id}

                sms_ok, sms_err = _send_workflow_sms(
                    db,
                    phone=booking.customer_phone,
                    text_body=neg_sms,
                    account_key=account_key,
                    thread_id=thread_id,
                    idempotency_key=f"appt-wf:{case.id}:conflict:{int(now_utc.timestamp())}",
                )
                if not sms_ok:
                    _fail_case_closed(
                        db,
                        case=case,
                        booking=booking,
                        error_reason=sms_err or "SMS delivery failed",
                        stage="conflict_negotiation_sms",
                        now_utc=now_utc,
                    )
                    return {"handled": True, "outcome": "failed", "caseId": case.id}

            actions: List[Dict[str, Any]] = []
            if alternatives:
                actions.append({
                    "action": "approve_reschedule",
                    "label": f"Move to {alternatives[0][0].strftime('%I:%M %p').lstrip('0')}",
                    "caseId": case.id,
                    "bookingId": booking.id,
                    "proposedStartTime": alternatives[0][0].isoformat(),
                    "style": "primary",
                })
            actions.extend([
                {"action": "keep_slot", "label": "Keep Current Slot", "caseId": case.id, "bookingId": booking.id, "style": "secondary"},
                {"action": "cancel_booking", "label": "Cancel Booking", "caseId": case.id, "bookingId": booking.id, "style": "danger"},
            ])

            alt_text = (
                " Offered alternatives: " + ", ".join(s.strftime("%I:%M %p").lstrip("0") for s, _ in alternatives) + "."
                if alternatives
                else " No conflict-free alternatives found today."
            )
            record_audit_log(
                db,
                booking_id=booking.id,
                case_id=case.id,
                event_type="conflict_detected",
                actor="system",
                summary=f"Conflict rescheduling {label}: {ctx['conflict_reason']}.{alt_text}",
                details={"conflictReason": ctx["conflict_reason"], "alternatives": ctx["alternative_slots"]},
                created_at=now_utc,
            )
            _, event_spec = post_assistant_message(
                db,
                sender="assistant",
                text_body=f"Conflict for {label}: {ctx['conflict_reason']}.{alt_text}",
                case_id=case.id,
                booking_id=booking.id,
                metadata={
                    "caseState": case.state,
                    "actions": actions,
                    "proposedStartTime": alternatives[0][0].isoformat() if alternatives else None,
                    "proposedEndTime": alternatives[0][1].isoformat() if alternatives else None,
                },
                requires_alert=True,
                alert_title="Reschedule Conflict — Decision Needed",
                severity="urgent",
                action_required=True,
                created_at=now_utc,
            )
            db.commit()
            _emit_alert_event(event_spec)
            return {
                "handled": True,
                "outcome": "conflict_escalated",
                "caseId": case.id,
                "alternatives": ctx["alternative_slots"],
            }

        # Auto-reschedule disabled -> propose and escalate for staff approval
        case.proposed_start_time = revised_start_aware.replace(tzinfo=None)
        case.proposed_end_time = revised_end_aware.replace(tzinfo=None)
        case.state = "awaiting_user_decision"
        case.requires_user_attention = True
        case.updated_at = now_utc
        new_time_str = revised_start_aware.strftime("%I:%M %p").lstrip("0")
        record_audit_log(
            db,
            booking_id=booking.id,
            case_id=case.id,
            event_type="reschedule_proposed",
            actor="client",
            summary=f"Client requested late start at {new_time_str} for {label}; awaiting staff approval.",
            created_at=now_utc,
        )
        _, event_spec = post_assistant_message(
            db,
            sender="assistant",
            text_body=f"Client requested moving {label} to {new_time_str}. Approve reschedule?",
            case_id=case.id,
            booking_id=booking.id,
            metadata={
                "caseState": "awaiting_user_decision",
                "proposedStartTime": revised_start_aware.isoformat(),
                "proposedEndTime": revised_end_aware.isoformat(),
                "actions": [
                    {
                        "action": "approve_reschedule",
                        "label": f"Approve {new_time_str}",
                        "caseId": case.id,
                        "bookingId": booking.id,
                        "proposedStartTime": revised_start_aware.isoformat(),
                        "style": "primary",
                    },
                    {"action": "reject_reschedule", "label": "Reject", "caseId": case.id, "bookingId": booking.id, "style": "secondary"},
                ],
            },
            requires_alert=True,
            alert_title="Reschedule Approval Needed",
            severity="warning",
            action_required=True,
            created_at=now_utc,
        )
        db.commit()
        _emit_alert_event(event_spec)
        return {"handled": True, "outcome": "awaiting_approval", "caseId": case.id}

    # 5. Unclear client reply -> escalate to Assistant thread
    case.state = "awaiting_user_decision"
    case.requires_user_attention = True
    case.updated_at = now_utc
    record_audit_log(
        db,
        booking_id=booking.id,
        case_id=case.id,
        event_type="client_reply_unclear",
        actor="client",
        summary=summary_for_staff,
        created_at=now_utc,
    )
    _, event_spec = post_assistant_message(
        db,
        sender="assistant",
        text_body=f"Client replied for {label}: \"{_scrub_text(body)}\". {summary_for_staff}",
        case_id=case.id,
        booking_id=booking.id,
        metadata={
            "caseState": "awaiting_user_decision",
            "actions": [
                {"action": "send_followup", "label": "Send Follow-Up", "caseId": case.id, "bookingId": booking.id, "style": "primary"},
                {"action": "keep_slot", "label": "Keep Slot", "caseId": case.id, "bookingId": booking.id, "style": "secondary"},
            ],
        },
        requires_alert=True,
        alert_title="Client Reply Needs Review",
        severity="warning",
        action_required=True,
        created_at=now_utc,
    )
    db.commit()
    _emit_alert_event(event_spec)
    return {"handled": True, "outcome": "unclear_escalated", "caseId": case.id}


def _get_or_create_workflow_case(
    db: Session,
    booking: CalendarEvent,
    now_utc: datetime,
) -> AppointmentWorkflowCase:
    """Return an existing AppointmentWorkflowCase for `booking`, or create one on demand."""
    case = (
        db.query(AppointmentWorkflowCase)
        .filter(AppointmentWorkflowCase.booking_id == booking.id)
        .first()
    )
    thread = _resolve_booking_thread(db, booking)
    thread_id = thread.id if thread else booking.thread_id
    account_key = booking.sms_account_key or (thread.sms_account_key if thread else "primary") or "primary"

    if case is None:
        case = AppointmentWorkflowCase(
            id=str(uuid.uuid4()),
            booking_id=booking.id,
            thread_id=thread_id,
            sms_account_key=account_key,
            state="monitoring",
            monitored_start_time=booking.start_time,
            followup_count=0,
            requires_user_attention=False,
            created_at=now_utc,
            updated_at=now_utc,
        )
        db.add(case)
        db.commit()
        db.refresh(case)
    elif thread_id and not case.thread_id:
        case.thread_id = thread_id
        case.updated_at = now_utc
        db.commit()
        db.refresh(case)

    return case


def _build_enquiry_booking_snapshots(
    db: Session,
    bookings: List[CalendarEvent],
    now_utc: datetime,
    now_hobart: datetime,
    cfg: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """Build deterministic, phone-scrubbed live booking snapshots with exact timing status."""
    settings = _extract_workflow_settings(cfg)
    no_show_window = max(int(settings["appointmentNoShowThresholdMinutes"]), 30)
    grace_minutes = int(settings["appointmentGraceMinutes"])
    workflow_enabled = bool(settings["appointmentWorkflowEnabled"])

    booking_snapshots: List[Dict[str, Any]] = []
    for b in bookings:
        sess = (
            db.query(ArrivalSession)
            .filter(ArrivalSession.booking_id == b.id)
            .order_by(ArrivalSession.created_at.desc())
            .first()
        )
        case = (
            db.query(AppointmentWorkflowCase)
            .filter(AppointmentWorkflowCase.booking_id == b.id)
            .first()
        )
        thread = _resolve_booking_thread(db, b)
        recent_msgs: List[Dict[str, Any]] = []
        if thread:
            rows = (
                db.query(Message)
                .filter(Message.thread_id == thread.id)
                .order_by(Message.at.desc())
                .limit(5)
                .all()
            )
            for m in reversed(rows):
                recent_msgs.append({
                    "role": m.role,
                    "text": _scrub_text(m.text),
                    "at": _format_utc_iso(m.at),
                })
        audits = (
            db.query(AppointmentAuditLog)
            .filter(AppointmentAuditLog.booking_id == b.id)
            .order_by(AppointmentAuditLog.created_at.desc())
            .limit(5)
            .all()
        )

        arrival_status = sess.status if sess else "none"
        arrived_at = sess.activated_at if sess and sess.activated_at else None
        is_checked_in = bool(arrival_status in {"arrived", "active"} or arrived_at is not None)

        start_utc = hobart_naive_to_utc_naive(b.start_time)
        end_utc = hobart_naive_to_utc_naive(b.end_time)

        minutes_until_start = (
            int(round((start_utc - now_utc).total_seconds() / 60.0))
            if start_utc > now_utc
            else 0
        )
        minutes_overdue = (
            int(round((now_utc - start_utc).total_seconds() / 60.0))
            if (now_utc >= start_utc and not is_checked_in)
            else 0
        )

        if (b.status or "").lower() in {"cancelled", "canceled"}:
            timing_status = "cancelled"
        elif now_utc < start_utc:
            timing_status = "upcoming"
        elif start_utc <= now_utc < end_utc and is_checked_in:
            timing_status = "in_progress_checked_in"
        elif (
            not is_checked_in
            and now_utc >= start_utc
            and (now_utc < end_utc or minutes_overdue <= no_show_window)
        ):
            timing_status = "overdue_not_checked_in"
        elif now_utc >= end_utc and is_checked_in:
            timing_status = "past_completed"
        else:
            timing_status = "past_not_checked_in"

        has_customer_phone = bool((b.customer_phone or "").strip())
        not_contacted_yet = case is None or (
            int(case.followup_count or 0) == 0 and case.last_client_contact_at is None
        )
        auto_followup_due_in_minutes: Optional[int] = (
            max(0, grace_minutes - minutes_overdue)
            if (
                timing_status == "overdue_not_checked_in"
                and workflow_enabled
                and not_contacted_yet
            )
            else None
        )

        booking_snapshots.append({
            "bookingId": b.id,
            "summary": _scrub_text(b.summary),
            "status": b.status,
            "startTime": format_hobart_iso(b.start_time),
            "endTime": format_hobart_iso(b.end_time),
            "timingStatus": timing_status,
            "isCheckedIn": is_checked_in,
            "minutesUntilStart": minutes_until_start,
            "minutesOverdue": minutes_overdue,
            "hasCustomerPhone": has_customer_phone,
            "autoFollowupDueInMinutes": auto_followup_due_in_minutes,
            "arrivalStatus": arrival_status,
            "arrivedAt": _format_utc_iso(arrived_at) if arrived_at else None,
            "workflowCase": serialize_workflow_case(db, case, cfg=cfg) if case else None,
            "recentMessages": recent_msgs,
            "recentAudit": [serialize_audit_log(a) for a in reversed(audits)],
        })

    return booking_snapshots


def handle_user_enquiry_message(
    db: Session,
    *,
    message: str,
    booking_id: Optional[str] = None,
    sender_role: str = "user",
) -> Dict[str, Any]:
    """Answer a natural-language staff/user enquiry using deterministic live DB context + OpenAI."""
    now_utc = _now_utc()
    now_hobart = to_hobart_naive(now_utc.replace(tzinfo=timezone.utc))
    cfg = _dyn("load_user_app_config", load_user_app_config)()
    if sender_role == "user" and not bool(cfg.get("userAssistantAiEnabled", True)):
        raise UserAssistantDisabledError("Assistant AI responses are currently turned off by admin.")
    settings = _extract_workflow_settings(cfg)

    user_msg, _ = post_assistant_message(
        db,
        sender=sender_role,
        text_body=message,
        booking_id=booking_id,
        requires_alert=False,
        created_at=now_utc,
    )
    db.commit()
    db.refresh(user_msg)

    bookings_q = db.query(CalendarEvent)
    if booking_id:
        bookings = bookings_q.filter(CalendarEvent.id == booking_id).all()
    else:
        day_start = now_hobart.replace(hour=0, minute=0, second=0, microsecond=0)
        day_end = day_start + timedelta(days=2)
        bookings = (
            bookings_q.filter(
                CalendarEvent.start_time >= day_start - timedelta(hours=6),
                CalendarEvent.start_time <= day_end,
            )
            .order_by(CalendarEvent.start_time.asc())
            .limit(20)
            .all()
        )

    booking_snapshots = _build_enquiry_booking_snapshots(db, bookings, now_utc, now_hobart, cfg)

    history_rows = (
        db.query(AppointmentAssistantMessage)
        .filter(AppointmentAssistantMessage.id != user_msg.id)
        .order_by(AppointmentAssistantMessage.created_at.desc())
        .limit(8)
        .all()
    )
    history_rows.reverse()
    recent_conversation = [
        {
            "sender": (row.sender or "assistant").lower(),
            "text": _scrub_text(row.text),
            "bookingId": row.booking_id,
            "caseId": row.case_id,
            "createdAt": _format_utc_iso(row.created_at),
        }
        for row in history_rows
    ]

    overdue_not_checked_in_count = sum(
        1 for s in booking_snapshots if s["timingStatus"] == "overdue_not_checked_in"
    )
    upcoming_count = sum(
        1 for s in booking_snapshots if s["timingStatus"] == "upcoming"
    )

    enquiry_payload = {
        "currentLocalTime": format_hobart_iso(now_hobart),
        "workflowEnabled": settings["appointmentWorkflowEnabled"],
        "graceMinutes": settings["appointmentGraceMinutes"],
        "overdueNotCheckedInCount": overdue_not_checked_in_count,
        "upcomingCount": upcoming_count,
        "bookings": booking_snapshots,
        "recentConversation": recent_conversation,
        "staffMessage": _scrub_text(message),
    }

    system_prompt = (
        "You are the Appointment Assistant helping staff check on bookings, late clients, ETAs, "
        "arrival check-ins, and reschedules. Answer clearly and concisely using ONLY the verified "
        "live data provided. Never invent bookings, ETAs, or phone numbers, and never include raw phone numbers.\n\n"
        "MANDATORY REPORTING RULES:\n"
        "1. Whenever ANY booking has timingStatus == \"overdue_not_checked_in\", ALWAYS report it FIRST "
        "(include client name, scheduled time, exact minutesOverdue, arrivalStatus, and whether auto-follow-up "
        "is still in its grace period using autoFollowupDueInMinutes or if workflowEnabled is false), and THEN "
        "mention the next \"upcoming\" booking.\n"
        "2. When an \"overdue_not_checked_in\" booking has hasCustomerPhone == true and has not just been contacted "
        "(workflowCase is null or followupCount == 0), concisely offer to message them to check on their ETA.\n"
        "3. Use recentConversation to understand short staff confirmations (e.g. \"yes\", \"go ahead\", \"message them\").\n\n"
        "RESPONSE FORMAT (STRICT JSON ONLY, NO MARKDOWN FENCES):\n"
        "{\"reply\": \"<concise answer>\", \"action\": null | {\"type\": \"send_followup\", \"bookingId\": \"<id>\", \"note\": \"<optional context>\"}}\n\n"
        "CRITICAL ACTION RULE:\n"
        "- Only emit \"action\" with type=\"send_followup\" when the staff member EXPLICITLY asks or confirms in "
        "the current staffMessage to message/text/follow up with that specific client.\n"
        "- NEVER emit \"action\" on a read-only question or status check — set \"action\": null."
    )

    try:
        ai_payload = _call_workflow_openai(
            system_prompt=system_prompt,
            user_prompt=json.dumps(enquiry_payload, ensure_ascii=False),
            expect_json=True,
        )
        if not isinstance(ai_payload, dict):
            raise ValueError("OpenAI enquiry response must be a JSON object.")
        raw_reply = ai_payload.get("reply")
        if not isinstance(raw_reply, str) or not raw_reply.strip():
            raise ValueError("OpenAI enquiry response missing non-empty 'reply'.")
        reply_text = _scrub_text(raw_reply)
        if not reply_text:
            raise ValueError("OpenAI enquiry response 'reply' is empty.")
        raw_action = ai_payload.get("action")
        if raw_action is not None and not isinstance(raw_action, dict):
            raise ValueError("OpenAI enquiry response 'action' must be null or an object.")
    except Exception as exc:
        err_text = f"Appointment Assistant is unavailable right now ({_scrub_text(str(exc))})."
        logger.warning("Appointment Assistant enquiry failed closed: %s", type(exc).__name__)
        if booking_id:
            record_audit_log(
                db,
                booking_id=booking_id,
                event_type="error",
                actor=sender_role,
                summary=f"Enquiry failed closed: {_scrub_text(str(exc))}",
                created_at=_now_utc(),
            )
        post_assistant_message(
            db,
            sender="assistant",
            text_body=err_text,
            booking_id=booking_id,
            metadata={"error": True},
            requires_alert=False,
            created_at=_now_utc(),
        )
        db.commit()
        raise HTTPException(status_code=503, detail=err_text) from exc

    assistant_msg: Optional[AppointmentAssistantMessage] = None
    if isinstance(raw_action, dict) and (raw_action.get("type") or "").strip().lower() == "send_followup":
        target_booking_id = str(raw_action.get("bookingId") or "").strip()
        bookings_by_id = {b.id: b for b in bookings}
        target_booking = bookings_by_id.get(target_booking_id)
        if target_booking is not None:
            case = _get_or_create_workflow_case(db, target_booking, _now_utc())
            action_note = (
                _scrub_text(raw_action.get("note"))
                if raw_action.get("note")
                else f"Staff requested follow-up in chat: {_scrub_text(message)}"
            )
            action_result = execute_user_case_action(
                db,
                case_id=case.id,
                action="send_followup",
                note=action_note,
                actor_role=sender_role,
            )
            action_msg_id = (action_result.get("assistantMessage") or {}).get("id")
            if action_msg_id:
                assistant_msg = (
                    db.query(AppointmentAssistantMessage)
                    .filter(AppointmentAssistantMessage.id == action_msg_id)
                    .first()
                )
            confirm_text = (action_result.get("assistantMessage") or {}).get("text") or ""
            combined_text = (
                reply_text
                if (not confirm_text or confirm_text.lower() in reply_text.lower())
                else f"{reply_text}\n\n{confirm_text}"
            )
            if assistant_msg is not None:
                assistant_msg.text = _scrub_text(combined_text)
                meta = _parse_json_dict(assistant_msg.metadata_json)
                meta["executedAction"] = "send_followup"
                meta["actionBookingId"] = target_booking.id
                assistant_msg.metadata_json = json.dumps(sanitize_user_payload(meta), ensure_ascii=False)
                db.commit()
                db.refresh(assistant_msg)
            else:
                assistant_msg, _ = post_assistant_message(
                    db,
                    sender="assistant",
                    text_body=combined_text,
                    case_id=case.id,
                    booking_id=target_booking.id,
                    metadata={
                        "caseState": "awaiting_client_reply",
                        "executedAction": "send_followup",
                        "actionBookingId": target_booking.id,
                    },
                    requires_alert=False,
                    created_at=_now_utc(),
                )
                db.commit()
                db.refresh(assistant_msg)
        else:
            logger.warning(
                "Appointment Assistant emitted send_followup for unverified bookingId=%s; skipping SMS.",
                _scrub_text(target_booking_id),
            )
            reply_text = (
                f"{reply_text}\n\n"
                "(No SMS was sent because the referenced booking could not be verified.)"
            )

    if assistant_msg is None:
        assistant_msg, _ = post_assistant_message(
            db,
            sender="assistant",
            text_body=reply_text,
            booking_id=booking_id,
            requires_alert=False,
            created_at=_now_utc(),
        )
        db.commit()
        db.refresh(assistant_msg)

    state = get_assistant_thread_state(db, limit=1)
    return {
        "userMessage": serialize_assistant_message(db, user_msg),
        "assistantMessage": serialize_assistant_message(db, assistant_msg),
        "cases": state["cases"],
        "activeAlerts": state["activeAlerts"],
    }


def execute_user_case_action(
    db: Session,
    *,
    case_id: str,
    action: str,
    proposed_start_time: Optional[str] = None,
    note: Optional[str] = None,
    actor_role: str = "user",
) -> Dict[str, Any]:
    """Execute a staff/user quick action on an AppointmentWorkflowCase."""
    normalized_action = (action or "").strip().lower()
    if normalized_action not in SUPPORTED_CASE_ACTIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported action '{action}'. Supported: {', '.join(sorted(SUPPORTED_CASE_ACTIONS))}.",
        )

    case = db.query(AppointmentWorkflowCase).filter(AppointmentWorkflowCase.id == case_id).first()
    if case is None:
        raise HTTPException(status_code=404, detail="Appointment workflow case not found.")

    booking = db.query(CalendarEvent).filter(CalendarEvent.id == case.booking_id).first()
    if booking is None:
        raise HTTPException(status_code=404, detail="Booking not found for workflow case.")

    now_utc = _now_utc()
    cfg = _dyn("load_user_app_config", load_user_app_config)()
    if (
        actor_role == "user"
        and normalized_action == "send_followup"
        and not bool(cfg.get("userAssistantAiEnabled", True))
    ):
        raise UserAssistantDisabledError("Assistant AI responses are currently turned off by admin.")
    label = _scrub_text(booking.summary or f"Booking {booking.id}")
    account_key = booking.sms_account_key or case.sms_account_key or "primary"
    scrubbed_note = _scrub_text(note) if note else None

    if normalized_action == "approve_reschedule":
        target_start_aware: Optional[datetime] = None
        if proposed_start_time:
            try:
                target_start_aware = parse_business_datetime(proposed_start_time)
            except Exception as exc:
                raise HTTPException(status_code=422, detail="Invalid proposedStartTime.") from exc
        elif case.proposed_start_time is not None:
            target_start_aware = case.proposed_start_time.replace(tzinfo=TZ_HOBART)
        elif case.eta_time is not None:
            target_start_aware = case.eta_time.replace(tzinfo=TZ_HOBART)
        else:
            raise HTTPException(status_code=400, detail="No proposed start time is available for this case.")

        duration_minutes = max(15, int((booking.end_time - booking.start_time).total_seconds() // 60))
        include_buffers = not bool(cfg.get("appointmentIgnoreBufferOnLateReschedule", True))
        ok_resched, err_msg = _execute_reschedule_under_lock(
            db,
            booking=booking,
            case=case,
            new_start_aware=target_start_aware,
            duration_minutes=duration_minutes,
            include_buffers=include_buffers,
            now_utc=now_utc,
        )
        if not ok_resched:
            raise HTTPException(status_code=409, detail=_scrub_text(err_msg or "Could not reschedule booking."))

        _clear_booking_reminder_marker(booking.id)
        _dyn("publish_user_event", publish_user_event)(
            "calendar_refresh",
            {"bookingId": booking.id, "reason": "manual_reschedule_approved"},
        )

        new_time_str = target_start_aware.strftime("%I:%M %p").lstrip("0")
        record_audit_log(
            db,
            booking_id=booking.id,
            case_id=case.id,
            event_type="manual_reschedule_approved",
            actor=actor_role,
            summary=f"Approved reschedule for {label} to {new_time_str}.",
            details={"newStartTime": target_start_aware.isoformat(), "note": scrubbed_note},
            created_at=now_utc,
        )
        assistant_msg, _ = post_assistant_message(
            db,
            sender="assistant",
            text_body=f"Rescheduled {label} to {new_time_str}. Monitoring reset for the new start time.",
            case_id=case.id,
            booking_id=booking.id,
            metadata={"caseState": "monitoring"},
            requires_alert=False,
            created_at=now_utc,
        )
        db.commit()
        db.refresh(case)
        db.refresh(assistant_msg)

    elif normalized_action == "reject_reschedule":
        case.proposed_start_time = None
        case.proposed_end_time = None
        case.state = "monitoring"
        case.requires_user_attention = False
        case.updated_at = now_utc
        record_audit_log(
            db,
            booking_id=booking.id,
            case_id=case.id,
            event_type="reschedule_rejected",
            actor=actor_role,
            summary=f"Rejected proposed reschedule for {label}.",
            details={"note": scrubbed_note},
            created_at=now_utc,
        )
        assistant_msg, _ = post_assistant_message(
            db,
            sender="assistant",
            text_body=f"Rejected proposed reschedule for {label}. Keeping current slot.",
            case_id=case.id,
            booking_id=booking.id,
            metadata={"caseState": "monitoring"},
            requires_alert=False,
            created_at=now_utc,
        )
        db.commit()
        db.refresh(case)
        db.refresh(assistant_msg)

    elif normalized_action == "send_followup":
        if not (booking.customer_phone or "").strip():
            raise HTTPException(status_code=400, detail="No customer phone number on file for this booking.")
        try:
            sms_text = _call_workflow_openai(
                system_prompt=(
                    f"{TORI_FIRST_PERSON_SMS_PERSONA} "
                    "Draft a polite, concise follow-up SMS (<=180 chars) checking in on a client for their "
                    "appointment and asking for their ETA. Return ONLY the SMS text."
                ),
                user_prompt=f"Booking: {label}\nExtra context: {scrubbed_note or 'Manual follow-up requested by staff.'}",
                expect_json=False,
            )
        except Exception as exc:
            _fail_case_closed(
                db,
                case=case,
                booking=booking,
                error_reason=str(exc),
                stage="manual_followup_generation",
                now_utc=now_utc,
            )
            raise HTTPException(status_code=503, detail=f"OpenAI unavailable: {_scrub_text(str(exc))}") from exc

        ok_sms, sms_err = _send_workflow_sms(
            db,
            phone=booking.customer_phone,
            text_body=sms_text,
            account_key=account_key,
            thread_id=case.thread_id,
            idempotency_key=f"appt-wf:{case.id}:manual-followup:{int(now_utc.timestamp())}",
        )
        if not ok_sms:
            raise HTTPException(status_code=502, detail=_scrub_text(sms_err or "Failed to send follow-up SMS."))

        case.followup_count = int(case.followup_count or 0) + 1
        case.last_client_contact_at = now_utc
        case.state = "awaiting_client_reply"
        case.requires_user_attention = False
        case.updated_at = now_utc
        record_audit_log(
            db,
            booking_id=booking.id,
            case_id=case.id,
            event_type="manual_followup_sent",
            actor=actor_role,
            summary=f"Sent manual follow-up SMS for {label}.",
            details={"note": scrubbed_note},
            created_at=now_utc,
        )
        assistant_msg, _ = post_assistant_message(
            db,
            sender="assistant",
            text_body=f"Sent follow-up SMS for {label}. Waiting for client reply.",
            case_id=case.id,
            booking_id=booking.id,
            metadata={"caseState": "awaiting_client_reply"},
            requires_alert=False,
            created_at=now_utc,
        )
        db.commit()
        db.refresh(case)
        db.refresh(assistant_msg)

    elif normalized_action == "keep_slot":
        case.proposed_start_time = None
        case.proposed_end_time = None
        case.state = "monitoring"
        case.requires_user_attention = False
        case.updated_at = now_utc
        record_audit_log(
            db,
            booking_id=booking.id,
            case_id=case.id,
            event_type="slot_kept",
            actor=actor_role,
            summary=f"Kept original slot for {label}.",
            details={"note": scrubbed_note},
            created_at=now_utc,
        )
        assistant_msg, _ = post_assistant_message(
            db,
            sender="assistant",
            text_body=f"Kept original slot for {label}.",
            case_id=case.id,
            booking_id=booking.id,
            metadata={"caseState": "monitoring"},
            requires_alert=False,
            created_at=now_utc,
        )
        db.commit()
        db.refresh(case)
        db.refresh(assistant_msg)

    elif normalized_action == "cancel_booking":
        cal_lock = _dyn("CALENDAR_MUTATION_LOCK", CALENDAR_MUTATION_LOCK)
        with cal_lock:
            cs = _dyn("calendar_service", calendar_service)
            if getattr(cs, "service", None):
                try:
                    calendar_id = os.getenv("CALENDAR_ID", "primary")
                    cs.service.events().delete(calendarId=calendar_id, eventId=booking.id).execute()
                except Exception as exc:
                    db.rollback()
                    raise HTTPException(
                        status_code=502,
                        detail="Calendar provider could not cancel this booking.",
                    ) from exc
                finally:
                    if hasattr(cs, "invalidate_bookings_cache"):
                        cs.invalidate_bookings_cache()
                    elif hasattr(cs, "_cache"):
                        cs._cache.clear()
            elif hasattr(cs, "invalidate_bookings_cache"):
                cs.invalidate_bookings_cache()
            elif hasattr(cs, "_cache"):
                cs._cache.clear()

            booking.status = "cancelled"
            case.state = "resolved_cancelled"
            case.requires_user_attention = False
            case.next_followup_at = None
            case.closed_at = now_utc
            case.updated_at = now_utc
            db.commit()

        _clear_booking_reminder_marker(booking.id)
        _dyn("publish_user_event", publish_user_event)(
            "calendar_refresh",
            {"bookingId": booking.id, "reason": "workflow_cancelled"},
        )
        record_audit_log(
            db,
            booking_id=booking.id,
            case_id=case.id,
            event_type="booking_cancelled",
            actor=actor_role,
            summary=f"Cancelled booking {label}.",
            details={"note": scrubbed_note},
            created_at=now_utc,
        )
        assistant_msg, _ = post_assistant_message(
            db,
            sender="assistant",
            text_body=f"Cancelled booking {label} and closed workflow case.",
            case_id=case.id,
            booking_id=booking.id,
            metadata={"caseState": "resolved_cancelled"},
            requires_alert=False,
            created_at=now_utc,
        )
        db.commit()
        db.refresh(case)
        db.refresh(assistant_msg)

    else:  # dismiss
        case.state = "resolved_dismissed"
        case.requires_user_attention = False
        case.next_followup_at = None
        case.user_alert_acked_at = now_utc
        case.closed_at = now_utc
        case.updated_at = now_utc
        record_audit_log(
            db,
            booking_id=booking.id,
            case_id=case.id,
            event_type="case_dismissed",
            actor=actor_role,
            summary=f"Dismissed workflow case for {label}.",
            details={"note": scrubbed_note},
            created_at=now_utc,
        )
        assistant_msg, _ = post_assistant_message(
            db,
            sender="assistant",
            text_body=f"Dismissed workflow case for {label}.",
            case_id=case.id,
            booking_id=booking.id,
            metadata={"caseState": "resolved_dismissed"},
            requires_alert=False,
            created_at=now_utc,
        )
        db.commit()
        db.refresh(case)
        db.refresh(assistant_msg)

    return {
        "ok": True,
        "case": serialize_workflow_case(db, case, cfg=cfg),
        "assistantMessage": serialize_assistant_message(db, assistant_msg),
    }


def acknowledge_assistant_alerts(
    db: Session,
    *,
    alert_id: Optional[str] = None,
    case_id: Optional[str] = None,
    ack_all: bool = False,
) -> Dict[str, Any]:
    """Acknowledge one, per-case, or all unacknowledged Appointment Assistant alerts."""
    now_utc = _now_utc()
    query = db.query(AppointmentAssistantMessage).filter(
        AppointmentAssistantMessage.requires_alert.is_(True),
        AppointmentAssistantMessage.alert_acked_at.is_(None),
    )
    if ack_all:
        pass
    elif alert_id:
        query = query.filter(AppointmentAssistantMessage.id == alert_id)
    elif case_id:
        query = query.filter(AppointmentAssistantMessage.case_id == case_id)
    else:
        return {"ok": True, "ackedCount": 0}

    rows = query.all()
    for row in rows:
        row.alert_acked_at = now_utc

    if case_id:
        case = db.query(AppointmentWorkflowCase).filter(AppointmentWorkflowCase.id == case_id).first()
        if case:
            case.user_alert_acked_at = now_utc
    elif ack_all:
        db.query(AppointmentWorkflowCase).filter(
            AppointmentWorkflowCase.user_alert_acked_at.is_(None)
        ).update({AppointmentWorkflowCase.user_alert_acked_at: now_utc}, synchronize_session=False)

    db.commit()
    return {"ok": True, "ackedCount": len(rows)}


def get_booking_audit_trail(db: Session, *, booking_id: str) -> Dict[str, Any]:
    rows = (
        db.query(AppointmentAuditLog)
        .filter(AppointmentAuditLog.booking_id == booking_id)
        .order_by(AppointmentAuditLog.created_at.asc())
        .all()
    )
    return {
        "bookingId": booking_id,
        "logs": [serialize_audit_log(r) for r in rows],
    }


__all__ = [
    "UserAssistantDisabledError",
    "ACTIVE_WORKFLOW_STATES",
    "TERMINAL_WORKFLOW_STATES",
    "SUPPORTED_CASE_ACTIONS",
    "APPOINTMENT_WORKFLOW_POLL_SECONDS",
    "CASE_LEASE_SECONDS",
    "record_audit_log",
    "post_assistant_message",
    "has_active_appointment_workflow_case",
    "resolve_case_on_arrival",
    "serialize_workflow_case",
    "serialize_assistant_message",
    "serialize_active_alerts",
    "serialize_audit_log",
    "get_assistant_thread_state",
    "process_appointment_workflow_tick",
    "appointment_workflow_worker",
    "handle_client_workflow_reply",
    "handle_user_enquiry_message",
    "execute_user_case_action",
    "acknowledge_assistant_alerts",
    "get_booking_audit_trail",
]
