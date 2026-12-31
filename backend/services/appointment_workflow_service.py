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
    from backend.core.config import BOOKING_REMINDER_LOCK, DAY_NAMES, PROMPTS_DIR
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
        ScheduledAssistantTask,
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
        get_max_booking_days_ahead,
        has_overlapping_other_booking,
        load_availability_config,
        load_working_hours,
        parse_business_datetime,
        subtract_busy_interval,
    )
    from backend.services.sms_service import (
        find_thread_by_phone,
        is_contact_blocked,
        sanitize_outgoing_urls,
    )
    from backend.services.rachel_memory_service import (
        load_rachel_memories,
        message_matches_thread_scope,
    )
    from backend.services.user_service import (
        load_user_app_config,
        publish_user_event,
        redact_phone_numbers,
        sanitize_user_payload,
    )
except ImportError:
    from core.config import BOOKING_REMINDER_LOCK, DAY_NAMES, PROMPTS_DIR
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
        ScheduledAssistantTask,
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
        get_max_booking_days_ahead,
        has_overlapping_other_booking,
        load_availability_config,
        load_working_hours,
        parse_business_datetime,
        subtract_busy_interval,
    )
    from services.sms_service import (
        find_thread_by_phone,
        is_contact_blocked,
        sanitize_outgoing_urls,
    )
    from services.rachel_memory_service import (
        load_rachel_memories,
        message_matches_thread_scope,
    )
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
ADMIN_TAKEOVER_PAUSE_MINUTES = 30
ETA_REQUEST_COOLDOWN_MINUTES = 30
RIPPLE_OVERLAP_THRESHOLD_MINUTES = 15
RIPPLE_MIN_PUSHBACK_MINUTES = 10
RIPPLE_MAX_DEPTH = 1
RECENT_THREAD_TRANSCRIPT_LIMIT = 15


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
    "send_message",
    "keep_slot",
    "cancel_booking",
    "dismiss",
})

SUPPORTED_SCHEDULED_TASK_ACTIONS = frozenset({
    "cancel_booking",
    "send_message",
    "reschedule_booking",
})
SCHEDULED_TASK_MIN_LEAD_SECONDS = 30
SCHEDULED_TASK_MAX_LEAD_DAYS = 7
SCHEDULED_TASK_MAX_DELAY_MINUTES = 10080

_ETA_HINT_RE = re.compile(
    r"\b(late|running\s+late|delayed|traffic|mins?|minutes?|be\s+there|on\s+my\s+way|omw|arriving|eta|sorry)\b",
    re.IGNORECASE,
)

_RELATIVE_LATENESS_RE = re.compile(r"\b(late|behind|delayed)\b", re.IGNORECASE)
_TRAVEL_ETA_RE = re.compile(
    r"\b(away|in\s+\d+\s*(?:m|min|mins|minute|minutes)|from\s+now)\b",
    re.IGNORECASE,
)

TORI_FIRST_PERSON_SMS_PERSONA = (
    "You are Tori, a sole operator texting your client directly. "
    "ALWAYS write in the first person as Tori ('I', 'me', 'my', 'you'). "
    "NEVER refer to Tori in the third person, and NEVER use 'Tori', 'she', 'her', "
    "'they', 'we', 'us', 'our', 'the provider', 'on behalf of', or speak as a receptionist or assistant."
)

_TEMPLATE_PLACEHOLDER_RE = re.compile(r"\{[^{}]*\}")


def _load_tori_voice_rules() -> str:
    """Extract ONLY the 'How you text:' voice section from backend/prompts/system_prompt.txt.

    Strictly stops before 'Conversation and business rules:' so bio-page URLs,
    pricing rules, and 5-turn wind-up rules are never injected into workflow SMS prompts.
    """
    candidates = [
        os.path.join(str(_dyn("PROMPTS_DIR", PROMPTS_DIR)), "system_prompt.txt"),
        os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "prompts",
            "system_prompt.txt",
        ),
    ]
    raw_text = ""
    for path in candidates:
        if path and os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    raw_text = fh.read()
                if raw_text.strip():
                    break
            except OSError:
                continue
    if not raw_text:
        return ""

    start_match = re.search(r"How you text:\s*", raw_text, flags=re.IGNORECASE)
    if not start_match:
        return ""
    section = raw_text[start_match.start():]
    stop_match = re.search(
        r"\n\s*Conversation and business rules:",
        section,
        flags=re.IGNORECASE,
    )
    if stop_match:
        section = section[:stop_match.start()]
    section = _TEMPLATE_PLACEHOLDER_RE.sub("", section).strip()
    return section


def _build_tori_sms_system_prompt(task_directive: str) -> str:
    """Build Tori's natural first-person SMS system prompt using ONLY voice rules + task directive."""
    parts = [TORI_FIRST_PERSON_SMS_PERSONA]
    voice_rules = _load_tori_voice_rules()
    if voice_rules:
        parts.append(voice_rules)
    directive = _TEMPLATE_PLACEHOLDER_RE.sub("", str(task_directive or "")).strip()
    if directive:
        parts.append(directive)
    parts.append(
        "Keep it natural, warm, and concise (usually 1-2 short sentences, <=200 chars). "
        "Never use robotic phrasing like 'Hi [Name], just checking in... Please send your ETA. Thanks!'. "
        "Never use em dashes or en dashes. Return ONLY the SMS text with no quotes or preamble."
    )
    return "\n\n".join(parts)


def _sanitize_workflow_sms_text(raw_text: Optional[str]) -> str:
    """Sanitize outbound SMS text (strip em/en dashes, clean URLs/quotes) and fail closed if empty."""
    cleaned = str(raw_text or "").strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
        cleaned = cleaned[1:-1].strip()
    sanitized = sanitize_outgoing_urls(cleaned) or ""
    sanitized = sanitized.strip()
    if not sanitized:
        raise RuntimeError("OpenAI returned an empty SMS.")
    return sanitized


def _load_recent_thread_transcript(
    db: Session,
    thread_id: Optional[str],
    *,
    limit: int = RECENT_THREAD_TRANSCRIPT_LIMIT,
) -> str:
    """Load the last `limit` chronological SMS messages formatted with Australia/Hobart timestamps."""
    if not thread_id:
        return "(No prior SMS history)"
    rows = (
        db.query(Message)
        .filter(Message.thread_id == thread_id)
        .order_by(Message.at.desc())
        .limit(max(1, int(limit)))
        .all()
    )
    if not rows:
        return "(No prior SMS history)"
    rows.reverse()
    lines: List[str] = []
    for row in rows:
        at_dt = row.at
        if at_dt is not None:
            at_utc = at_dt.replace(tzinfo=timezone.utc) if at_dt.tzinfo is None else at_dt.astimezone(timezone.utc)
            at_hobart = to_hobart_naive(at_utc)
            ts_label = at_hobart.strftime("%a %d %b, %I:%M %p")
        else:
            ts_label = "unknown time"
        speaker = "Client" if (row.role or "").lower() == "customer" else "Tori"
        lines.append(f"[{speaker} | {ts_label}]: {(row.text or '').strip()}")
    return "\n".join(lines)


def is_admin_takeover_paused(
    db: Session,
    thread_id: Optional[str],
    now_utc: Optional[datetime] = None,
    pause_minutes: Optional[int] = None,
) -> Tuple[bool, Optional[datetime]]:
    """Return (True, latest_manual_at) if Admin manually replied on this thread within the pause window.

    Uses naive UTC comparison to match SQLite DateTime storage in Message.at and ThreadEvent.at.
    """
    if not thread_id:
        return False, None
    resolved_pause = int(
        _dyn("ADMIN_TAKEOVER_PAUSE_MINUTES", ADMIN_TAKEOVER_PAUSE_MINUTES)
        if pause_minutes is None
        else pause_minutes
    )
    if resolved_pause <= 0:
        return False, None

    now_naive = (now_utc or _now_utc()).replace(tzinfo=None)
    cutoff = now_naive - timedelta(minutes=resolved_pause)

    manual_msg = (
        db.query(Message)
        .filter(
            Message.thread_id == thread_id,
            Message.role == "agent",
            Message.at >= cutoff,
            Message.provider_message_id.like("manual-reply:%"),
        )
        .order_by(Message.at.desc())
        .first()
    )
    manual_event = (
        db.query(ThreadEvent)
        .filter(
            ThreadEvent.thread_id == thread_id,
            ThreadEvent.type == "human-reply-sent",
            ThreadEvent.at >= cutoff,
        )
        .order_by(ThreadEvent.at.desc())
        .first()
    )

    candidates: List[datetime] = []
    if manual_msg is not None and manual_msg.at is not None:
        candidates.append(manual_msg.at.replace(tzinfo=None))
    if manual_event is not None and manual_event.at is not None:
        candidates.append(manual_event.at.replace(tzinfo=None))
    if not candidates:
        return False, None
    return True, max(candidates)


def _mirror_provider_message_to_active_arrival_session(
    db: Session,
    *,
    booking_id: str,
    text_body: str,
    now_utc: datetime,
) -> Optional[ArrivalSession]:
    """Mirror an outbound provider SMS into an active ArrivalSession chat (matches arrival.py)."""
    active_session = (
        db.query(ArrivalSession)
        .filter(
            ArrivalSession.booking_id == booking_id,
            ArrivalSession.status != "closed",
            or_(
                ArrivalSession.status == "active",
                ArrivalSession.activated_at.isnot(None),
            ),
        )
        .order_by(ArrivalSession.created_at.desc())
        .first()
    )
    if active_session is None:
        return None
    db.add(
        ArrivalChatMessage(
            id=str(uuid.uuid4()),
            session_id=active_session.id,
            sender="provider",
            text=text_body,
            created_at=now_utc,
        )
    )
    active_session.last_activity_at = now_utc
    if hasattr(active_session, "provider_manual_reply_at"):
        active_session.provider_manual_reply_at = now_utc
    return active_session


def _compute_physical_overlap_minutes(
    start_a: datetime,
    end_a: datetime,
    start_b: datetime,
    end_b: datetime,
) -> int:
    """Compute exact physical overlap in whole minutes (ignoring buffers)."""
    a_s = start_a.replace(tzinfo=None)
    a_e = end_a.replace(tzinfo=None)
    b_s = start_b.replace(tzinfo=None)
    b_e = end_b.replace(tzinfo=None)
    overlap_start = max(a_s, b_s)
    overlap_end = min(a_e, b_e)
    if overlap_end <= overlap_start:
        return 0
    return int((overlap_end - overlap_start).total_seconds() // 60)


_ETA_REMINDER_PHRASES = (
    "traveling time wise",
    "travelling time wise",
    "booking with me",
)


def _get_last_eta_request_status(
    db: Session,
    *,
    booking: CalendarEvent,
    case: Optional[AppointmentWorkflowCase],
    thread_id: Optional[str],
    now_utc: datetime,
) -> Dict[str, Any]:
    """Inspect the most recent outbound ETA request (1-hour reminder or workflow follow-up)
    within the last 6 hours, whether the client replied after it, and whether the 30-minute
    ETA request cooldown is currently active (<= 30 minutes elapsed)."""
    now_naive = (now_utc or _now_utc()).replace(tzinfo=None)
    lookback_cutoff = now_naive - timedelta(hours=6)
    cooldown_mins = int(_dyn("ETA_REQUEST_COOLDOWN_MINUTES", ETA_REQUEST_COOLDOWN_MINUTES))

    candidates: List[datetime] = []
    if case is not None and case.last_client_contact_at is not None:
        contact_naive = case.last_client_contact_at.replace(tzinfo=None)
        if lookback_cutoff <= contact_naive <= now_naive:
            candidates.append(contact_naive)

    resolved_thread_id = thread_id or booking.thread_id
    if resolved_thread_id:
        outbound_rows = (
            db.query(Message)
            .filter(
                Message.thread_id == resolved_thread_id,
                Message.role.in_(("agent", "system")),
                Message.at >= lookback_cutoff,
                Message.at <= now_naive,
            )
            .order_by(Message.at.desc())
            .limit(30)
            .all()
        )
        for row in outbound_rows:
            if row.at is None:
                continue
            pmid = str(row.provider_message_id or "").lower()
            text_low = str(row.text or "").lower()
            is_eta_req = (
                pmid.startswith("booking-reminder:")
                or pmid.startswith("appt-wf:")
                or any(phrase in text_low for phrase in _ETA_REMINDER_PHRASES)
            )
            if is_eta_req:
                candidates.append(row.at.replace(tzinfo=None))

    if not candidates:
        return {
            "lastEtaRequestAt": None,
            "lastEtaRequestAtUtc": None,
            "minutesSinceLastEtaRequest": None,
            "etaCooldownActive": False,
            "etaReminderReplied": False,
            "lastClientReplyAfterEtaRequest": None,
        }

    last_eta_utc = max(candidates)
    elapsed_seconds = max(0.0, (now_naive - last_eta_utc).total_seconds())
    minutes_since = int(elapsed_seconds // 60)
    cooldown_active = elapsed_seconds <= float(cooldown_mins * 60)

    eta_replied = False
    last_reply_text: Optional[str] = None
    if resolved_thread_id:
        reply_row = (
            db.query(Message)
            .filter(
                Message.thread_id == resolved_thread_id,
                Message.role == "customer",
                Message.at > last_eta_utc,
                Message.at <= now_naive,
            )
            .order_by(Message.at.desc())
            .first()
        )
        if reply_row is not None and (reply_row.text or "").strip():
            eta_replied = True
            last_reply_text = _scrub_text(reply_row.text)

    last_eta_hobart = to_hobart_naive(last_eta_utc.replace(tzinfo=timezone.utc))
    return {
        "lastEtaRequestAt": format_hobart_iso(last_eta_hobart),
        "lastEtaRequestAtUtc": last_eta_utc,
        "minutesSinceLastEtaRequest": minutes_since,
        "etaCooldownActive": cooldown_active,
        "etaReminderReplied": eta_replied,
        "lastClientReplyAfterEtaRequest": last_reply_text,
    }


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
    model = os.getenv("APPOINTMENT_ASSISTANT_MODEL", "gpt-6-luna")
    reasoning_effort = (os.getenv("APPOINTMENT_ASSISTANT_REASONING_EFFORT") or "low").strip().lower()
    create_kwargs: Dict[str, Any] = {
        "model": model,
        "input": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    if reasoning_effort in {"low", "medium", "high"}:
        create_kwargs["reasoning"] = {"effort": reasoning_effort}
    response = ai_client.responses.create(**create_kwargs)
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
                "burstCount": 2,
                "forceMaxAlarmVolume": False,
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


def get_assistant_thread_state(
    db: Session,
    *,
    limit: int = 100,
    thread_scope: Optional[str] = None,
) -> Dict[str, Any]:
    clamped_limit = max(1, min(500, int(limit or 100)))
    cfg = _dyn("load_user_app_config", load_user_app_config)()
    fetch_limit = max(clamped_limit * 4, 200)
    raw_msg_rows = (
        db.query(AppointmentAssistantMessage)
        .order_by(AppointmentAssistantMessage.created_at.desc(), AppointmentAssistantMessage.id.desc())
        .limit(fetch_limit)
        .all()
    )
    msg_rows = [
        row for row in raw_msg_rows
        if message_matches_thread_scope(row.metadata_json, thread_scope)
    ][:clamped_limit]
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
    allow_overlap: bool = False,
) -> Tuple[bool, Optional[str]]:
    """Acquire CALENDAR_MUTATION_LOCK (non-nested), verify availability (or sanity guards when
    allow_overlap=True), patch Google Calendar fail-closed, update local CalendarEvent +
    ArrivalSession + AppointmentWorkflowCase."""
    if new_start_aware is None or new_start_aware.tzinfo is None:
        return False, "Invalid reschedule start time."
    if int(duration_minutes or 0) <= 0:
        return False, "Invalid booking duration."
    new_start_hobart = new_start_aware.astimezone(TZ_HOBART)
    new_end_aware = new_start_hobart + timedelta(minutes=int(duration_minutes))
    if new_end_aware <= new_start_hobart:
        return False, "Rescheduled end time must be after start time."
    now_hobart_aware = (
        now_utc.replace(tzinfo=timezone.utc).astimezone(TZ_HOBART)
        if now_utc.tzinfo is None
        else now_utc.astimezone(TZ_HOBART)
    )
    max_days = _dyn("get_max_booking_days_ahead", get_max_booking_days_ahead)()
    if new_start_hobart > now_hobart_aware + timedelta(days=max_days):
        return False, f"Requested reschedule time is more than {max_days} days in the future."

    cal_lock = _dyn("CALENDAR_MUTATION_LOCK", CALENDAR_MUTATION_LOCK)
    account_key = booking.sms_account_key or case.sms_account_key or "primary"
    old_start_aware = booking.start_time.replace(tzinfo=TZ_HOBART)
    old_end_aware = booking.end_time.replace(tzinfo=TZ_HOBART)
    old_buffer = max(0, int(getattr(booking, "buffer_minutes", 0) or 0))
    exclude_end = old_end_aware + timedelta(minutes=old_buffer) if include_buffers else old_end_aware

    with cal_lock:
        cs = _dyn("calendar_service", calendar_service)
        if hasattr(cs, "_cache"):
            cs._cache.clear()

        if not allow_overlap:
            avail_fn = _dyn("booking_availability_error", booking_availability_error)
            avail_err = avail_fn(
                new_start_hobart,
                duration_minutes,
                account_key,
                now=now_hobart_aware,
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
                "start": {"dateTime": new_start_hobart.isoformat()},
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

        new_start_naive = new_start_hobart.replace(tzinfo=None)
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
                    text=f"Booking rescheduled to {new_start_hobart.strftime('%a %d %b, %I:%M %p')}.",
                    created_at=now_utc,
                )
            )

        # Continuous monitoring reset: monitor the new start time from scratch
        ctx = _parse_json_dict(case.context_json)
        ctx.pop("conflict_reason", None)
        ctx.pop("alternative_slots", None)
        ctx.pop("ripple", None)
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

        # Any pending decision prompt (including a prior customer-cancellation
        # prompt) has been superseded by this completed reschedule.  Keep it in
        # history, but remove it from active notifications/actions.
        stale_alerts = (
            db.query(AppointmentAssistantMessage)
            .filter(
                AppointmentAssistantMessage.case_id == case.id,
                AppointmentAssistantMessage.requires_alert.is_(True),
                AppointmentAssistantMessage.alert_acked_at.is_(None),
            )
            .all()
        )
        for alert in stale_alerts:
            alert.alert_acked_at = now_utc
        if stale_alerts:
            case.user_alert_acked_at = now_utc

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


def _has_client_replied_since_monitoring(
    db: Session,
    *,
    case: AppointmentWorkflowCase,
    booking: CalendarEvent,
    thread_id: Optional[str],
    now_utc: datetime,
) -> bool:
    """Return True if any client reply is recorded on the case or thread since monitoring started."""
    ctx = _parse_json_dict(case.context_json)
    if ctx.get("last_client_reply_at") or ctx.get("last_client_reply"):
        return True
    start_utc = hobart_naive_to_utc_naive(booking.start_time)
    monitoring_since = min(case.created_at, start_utc) if case.created_at else start_utc
    if thread_id:
        recent_sms = (
            db.query(Message.id)
            .filter(
                Message.thread_id == thread_id,
                Message.role == "customer",
                Message.at >= monitoring_since,
                Message.at <= now_utc,
            )
            .first()
        )
        if recent_sms is not None:
            return True
    session = (
        db.query(ArrivalSession)
        .filter(ArrivalSession.booking_id == booking.id)
        .order_by(ArrivalSession.created_at.desc())
        .first()
    )
    if session is not None:
        recent_chat = (
            db.query(ArrivalChatMessage.id)
            .filter(
                ArrivalChatMessage.session_id == session.id,
                ArrivalChatMessage.sender == "client",
                ArrivalChatMessage.created_at >= monitoring_since,
                ArrivalChatMessage.created_at <= now_utc,
            )
            .first()
        )
        if recent_chat is not None:
            return True
    return False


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


def _check_and_trigger_ripple(
    db: Session,
    *,
    moved_booking: CalendarEvent,
    moved_case: Optional[AppointmentWorkflowCase],
    now_utc: datetime,
    ripple_depth: int = 0,
) -> Dict[str, Any]:
    """Smart Ripple Phase 1 ('Bird in the Hand') after a booking has been moved.

    Runs outside CALENDAR_MUTATION_LOCK. Checks bidirectional physical overlap
    (ignoring buffers) on the same SMS account:
      - < 15 min overlap: ignored (buffers absorb it).
      - >= 15 min overlap with ripple_depth >= 1: escalate to Tori (max depth 1 hop).
      - > 1 booking overlapping >= 15 min: escalate to Tori.
      - 1 booking overlapping >= 15 min: guard arrived / taken-over / admin-paused /
        blocked / missing-phone -> escalate to Tori; otherwise commit case_b state
        BEFORE sending Phase 1 ETA-only SMS to Client B.
    """
    account_key = moved_booking.sms_account_key or "primary"
    new_start_hobart = moved_booking.start_time
    new_end_hobart = moved_booking.end_time

    account_filter = (
        or_(CalendarEvent.sms_account_key == account_key, CalendarEvent.sms_account_key.is_(None))
        if account_key == "primary"
        else (CalendarEvent.sms_account_key == account_key)
    )
    overlaps_raw = (
        db.query(CalendarEvent)
        .filter(
            CalendarEvent.id != moved_booking.id,
            CalendarEvent.status != "cancelled",
            CalendarEvent.status != "canceled",
            account_filter,
            CalendarEvent.start_time < new_end_hobart,
            CalendarEvent.end_time > new_start_hobart,
        )
        .order_by(CalendarEvent.start_time.asc())
        .all()
    )

    scored: List[Tuple[CalendarEvent, int]] = []
    for other in overlaps_raw:
        mins = _compute_physical_overlap_minutes(
            new_start_hobart, new_end_hobart, other.start_time, other.end_time
        )
        if mins > 0:
            scored.append((other, mins))

    significant = [(other, mins) for other, mins in scored if mins >= RIPPLE_OVERLAP_THRESHOLD_MINUTES]
    moved_label = _scrub_text(moved_booking.summary or f"Booking {moved_booking.id}")

    if not significant:
        if scored:
            record_audit_log(
                db,
                booking_id=moved_booking.id,
                case_id=moved_case.id if moved_case else None,
                event_type="ripple_ignored_under_threshold",
                actor="system",
                summary=f"Moved {moved_label} has minor overlap (<{RIPPLE_OVERLAP_THRESHOLD_MINUTES}m); no ripple needed.",
                details={
                    "overlaps": [
                        {"bookingId": b.id, "summary": _scrub_text(b.summary), "overlapMinutes": m}
                        for b, m in scored
                    ]
                },
                created_at=now_utc,
            )
            db.commit()
        return {"triggered": False, "reason": "under_threshold"}

    # Max depth guard (1 hop): never cascade into Client C
    if ripple_depth >= RIPPLE_MAX_DEPTH:
        overlap_desc = ", ".join(
            f"{_scrub_text(b.summary or b.id)} ({m} mins)" for b, m in significant
        )
        record_audit_log(
            db,
            booking_id=moved_booking.id,
            case_id=moved_case.id if moved_case else None,
            event_type="ripple_max_depth_escalated",
            actor="system",
            summary=f"Ripple move for {moved_label} overlaps {overlap_desc}; escalated to Tori (max depth reached).",
            details={
                "rippleDepth": ripple_depth,
                "overlaps": [
                    {"bookingId": b.id, "summary": _scrub_text(b.summary), "overlapMinutes": m}
                    for b, m in significant
                ],
            },
            created_at=now_utc,
        )
        if moved_case is not None:
            moved_case.requires_user_attention = True
            moved_case.updated_at = now_utc
        _, event_spec = post_assistant_message(
            db,
            sender="assistant",
            text_body=(
                f"Moving {moved_label} now overlaps {overlap_desc}. "
                "I didn't message the next client to avoid a chain reaction - please review."
            ),
            case_id=moved_case.id if moved_case else None,
            booking_id=moved_booking.id,
            metadata={"rippleEscalation": "max_depth"},
            requires_alert=True,
            alert_title="Schedule Overlap Needs Review",
            severity="urgent",
            action_required=True,
            created_at=now_utc,
        )
        db.commit()
        _emit_alert_event(event_spec)
        return {"triggered": False, "reason": "max_depth_escalated"}

    # Multi-overlap guard: >1 booking overlapping >= 15 min -> escalate directly to Tori
    if len(significant) > 1:
        overlap_desc = ", ".join(
            f"{_scrub_text(b.summary or b.id)} ({m} mins)" for b, m in significant
        )
        record_audit_log(
            db,
            booking_id=moved_booking.id,
            case_id=moved_case.id if moved_case else None,
            event_type="ripple_multi_overlap_escalated",
            actor="system",
            summary=f"Moving {moved_label} overlaps multiple bookings ({overlap_desc}); escalated to Tori.",
            details={
                "overlaps": [
                    {"bookingId": b.id, "summary": _scrub_text(b.summary), "overlapMinutes": m}
                    for b, m in significant
                ]
            },
            created_at=now_utc,
        )
        if moved_case is not None:
            moved_case.requires_user_attention = True
            moved_case.updated_at = now_utc
        _, event_spec = post_assistant_message(
            db,
            sender="assistant",
            text_body=(
                f"Moving {moved_label} overlaps multiple bookings ({overlap_desc}). "
                "I didn't text those clients - please decide how you'd like to adjust them."
            ),
            case_id=moved_case.id if moved_case else None,
            booking_id=moved_booking.id,
            metadata={"rippleEscalation": "multi_overlap"},
            requires_alert=True,
            alert_title="Multiple Overlapping Bookings",
            severity="urgent",
            action_required=True,
            created_at=now_utc,
        )
        db.commit()
        _emit_alert_event(event_spec)
        return {"triggered": False, "reason": "multi_overlap_escalated"}

    # Single overlapping booking B (>= 15 min)
    booking_b, overlap_mins = significant[0]
    label_b = _scrub_text(booking_b.summary or f"Booking {booking_b.id}")
    thread_b = _resolve_booking_thread(db, booking_b)
    thread_b_id = thread_b.id if thread_b else booking_b.thread_id
    account_b = booking_b.sms_account_key or account_key

    # Client B safety guards: arrived, taken-over, admin-paused, no phone, blocked
    guard_reason: Optional[str] = None
    if _booking_has_arrived(db, booking_b, thread_b_id):
        guard_reason = "Client has already arrived"
    elif thread_b is not None and thread_b.state == "taken-over":
        guard_reason = "SMS thread is under manual takeover"
    elif is_admin_takeover_paused(db, thread_b_id, now_utc)[0]:
        guard_reason = "Admin is currently messaging this client directly"
    elif not (booking_b.customer_phone or "").strip():
        guard_reason = "No phone number on file"
    elif is_contact_blocked(db, account_b, booking_b.customer_phone):
        guard_reason = "Contact is blocked"

    if guard_reason is not None:
        record_audit_log(
            db,
            booking_id=booking_b.id,
            case_id=moved_case.id if moved_case else None,
            event_type="ripple_escalated_guard",
            actor="system",
            summary=f"Overlap of {overlap_mins}m between {moved_label} and {label_b}; skipped texting {label_b} ({guard_reason}).",
            details={
                "sourceBookingId": moved_booking.id,
                "overlapMinutes": overlap_mins,
                "reason": guard_reason,
            },
            created_at=now_utc,
        )
        _, event_spec = post_assistant_message(
            db,
            sender="assistant",
            text_body=(
                f"Moving {moved_label} overlaps {label_b} by {overlap_mins} mins, "
                f"but I didn't text {label_b} ({guard_reason}). Please handle directly."
            ),
            case_id=moved_case.id if moved_case else None,
            booking_id=booking_b.id,
            metadata={
                "rippleEscalation": guard_reason,
                "sourceBookingId": moved_booking.id,
                "overlapMinutes": overlap_mins,
            },
            requires_alert=True,
            alert_title="Overlap Needs Attention",
            severity="urgent",
            action_required=True,
            created_at=now_utc,
        )
        db.commit()
        _emit_alert_event(event_spec)
        return {"triggered": False, "reason": f"escalated:{guard_reason}"}

    case_b = _get_or_create_workflow_case(db, booking_b, now_utc)

    # Idempotency check BEFORE acquiring lease
    ctx_b_pre = _parse_json_dict(case_b.context_json)
    existing_ripple = ctx_b_pre.get("ripple") if isinstance(ctx_b_pre.get("ripple"), dict) else {}
    if (
        existing_ripple.get("sourceBookingId") == moved_booking.id
        and existing_ripple.get("phase") in ("eta_check", "pushback_pending")
    ):
        return {"triggered": False, "reason": "already_rippled", "caseId": case_b.id}

    if not _acquire_case_lease(db, case_b.id, now_utc):
        return {"triggered": False, "reason": "lease_busy", "caseId": case_b.id}

    try:
        db.refresh(case_b)
        db.refresh(booking_b)
        ctx_b = _parse_json_dict(case_b.context_json)
        existing_ripple = ctx_b.get("ripple") if isinstance(ctx_b.get("ripple"), dict) else {}
        if (
            existing_ripple.get("sourceBookingId") == moved_booking.id
            and existing_ripple.get("phase") in ("eta_check", "pushback_pending")
        ):
            return {"triggered": False, "reason": "already_rippled", "caseId": case_b.id}

        target_pushback = max(RIPPLE_MIN_PUSHBACK_MINUTES, overlap_mins - RIPPLE_OVERLAP_THRESHOLD_MINUTES)
        client_b_name, service_b_name, _ = _parse_summary_parts(booking_b.summary or "")
        b_start_label = booking_b.start_time.strftime("%I:%M %p").lstrip("0")
        transcript_b = _load_recent_thread_transcript(db, thread_b_id)

        sys_prompt = _build_tori_sms_system_prompt(
            "Send a short, casual text checking if this client is still on track for their upcoming "
            "appointment and asking roughly what time they expect to arrive (their ETA). "
            "Do NOT mention any other client or booking, and do NOT ask them to move or push back their time yet."
        )
        usr_prompt = (
            f"Client: {client_b_name or 'Client'}\n"
            f"Service: {service_b_name or 'Appointment'}\n"
            f"Scheduled start: {b_start_label}\n"
            f"Recent SMS thread:\n{transcript_b}"
        )
        try:
            raw_sms = _call_workflow_openai(
                system_prompt=sys_prompt,
                user_prompt=usr_prompt,
                expect_json=False,
            )
            eta_sms = _sanitize_workflow_sms_text(raw_sms)
        except Exception as exc:
            _fail_case_closed(
                db,
                case=case_b,
                booking=booking_b,
                error_reason=str(exc),
                stage="ripple_eta_generation",
                now_utc=now_utc,
            )
            return {"triggered": False, "reason": "openai_failed", "caseId": case_b.id}

        # L1-1: Commit case_b state & ripple metadata BEFORE calling _send_workflow_sms
        # so has_active_appointment_workflow_case immediately intercepts any reply from Client B.
        ctx_b["ripple"] = sanitize_user_payload({
            "phase": "eta_check",
            "sourceBookingId": moved_booking.id,
            "sourceCaseId": moved_case.id if moved_case else None,
            "sourceNewStartIso": format_hobart_iso(moved_booking.start_time),
            "sourceNewEndIso": format_hobart_iso(moved_booking.end_time),
            "origStartIso": format_hobart_iso(booking_b.start_time),
            "origEndIso": format_hobart_iso(booking_b.end_time),
            "origOverlapMinutes": overlap_mins,
            "physicalOverlapMinutes": overlap_mins,
            "targetPushbackMinutes": target_pushback,
            "suggestedPushbackMinutes": target_pushback,
            "depth": ripple_depth + 1,
            "initiatedAt": _format_utc_iso(now_utc),
        })
        case_b.state = "awaiting_client_reply"
        case_b.thread_id = thread_b_id or case_b.thread_id
        case_b.followup_count = max(1, int(case_b.followup_count or 0))
        case_b.last_client_contact_at = now_utc
        case_b.next_followup_at = None
        case_b.requires_user_attention = False
        case_b.closed_at = None
        case_b.context_json = json.dumps(ctx_b, ensure_ascii=False)
        case_b.updated_at = now_utc
        db.commit()

        sms_ok, sms_err = _send_workflow_sms(
            db,
            phone=booking_b.customer_phone,
            text_body=eta_sms,
            account_key=account_b,
            thread_id=thread_b_id,
            idempotency_key=f"appt-wf:{case_b.id}:ripple-eta:{moved_booking.id}",
        )
        if not sms_ok:
            _fail_case_closed(
                db,
                case=case_b,
                booking=booking_b,
                error_reason=sms_err or "SMS delivery failed",
                stage="ripple_eta_sms",
                now_utc=now_utc,
            )
            return {"triggered": False, "reason": "sms_failed", "caseId": case_b.id}

        record_audit_log(
            db,
            booking_id=booking_b.id,
            case_id=case_b.id,
            event_type="ripple_phase1_eta_sent",
            actor="system",
            summary=(
                f"Overlap of {overlap_mins}m with {moved_label}; sent ETA check SMS to {label_b} "
                f"(target pushback {target_pushback}m if on time)."
            ),
            details={
                "sourceBookingId": moved_booking.id,
                "overlapMinutes": overlap_mins,
                "targetPushbackMinutes": target_pushback,
            },
            created_at=now_utc,
        )
        post_assistant_message(
            db,
            sender="assistant",
            text_body=(
                f"Moving {moved_label} overlaps {label_b} by {overlap_mins} mins. "
                f"I texted {label_b} to check their ETA first before asking for any pushback."
            ),
            case_id=case_b.id,
            booking_id=booking_b.id,
            metadata={
                "caseState": "awaiting_client_reply",
                "ripplePhase": "eta_check",
                "overlapMinutes": overlap_mins,
            },
            requires_alert=False,
            created_at=now_utc,
        )
        db.commit()
        return {
            "triggered": True,
            "phase": "eta_check",
            "caseId": case_b.id,
            "targetBookingId": booking_b.id,
            "overlapMinutes": overlap_mins,
        }
    finally:
        _release_case_lease(db, case_b.id)


def process_due_scheduled_assistant_tasks(
    db: Session,
    now_utc: Optional[datetime] = None,
) -> int:
    """Execute all due pending ScheduledAssistantTask rows.

    Always runs regardless of whether autonomous appointmentWorkflowEnabled is on.
    Fails closed on Calendar/OpenAI/SMS errors by marking the task `failed` and
    posting a warning alert in Assistant chat.
    """
    now_naive_utc = (now_utc or _now_utc()).replace(tzinfo=None)
    due_rows = (
        db.query(ScheduledAssistantTask)
        .filter(
            ScheduledAssistantTask.status == "pending",
            ScheduledAssistantTask.run_at_utc <= now_naive_utc,
        )
        .order_by(ScheduledAssistantTask.run_at_utc.asc())
        .all()
    )
    if not due_rows:
        return 0

    due_ids = [row.id for row in due_rows]
    processed = 0

    for task_id in due_ids:
        claimed = (
            db.query(ScheduledAssistantTask)
            .filter(
                ScheduledAssistantTask.id == task_id,
                ScheduledAssistantTask.status == "pending",
                ScheduledAssistantTask.run_at_utc <= now_naive_utc,
            )
            .update(
                {ScheduledAssistantTask.status: "executing"},
                synchronize_session=False,
            )
        )
        db.commit()
        if claimed != 1:
            continue

        task = (
            db.query(ScheduledAssistantTask)
            .filter(ScheduledAssistantTask.id == task_id)
            .first()
        )
        if task is None:
            continue

        booking_id = task.booking_id
        action_type = (task.action_type or "").strip().lower()
        requested_by_role = task.requested_by_role or "user"
        task_note = _scrub_text(task.note) if task.note else None

        booking = db.query(CalendarEvent).filter(CalendarEvent.id == booking_id).first()
        if booking is None or (booking.status or "").strip().lower() == "cancelled":
            task.status = "skipped"
            task.executed_at = now_naive_utc
            task.result_summary = "Booking already cancelled or removed."
            record_audit_log(
                db,
                booking_id=booking_id,
                event_type="scheduled_task_skipped",
                actor="system",
                summary=f"Skipped scheduled {action_type}: booking already cancelled or removed.",
                details={"taskId": task.id, "actionType": action_type},
                created_at=now_naive_utc,
            )
            db.commit()
            processed += 1
            continue

        label = _scrub_text(booking.summary or f"Booking {booking.id}")
        thread = _resolve_booking_thread(db, booking)
        thread_id = thread.id if thread else booking.thread_id
        account_key = (
            booking.sms_account_key
            or (thread.sms_account_key if thread else "primary")
            or "primary"
        )

        if task.only_if_not_arrived and _booking_has_arrived(db, booking, thread_id):
            task.status = "skipped"
            task.executed_at = now_naive_utc
            task.result_summary = "Skipped because client has already arrived."
            record_audit_log(
                db,
                booking_id=booking.id,
                event_type="scheduled_task_skipped",
                actor="system",
                summary=f"Skipped scheduled {action_type} for {label}: client has already arrived.",
                details={"taskId": task.id, "actionType": action_type},
                created_at=now_naive_utc,
            )
            post_assistant_message(
                db,
                sender="assistant",
                text_body=(
                    f"Skipped scheduled {action_type.replace('_', ' ')} for {label} "
                    "because the client has already arrived."
                ),
                booking_id=booking.id,
                metadata={
                    "scheduledTaskId": task.id,
                    "scheduledAction": action_type,
                    "scheduledTaskStatus": "skipped",
                },
                requires_alert=False,
                created_at=now_naive_utc,
            )
            db.commit()
            processed += 1
            continue

        admin_paused, _ = is_admin_takeover_paused(db, thread_id, now_naive_utc)

        try:
            if action_type == "cancel_booking":
                case = _get_or_create_workflow_case(db, booking, now_naive_utc)
                execute_user_case_action(
                    db,
                    case_id=case.id,
                    action="cancel_booking",
                    note=task_note,
                    actor_role=requested_by_role,
                )
                sms_suffix = ""
                if task.notify_client:
                    if admin_paused:
                        sms_suffix = " (Didn't text the client because Admin is currently messaging them directly.)"
                    elif (booking.customer_phone or "").strip():
                        transcript = _load_recent_thread_transcript(db, thread_id)
                        sms_ok, _ = _send_post_commit_confirmation_sms(
                            db,
                            booking=booking,
                            case=case,
                            account_key=account_key,
                            thread_id=thread_id,
                            idempotency_key=f"sched-task:{task.id}:cancel",
                            now_utc=now_naive_utc,
                            action_description=f"Cancelled {label}",
                            task_directive="Let the client know warmly and briefly that their appointment has been cancelled.",
                            user_prompt=(
                                f"Booking: {label}\n"
                                f"Extra context: {task_note or 'Scheduled cancellation'}\n"
                                f"Recent SMS thread:\n{transcript}"
                            ),
                        )
                        if not sms_ok:
                            sms_suffix = " (Booking cancelled, but notification SMS could not be sent.)"

                summary_text = f"Completed scheduled task: cancelled {label}.{sms_suffix}"
                task.status = "executed"
                task.executed_at = now_naive_utc
                task.result_summary = _scrub_text(summary_text)
                record_audit_log(
                    db,
                    booking_id=booking.id,
                    case_id=case.id,
                    event_type="scheduled_task_executed",
                    actor=requested_by_role,
                    summary=summary_text,
                    details={"taskId": task.id, "actionType": action_type, "notifyClient": bool(task.notify_client)},
                    created_at=now_naive_utc,
                )
                post_assistant_message(
                    db,
                    sender="assistant",
                    text_body=summary_text,
                    case_id=case.id,
                    booking_id=booking.id,
                    metadata={
                        "scheduledTaskId": task.id,
                        "scheduledAction": action_type,
                        "scheduledTaskStatus": "executed",
                    },
                    requires_alert=False,
                    created_at=now_naive_utc,
                )
                db.commit()
                processed += 1

            elif action_type == "send_message":
                if admin_paused:
                    skip_summary = (
                        f"Skipped scheduled message for {label} because Admin is currently messaging them directly."
                    )
                    task.status = "skipped"
                    task.executed_at = now_naive_utc
                    task.result_summary = _scrub_text(skip_summary)
                    record_audit_log(
                        db,
                        booking_id=booking.id,
                        event_type="scheduled_task_skipped",
                        actor="system",
                        summary=skip_summary,
                        details={"taskId": task.id, "actionType": action_type, "reason": "admin_takeover_paused"},
                        created_at=now_naive_utc,
                    )
                    post_assistant_message(
                        db,
                        sender="assistant",
                        text_body=skip_summary,
                        booking_id=booking.id,
                        metadata={
                            "scheduledTaskId": task.id,
                            "scheduledAction": action_type,
                            "scheduledTaskStatus": "skipped",
                        },
                        requires_alert=False,
                        created_at=now_naive_utc,
                    )
                    db.commit()
                    processed += 1
                else:
                    case = _get_or_create_workflow_case(db, booking, now_naive_utc)
                    execute_user_case_action(
                        db,
                        case_id=case.id,
                        action="send_message",
                        note=task_note,
                        actor_role=requested_by_role,
                    )
                    summary_text = f"Completed scheduled task: sent message to {label}."
                    task.status = "executed"
                    task.executed_at = now_naive_utc
                    task.result_summary = _scrub_text(summary_text)
                    record_audit_log(
                        db,
                        booking_id=booking.id,
                        case_id=case.id,
                        event_type="scheduled_task_executed",
                        actor=requested_by_role,
                        summary=summary_text,
                        details={"taskId": task.id, "actionType": action_type},
                        created_at=now_naive_utc,
                    )
                    post_assistant_message(
                        db,
                        sender="assistant",
                        text_body=summary_text,
                        case_id=case.id,
                        booking_id=booking.id,
                        metadata={
                            "scheduledTaskId": task.id,
                            "scheduledAction": action_type,
                            "scheduledTaskStatus": "executed",
                        },
                        requires_alert=False,
                        created_at=now_naive_utc,
                    )
                    db.commit()
                    processed += 1

            elif action_type == "reschedule_booking":
                if not (task.new_start_iso or "").strip():
                    raise ValueError("Scheduled reschedule task is missing newStartIso.")
                new_start_aware = parse_business_datetime(str(task.new_start_iso))
                case = _get_or_create_workflow_case(db, booking, now_naive_utc)
                duration_minutes = max(
                    15, int((booking.end_time - booking.start_time).total_seconds() // 60)
                )
                ok_resched, resched_err = _execute_reschedule_under_lock(
                    db,
                    booking=booking,
                    case=case,
                    new_start_aware=new_start_aware,
                    duration_minutes=duration_minutes,
                    include_buffers=False,
                    now_utc=now_naive_utc,
                    allow_overlap=True,
                )
                if not ok_resched:
                    raise RuntimeError(
                        _scrub_text(resched_err or "Calendar provider could not reschedule this booking.")
                    )

                _clear_booking_reminder_marker(booking.id)
                _dyn("publish_user_event", publish_user_event)(
                    "calendar_refresh",
                    {"bookingId": booking.id, "reason": "scheduled_rescheduled"},
                )
                new_slot_label = (
                    new_start_aware.astimezone(TZ_HOBART)
                    .strftime("%a %d %b, %I:%M %p")
                    .replace(" 0", " ")
                )
                db.commit()

                _check_and_trigger_ripple(
                    db,
                    moved_booking=booking,
                    moved_case=case,
                    now_utc=now_naive_utc,
                    ripple_depth=0,
                )

                sms_suffix = ""
                if task.notify_client:
                    if admin_paused:
                        sms_suffix = " (Updated the calendar, but didn't text the client because Admin is currently messaging them directly.)"
                    elif (booking.customer_phone or "").strip():
                        transcript = _load_recent_thread_transcript(db, thread_id)
                        sms_ok, _ = _send_post_commit_confirmation_sms(
                            db,
                            booking=booking,
                            case=case,
                            account_key=account_key,
                            thread_id=thread_id,
                            idempotency_key=f"sched-task:{task.id}:resched",
                            now_utc=now_naive_utc,
                            action_description=f"Rescheduled {label} to {new_slot_label}",
                            task_directive=f"Let the client know casually and warmly that their booking has been moved to {new_slot_label}.",
                            user_prompt=(
                                f"Booking: {label}\n"
                                f"New time: {new_slot_label}\n"
                                f"Extra context: {task_note or 'Scheduled reschedule'}\n"
                                f"Recent SMS thread:\n{transcript}"
                            ),
                        )
                        if not sms_ok:
                            sms_suffix = " (Calendar updated, but confirmation SMS could not be sent.)"

                summary_text = f"Completed scheduled task: rescheduled {label} to {new_slot_label}.{sms_suffix}"
                task.status = "executed"
                task.executed_at = now_naive_utc
                task.result_summary = _scrub_text(summary_text)
                record_audit_log(
                    db,
                    booking_id=booking.id,
                    case_id=case.id,
                    event_type="scheduled_task_executed",
                    actor=requested_by_role,
                    summary=summary_text,
                    details={
                        "taskId": task.id,
                        "actionType": action_type,
                        "newStartTime": new_start_aware.isoformat(),
                        "notifyClient": bool(task.notify_client),
                    },
                    created_at=now_naive_utc,
                )
                post_assistant_message(
                    db,
                    sender="assistant",
                    text_body=summary_text,
                    case_id=case.id,
                    booking_id=booking.id,
                    metadata={
                        "scheduledTaskId": task.id,
                        "scheduledAction": action_type,
                        "scheduledTaskStatus": "executed",
                        "newStartTime": new_start_aware.isoformat(),
                    },
                    requires_alert=False,
                    created_at=now_naive_utc,
                )
                db.commit()
                processed += 1

            else:
                raise ValueError(f"Unsupported scheduled task action: {action_type}")

        except Exception as exc:
            db.rollback()
            err_detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
            err_scrubbed = _scrub_text(str(err_detail) or type(exc).__name__)
            logger.warning(
                "ScheduledAssistantTask id=%s action=%s failed closed: %s",
                task_id,
                action_type,
                type(exc).__name__,
            )
            failed_task = (
                db.query(ScheduledAssistantTask)
                .filter(ScheduledAssistantTask.id == task_id)
                .first()
            )
            if failed_task is not None:
                failed_task.status = "failed"
                failed_task.executed_at = now_naive_utc
                failed_task.result_summary = err_scrubbed
            record_audit_log(
                db,
                booking_id=booking_id,
                event_type="scheduled_task_failed",
                actor="system",
                summary=f"Scheduled {action_type} for {label} failed: {err_scrubbed}",
                details={"taskId": task_id, "actionType": action_type, "error": err_scrubbed},
                created_at=now_naive_utc,
            )
            _, event_spec = post_assistant_message(
                db,
                sender="assistant",
                text_body=f"Scheduled {action_type.replace('_', ' ')} for {label} failed: {err_scrubbed}",
                booking_id=booking_id,
                metadata={
                    "scheduledTaskId": task_id,
                    "scheduledAction": action_type,
                    "scheduledTaskStatus": "failed",
                },
                requires_alert=True,
                alert_title="Scheduled Task Failed",
                severity="warning",
                action_required=True,
                created_at=now_naive_utc,
            )
            db.commit()
            _emit_alert_event(event_spec)
            processed += 1

    return processed


def process_appointment_workflow_tick(now_utc: Optional[datetime] = None) -> int:
    """Run one deterministic monitoring pass over due scheduled bookings and scheduled tasks.

    Returns the number of tasks/bookings actively processed in this tick.
    """
    cfg = _dyn("load_user_app_config", load_user_app_config)()
    now = now_utc or _now_utc()
    db_factory = _dyn("SessionLocal", SessionLocal)
    db: Session = db_factory()
    processed = 0
    try:
        # Staff-scheduled tasks ALWAYS run when due, even if autonomous workflow is disabled.
        processed += process_due_scheduled_assistant_tasks(db, now_utc=now)

        if not cfg.get("appointmentWorkflowEnabled"):
            return processed

        now_hobart = to_hobart_naive(now.replace(tzinfo=timezone.utc))
        grace_minutes = int(cfg.get("appointmentGraceMinutes", 5))
        followup_interval = int(cfg.get("appointmentFollowupIntervalMinutes", 10))
        max_followups = int(cfg.get("appointmentMaxFollowups", 2))
        no_show_threshold = int(cfg.get("appointmentNoShowThresholdMinutes", 25))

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
            if (
                str(booking.id or "").startswith("demo-sandbox-")
                or str(booking.customer_phone or "").startswith("demo:")
            ):
                continue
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
                    client_replied = _has_client_replied_since_monitoring(
                        db,
                        case=case,
                        booking=booking,
                        thread_id=thread_id,
                        now_utc=now,
                    )
                    if not client_replied:
                        cal_lock = _dyn("CALENDAR_MUTATION_LOCK", CALENDAR_MUTATION_LOCK)
                        cancel_error: Optional[Exception] = None
                        with cal_lock:
                            cs = _dyn("calendar_service", calendar_service)
                            if getattr(cs, "service", None):
                                try:
                                    if hasattr(cs, "delete_booking_event"):
                                        cs.delete_booking_event(booking.id)
                                    else:
                                        calendar_id = os.getenv("CALENDAR_ID", "primary")
                                        cs.service.events().delete(calendarId=calendar_id, eventId=booking.id).execute()
                                except Exception as exc:
                                    resp_status = getattr(getattr(exc, "resp", None), "status", None)
                                    if resp_status not in {404, 410}:
                                        cancel_error = exc
                                        db.rollback()
                                finally:
                                    if hasattr(cs, "invalidate_bookings_cache"):
                                        cs.invalidate_bookings_cache()
                                    elif hasattr(cs, "_cache"):
                                        cs._cache.clear()
                            elif hasattr(cs, "invalidate_bookings_cache"):
                                cs.invalidate_bookings_cache()
                            elif hasattr(cs, "_cache"):
                                cs._cache.clear()

                            if cancel_error is None:
                                booking.status = "cancelled"
                                open_sessions = (
                                    db.query(ArrivalSession)
                                    .filter(
                                        ArrivalSession.booking_id == booking.id,
                                        ArrivalSession.status != "closed",
                                    )
                                    .all()
                                )
                                for sess in open_sessions:
                                    sess.status = "closed"
                                    sess.closed_at = now
                                    sess.next_alert_at = None
                                    sess.followup_alert_active = False
                                    sess.booking_end_alarm_active = False
                                    sess.last_activity_at = now

                                case.state = "resolved_no_show"
                                case.requires_user_attention = False
                                case.next_followup_at = None
                                case.closed_at = now
                                case.updated_at = now
                                db.commit()

                        if cancel_error is not None:
                            logger.warning(
                                "Auto-cancel on no-show failed for booking %s: %s",
                                booking.id,
                                cancel_error,
                            )
                            record_audit_log(
                                db,
                                booking_id=booking.id,
                                case_id=case.id,
                                event_type="no_show_auto_cancel_error",
                                actor="system",
                                summary=f"Failed to auto-cancel {label} as no-show due to calendar error.",
                                details={
                                    "elapsedMinutes": round(elapsed_minutes, 1),
                                    "followupCount": case.followup_count,
                                    "error": _scrub_text(str(cancel_error)),
                                },
                                created_at=now,
                            )
                            db.commit()
                            continue

                        _clear_booking_reminder_marker(booking.id)
                        _dyn("publish_user_event", publish_user_event)(
                            "calendar_refresh",
                            {"bookingId": booking.id, "reason": "workflow_no_show_auto_cancelled"},
                        )
                        record_audit_log(
                            db,
                            booking_id=booking.id,
                            case_id=case.id,
                            event_type="no_show_auto_cancelled",
                            actor="system",
                            summary=f"Auto-cancelled {label} as no-show after {int(elapsed_minutes)} min past start with no arrival or client reply.",
                            details={
                                "elapsedMinutes": round(elapsed_minutes, 1),
                                "followupCount": case.followup_count,
                                "autoCancelled": True,
                            },
                            created_at=now,
                        )
                        post_assistant_message(
                            db,
                            sender="assistant",
                            text_body=(
                                f"{label} was automatically cancelled as a no-show after {int(elapsed_minutes)} "
                                "minutes past start with no arrival or reply from the client."
                            ),
                            case_id=case.id,
                            booking_id=booking.id,
                            metadata={
                                "caseState": "resolved_no_show",
                                "autoCancelled": True,
                                "severity": "info",
                                "actionRequired": False,
                            },
                            requires_alert=False,
                            severity="info",
                            action_required=False,
                            created_at=now,
                        )
                        db.commit()
                        processed += 1
                        continue

                    case.state = "resolved_no_show"
                    case.requires_user_attention = False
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
                    post_assistant_message(
                        db,
                        sender="assistant",
                        text_body=(
                            f"{label} is now {int(elapsed_minutes)} minutes past start with no arrival confirmed. "
                            "Flagged as a potential no-show."
                        ),
                        case_id=case.id,
                        booking_id=booking.id,
                        metadata={
                            "caseState": "resolved_no_show",
                            "severity": "info",
                            "actionRequired": False,
                            "actions": [
                                {"action": "cancel_booking", "label": "Cancel Booking", "caseId": case.id, "bookingId": booking.id, "style": "danger"},
                                {"action": "dismiss", "label": "Dismiss", "caseId": case.id, "bookingId": booking.id, "style": "secondary"},
                            ],
                        },
                        requires_alert=False,
                        severity="info",
                        action_required=False,
                        created_at=now,
                    )
                    db.commit()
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

                # L2-1: Skip generic overdue check-in outreach when an active Smart Ripple is running
                ctx_tick = _parse_json_dict(case.context_json)
                active_ripple = ctx_tick.get("ripple") if isinstance(ctx_tick.get("ripple"), dict) else None
                if active_ripple and active_ripple.get("phase") in ("eta_check", "pushback_pending"):
                    continue

                # 4. Respect human takeover, admin manual takeover pause & blocked contacts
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

                # L2-4: Admin manual takeover pause (30-min collision guard)
                admin_paused, manual_at = is_admin_takeover_paused(db, thread_id, now)
                if admin_paused:
                    manual_iso = _format_utc_iso(manual_at)
                    if ctx_tick.get("admin_pause_logged_at") != manual_iso:
                        ctx_tick["admin_pause_logged_at"] = manual_iso
                        case.context_json = json.dumps(ctx_tick, ensure_ascii=False)
                        case.updated_at = now
                        record_audit_log(
                            db,
                            booking_id=booking.id,
                            case_id=case.id,
                            event_type="admin_takeover_paused",
                            actor="system",
                            summary=(
                                f"Paused automated outreach for {label}: Admin replied manually "
                                f"within the last {ADMIN_TAKEOVER_PAUSE_MINUTES} mins."
                            ),
                            details={"lastManualReplyAt": manual_iso},
                            created_at=now,
                        )
                        db.commit()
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
                attempt_num = int(case.followup_count or 0) + 1
                idempotency_key = f"appt-wf:{case.id}:followup:{attempt_num}"
                existing_outreach = (
                    db.query(Message)
                    .filter(
                        Message.thread_id == thread_id,
                        Message.provider_message_id == idempotency_key,
                    )
                    .first()
                    if thread_id
                    else None
                )
                if existing_outreach is not None:
                    contacted_at = existing_outreach.at or now
                    case.followup_count = attempt_num
                    case.state = "awaiting_client_reply"
                    case.last_client_contact_at = contacted_at
                    case.next_followup_at = (
                        contacted_at + timedelta(minutes=followup_interval)
                        if attempt_num < max_followups
                        else None
                    )
                    case.updated_at = now
                    logger.info(
                        "Skipping duplicate overdue outreach dispatch for case %s attempt %s (message %s already recorded).",
                        case.id,
                        attempt_num,
                        existing_outreach.id,
                    )
                    db.commit()
                    processed += 1
                    continue

                should_send = False
                if case.followup_count == 0:
                    # Respect 30-minute ETA request cooldown (e.g. recent 1-hour reminder)
                    eta_status = _get_last_eta_request_status(
                        db,
                        booking=booking,
                        case=case,
                        thread_id=thread_id,
                        now_utc=now,
                    )
                    if not eta_status["etaCooldownActive"]:
                        should_send = True
                elif (
                    case.followup_count < max_followups
                    and case.next_followup_at is not None
                    and now >= case.next_followup_at
                ):
                    should_send = True

                if not should_send:
                    continue

                client_name, service_name, _ = _parse_summary_parts(booking.summary or "")
                start_label = booking.start_time.strftime("%I:%M %p").lstrip("0")
                transcript = _load_recent_thread_transcript(db, thread_id)
                sys_prompt = _build_tori_sms_system_prompt(
                    "Draft a relaxed, natural check-in text for a client who is a few minutes past their "
                    "appointment start time, asking if they're still on their way and roughly when they'll get here."
                )
                usr_prompt = (
                    f"Client: {client_name or 'Client'}\n"
                    f"Service: {service_name or 'Appointment'}\n"
                    f"Scheduled start: {start_label}\n"
                    f"Minutes past start: {int(elapsed_minutes)}\n"
                    f"Follow-up number: {attempt_num} of {max_followups}\n"
                    f"Recent SMS thread:\n{transcript}"
                )
                try:
                    raw_sms = _call_workflow_openai(
                        system_prompt=sys_prompt,
                        user_prompt=usr_prompt,
                        expect_json=False,
                    )
                    sms_text = _sanitize_workflow_sms_text(raw_sms)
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


def _send_post_commit_confirmation_sms(
    db: Session,
    *,
    booking: CalendarEvent,
    case: Optional[AppointmentWorkflowCase],
    account_key: str,
    thread_id: Optional[str],
    idempotency_key: str,
    now_utc: datetime,
    action_description: str,
    pre_generated_text: Optional[str] = None,
    task_directive: Optional[str] = None,
    user_prompt: Optional[str] = None,
) -> Tuple[bool, Optional[str]]:
    """Send a Tori-voice confirmation SMS AFTER a calendar mutation has already committed.

    Fail-closed without rolling back the committed calendar mutation and without
    fabricating hardcoded fallback prose (L2-2 / L2-3).
    """
    if not (booking.customer_phone or "").strip():
        return False, "no_phone"
    label = _scrub_text(booking.summary or f"Booking {booking.id}")

    try:
        if pre_generated_text and pre_generated_text.strip():
            sms_text = _sanitize_workflow_sms_text(pre_generated_text)
        else:
            raw_sms = _call_workflow_openai(
                system_prompt=_build_tori_sms_system_prompt(
                    task_directive or "Confirm the updated booking time warmly and casually."
                ),
                user_prompt=user_prompt or f"Booking: {label}",
                expect_json=False,
            )
            sms_text = _sanitize_workflow_sms_text(raw_sms)
    except Exception as exc:
        err_clean = _scrub_text(str(exc))
        record_audit_log(
            db,
            booking_id=booking.id,
            case_id=case.id if case else None,
            event_type="confirmation_sms_generation_failed",
            actor="system",
            summary=f"{action_description} for {label}, but confirmation SMS generation failed: {err_clean}",
            details={"error": err_clean},
            created_at=now_utc,
        )
        _, event_spec = post_assistant_message(
            db,
            sender="assistant",
            text_body=(
                f"{action_description} for {label} succeeded on the calendar, "
                f"but I couldn't generate a confirmation SMS ({err_clean}). No SMS was sent to the client."
            ),
            case_id=case.id if case else None,
            booking_id=booking.id,
            metadata={"smsWarning": "confirmation_sms_generation_failed"},
            requires_alert=True,
            alert_title="Calendar Updated - SMS Not Sent",
            severity="warning",
            action_required=True,
            created_at=now_utc,
        )
        db.commit()
        _emit_alert_event(event_spec)
        return False, err_clean

    sms_ok, sms_err = _send_workflow_sms(
        db,
        phone=booking.customer_phone,
        text_body=sms_text,
        account_key=account_key,
        thread_id=thread_id,
        idempotency_key=idempotency_key,
    )
    if not sms_ok:
        err_clean = _scrub_text(sms_err or "SMS delivery failed")
        record_audit_log(
            db,
            booking_id=booking.id,
            case_id=case.id if case else None,
            event_type="sms_delivery_failed",
            actor="system",
            summary=f"{action_description} for {label}, but confirmation SMS failed: {err_clean}",
            details={"error": err_clean},
            created_at=now_utc,
        )
        _, event_spec = post_assistant_message(
            db,
            sender="assistant",
            text_body=(
                f"{action_description} for {label} succeeded on the calendar, "
                f"but the confirmation SMS failed to deliver ({err_clean}). No SMS was sent to the client."
            ),
            case_id=case.id if case else None,
            booking_id=booking.id,
            metadata={"smsWarning": "sms_delivery_failed"},
            requires_alert=True,
            alert_title="Calendar Updated - SMS Failed",
            severity="warning",
            action_required=True,
            created_at=now_utc,
        )
        db.commit()
        _emit_alert_event(event_spec)
        return False, err_clean

    return True, None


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

    # A cancellation recorded outside this workflow can leave an otherwise-active
    # case behind.  Never let a later ETA/time-change reply revive that booking via
    # _execute_reschedule_under_lock (which intentionally marks valid reschedules as
    # scheduled).  Reconcile the stale case and its actionable prompts instead.
    if str(booking.status or "").strip().lower() in {"cancelled", "canceled"}:
        case.state = "resolved_cancelled"
        case.requires_user_attention = False
        case.next_followup_at = None
        case.proposed_start_time = None
        case.proposed_end_time = None
        case.closed_at = case.closed_at or now_utc
        case.updated_at = now_utc
        stale_alerts = (
            db.query(AppointmentAssistantMessage)
            .filter(
                AppointmentAssistantMessage.case_id == case.id,
                AppointmentAssistantMessage.requires_alert.is_(True),
                AppointmentAssistantMessage.alert_acked_at.is_(None),
            )
            .all()
        )
        for alert in stale_alerts:
            alert.alert_acked_at = now_utc
        case.user_alert_acked_at = now_utc
        record_audit_log(
            db,
            booking_id=booking.id,
            case_id=case.id,
            event_type="client_reply_after_cancellation",
            actor="client",
            summary=f"Received a client reply for cancelled {label}; no reschedule or automated SMS was sent.",
            created_at=now_utc,
        )
        post_assistant_message(
            db,
            sender="assistant",
            text_body=f"{label} remains cancelled. A later client reply was recorded without rescheduling or sending an automated confirmation.",
            case_id=case.id,
            booking_id=booking.id,
            metadata={"caseState": "resolved_cancelled", "replyOutcome": "booking_already_cancelled"},
            requires_alert=False,
            created_at=now_utc,
        )
        db.commit()
        return {"handled": True, "outcome": "booking_already_cancelled", "caseId": case.id}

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

    # 2b. L2-4: Admin manual takeover pause (30-min collision guard)
    admin_paused, manual_at = is_admin_takeover_paused(db, thread_id, now_utc)
    if admin_paused:
        record_audit_log(
            db,
            booking_id=booking.id,
            case_id=case.id,
            event_type="client_reply_admin_takeover_paused",
            actor="client",
            summary=f"Client replied for {label} during Admin manual takeover pause (no auto-SMS or reschedule).",
            details={"lastManualReplyAt": _format_utc_iso(manual_at)},
            created_at=now_utc,
        )
        post_assistant_message(
            db,
            sender="assistant",
            text_body=(
                f"Client replied for {label} while Admin is actively messaging them directly "
                f"(no auto-SMS or reschedule sent): \"{_scrub_text(body)}\""
            ),
            case_id=case.id,
            booking_id=booking.id,
            metadata={"caseState": case.state, "adminTakeoverPaused": True},
            requires_alert=False,
            created_at=now_utc,
        )
        db.commit()
        return {"handled": True, "outcome": "admin_takeover_paused", "caseId": case.id}

    cfg = _dyn("load_user_app_config", load_user_app_config)()
    account_key = booking.sms_account_key or case.sms_account_key or "primary"
    now_hobart_aware = now_utc.replace(tzinfo=timezone.utc).astimezone(TZ_HOBART)
    duration_minutes = max(15, int((booking.end_time - booking.start_time).total_seconds() // 60))
    recent_transcript = _load_recent_thread_transcript(db, thread_id)
    ripple = ctx.get("ripple") if isinstance(ctx.get("ripple"), dict) else None
    ripple_phase = str(ripple.get("phase") or "") if ripple else ""
    voice_rules = _load_tori_voice_rules()

    # 3. Classify reply via OpenAI outside all locks with FULL recent thread transcript (fail closed on outage)
    system_prompt = (
        "You analyze a client's SMS reply about their appointment and return STRICT JSON only:\n"
        "{\n"
        '  "intent": "running_late" | "running_early" | "reschedule" | "accept_alternative" | "accept_pushback" | "on_time" | "decline_pushback" | "cancel" | "arrived" | "unclear",\n'
        '  "eta_minutes_from_now": integer or null,\n'
        '  "requested_start_iso": ISO-8601 Australia/Hobart datetime string or null,\n'
        '  "summary_for_staff": short staff summary without phone numbers,\n'
        '  "reply_to_client": short casual first-person SMS reply from Tori (<=180 chars, no em/en dashes)\n'
        "}\n"
        f"For `reply_to_client` ONLY: {TORI_FIRST_PERSON_SMS_PERSONA}\n"
        + (f"{voice_rules}\n" if voice_rules else "")
        + "Keep `summary_for_staff` concise and staff-facing without phone numbers.\n"
        "MULTI-TURN DATE/TIME RESOLUTION RULE:\n"
        "- ALWAYS read the full Recent SMS thread to resolve relative dates, days, and AM/PM references.\n"
        "- For example, if an earlier message says 'tomorrow around 9' and the latest reply says '9pm', "
        "set requested_start_iso to TOMORROW's date at 21:00 Australia/Hobart, NEVER today.\n"
        "- RELATIVE LATENESS vs. TRAVEL ETA RULE:\n"
        "  * When the client says they are 'running X minutes late' or 'X minutes behind' (relative to their scheduled appointment time), "
        "set intent='running_late' and calculate requested_start_iso from `Current booked slot` start + X minutes "
        "(for example, a 2:30 PM booking + 'running 20 mins late' = 14:50 Australia/Hobart, NEVER `Current Australia/Hobart time` + 20 minutes!). "
        "Leave eta_minutes_from_now as null (or the minutes from `Current Australia/Hobart time` until that arrival time, NOT X).\n"
        "  * ONLY calculate requested_start_iso from `Current Australia/Hobart time` + X minutes (and set eta_minutes_from_now=X) "
        "when the client says they are 'X minutes away' or 'be there in X minutes'.\n"
        "- If they confirm they are on time / leaving now for their scheduled time, set intent='on_time'.\n"
        "- If ripple_phase == 'pushback_pending' and they agree to the pushed-back time, set intent='accept_pushback'.\n"
        "- If ripple_phase == 'pushback_pending' and they decline or cannot push back, set intent='decline_pushback'."
    )
    ripple_context_line = (
        f"Active ripple state: {json.dumps(ripple, ensure_ascii=False)}\n"
        if ripple_phase in ("eta_check", "pushback_pending")
        else ""
    )
    user_prompt = (
        f"Current Australia/Hobart time: {now_hobart_aware.isoformat()}\n"
        f"Booking: {label}\n"
        f"Current booked slot: {format_hobart_iso(booking.start_time)} to {format_hobart_iso(booking.end_time)} ({duration_minutes} mins)\n"
        f"Proposed alternative (if any): {format_hobart_iso(case.proposed_start_time)}\n"
        f"{ripple_context_line}"
        f"Recent SMS thread (chronological):\n{recent_transcript}\n\n"
        f"Latest client SMS: {body}"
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

    # Parse ETA / requested start time
    eta_mins_raw = parsed.get("eta_minutes_from_now")
    req_iso = parsed.get("requested_start_iso")
    booking_start_hobart = booking.start_time.replace(tzinfo=TZ_HOBART)
    mentions_relative_lateness = (
        bool(_RELATIVE_LATENESS_RE.search(body or ""))
        and not bool(_TRAVEL_ETA_RE.search(body or ""))
    )
    eta_mins: Optional[int] = None
    if eta_mins_raw is not None:
        try:
            eta_mins = max(1, int(eta_mins_raw))
        except (TypeError, ValueError):
            eta_mins = None

    revised_start_aware: Optional[datetime] = None
    if req_iso:
        try:
            revised_start_aware = parse_business_datetime(str(req_iso))
        except Exception:
            revised_start_aware = None

    # Deterministic guard: if client texted BEFORE their scheduled start time saying they are
    # running late, and the classifier erroneously computed an ETA before booking.start_time
    # (e.g. now + 20m = 2:22 PM instead of 2:30 PM + 20m = 2:50 PM), re-anchor to booking_start_hobart.
    if (
        intent == "running_late"
        and booking_start_hobart > now_hobart_aware
        and revised_start_aware is not None
        and revised_start_aware < booking_start_hobart
    ):
        late_offset_mins: Optional[int] = eta_mins
        if late_offset_mins is None and revised_start_aware > now_hobart_aware:
            late_offset_mins = max(
                1,
                int(round((revised_start_aware - now_hobart_aware).total_seconds() / 60.0)),
            )
        if late_offset_mins is not None:
            revised_start_aware = (
                booking_start_hobart + timedelta(minutes=late_offset_mins)
            ).replace(second=0, microsecond=0)
            ctx["eta_minutes"] = late_offset_mins
            # Discard pre-generated reply_to_client because it may quote the stale pre-booking time.
            reply_to_client = ""

    if revised_start_aware is None and eta_mins is not None:
        anchor_base = (
            booking_start_hobart
            if (
                intent == "running_late"
                and mentions_relative_lateness
                and (booking_start_hobart + timedelta(minutes=eta_mins)) > now_hobart_aware
            )
            else now_hobart_aware
        )
        revised_start_aware = (anchor_base + timedelta(minutes=eta_mins)).replace(second=0, microsecond=0)
        ctx["eta_minutes"] = eta_mins
    if revised_start_aware is None and intent == "accept_alternative" and case.proposed_start_time is not None:
        revised_start_aware = case.proposed_start_time.replace(tzinfo=TZ_HOBART)

    biz_now = _now_utc().replace(tzinfo=timezone.utc).astimezone(TZ_HOBART)
    min_start = max(now_hobart_aware, biz_now).replace(second=0, microsecond=0)

    # ------------------------------------------------------------------
    # 3b. Smart Ripple Phase 2 (Client B reply handling — L1-7)
    # ------------------------------------------------------------------
    if ripple and ripple_phase == "eta_check":
        try:
            orig_start_aware = (
                parse_business_datetime(str(ripple.get("origStartIso")))
                if ripple.get("origStartIso")
                else booking.start_time.replace(tzinfo=TZ_HOBART)
            )
        except Exception:
            orig_start_aware = booking.start_time.replace(tzinfo=TZ_HOBART)
        orig_overlap = int(ripple.get("origOverlapMinutes") or ripple.get("physicalOverlapMinutes") or 15)
        target_pushback = int(
            ripple.get("targetPushbackMinutes")
            or ripple.get("suggestedPushbackMinutes")
            or max(RIPPLE_MIN_PUSHBACK_MINUTES, orig_overlap - RIPPLE_OVERLAP_THRESHOLD_MINUTES)
        )
        required_start_aware = orig_start_aware + timedelta(minutes=target_pushback)
        ripple_depth = int(ripple.get("depth") or 1)

        # Check remaining physical overlap against Client A's moved slot
        source_booking = (
            db.query(CalendarEvent).filter(CalendarEvent.id == ripple.get("sourceBookingId")).first()
            if ripple.get("sourceBookingId")
            else None
        )

        # Phase 2A: Client B is already running late enough to clear overlap
        clears_overlap = False
        if revised_start_aware is not None and intent in ("running_late", "reschedule", "accept_alternative"):
            candidate_start = (
                min_start + timedelta(minutes=1)
                if revised_start_aware < min_start
                else revised_start_aware
            )
            candidate_end = candidate_start + timedelta(minutes=duration_minutes)
            if candidate_start >= required_start_aware:
                clears_overlap = True
            elif source_booking is not None:
                rem_overlap = _compute_physical_overlap_minutes(
                    source_booking.start_time,
                    source_booking.end_time,
                    candidate_start.replace(tzinfo=None),
                    candidate_end.replace(tzinfo=None),
                )
                if rem_overlap < RIPPLE_OVERLAP_THRESHOLD_MINUTES:
                    clears_overlap = True

            if clears_overlap:
                ok_resched, resched_err = _execute_reschedule_under_lock(
                    db,
                    booking=booking,
                    case=case,
                    new_start_aware=candidate_start,
                    duration_minutes=duration_minutes,
                    include_buffers=False,
                    now_utc=now_utc,
                    allow_overlap=True,
                )
                if not ok_resched:
                    _fail_case_closed(
                        db,
                        case=case,
                        booking=booking,
                        error_reason=resched_err or "Reschedule failed",
                        stage="ripple_phase2a_reschedule",
                        now_utc=now_utc,
                    )
                    return {"handled": True, "outcome": "failed", "caseId": case.id}

                _clear_booking_reminder_marker(booking.id)
                _dyn("publish_user_event", publish_user_event)(
                    "calendar_refresh",
                    {"bookingId": booking.id, "reason": "ripple_auto_moved_eta"},
                )
                new_time_str = candidate_start.strftime("%I:%M %p").lstrip("0")
                _send_post_commit_confirmation_sms(
                    db,
                    booking=booking,
                    case=case,
                    account_key=account_key,
                    thread_id=thread_id,
                    idempotency_key=f"appt-wf:{case.id}:ripple-eta-confirm:{int(now_utc.timestamp())}",
                    now_utc=now_utc,
                    action_description=f"Moved {label} to {new_time_str}",
                    pre_generated_text=reply_to_client or None,
                    task_directive=f"Warmly confirm you've moved their appointment to {new_time_str} to match their ETA.",
                    user_prompt=f"Booking: {label}\nNew time: {new_time_str}\nRecent SMS thread:\n{recent_transcript}",
                )
                record_audit_log(
                    db,
                    booking_id=booking.id,
                    case_id=case.id,
                    event_type="ripple_resolved_via_eta",
                    actor="system",
                    summary=f"Ripple resolved naturally: {label} was already running late; moved to {new_time_str}.",
                    details={"newStartTime": candidate_start.isoformat()},
                    created_at=now_utc,
                )
                post_assistant_message(
                    db,
                    sender="assistant",
                    text_body=(
                        f"{label} is already running late, so I moved them to {new_time_str}. "
                        "Overlap resolved without asking them to push back."
                    ),
                    case_id=case.id,
                    booking_id=booking.id,
                    metadata={"caseState": "monitoring", "rippleOutcome": "resolved_via_eta"},
                    requires_alert=False,
                    created_at=now_utc,
                )
                db.commit()
                # Check for Client C overlap at depth=1 (will escalate to Tori, never text Client C)
                cascade_result = _check_and_trigger_ripple(
                    db,
                    moved_booking=booking,
                    moved_case=case,
                    now_utc=now_utc,
                    ripple_depth=ripple_depth,
                )
                return {
                    "handled": True,
                    "outcome": "ripple_auto_moved_eta",
                    "caseId": case.id,
                    "newStartTime": candidate_start.isoformat(),
                    "ripple": cascade_result,
                }

        # Phase 2B: Client B is on time or only slightly late (overlap still >= 15 min)
        # Anchor pushback STRICTLY to B_orig_start + targetPushbackMinutes (L1-7)!
        pushed_start_aware = orig_start_aware + timedelta(minutes=target_pushback)
        pushed_end_aware = pushed_start_aware + timedelta(minutes=duration_minutes)
        pushed_label = pushed_start_aware.strftime("%I:%M %p").lstrip("0")
        orig_label = orig_start_aware.strftime("%I:%M %p").lstrip("0")
        client_name, service_name, _ = _parse_summary_parts(booking.summary or "")

        try:
            raw_push_sms = _call_workflow_openai(
                system_prompt=_build_tori_sms_system_prompt(
                    f"Ask the client casually and warmly if they'd mind pushing their {orig_label} "
                    f"appointment back by {target_pushback} minutes to {pushed_label}. "
                    "Do NOT mention another client by name or overshare."
                ),
                user_prompt=(
                    f"Client: {client_name or 'Client'}\n"
                    f"Service: {service_name or 'Appointment'}\n"
                    f"Original time: {orig_label}\n"
                    f"Requested pushback: {target_pushback} minutes to {pushed_label}\n"
                    f"Recent SMS thread:\n{recent_transcript}"
                ),
                expect_json=False,
            )
            push_sms = _sanitize_workflow_sms_text(raw_push_sms)
        except Exception as exc:
            _fail_case_closed(
                db,
                case=case,
                booking=booking,
                error_reason=str(exc),
                stage="ripple_pushback_generation",
                now_utc=now_utc,
            )
            return {"handled": True, "outcome": "failed", "caseId": case.id}

        # Commit pushback_pending state BEFORE sending SMS (L1-1)
        ripple["phase"] = "pushback_pending"
        ripple["pushedStartIso"] = pushed_start_aware.isoformat()
        ripple["pushedEndIso"] = pushed_end_aware.isoformat()
        ctx["ripple"] = sanitize_user_payload(ripple)
        case.context_json = json.dumps(ctx, ensure_ascii=False)
        case.proposed_start_time = pushed_start_aware.replace(tzinfo=None)
        case.proposed_end_time = pushed_end_aware.replace(tzinfo=None)
        case.state = "awaiting_client_reply"
        case.last_client_contact_at = now_utc
        case.updated_at = now_utc
        db.commit()

        sms_ok, sms_err = _send_workflow_sms(
            db,
            phone=booking.customer_phone,
            text_body=push_sms,
            account_key=account_key,
            thread_id=thread_id,
            idempotency_key=f"appt-wf:{case.id}:ripple-pushback:{int(now_utc.timestamp())}",
        )
        if not sms_ok:
            _fail_case_closed(
                db,
                case=case,
                booking=booking,
                error_reason=sms_err or "SMS delivery failed",
                stage="ripple_pushback_sms",
                now_utc=now_utc,
            )
            return {"handled": True, "outcome": "failed", "caseId": case.id}

        record_audit_log(
            db,
            booking_id=booking.id,
            case_id=case.id,
            event_type="ripple_phase2_pushback_asked",
            actor="system",
            summary=f"Asked {label} to push back {target_pushback}m from {orig_label} to {pushed_label}.",
            details={
                "origStartIso": orig_start_aware.isoformat(),
                "pushedStartIso": pushed_start_aware.isoformat(),
                "targetPushbackMinutes": target_pushback,
            },
            created_at=now_utc,
        )
        post_assistant_message(
            db,
            sender="assistant",
            text_body=(
                f"{label} is on track for {orig_label}, so I asked if they can push back "
                f"{target_pushback} mins to {pushed_label}."
            ),
            case_id=case.id,
            booking_id=booking.id,
            metadata={
                "caseState": "awaiting_client_reply",
                "ripplePhase": "pushback_pending",
                "proposedStartTime": pushed_start_aware.isoformat(),
            },
            requires_alert=False,
            created_at=now_utc,
        )
        db.commit()
        return {
            "handled": True,
            "outcome": "ripple_pushback_requested",
            "caseId": case.id,
            "proposedStartTime": pushed_start_aware.isoformat(),
            "targetPushbackMinutes": target_pushback,
        }

    if ripple and ripple_phase == "pushback_pending":
        try:
            pushed_start_aware = (
                parse_business_datetime(str(ripple.get("pushedStartIso")))
                if ripple.get("pushedStartIso")
                else case.proposed_start_time.replace(tzinfo=TZ_HOBART)
            )
        except Exception:
            pushed_start_aware = booking.start_time.replace(tzinfo=TZ_HOBART) + timedelta(
                minutes=int(ripple.get("targetPushbackMinutes") or RIPPLE_MIN_PUSHBACK_MINUTES)
            )
        ripple_depth = int(ripple.get("depth") or 1)

        if intent in ("accept_pushback", "accept_alternative", "reschedule", "running_late"):
            target_start_aware = pushed_start_aware
            if revised_start_aware is not None and revised_start_aware >= pushed_start_aware:
                target_start_aware = revised_start_aware
            if target_start_aware < min_start:
                target_start_aware = min_start + timedelta(minutes=1)

            ok_resched, resched_err = _execute_reschedule_under_lock(
                db,
                booking=booking,
                case=case,
                new_start_aware=target_start_aware,
                duration_minutes=duration_minutes,
                include_buffers=False,
                now_utc=now_utc,
                allow_overlap=True,
            )
            if not ok_resched:
                _fail_case_closed(
                    db,
                    case=case,
                    booking=booking,
                    error_reason=resched_err or "Reschedule failed",
                    stage="ripple_pushback_reschedule",
                    now_utc=now_utc,
                )
                return {"handled": True, "outcome": "failed", "caseId": case.id}

            _clear_booking_reminder_marker(booking.id)
            _dyn("publish_user_event", publish_user_event)(
                "calendar_refresh",
                {"bookingId": booking.id, "reason": "ripple_pushback_accepted"},
            )
            new_time_str = target_start_aware.strftime("%I:%M %p").lstrip("0")
            _send_post_commit_confirmation_sms(
                db,
                booking=booking,
                case=case,
                account_key=account_key,
                thread_id=thread_id,
                idempotency_key=f"appt-wf:{case.id}:ripple-push-confirm:{int(now_utc.timestamp())}",
                now_utc=now_utc,
                action_description=f"Moved {label} to {new_time_str}",
                pre_generated_text=reply_to_client or None,
                task_directive=f"Thank them warmly and confirm their booking is now at {new_time_str}.",
                user_prompt=f"Booking: {label}\nNew time: {new_time_str}\nRecent SMS thread:\n{recent_transcript}",
            )
            record_audit_log(
                db,
                booking_id=booking.id,
                case_id=case.id,
                event_type="ripple_pushback_accepted",
                actor="client",
                summary=f"{label} accepted pushback; moved to {new_time_str}.",
                details={"newStartTime": target_start_aware.isoformat()},
                created_at=now_utc,
            )
            post_assistant_message(
                db,
                sender="assistant",
                text_body=f"{label} agreed to push back. I moved them to {new_time_str}.",
                case_id=case.id,
                booking_id=booking.id,
                metadata={"caseState": "monitoring", "rippleOutcome": "pushback_accepted"},
                requires_alert=False,
                created_at=now_utc,
            )
            db.commit()
            # 1-hop cascade check against Client C -> escalates to Tori if >= 15 min overlap
            cascade_result = _check_and_trigger_ripple(
                db,
                moved_booking=booking,
                moved_case=case,
                now_utc=now_utc,
                ripple_depth=ripple_depth,
            )
            return {
                "handled": True,
                "outcome": "ripple_pushback_accepted",
                "caseId": case.id,
                "newStartTime": target_start_aware.isoformat(),
                "ripple": cascade_result,
            }

        # Client B declined pushback or replied unclearly -> escalate to Tori
        ctx.pop("ripple", None)
        case.context_json = json.dumps(ctx, ensure_ascii=False)
        case.state = "awaiting_user_decision"
        case.requires_user_attention = True
        case.updated_at = now_utc
        record_audit_log(
            db,
            booking_id=booking.id,
            case_id=case.id,
            event_type="ripple_pushback_declined",
            actor="client",
            summary=f"{label} could not push back: {summary_for_staff}",
            created_at=now_utc,
        )
        _, event_spec = post_assistant_message(
            db,
            sender="assistant",
            text_body=f"{label} can't push back ({summary_for_staff}). Please decide how you'd like to handle the overlap.",
            case_id=case.id,
            booking_id=booking.id,
            metadata={
                "caseState": "awaiting_user_decision",
                "rippleOutcome": "pushback_declined",
                "actions": [
                    {"action": "keep_slot", "label": "Keep Slot", "caseId": case.id, "bookingId": booking.id, "style": "secondary"},
                    {"action": "cancel_booking", "label": "Cancel Booking", "caseId": case.id, "bookingId": booking.id, "style": "danger"},
                ],
            },
            requires_alert=True,
            alert_title="Client Declined Pushback",
            severity="urgent",
            action_required=True,
            created_at=now_utc,
        )
        db.commit()
        _emit_alert_event(event_spec)
        return {"handled": True, "outcome": "ripple_pushback_declined", "caseId": case.id}

    # ------------------------------------------------------------------
    # 4. Normal Client A autonomous move (running_late / running_early / reschedule / accept_alternative)
    # ------------------------------------------------------------------
    if intent in ("running_late", "running_early", "reschedule", "accept_alternative") and revised_start_aware is not None:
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
            # L1-4: Autonomous Client A move uses allow_overlap=True ("Bird in the Hand")
            ok_resched, conflict_err = _execute_reschedule_under_lock(
                db,
                booking=booking,
                case=case,
                new_start_aware=revised_start_aware,
                duration_minutes=duration_minutes,
                include_buffers=False,
                now_utc=now_utc,
                allow_overlap=True,
            )
            if ok_resched:
                # Released CALENDAR_MUTATION_LOCK -> clear reminder, emit refresh, send SMS under OUTBOUND_SMS_SEND_LOCK
                _clear_booking_reminder_marker(booking.id)
                pub_fn = _dyn("publish_user_event", publish_user_event)
                pub_fn(
                    "calendar_refresh",
                    {"bookingId": booking.id, "reason": "auto_rescheduled"},
                )

                new_time_str = revised_start_aware.strftime("%I:%M %p").lstrip("0")
                _send_post_commit_confirmation_sms(
                    db,
                    booking=booking,
                    case=case,
                    account_key=account_key,
                    thread_id=thread_id,
                    idempotency_key=f"appt-wf:{case.id}:resched:{int(now_utc.timestamp())}",
                    now_utc=now_utc,
                    action_description=f"Auto-rescheduled {label} to {new_time_str}",
                    pre_generated_text=reply_to_client or None,
                    task_directive=f"Warmly and casually confirm their booking has been moved to {new_time_str}.",
                    user_prompt=f"Booking: {label}\nNew time: {new_time_str}\nRecent SMS thread:\n{recent_transcript}",
                )

                record_audit_log(
                    db,
                    booking_id=booking.id,
                    case_id=case.id,
                    event_type="auto_rescheduled",
                    actor="system",
                    summary=f"Auto-rescheduled {label} to {new_time_str} (allow_overlap=True).",
                    details={
                        "newStartTime": revised_start_aware.isoformat(),
                        "newEndTime": revised_end_aware.isoformat(),
                        "includeBuffers": False,
                    },
                    created_at=now_utc,
                )
                # L2-5: Silent FYI (requires_alert=False) for routine autonomous reschedules
                post_assistant_message(
                    db,
                    sender="assistant",
                    text_body=(
                        f"Auto-rescheduled {label} to {new_time_str} based on client reply. "
                        "Continuous monitoring reset for the updated start time."
                    ),
                    case_id=case.id,
                    booking_id=booking.id,
                    metadata={
                        "caseState": "monitoring",
                        "proposedStartTime": revised_start_aware.isoformat(),
                        "proposedEndTime": revised_end_aware.isoformat(),
                    },
                    requires_alert=False,
                    created_at=now_utc,
                )
                db.commit()

                # Trigger Smart Ripple check outside all locks
                ripple_result = _check_and_trigger_ripple(
                    db,
                    moved_booking=booking,
                    moved_case=case,
                    now_utc=now_utc,
                    ripple_depth=0,
                )
                return {
                    "handled": True,
                    "outcome": "auto_rescheduled",
                    "caseId": case.id,
                    "newStartTime": revised_start_aware.isoformat(),
                    "ripple": ripple_result,
                }

            # Calendar provider or sanity guard failed -> fail closed (zero DB mutation, zero SMS)
            _fail_case_closed(
                db,
                case=case,
                booking=booking,
                error_reason=conflict_err or "Could not reschedule booking.",
                stage="auto_reschedule",
                now_utc=now_utc,
            )
            return {"handled": True, "outcome": "failed", "caseId": case.id}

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

        admin_paused, _ = is_admin_takeover_paused(
            db,
            thread.id if thread else b.thread_id,
            now_utc,
        )
        eta_status = _get_last_eta_request_status(
            db,
            booking=b,
            case=case,
            thread_id=thread.id if thread else b.thread_id,
            now_utc=now_utc,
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
            "adminTakeoverPaused": admin_paused,
            "lastEtaRequestAt": eta_status["lastEtaRequestAt"],
            "minutesSinceLastEtaRequest": eta_status["minutesSinceLastEtaRequest"],
            "etaCooldownActive": eta_status["etaCooldownActive"],
            "etaReminderReplied": eta_status["etaReminderReplied"],
            "lastClientReplyAfterEtaRequest": eta_status["lastClientReplyAfterEtaRequest"],
            "autoFollowupDueInMinutes": auto_followup_due_in_minutes,
            "arrivalStatus": arrival_status,
            "arrivedAt": _format_utc_iso(arrived_at) if arrived_at else None,
            "workflowCase": serialize_workflow_case(db, case, cfg=cfg) if case else None,
            "recentMessages": recent_msgs,
            "recentAudit": [serialize_audit_log(a) for a in reversed(audits)],
        })

    return booking_snapshots


def _round_currency(value: float) -> float:
    return round(float(value) * 100.0) / 100.0


def _load_service_addons_safe() -> List[Dict[str, Any]]:
    loader = _dyn("load_service_addons", None)
    if loader is None:
        try:
            from backend.services.settings_service import load_service_addons as loader
        except ImportError:
            try:
                from services.settings_service import load_service_addons as loader
            except ImportError:
                return []
    try:
        items = loader() if callable(loader) else []
        return items if isinstance(items, list) else []
    except Exception:
        return []


def _build_today_tally_snapshot(db: Session, now_hobart: datetime) -> Dict[str, Any]:
    """Build today's Daily Tally summary (Australia/Hobart) matching DailyTallyView/bookingTotals."""
    day_start = now_hobart.replace(hour=0, minute=0, second=0, microsecond=0)
    day_end = day_start + timedelta(days=1)
    today_bookings = (
        db.query(CalendarEvent)
        .filter(
            CalendarEvent.start_time >= day_start,
            CalendarEvent.start_time < day_end,
        )
        .order_by(CalendarEvent.start_time.asc())
        .all()
    )

    raw_addons = _load_service_addons_safe()
    seen_addons: set[str] = set()
    natural_addons: List[Tuple[str, float]] = []
    for addon in raw_addons:
        if not isinstance(addon, dict):
            continue
        name = re.sub(r"\s+", " ", str(addon.get("name") or "").strip().lower())
        if not name or "natural" not in name or name in seen_addons:
            continue
        try:
            price = float(addon.get("price", 0))
        except (TypeError, ValueError):
            continue
        if price <= 0:
            continue
        seen_addons.add(name)
        natural_addons.append((name, price))

    arrived_count = 0
    gross_total = 0.0
    extras_total = 0.0
    net_total = 0.0

    for booking in today_bookings:
        if booking.amount is None:
            continue
        status_low = (booking.status or "").strip().lower()
        if status_low in ("cancelled", "no_show", "not_arrived"):
            continue
        is_arrived = status_low in ("arrived", "completed") or _booking_has_arrived(
            db, booking, booking.thread_id
        )
        if not is_arrived:
            continue

        arrived_count += 1
        gross = _round_currency(booking.amount)
        _, parsed_service, _ = _parse_summary_parts(booking.summary or "")
        text_sources = [
            re.sub(r"\s+", " ", src.strip().lower())
            for src in (parsed_service, booking.summary or "")
            if src and src.strip()
        ]
        deduction = 0.0
        for addon_name, addon_price in natural_addons:
            pat = re.compile(rf"(?:^|[^a-z0-9]){re.escape(addon_name)}(?:$|[^a-z0-9])", re.IGNORECASE)
            if any(pat.search(src) for src in text_sources):
                deduction = _round_currency(deduction + addon_price)

        net = _round_currency(max(0.0, gross - deduction))
        gross_total = _round_currency(gross_total + gross)
        extras_total = _round_currency(extras_total + deduction)
        net_total = _round_currency(net_total + net)

    share_40_total = _round_currency(net_total * 0.4)
    return {
        "date": day_start.strftime("%Y-%m-%d"),
        "arrivedCount": arrived_count,
        "netTotal": net_total,
        "extrasTotal": extras_total,
        "grossTotal": gross_total,
        "share40Total": share_40_total,
    }


def _build_working_hours_snapshot(now_hobart: datetime, days: int = 4) -> List[Dict[str, Any]]:
    """Return concise working hours / availability for today and the next 3 days."""
    avail_loader = _dyn("load_availability_config", load_availability_config)
    cfg = avail_loader() if callable(avail_loader) else {}
    weekly = cfg.get("weeklyHours") if isinstance(cfg, dict) else []
    by_day: Dict[str, Dict[str, Any]] = {}
    if isinstance(weekly, list):
        for entry in weekly:
            if isinstance(entry, dict) and entry.get("day"):
                by_day[str(entry["day"]).strip().lower()] = entry

    summary: List[Dict[str, Any]] = []
    for offset in range(max(1, int(days))):
        target_date = now_hobart.date() + timedelta(days=offset)
        day_name = DAY_NAMES[target_date.weekday()] if target_date.weekday() < len(DAY_NAMES) else target_date.strftime("%A")
        entry = by_day.get(day_name.lower(), {})
        enabled = bool(entry.get("enabled", False))
        summary.append({
            "date": target_date.isoformat(),
            "day": day_name,
            "enabled": enabled,
            "open": entry.get("open") if enabled else None,
            "close": entry.get("close") if enabled else None,
        })
    return summary


def _build_pending_questions_snapshot(db: Session, limit: int = 10) -> Dict[str, Any]:
    """Return phone-scrubbed summary of pending forwarded information requests."""
    events = (
        db.query(ThreadEvent)
        .filter(ThreadEvent.type.in_(["information-request", "catch-up-handoff"]))
        .order_by(ThreadEvent.at.desc(), ThreadEvent.id.desc())
        .limit(50)
        .all()
    )
    unresolved: List[Dict[str, Any]] = []
    for event in events:
        meta = _parse_json_dict(event.meta)
        if meta.get("status") == "resolved":
            continue
        customer_message = None
        customer_message_id = meta.get("customer_message_id")
        if customer_message_id:
            customer_message = (
                db.query(Message)
                .filter(
                    Message.id == customer_message_id,
                    Message.thread_id == event.thread_id,
                    Message.role == "customer",
                )
                .first()
            )
        if customer_message is None:
            customer_message = (
                db.query(Message)
                .filter(
                    Message.thread_id == event.thread_id,
                    Message.role == "customer",
                )
                .order_by(Message.at.desc(), Message.id.desc())
                .first()
            )
        question = _scrub_text(customer_message.text if customer_message and customer_message.text else "")
        reason = _scrub_text(meta.get("reason") or "More business information is needed.")
        unresolved.append({
            "requestEventId": event.id,
            "question": question[:220],
            "reason": reason[:180],
            "createdAt": _format_utc_iso(event.at),
        })
    return {
        "count": len(unresolved),
        "items": unresolved[: max(1, int(limit))],
    }


def _extract_raw_phone_from_message(raw_message: str) -> Optional[str]:
    """Extract a candidate phone number from an unscrubbed admin message."""
    for match in re.finditer(r"(?:\+?\d[\d\s\-()]{7,18}\d)", str(raw_message or "")):
        candidate = match.group(0).strip()
        digits = re.sub(r"\D", "", candidate)
        if 8 <= len(digits) <= 15:
            return candidate
    return None


def _record_bulk_sms_opt_out_fn():
    fn = _dyn("record_bulk_sms_opt_out", None)
    if fn is not None:
        return fn
    try:
        from backend.services.bulk_sms_service import record_bulk_sms_opt_out as fn
    except ImportError:
        from services.bulk_sms_service import record_bulk_sms_opt_out as fn
    return fn


def handle_user_enquiry_message(
    db: Session,
    *,
    message: str,
    booking_id: Optional[str] = None,
    sender_role: str = "user",
    source: Optional[str] = None,
    username: Optional[str] = None,
    thread_scope: Optional[str] = None,
) -> Dict[str, Any]:
    """Answer a natural-language staff/user enquiry using deterministic live DB context + OpenAI."""
    now_utc = _now_utc()
    now_hobart = to_hobart_naive(now_utc.replace(tzinfo=timezone.utc))
    cfg = _dyn("load_user_app_config", load_user_app_config)()
    if sender_role == "user" and not bool(cfg.get("userAssistantAiEnabled", True)):
        raise UserAssistantDisabledError("Assistant AI responses are currently turned off by admin.")
    settings = _extract_workflow_settings(cfg)
    normalized_source = str(source).strip() if source and str(source).strip() else None
    normalized_thread_scope = str(thread_scope).strip() if thread_scope and str(thread_scope).strip() else None
    normalized_username = str(username).strip().lower() if username and str(username).strip() else None

    def _with_source(meta: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        if not normalized_source and not normalized_thread_scope:
            return meta
        merged = dict(meta or {})
        if normalized_source:
            merged["source"] = normalized_source
        if normalized_thread_scope:
            merged["threadScope"] = normalized_thread_scope
        return merged

    user_msg, _ = post_assistant_message(
        db,
        sender=sender_role,
        text_body=message,
        booking_id=booking_id,
        metadata=_with_source(),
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
        day_end = day_start + timedelta(days=7)
        bookings = (
            bookings_q.filter(
                CalendarEvent.start_time >= day_start - timedelta(hours=6),
                CalendarEvent.start_time <= day_end,
            )
            .order_by(CalendarEvent.start_time.asc())
            .limit(30)
            .all()
        )

    booking_snapshots = _build_enquiry_booking_snapshots(db, bookings, now_utc, now_hobart, cfg)

    raw_history_rows = (
        db.query(AppointmentAssistantMessage)
        .filter(AppointmentAssistantMessage.id != user_msg.id)
        .order_by(AppointmentAssistantMessage.created_at.desc(), AppointmentAssistantMessage.id.desc())
        .limit(40)
        .all()
    )
    history_rows = [
        row for row in raw_history_rows
        if message_matches_thread_scope(row.metadata_json, normalized_thread_scope)
    ][:8]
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

    pending_tasks_q = db.query(ScheduledAssistantTask).filter(
        ScheduledAssistantTask.status == "pending"
    )
    if booking_id:
        pending_tasks_q = pending_tasks_q.filter(ScheduledAssistantTask.booking_id == booking_id)
    pending_task_rows = (
        pending_tasks_q.order_by(ScheduledAssistantTask.run_at_utc.asc()).limit(50).all()
    )
    pending_scheduled_tasks = [
        {
            "taskId": row.id,
            "bookingId": row.booking_id,
            "actionType": row.action_type,
            "runAtLocal": format_hobart_iso(to_hobart_naive(row.run_at_utc.replace(tzinfo=timezone.utc))),
            "onlyIfNotArrived": bool(row.only_if_not_arrived),
            "notifyClient": bool(row.notify_client),
            "note": _scrub_text(row.note) if row.note else None,
        }
        for row in pending_task_rows
    ]

    today_tally = _build_today_tally_snapshot(db, now_hobart)
    working_hours_snapshot = _build_working_hours_snapshot(now_hobart, days=4)
    pending_questions = _build_pending_questions_snapshot(db, limit=10)
    rachel_memories: List[Dict[str, Any]] = []
    if normalized_username:
        rachel_memories = [
            {"category": row.category, "content": _scrub_text(row.content)}
            for row in load_rachel_memories(db, normalized_username, limit=50)
        ]

    enquiry_payload = {
        "currentLocalTime": format_hobart_iso(now_hobart),
        "callerRole": sender_role,
        "workflowEnabled": settings["appointmentWorkflowEnabled"],
        "graceMinutes": settings["appointmentGraceMinutes"],
        "overdueNotCheckedInCount": overdue_not_checked_in_count,
        "upcomingCount": upcoming_count,
        "bookings": booking_snapshots,
        "todayTally": today_tally,
        "workingHours": working_hours_snapshot,
        "pendingQuestions": pending_questions,
        "pendingScheduledTasks": pending_scheduled_tasks,
        "recentConversation": recent_conversation,
        "rachelMemories": rachel_memories,
        "staffMessage": _scrub_text(message),
    }

    system_prompt = (
        "You are Tori's Appointment Assistant helping her (and Admin) check on bookings, late clients, ETAs, "
        "arrival check-ins, Today's Tally/earnings, Working Hours/availability, Pending Questions, messages, "
        "reschedules, cancellations, delayed scheduled tasks, and (Admin only) Bulk SMS Do-Not-Contact requests. "
        "Answer clearly and concisely using ONLY the verified live data provided. Never invent "
        "bookings, tally figures, working hours, ETAs, scheduled tasks, or phone numbers, and never include raw phone numbers.\n\n"
        "MANDATORY REPORTING RULES:\n"
        "1. Whenever ANY booking has timingStatus == \"overdue_not_checked_in\" and the user asks about bookings/schedule/next booking, ALWAYS report it FIRST "
        "(include client name, scheduled time, exact minutesOverdue, arrivalStatus, and whether auto-follow-up "
        "is still in its grace period using autoFollowupDueInMinutes or if workflowEnabled is false), and THEN "
        "mention the next \"upcoming\" booking.\n"
        "2. When an \"overdue_not_checked_in\" booking has hasCustomerPhone == true and has not just been contacted "
        "(workflowCase is null or followupCount == 0) AND etaCooldownActive is false, concisely offer to message them to check on their ETA.\n"
        "3. When Tori asks how far away a client is or about their ETA: report `lastClientReplyAfterEtaRequest` if "
        "`etaReminderReplied` is true, OR explicitly advise that an ETA check-in / 1-hour reminder was sent "
        "`minutesSinceLastEtaRequest` minutes ago and we haven't had a reply yet.\n"
        "4. If `etaCooldownActive` is true (30 minutes or less since the last ETA request), DO NOT offer to send "
        "another ETA follow-up and DO NOT emit action `send_followup`.\n"
        "5. Use recentConversation to understand short staff confirmations (e.g. \"yes\", \"go ahead\", \"message them\").\n"
        "6. Use `pendingScheduledTasks[]` to answer questions like \"what tasks are scheduled?\" and to find `taskId` when cancelling a scheduled task.\n"
        "7. Use `todayTally` (arrivedCount, netTotal, extrasTotal, grossTotal, share40Total) to answer questions about today's tally or earnings.\n"
        "8. Use `workingHours` to answer questions about working hours or availability for today and the next 3 days.\n"
        "9. Use `pendingQuestions` to report how many client questions are waiting in the Questions tab and summarize them concisely.\n\n"
        "RESPONSE FORMAT (STRICT JSON ONLY, NO MARKDOWN FENCES):\n"
        "{\"reply\": \"<concise answer>\", \"action\": null | {\n"
        "  \"type\": \"send_followup\" | \"send_message\" | \"reschedule_booking\" | \"cancel_booking\" | \"schedule_task\" | \"cancel_scheduled_task\" | \"add_to_bulk_sms_dnc\",\n"
        "  \"bookingId\": \"<verified bookingId from bookings[] (optional for add_to_bulk_sms_dnc if phone was provided in admin message)>\",\n"
        "  \"messageIntent\": \"<optional: what Tori wants to say to the client>\",\n"
        "  \"newStartIso\": \"<ISO-8601 Australia/Hobart datetime, required for reschedule_booking or schedule_task with scheduledAction=reschedule_booking>\",\n"
        "  \"notifyClient\": true,\n"
        "  \"note\": \"<optional context or message instruction>\",\n"
        "  \"reason\": \"<optional reason for add_to_bulk_sms_dnc>\",\n"
        "  \"scheduledAction\": \"<for schedule_task: cancel_booking | send_message | reschedule_booking>\",\n"
        "  \"delayMinutes\": \"<for schedule_task: integer 1..10080 (alternative to runAtIso)>\",\n"
        "  \"runAtIso\": \"<for schedule_task: ISO-8601 Australia/Hobart datetime (alternative to delayMinutes)>\",\n"
        "  \"onlyIfNotArrived\": false,\n"
        "  \"taskId\": \"<for cancel_scheduled_task: verified taskId from pendingScheduledTasks[]>\"\n"
        "}}\n\n"
        "CRITICAL ACTION RULE:\n"
        "- Only emit \"action\" when staff EXPLICITLY asks or confirms in the current staffMessage to "
        "message/text/follow up, reschedule, cancel, schedule a delayed task, cancel a scheduled task, or (Admin only) add a contact to Bulk SMS DNC.\n"
        "- `add_to_bulk_sms_dnc` is STRICTLY ADMIN ONLY (`callerRole == \"admin\"`). If `callerRole == \"user\"`, politely explain that only Admin can add numbers to the Bulk SMS DNC list.\n"
        "- You CAN schedule delayed actions (e.g. \"cancel Davo's booking in 25 minutes\", \"cancel Michael in 20 minutes if he hasn't arrived\", "
        "\"message Chris at 7:30 PM asking if he's still on\") using `action.type = \"schedule_task\"`! "
        "When staff asks to do an action LATER (in X minutes, at a specific time, or conditionally if they haven't arrived), "
        "ALWAYS emit `action.type = \"schedule_task\"` (with `scheduledAction`, `delayMinutes` or `runAtIso`, `onlyIfNotArrived`, `notifyClient`, and `note`) — "
        "NEVER execute `cancel_booking`, `send_message`, or `reschedule_booking` immediately for a delayed request.\n"
        "- When staff asks to cancel a scheduled task (e.g. \"cancel that scheduled task\"), emit `action.type = \"cancel_scheduled_task\"` "
        "with the matching `taskId` from `pendingScheduledTasks[]` (or `bookingId`).\n"
        "- `cancel_booking` with `\"notifyClient\": true` BOTH cancels the booking on the calendar AND automatically "
        "sends a natural Tori-voice SMS to the client using your `\"note\"`.\n"
        "- Whenever staff asks to cancel a booking immediately and notify/message the client, OR asks to call off an upcoming "
        "appointment right now (e.g., \"notify the client that something's come up and I'll get back to them when I'm able to see them\", "
        "\"tell them I can't make it\", \"cancel and let them know\"), ALWAYS emit `action.type = \"cancel_booking\"` "
        "with `\"notifyClient\": true` and put the apology/reason in `\"note\"` — NEVER emit `send_message` alone!\n"
        "- Same for `reschedule_booking`: `\"notifyClient\": true` automatically sends the client SMS too.\n"
        "- Use type=\"send_followup\" for overdue ETA check-ins and type=\"send_message\" for general messages that do NOT cancel or reschedule a booking.\n"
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
            metadata=_with_source({"error": True}),
            requires_alert=False,
            created_at=_now_utc(),
        )
        db.commit()
        raise HTTPException(status_code=503, detail=err_text) from exc

    assistant_msg: Optional[AppointmentAssistantMessage] = None
    action_type = (raw_action.get("type") or "").strip().lower() if isinstance(raw_action, dict) else ""
    if action_type in ("send_followup", "send_message", "reschedule_booking", "cancel_booking"):
        target_booking_id = str(raw_action.get("bookingId") or "").strip()
        bookings_by_id = {b.id: b for b in bookings}
        target_booking = bookings_by_id.get(target_booking_id)
        if target_booking is None:
            logger.warning(
                "Appointment Assistant emitted %s for unverified bookingId=%s; skipping action.",
                action_type,
                _scrub_text(target_booking_id),
            )
            reply_text = (
                f"{reply_text}\n\n"
                "(No action was taken because the referenced booking could not be verified.)"
            )
        else:
            action_now = _now_utc()
            target_label = _scrub_text(target_booking.summary or f"Booking {target_booking.id}")
            target_thread = _resolve_booking_thread(db, target_booking)
            target_thread_id = target_thread.id if target_thread else target_booking.thread_id
            target_account = target_booking.sms_account_key or (target_thread.sms_account_key if target_thread else "primary") or "primary"
            notify_client = bool(raw_action.get("notifyClient", True))
            message_intent = _scrub_text(raw_action.get("messageIntent")) if raw_action.get("messageIntent") else ""
            action_note = (
                message_intent
                or (_scrub_text(raw_action.get("note")) if raw_action.get("note") else "")
                or f"Staff requested {action_type} in chat: {_scrub_text(message)}"
            )

            if action_type in ("send_followup", "send_message"):
                target_case_existing = (
                    db.query(AppointmentWorkflowCase)
                    .filter(AppointmentWorkflowCase.booking_id == target_booking.id)
                    .first()
                )
                eta_status_action = (
                    _get_last_eta_request_status(
                        db,
                        booking=target_booking,
                        case=target_case_existing,
                        thread_id=target_thread_id,
                        now_utc=action_now,
                    )
                    if action_type == "send_followup"
                    else {"etaCooldownActive": False}
                )
                if action_type == "send_followup" and eta_status_action.get("etaCooldownActive"):
                    mins_since = eta_status_action.get("minutesSinceLastEtaRequest")
                    cooldown_note = (
                        f"I already sent an ETA check-in to {target_label} {mins_since} minutes ago "
                        f"and haven't heard back yet. I'll wait until more than {ETA_REQUEST_COOLDOWN_MINUTES} minutes "
                        "have passed before messaging them again."
                    )
                    record_audit_log(
                        db,
                        booking_id=target_booking.id,
                        case_id=target_case_existing.id if target_case_existing else None,
                        event_type="eta_cooldown_blocked",
                        actor=sender_role,
                        summary=cooldown_note,
                        details={
                            "minutesSinceLastEtaRequest": mins_since,
                            "lastEtaRequestAt": eta_status_action.get("lastEtaRequestAt"),
                        },
                        created_at=action_now,
                    )
                    assistant_msg, _ = post_assistant_message(
                        db,
                        sender="assistant",
                        text_body=cooldown_note,
                        case_id=target_case_existing.id if target_case_existing else None,
                        booking_id=target_booking.id,
                        metadata=_with_source({
                            "actionBlocked": "eta_cooldown_active",
                            "actionBookingId": target_booking.id,
                            "minutesSinceLastEtaRequest": mins_since,
                        }),
                        requires_alert=False,
                        created_at=action_now,
                    )
                    db.commit()
                    db.refresh(assistant_msg)
                else:
                    case = _get_or_create_workflow_case(db, target_booking, action_now)
                    action_result = execute_user_case_action(
                        db,
                        case_id=case.id,
                        action=action_type,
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
                        meta["executedAction"] = action_type
                        meta["actionBookingId"] = target_booking.id
                        if normalized_source:
                            meta["source"] = normalized_source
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
                            metadata=_with_source({
                                "caseState": "awaiting_client_reply",
                                "executedAction": action_type,
                                "actionBookingId": target_booking.id,
                            }),
                            requires_alert=False,
                            created_at=action_now,
                        )
                        db.commit()
                        db.refresh(assistant_msg)

            elif action_type == "reschedule_booking":
                new_start_raw = raw_action.get("newStartIso") or raw_action.get("newStartTime")
                new_start_aware: Optional[datetime] = None
                if new_start_raw:
                    try:
                        new_start_aware = parse_business_datetime(str(new_start_raw))
                    except Exception:
                        new_start_aware = None
                if new_start_aware is None:
                    reply_text = (
                        f"{reply_text}\n\n"
                        "(Could not reschedule because the requested date/time was missing or invalid.)"
                    )
                else:
                    case = _get_or_create_workflow_case(db, target_booking, action_now)
                    duration_minutes = max(
                        15, int((target_booking.end_time - target_booking.start_time).total_seconds() // 60)
                    )
                    ok_resched, resched_err = _execute_reschedule_under_lock(
                        db,
                        booking=target_booking,
                        case=case,
                        new_start_aware=new_start_aware,
                        duration_minutes=duration_minutes,
                        include_buffers=False,
                        now_utc=action_now,
                        allow_overlap=True,
                    )
                    if not ok_resched:
                        raise HTTPException(
                            status_code=502,
                            detail=_scrub_text(resched_err or "Calendar provider could not reschedule this booking."),
                        )

                    _clear_booking_reminder_marker(target_booking.id)
                    _dyn("publish_user_event", publish_user_event)(
                        "calendar_refresh",
                        {"bookingId": target_booking.id, "reason": "chat_rescheduled"},
                    )
                    new_slot_label = new_start_aware.astimezone(TZ_HOBART).strftime("%a %d %b, %I:%M %p").replace(" 0", " ")
                    record_audit_log(
                        db,
                        booking_id=target_booking.id,
                        case_id=case.id,
                        event_type="chat_rescheduled",
                        actor=sender_role,
                        summary=f"Rescheduled {target_label} to {new_slot_label} via Assistant chat.",
                        details={
                            "newStartTime": new_start_aware.isoformat(),
                            "notifyClient": notify_client,
                            "note": action_note,
                        },
                        created_at=action_now,
                    )
                    db.commit()

                    # Check for Smart Ripple overlap outside CALENDAR_MUTATION_LOCK
                    _check_and_trigger_ripple(
                        db,
                        moved_booking=target_booking,
                        moved_case=case,
                        now_utc=action_now,
                        ripple_depth=0,
                    )

                    sms_suffix = ""
                    if notify_client and (target_booking.customer_phone or "").strip():
                        transcript = _load_recent_thread_transcript(db, target_thread_id)
                        sms_ok, _ = _send_post_commit_confirmation_sms(
                            db,
                            booking=target_booking,
                            case=case,
                            account_key=target_account,
                            thread_id=target_thread_id,
                            idempotency_key=f"appt-wf:{case.id}:chat-resched:{int(action_now.timestamp())}",
                            now_utc=action_now,
                            action_description=f"Rescheduled {target_label} to {new_slot_label}",
                            task_directive=f"Let the client know casually and warmly that their booking has been moved to {new_slot_label}.",
                            user_prompt=(
                                f"Booking: {target_label}\n"
                                f"New time: {new_slot_label}\n"
                                f"Extra context: {action_note}\n"
                                f"Recent SMS thread:\n{transcript}"
                            ),
                        )
                        if not sms_ok:
                            sms_suffix = " (Calendar updated, but confirmation SMS could not be sent.)"

                    final_text = f"{reply_text}{sms_suffix}"
                    assistant_msg, _ = post_assistant_message(
                        db,
                        sender="assistant",
                        text_body=final_text,
                        case_id=case.id,
                        booking_id=target_booking.id,
                        metadata=_with_source({
                            "caseState": "monitoring",
                            "executedAction": "reschedule_booking",
                            "actionBookingId": target_booking.id,
                            "newStartTime": new_start_aware.isoformat(),
                        }),
                        requires_alert=False,
                        created_at=_now_utc(),
                    )
                    db.commit()
                    db.refresh(assistant_msg)

            elif action_type == "cancel_booking":
                case = _get_or_create_workflow_case(db, target_booking, action_now)
                action_result = execute_user_case_action(
                    db,
                    case_id=case.id,
                    action="cancel_booking",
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

                sms_suffix = ""
                if notify_client and (target_booking.customer_phone or "").strip():
                    transcript = _load_recent_thread_transcript(db, target_thread_id)
                    sms_ok, _ = _send_post_commit_confirmation_sms(
                        db,
                        booking=target_booking,
                        case=case,
                        account_key=target_account,
                        thread_id=target_thread_id,
                        idempotency_key=f"appt-wf:{case.id}:chat-cancel:{int(action_now.timestamp())}",
                        now_utc=action_now,
                        action_description=f"Cancelled {target_label}",
                        task_directive="Let the client know warmly and briefly that their appointment has been cancelled.",
                        user_prompt=(
                            f"Booking: {target_label}\n"
                            f"Extra context: {action_note}\n"
                            f"Recent SMS thread:\n{transcript}"
                        ),
                    )
                    if not sms_ok:
                        sms_suffix = " (Booking cancelled, but notification SMS could not be sent.)"

                confirm_text = (action_result.get("assistantMessage") or {}).get("text") or ""
                combined_text = (
                    reply_text
                    if (not confirm_text or confirm_text.lower() in reply_text.lower())
                    else f"{reply_text}\n\n{confirm_text}"
                ) + sms_suffix
                if assistant_msg is not None:
                    assistant_msg.text = _scrub_text(combined_text)
                    meta = _parse_json_dict(assistant_msg.metadata_json)
                    meta["executedAction"] = "cancel_booking"
                    meta["actionBookingId"] = target_booking.id
                    if normalized_source:
                        meta["source"] = normalized_source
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
                        metadata=_with_source({
                            "caseState": "resolved_cancelled",
                            "executedAction": "cancel_booking",
                            "actionBookingId": target_booking.id,
                        }),
                        requires_alert=False,
                        created_at=_now_utc(),
                    )
                    db.commit()
                    db.refresh(assistant_msg)

    elif action_type == "schedule_task":
        action_now = _now_utc().replace(tzinfo=None)
        target_booking_id = str(raw_action.get("bookingId") or "").strip()
        bookings_by_id = {b.id: b for b in bookings}
        target_booking = bookings_by_id.get(target_booking_id)
        if target_booking is None and target_booking_id:
            target_booking = (
                db.query(CalendarEvent)
                .filter(CalendarEvent.id == target_booking_id)
                .first()
            )
        scheduled_action = str(raw_action.get("scheduledAction") or "").strip().lower()

        if target_booking is None or (target_booking.status or "").strip().lower() == "cancelled":
            reply_text = (
                f"{reply_text}\n\n"
                "(Could not schedule task because the referenced booking could not be verified or is already cancelled.)"
            )
        elif scheduled_action not in SUPPORTED_SCHEDULED_TASK_ACTIONS:
            reply_text = (
                f"{reply_text}\n\n"
                "(Could not schedule task because the requested action type is not supported.)"
            )
        else:
            run_at_utc: Optional[datetime] = None
            delay_mins_used: Optional[int] = None
            raw_delay = raw_action.get("delayMinutes")
            raw_run_at = raw_action.get("runAtIso")

            if raw_delay is not None and not isinstance(raw_delay, bool):
                try:
                    delay_int = int(raw_delay)
                except (TypeError, ValueError):
                    delay_int = -1
                if 1 <= delay_int <= SCHEDULED_TASK_MAX_DELAY_MINUTES:
                    delay_mins_used = delay_int
                    run_at_utc = action_now + timedelta(minutes=delay_int)
            elif raw_run_at:
                try:
                    parsed_run_at = parse_business_datetime(str(raw_run_at))
                    run_at_utc = parsed_run_at.astimezone(timezone.utc).replace(tzinfo=None)
                except Exception:
                    run_at_utc = None

            lead_seconds = (run_at_utc - action_now).total_seconds() if run_at_utc is not None else -1.0
            max_lead_seconds = SCHEDULED_TASK_MAX_LEAD_DAYS * 86400

            validated_new_start_iso: Optional[str] = None
            new_start_invalid = False
            if scheduled_action == "reschedule_booking":
                raw_new_start = raw_action.get("newStartIso") or raw_action.get("newStartTime")
                if raw_new_start:
                    try:
                        validated_new_start_iso = parse_business_datetime(str(raw_new_start)).isoformat()
                    except Exception:
                        new_start_invalid = True
                else:
                    new_start_invalid = True

            if run_at_utc is None or lead_seconds < SCHEDULED_TASK_MIN_LEAD_SECONDS or lead_seconds > max_lead_seconds:
                reply_text = (
                    f"{reply_text}\n\n"
                    "(Could not schedule task because the scheduled time must be between 30 seconds and 7 days in the future.)"
                )
            elif new_start_invalid:
                reply_text = (
                    f"{reply_text}\n\n"
                    "(Could not schedule reschedule because the new appointment date/time was missing or invalid.)"
                )
            else:
                only_if_not_arrived = bool(raw_action.get("onlyIfNotArrived", False))
                notify_client = bool(raw_action.get("notifyClient", True))
                raw_note = raw_action.get("messageIntent") or raw_action.get("note")
                task_note = _scrub_text(str(raw_note)) if raw_note else None
                target_label = _scrub_text(target_booking.summary or f"Booking {target_booking.id}")

                task = ScheduledAssistantTask(
                    id=str(uuid.uuid4()),
                    booking_id=target_booking.id,
                    action_type=scheduled_action,
                    run_at_utc=run_at_utc,
                    only_if_not_arrived=only_if_not_arrived,
                    notify_client=notify_client,
                    new_start_iso=validated_new_start_iso,
                    note=task_note,
                    requested_by_role=sender_role,
                    status="pending",
                    result_summary=None,
                    created_at=action_now,
                    executed_at=None,
                )
                db.add(task)

                run_at_hobart = to_hobart_naive(run_at_utc.replace(tzinfo=timezone.utc))
                if run_at_hobart.date() == now_hobart.date():
                    time_label = run_at_hobart.strftime("%I:%M %p").lstrip("0")
                else:
                    time_label = run_at_hobart.strftime("%a %d %b, %I:%M %p").replace(" 0", " ")
                delay_suffix = f" (in {delay_mins_used} minutes)" if delay_mins_used is not None else ""
                arrival_cond = " if they haven't arrived" if only_if_not_arrived else ""
                action_phrase_map = {
                    "cancel_booking": f"cancel {target_label}",
                    "send_message": f"message {target_label}",
                    "reschedule_booking": f"reschedule {target_label}",
                }
                confirm_text = (
                    f"Scheduled: {action_phrase_map[scheduled_action]} at {time_label}{delay_suffix}{arrival_cond}."
                )

                record_audit_log(
                    db,
                    booking_id=target_booking.id,
                    event_type="scheduled_task_created",
                    actor=sender_role,
                    summary=confirm_text,
                    details={
                        "taskId": task.id,
                        "scheduledAction": scheduled_action,
                        "runAtUtc": _format_utc_iso(run_at_utc),
                        "runAtLocal": format_hobart_iso(run_at_hobart),
                        "onlyIfNotArrived": only_if_not_arrived,
                        "notifyClient": notify_client,
                        "newStartIso": validated_new_start_iso,
                        "note": task_note,
                    },
                    created_at=action_now,
                )
                combined_text = (
                    reply_text
                    if confirm_text.lower() in reply_text.lower()
                    else f"{reply_text}\n\n{confirm_text}"
                )
                assistant_msg, _ = post_assistant_message(
                    db,
                    sender="assistant",
                    text_body=combined_text,
                    booking_id=target_booking.id,
                    metadata=_with_source({
                        "executedAction": "schedule_task",
                        "scheduledTaskId": task.id,
                        "scheduledAction": scheduled_action,
                        "actionBookingId": target_booking.id,
                        "runAtLocal": format_hobart_iso(run_at_hobart),
                        "onlyIfNotArrived": only_if_not_arrived,
                    }),
                    requires_alert=False,
                    created_at=action_now,
                )
                db.commit()
                db.refresh(assistant_msg)

    elif action_type == "cancel_scheduled_task":
        action_now = _now_utc().replace(tzinfo=None)
        target_task_id = str(raw_action.get("taskId") or "").strip()
        target_booking_id = str(raw_action.get("bookingId") or "").strip()

        matched_tasks: List[ScheduledAssistantTask] = []
        if target_task_id:
            row = (
                db.query(ScheduledAssistantTask)
                .filter(
                    ScheduledAssistantTask.id == target_task_id,
                    ScheduledAssistantTask.status == "pending",
                )
                .first()
            )
            if row is not None:
                matched_tasks = [row]
        elif target_booking_id:
            matched_tasks = (
                db.query(ScheduledAssistantTask)
                .filter(
                    ScheduledAssistantTask.booking_id == target_booking_id,
                    ScheduledAssistantTask.status == "pending",
                )
                .order_by(ScheduledAssistantTask.run_at_utc.asc())
                .all()
            )

        if not matched_tasks:
            reply_text = (
                f"{reply_text}\n\n"
                "(No matching pending scheduled task was found to cancel.)"
            )
        else:
            cancelled_ids: List[str] = []
            for row in matched_tasks:
                row.status = "cancelled"
                row.executed_at = action_now
                row.result_summary = "Cancelled by staff"
                cancelled_ids.append(row.id)
                record_audit_log(
                    db,
                    booking_id=row.booking_id,
                    event_type="scheduled_task_cancelled",
                    actor=sender_role,
                    summary=f"Cancelled scheduled {row.action_type} task ({row.id}).",
                    details={"taskId": row.id, "actionType": row.action_type},
                    created_at=action_now,
                )
            confirm_text = (
                f"Cancelled {len(cancelled_ids)} scheduled task{'s' if len(cancelled_ids) != 1 else ''}."
            )
            combined_text = (
                reply_text
                if confirm_text.lower() in reply_text.lower()
                else f"{reply_text}\n\n{confirm_text}"
            )
            assistant_msg, _ = post_assistant_message(
                db,
                sender="assistant",
                text_body=combined_text,
                booking_id=matched_tasks[0].booking_id,
                metadata=_with_source({
                    "executedAction": "cancel_scheduled_task",
                    "cancelledTaskIds": cancelled_ids,
                }),
                requires_alert=False,
                created_at=action_now,
            )
            db.commit()
            db.refresh(assistant_msg)

    elif action_type == "add_to_bulk_sms_dnc":
        action_now = _now_utc()
        if sender_role != "admin":
            denial_text = (
                "Adding contacts to the Bulk SMS Do-Not-Contact list is restricted to Admin only."
            )
            assistant_msg, _ = post_assistant_message(
                db,
                sender="assistant",
                text_body=denial_text,
                booking_id=booking_id,
                metadata=_with_source({
                    "actionBlocked": "admin_only",
                    "requestedAction": "add_to_bulk_sms_dnc",
                }),
                requires_alert=False,
                created_at=action_now,
            )
            db.commit()
            db.refresh(assistant_msg)
        else:
            target_booking_id = str(raw_action.get("bookingId") or booking_id or "").strip()
            target_booking: Optional[CalendarEvent] = None
            if target_booking_id:
                bookings_by_id = {b.id: b for b in bookings}
                target_booking = bookings_by_id.get(target_booking_id) or (
                    db.query(CalendarEvent)
                    .filter(CalendarEvent.id == target_booking_id)
                    .first()
                )
            dnc_phone: Optional[str] = None
            dnc_account_key = "primary"
            dnc_thread: Optional[Thread] = None
            target_label = "that contact"
            if target_booking is not None:
                target_label = _scrub_text(target_booking.summary or f"Booking {target_booking.id}")
                dnc_account_key = target_booking.sms_account_key or "primary"
                if (target_booking.customer_phone or "").strip():
                    dnc_phone = target_booking.customer_phone.strip()
                dnc_thread = _resolve_booking_thread(db, target_booking)
                if not dnc_phone and dnc_thread is not None and (dnc_thread.customer_phone or "").strip():
                    dnc_phone = dnc_thread.customer_phone.strip()
                if not dnc_phone:
                    sess = (
                        db.query(ArrivalSession)
                        .filter(ArrivalSession.booking_id == target_booking.id)
                        .order_by(ArrivalSession.created_at.desc())
                        .first()
                    )
                    if sess is not None and sess.thread_id:
                        sess_thread = db.query(Thread).filter(Thread.id == sess.thread_id).first()
                        if sess_thread is not None and (sess_thread.customer_phone or "").strip():
                            dnc_phone = sess_thread.customer_phone.strip()
                            dnc_thread = sess_thread
                            dnc_account_key = sess_thread.sms_account_key or dnc_account_key

            if not dnc_phone:
                dnc_phone = _extract_raw_phone_from_message(message)

            dnc_reason = _scrub_text(
                raw_action.get("reason")
                or raw_action.get("note")
                or "Added via Admin Assistant"
            )[:300] or "Added via Admin Assistant"

            if not dnc_phone:
                reply_text = (
                    f"{reply_text}\n\n"
                    "(Could not add to Bulk SMS DNC because no valid booking or phone number was found.)"
                )
            else:
                try:
                    opt_out_fn = _record_bulk_sms_opt_out_fn()
                    opt_out = opt_out_fn(
                        db,
                        dnc_account_key,
                        dnc_phone,
                        source="assistant_dnc",
                        trigger_text=dnc_reason,
                    )
                    if dnc_thread is None:
                        finder = _dyn("find_thread_by_phone", find_thread_by_phone)
                        dnc_thread = finder(db, opt_out.customer_phone, dnc_account_key)
                    if dnc_thread is not None:
                        db.add(ThreadEvent(
                            id=str(uuid.uuid4()),
                            thread_id=dnc_thread.id,
                            type="bulk-sms-opted-out",
                            agent_id=None,
                            meta=json.dumps({
                                "source": "assistant_dnc",
                                "reason": dnc_reason,
                                "phone": opt_out.customer_phone,
                            }),
                            at=action_now,
                        ))
                    if target_booking is not None:
                        record_audit_log(
                            db,
                            booking_id=target_booking.id,
                            event_type="bulk_sms_dnc_added",
                            actor=sender_role,
                            summary=f"Added {target_label} to Bulk SMS Do-Not-Contact list.",
                            details={"reason": dnc_reason, "accountKey": dnc_account_key},
                            created_at=action_now,
                        )
                    confirm_text = f"Added {target_label} to the Bulk SMS Do-Not-Contact list."
                    combined_text = (
                        reply_text
                        if confirm_text.lower() in reply_text.lower()
                        else f"{reply_text}\n\n{confirm_text}"
                    )
                    assistant_msg, _ = post_assistant_message(
                        db,
                        sender="assistant",
                        text_body=combined_text,
                        booking_id=target_booking.id if target_booking else booking_id,
                        metadata=_with_source({
                            "executedAction": "add_to_bulk_sms_dnc",
                            "optOutId": opt_out.id,
                            "accountKey": dnc_account_key,
                        }),
                        requires_alert=False,
                        created_at=action_now,
                    )
                    db.commit()
                    db.refresh(assistant_msg)
                except HTTPException as exc:
                    db.rollback()
                    reply_text = (
                        f"{reply_text}\n\n"
                        f"(Could not add to Bulk SMS DNC: {_scrub_text(str(exc.detail))})"
                    )

    if assistant_msg is None:
        assistant_msg, _ = post_assistant_message(
            db,
            sender="assistant",
            text_body=reply_text,
            booking_id=booking_id,
            metadata=_with_source(),
            requires_alert=False,
            created_at=_now_utc(),
        )
        db.commit()
        db.refresh(assistant_msg)

    state = get_assistant_thread_state(db, limit=1, thread_scope=normalized_thread_scope)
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
        and normalized_action in ("send_followup", "send_message")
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

    elif normalized_action in ("send_followup", "send_message"):
        if not (booking.customer_phone or "").strip():
            raise HTTPException(status_code=400, detail="No customer phone number on file for this booking.")
        transcript = _load_recent_thread_transcript(db, case.thread_id)
        directive = (
            "Draft a relaxed, natural follow-up text checking in on this client for their appointment "
            "and asking for their rough ETA."
            if normalized_action == "send_followup"
            else "Draft a natural, casual text to this client conveying the requested message intent."
        )
        try:
            raw_sms = _call_workflow_openai(
                system_prompt=_build_tori_sms_system_prompt(directive),
                user_prompt=(
                    f"Booking: {label}\n"
                    f"Message intent / context: {scrubbed_note or 'Manual check-in requested by Tori.'}\n"
                    f"Recent SMS thread:\n{transcript}"
                ),
                expect_json=False,
            )
            sms_text = _sanitize_workflow_sms_text(raw_sms)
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

        # L1-5: Always send SMS via _send_workflow_sms (mirrors to Message)
        ok_sms, sms_err = _send_workflow_sms(
            db,
            phone=booking.customer_phone,
            text_body=sms_text,
            account_key=account_key,
            thread_id=case.thread_id,
            idempotency_key=f"appt-wf:{case.id}:{normalized_action}:{int(now_utc.timestamp())}",
        )
        if not ok_sms:
            raise HTTPException(status_code=502, detail=_scrub_text(sms_err or "Failed to send SMS."))

        # L1-5: Also mirror into active ArrivalSession chat if one exists (no nonexistent SSE event)
        _mirror_provider_message_to_active_arrival_session(
            db,
            booking_id=booking.id,
            text_body=sms_text,
            now_utc=now_utc,
        )

        case.followup_count = int(case.followup_count or 0) + 1
        case.last_client_contact_at = now_utc
        case.state = "awaiting_client_reply"
        case.requires_user_attention = False
        case.updated_at = now_utc
        event_type = "manual_followup_sent" if normalized_action == "send_followup" else "manual_message_sent"
        msg_body = (
            f"Sent follow-up SMS for {label}. Waiting for client reply."
            if normalized_action == "send_followup"
            else f"Sent message to {label}."
        )
        record_audit_log(
            db,
            booking_id=booking.id,
            case_id=case.id,
            event_type=event_type,
            actor=actor_role,
            summary=f"Sent manual SMS ({normalized_action}) for {label}.",
            details={"note": scrubbed_note},
            created_at=now_utc,
        )
        assistant_msg, _ = post_assistant_message(
            db,
            sender="assistant",
            text_body=msg_body,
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
                    if hasattr(cs, "delete_booking_event"):
                        cs.delete_booking_event(booking.id)
                    else:
                        calendar_id = os.getenv("CALENDAR_ID", "primary")
                        cs.service.events().delete(calendarId=calendar_id, eventId=booking.id).execute()
                except Exception as exc:
                    resp_status = getattr(getattr(exc, "resp", None), "status", None)
                    if resp_status not in {404, 410}:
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
            open_sessions = (
                db.query(ArrivalSession)
                .filter(
                    ArrivalSession.booking_id == booking.id,
                    ArrivalSession.status != "closed",
                )
                .all()
            )
            for sess in open_sessions:
                sess.status = "closed"
                sess.closed_at = now_utc
                sess.next_alert_at = None
                sess.followup_alert_active = False
                sess.booking_end_alarm_active = False
                sess.last_activity_at = now_utc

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
    "ADMIN_TAKEOVER_PAUSE_MINUTES",
    "ETA_REQUEST_COOLDOWN_MINUTES",
    "RIPPLE_OVERLAP_THRESHOLD_MINUTES",
    "RIPPLE_MIN_PUSHBACK_MINUTES",
    "RIPPLE_MAX_DEPTH",
    "is_admin_takeover_paused",
    "record_audit_log",
    "post_assistant_message",
    "has_active_appointment_workflow_case",
    "resolve_case_on_arrival",
    "serialize_workflow_case",
    "serialize_assistant_message",
    "serialize_active_alerts",
    "serialize_audit_log",
    "get_assistant_thread_state",
    "SUPPORTED_SCHEDULED_TASK_ACTIONS",
    "process_due_scheduled_assistant_tasks",
    "process_appointment_workflow_tick",
    "appointment_workflow_worker",
    "handle_client_workflow_reply",
    "handle_user_enquiry_message",
    "execute_user_case_action",
    "acknowledge_assistant_alerts",
    "get_booking_audit_trail",
]
