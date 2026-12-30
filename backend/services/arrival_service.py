"""Arrival, check-in, SMS arrival tunnel, and WebRTC call signaling service module."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import math
import os
import random
import re
import secrets
import string
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

from fastapi import HTTPException, Request
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

try:
    import mobilemessage_service
except ImportError:
    from backend import mobilemessage_service

try:
    from backend.core.config import (
        ARRIVAL_LINK_SECRET_PATH,
        DATA_DIR,
        FIRST_CONTACT_ACCOUNT_KEYS,
        TMP_DIR,
    )
    from backend.core.clients import canonical_phone_number, openai_client
    from backend.core.database import SessionLocal
    from backend.core.state import OUTBOUND_SMS_SEND_LOCK, WEBRTC_SIGNAL_LOCK, _vapid_key_lock
    from backend.models import (
        AppointmentWorkflowCase,
        ArrivalCallSession,
        ArrivalChatMessage,
        ArrivalSession,
        CalendarEvent,
        Message,
        PushSubscription,
        Thread,
        ThreadEvent,
    )
    from backend.services.user_service import (
        BOOKING_END_ALARM_GRACE_MINUTES,
        CALL_RING_TIMEOUT_SECONDS,
        build_webrtc_ice_servers,
        get_active_voice_guard_state,
        load_user_app_config,
        publish_user_event,
        redact_phone_numbers,
    )
except ImportError:
    from core.config import (
        ARRIVAL_LINK_SECRET_PATH,
        DATA_DIR,
        FIRST_CONTACT_ACCOUNT_KEYS,
        TMP_DIR,
    )
    from core.clients import canonical_phone_number, openai_client
    from core.database import SessionLocal
    from core.state import OUTBOUND_SMS_SEND_LOCK, WEBRTC_SIGNAL_LOCK, _vapid_key_lock
    from models import (
        AppointmentWorkflowCase,
        ArrivalCallSession,
        ArrivalChatMessage,
        ArrivalSession,
        CalendarEvent,
        Message,
        PushSubscription,
        Thread,
        ThreadEvent,
    )
    from services.user_service import (
        BOOKING_END_ALARM_GRACE_MINUTES,
        CALL_RING_TIMEOUT_SECONDS,
        build_webrtc_ice_servers,
        get_active_voice_guard_state,
        load_user_app_config,
        publish_user_event,
        redact_phone_numbers,
    )

try:
    from pywebpush import WebPushException, webpush
    WEB_PUSH_AVAILABLE = True
except ImportError:
    WebPushException = Exception
    webpush = None
    WEB_PUSH_AVAILABLE = False

logger = logging.getLogger(__name__)

_link_secret_lock = threading.Lock()

ARRIVAL_INTERROGATIVE_LEAD_RE = re.compile(
    r"^(?:where|how|what|which|who|when|why|is|are|do|does|did|can|could|should|would|will|have\s+you|did\s+you|is\s+there|are\s+there)\b"
)

ARRIVAL_NEGATIVE_PATTERNS = (
    r"\bnot (?:there|here|outside|downstairs) yet\b",
    r"\b(?:have not|haven't|has not|hasn't|not) arrived\b",
    r"\b(?:when|once|before|after|if) (?:i|we) (?:arrive|get there|get here|park)\b",
    r"\b(?:i|we)(?:'m| are| am)? (?:on (?:my|our|the) way|almost there|nearly there|running late|still driving)\b",
    r"\b(?:minutes?|mins?|hours?) away\b",
    r"\b(?:will|should|might|may|gonna|going to) (?:be there|be here|arrive)\b",
)

ARRIVAL_POSITIVE_PATTERNS = (
    r"^(?:here|arrived|outside|downstairs|out front)(?:\s+now)?$",
    r"^(?:just )?arrived\b",
    r"\b(?:i(?:'m| am)|we(?:'re| are)) (?:here|outside|downstairs|out front|parked)\b",
    r"\b(?:i|we)(?:'ve| have)? (?:just )?arrived\b",
    r"\bjust (?:got|made it|pulled up|parked) (?:here|outside|out front|downstairs)\b",
    r"\b(?:i(?:'m| am)|we(?:'re| are)) (?:at|outside) (?:the )?(?:front )?(?:door|gate|entrance|buzzer|intercom|lobby|building)\b",
    r"\b(?:i(?:'m| am)|we(?:'re| are)) in (?:the )?(?:waiting room|reception|lobby|car\s*park|carpark|driveway)\b",
    r"\bwaiting (?:outside|out front|downstairs|in (?:the )?(?:lobby|car\s*park|carpark)|at (?:the )?(?:front )?(?:door|gate|entrance))\b",
    r"\b(?:parked|pulled up) (?:outside|out front|downstairs|in (?:the )?(?:car\s*park|carpark|driveway))\b",
    r"\b(?:i(?:'m| am)|we(?:'re| are)|just|waiting|parked|pulled up)\b.*\b(?:car\s*park|carpark|downstairs|out front|outside)\b",
)

ARRIVAL_ALERT_INTERVAL_SECONDS = 60
ARRIVAL_ALERT_LEASE_SECONDS = 300
ARRIVAL_AUTO_REPLY_BLOCK_WINDOW = timedelta(hours=2)
CLIENT_ONLINE_THRESHOLD_SECONDS = 15
MAX_BOOKING_END_ALARM_COUNT = 10


def _dyn(name: str, fallback: Any = None) -> Any:
    import sys
    for mod_name in ("backend.main", "main"):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, name):
            return getattr(mod, name)
    return fallback


def to_hobart_naive(dt: datetime) -> datetime:
    """Convert aware UTC/offset datetime to naive Australia/Hobart local time (leave naive Hobart as-is)."""
    tz_hobart = ZoneInfo("Australia/Hobart")
    if dt.tzinfo is None:
        return dt
    return dt.astimezone(tz_hobart).replace(tzinfo=None)


def hobart_naive_to_utc_naive(dt: datetime) -> datetime:
    """Convert naive Australia/Hobart local time (or aware datetime) to naive UTC."""
    tz_hobart = ZoneInfo("Australia/Hobart")
    aware = dt.replace(tzinfo=tz_hobart) if dt.tzinfo is None else dt.astimezone(tz_hobart)
    return aware.astimezone(timezone.utc).replace(tzinfo=None)


def format_hobart_iso(dt: Optional[datetime]) -> Optional[str]:
    """Serialize a naive Hobart local (or aware) datetime with explicit Australia/Hobart ISO offset."""
    if dt is None:
        return None
    tz_hobart = ZoneInfo("Australia/Hobart")
    aware = dt.replace(tzinfo=tz_hobart) if dt.tzinfo is None else dt.astimezone(tz_hobart)
    return aware.isoformat()


def _hash_arrival_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _resolve_link_secret_path() -> str:
    data_dir = _dyn("DATA_DIR", DATA_DIR)
    if str(data_dir) != str(DATA_DIR):
        return os.path.join(str(data_dir), "arrival_link_secret.key")
    return ARRIVAL_LINK_SECRET_PATH


def _arrival_link_secret() -> bytes:
    """Load or create the persistent 32-byte HMAC secret used for deterministic 16-17 char codes."""
    secret_path = _resolve_link_secret_path()
    with _link_secret_lock:
        if os.path.isfile(secret_path):
            raw = Path(secret_path).read_bytes()
            if len(raw) >= 32:
                return raw[:32]
        os.makedirs(os.path.dirname(secret_path), exist_ok=True)
        generated = secrets.token_bytes(32)
        tmp_path = f"{secret_path}.{secrets.token_hex(6)}.tmp"
        Path(tmp_path).write_bytes(generated)
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        os.replace(tmp_path, secret_path)
        return generated


def _base62_encode(value: int) -> str:
    """Base-62 encoding adapted from the existing shortener."""
    if value <= 0:
        raise ValueError("Short-link value must be positive.")
    alphabet = string.digits + string.ascii_letters
    encoded: List[str] = []
    while value:
        value, remainder = divmod(value, len(alphabet))
        encoded.append(alphabet[remainder])
    return "".join(reversed(encoded))


def _derive_arrival_short_code(session_id: str, link_nonce: str) -> str:
    """Deterministically derive an exact 8-character base-62 short code."""
    secret = _arrival_link_secret()
    digest = hmac.new(
        secret,
        f"arrival:{session_id}:{link_nonce}".encode("utf-8"),
        hashlib.sha256,
    ).digest()
    low = 62 ** 7
    span = (62 ** 8) - low
    numeric = low + (int.from_bytes(digest[:16], "big") % span)
    return _base62_encode(numeric)


def _new_arrival_short_code() -> str:
    return _derive_arrival_short_code(str(uuid.uuid4()), secrets.token_urlsafe(24))


def ensure_arrival_invite_token(db: Session, session: ArrivalSession) -> str:
    """Recover or safely mint a 16-17 char invite token while preserving legacy SMS links."""
    if session.link_nonce:
        return _derive_arrival_short_code(session.id, session.link_nonce)
    if not session.client_token_hash and session.invite_token_hash:
        session.client_token_hash = session.invite_token_hash
    nonce = secrets.token_urlsafe(24)
    token = _derive_arrival_short_code(session.id, nonce)
    session.link_nonce = nonce
    session.invite_token_hash = _hash_arrival_token(token)
    db.flush()
    return token


def is_session_superseded(db: Session, session: ArrivalSession) -> bool:
    """Return True if session was closed because a newer ArrivalSession was issued for booking_id."""
    if session.status != "closed":
        return False
    newer = (
        db.query(ArrivalSession.id)
        .filter(
            ArrivalSession.booking_id == session.booking_id,
            ArrivalSession.id != session.id,
            ArrivalSession.created_at >= session.created_at,
            ArrivalSession.status.in_(["invited", "active"]),
        )
        .first()
    )
    return newer is not None


def _arrival_booking(db: Session, booking_id: str) -> Optional[CalendarEvent]:
    return db.query(CalendarEvent).filter(CalendarEvent.id == booking_id).first()


def _parse_summary_parts(summary: Optional[str]) -> tuple[str, str, str]:
    raw = str(summary or "Appointment").strip()
    provider = "Tori"
    cleaned = re.sub(r"\s*\((?:Tori|Anonymous)\)\s*$", "", raw, flags=re.IGNORECASE).strip()
    if " - " in cleaned:
        client_part, service_part = cleaned.split(" - ", 1)
        return client_part.strip() or "Client", service_part.strip() or "Appointment", provider
    return "Client", cleaned or "Appointment", provider


def _resolve_booking_amount(
    booking: Optional[CalendarEvent],
    service_name: str,
    fallback_account_key: Optional[str] = None,
    line_services_cache: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> Optional[int]:
    if not booking:
        return None
    saved_amount = getattr(booking, "amount", None)
    if saved_amount is not None:
        return int(saved_amount)
    normalized_service_name = " ".join((service_name or "").casefold().split())
    for provider_suffix in (" (anonymous)", " (tori)"):
        if normalized_service_name.endswith(provider_suffix):
            normalized_service_name = normalized_service_name[:-len(provider_suffix)].strip()
            break
    verified_legacy_prices = {
        "my friend is offerring this anonymously": 200,
        "deepthroat bbbj cim": 200,
        "full service": 250,
        "girlfriend experience (gfe)": 300,
    }
    if normalized_service_name in verified_legacy_prices:
        return verified_legacy_prices[normalized_service_name]
    account_key = getattr(booking, "sms_account_key", None) or fallback_account_key or "primary"
    if account_key not in FIRST_CONTACT_ACCOUNT_KEYS:
        account_key = "primary"
    if line_services_cache is not None and account_key in line_services_cache:
        services = line_services_cache[account_key]
    else:
        try:
            from backend.services.settings_service import load_line_services as _default_loader
        except ImportError:
            from services.settings_service import load_line_services as _default_loader
        loader = _dyn("load_line_services", _default_loader)
        services = loader(account_key)
        if line_services_cache is not None:
            line_services_cache[account_key] = services
    for service in services:
        candidate_name = " ".join(str(service.get("name") or "").strip().casefold().split())
        if candidate_name and candidate_name in {normalized_service_name, (service_name or "").strip().casefold()}:
            try:
                return int(service.get("price"))
            except (TypeError, ValueError):
                break
    return None


def _resolve_booking_show_duration(
    booking: Optional[CalendarEvent],
    fallback_account_key: Optional[str] = None,
    line_services_cache: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> bool:
    if not booking:
        return True
    saved_show_duration = getattr(booking, "show_duration", None)
    if saved_show_duration is not None:
        return bool(saved_show_duration)
    _, service_name, _ = _parse_summary_parts(getattr(booking, "summary", None))
    normalized_service_name = " ".join((service_name or "").casefold().split())
    for provider_suffix in (" (anonymous)", " (tori)"):
        if normalized_service_name.endswith(provider_suffix):
            normalized_service_name = normalized_service_name[:-len(provider_suffix)].strip()
            break
    account_key = getattr(booking, "sms_account_key", None) or fallback_account_key or "primary"
    if account_key not in FIRST_CONTACT_ACCOUNT_KEYS:
        account_key = "primary"
    if line_services_cache is not None and account_key in line_services_cache:
        services = line_services_cache[account_key]
    else:
        try:
            from backend.services.settings_service import load_line_services as _default_loader
        except ImportError:
            from services.settings_service import load_line_services as _default_loader
        loader = _dyn("load_line_services", _default_loader)
        services = loader(account_key)
        if line_services_cache is not None:
            line_services_cache[account_key] = services
    for service in services:
        candidate_name = " ".join(str(service.get("name") or "").strip().casefold().split())
        if candidate_name and candidate_name in {normalized_service_name, (service_name or "").strip().casefold()}:
            return bool(service.get("showDuration", True) is not False)
    return True


def sanitized_client_booking_view(
    booking: Optional[CalendarEvent],
    fallback_account_key: Optional[str] = None,
    line_services_cache: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """Return customer-safe booking metadata (never exposes customerPhone, notes, or threadId)."""
    if not booking:
        return {
            "id": None,
            "summary": "Appointment",
            "serviceName": "Appointment",
            "providerName": "Tori",
            "startTime": None,
            "endTime": None,
            "status": "scheduled",
            "durationMinutes": 60,
            "amount": None,
            "rescheduleCount": 0,
            "alreadyRescheduled": False,
        }
    _, service_name, provider_name = _parse_summary_parts(booking.summary)
    duration_min = max(15, int((booking.end_time - booking.start_time).total_seconds() // 60))
    resolved_amount = _resolve_booking_amount(
        booking,
        service_name,
        fallback_account_key=fallback_account_key,
        line_services_cache=line_services_cache,
    )
    reschedule_count = int(getattr(booking, "reschedule_count", 0) or 0)
    return {
        "id": booking.id,
        "summary": redact_phone_numbers(service_name),
        "serviceName": redact_phone_numbers(service_name),
        "providerName": provider_name,
        "startTime": format_hobart_iso(booking.start_time),
        "endTime": format_hobart_iso(booking.end_time),
        "status": getattr(booking, "status", "scheduled") or "scheduled",
        "durationMinutes": duration_min,
        "amount": resolved_amount,
        "rescheduleCount": reschedule_count,
        "alreadyRescheduled": bool(reschedule_count >= 1),
    }


def compute_arrival_window_info(
    booking: Optional[CalendarEvent],
    session: ArrivalSession,
    now_utc: Optional[datetime] = None,
    cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Evaluate arrival check-in, chat, voice call, and self-service modification windows."""
    now = now_utc or datetime.utcnow()
    emp_cfg = cfg if cfg is not None else load_user_app_config()
    before_min = int(emp_cfg.get("arrivalWindowBeforeMinutes", 30))
    after_min = int(emp_cfg.get("arrivalWindowAfterMinutes", 30))
    cutoff_min = int(emp_cfg.get("clientManageCutoffMinutes", 0))
    voice_enabled = bool(emp_cfg.get("voiceCallEnabled", True))
    chat_enabled = bool(emp_cfg.get("arrivalChatEnabled", True))

    booking_cancelled = bool(
        booking and str(getattr(booking, "status", "") or "").casefold() in {"cancelled", "canceled"}
    )
    window_opens_utc: Optional[datetime] = None
    window_closes_utc: Optional[datetime] = None
    start_utc: Optional[datetime] = None

    if booking:
        start_utc = hobart_naive_to_utc_naive(booking.start_time)
        window_opens_utc = start_utc - timedelta(minutes=before_min)
        window_closes_utc = start_utc + timedelta(minutes=after_min)

    if booking is None or session.status == "closed" or booking_cancelled:
        window_state = "closed"
    elif session.expires_at <= now or session.status == "expired":
        window_state = "expired"
    elif session.status == "active":
        window_state = "open"
    elif window_opens_utc is not None and now < window_opens_utc:
        window_state = "too_early"
    elif window_closes_utc is not None and now > window_closes_utc:
        window_state = "expired"
    else:
        window_state = "open"

    can_check_in = bool(
        booking is not None
        and window_state == "open"
        and session.status in {"invited", "active"}
        and not booking_cancelled
    )
    can_modify = bool(
        booking
        and not booking_cancelled
        and session.status == "invited"
        and start_utc is not None
        and now < (start_utc - timedelta(minutes=cutoff_min))
    )
    can_message = bool(
        booking is not None
        and window_state == "open"
        and chat_enabled
        and not booking_cancelled
        and session.status == "active"
    )
    can_voice_call = bool(
        booking is not None
        and window_state == "open"
        and voice_enabled
        and not booking_cancelled
        and session.status == "active"
    )

    return {
        "windowState": window_state,
        "windowOpensAt": window_opens_utc.isoformat() + "Z" if window_opens_utc else None,
        "windowClosesAt": window_closes_utc.isoformat() + "Z" if window_closes_utc else None,
        "canCheckIn": can_check_in,
        "canModifyBooking": can_modify,
        "canMessage": can_message,
        "canVoiceCall": can_voice_call,
        "arrivalChatEnabled": chat_enabled,
        "requireCheckinForChatAndCall": True,
        "beforeMinutes": before_min,
        "afterMinutes": after_min,
        "cutoffMinutes": cutoff_min,
    }


def _arrival_messages(db: Session, session_id: str, *, scrub_phones: bool = False) -> List[Dict[str, Any]]:
    messages = (
        db.query(ArrivalChatMessage)
        .filter(ArrivalChatMessage.session_id == session_id)
        .order_by(ArrivalChatMessage.created_at.asc(), ArrivalChatMessage.id.asc())
        .all()
    )
    return [
        {
            "id": message.id,
            "sender": message.sender,
            "text": redact_phone_numbers(message.text) if scrub_phones else message.text,
            "imageUrl": message.image_url or "",
            "createdAt": message.created_at.isoformat() + "Z",
        }
        for message in messages
    ]


def serialize_arrival_call(call: Optional[ArrivalCallSession]) -> Optional[Dict[str, Any]]:
    if not call:
        return None
    try:
        client_cands = json.loads(call.client_candidates_json or "[]")
    except ValueError:
        client_cands = []
    try:
        provider_cands = json.loads(call.provider_candidates_json or "[]")
    except ValueError:
        provider_cands = []
    return {
        "id": call.id,
        "sessionId": call.arrival_session_id,
        "caller": call.caller,
        "status": call.status,
        "offerSdp": call.offer_sdp,
        "answerSdp": call.answer_sdp,
        "clientCandidates": client_cands,
        "providerCandidates": provider_cands,
        "smsWakeSent": bool(call.sms_wake_sent),
        "createdAt": call.created_at.isoformat() + "Z",
        "answeredAt": call.answered_at.isoformat() + "Z" if call.answered_at else None,
        "endedAt": call.ended_at.isoformat() + "Z" if call.ended_at else None,
        "updatedAt": call.updated_at.isoformat() + "Z",
    }


def expire_stale_arrival_calls(db: Optional[Session] = None, session_id: Optional[str] = None) -> int:
    """Transition ringing calls older than 45s to missed and silence active call alarms."""
    owns_db = db is None
    local_db = db or _dyn("SessionLocal", SessionLocal)()
    expired_calls: List[Tuple[str, str]] = []
    try:
        now = datetime.utcnow()
        cutoff = now - timedelta(seconds=CALL_RING_TIMEOUT_SECONDS)
        with WEBRTC_SIGNAL_LOCK:
            query = local_db.query(ArrivalCallSession).filter(
                ArrivalCallSession.status == "ringing",
                ArrivalCallSession.created_at <= cutoff,
            )
            if session_id:
                query = query.filter(ArrivalCallSession.arrival_session_id == session_id)
            stale = query.all()
            for row in stale:
                row.status = "missed"
                row.ended_at = now
                row.updated_at = now
                expired_calls.append((row.id, row.arrival_session_id))
            if expired_calls:
                local_db.commit()
    except Exception:
        if owns_db:
            local_db.rollback()
    finally:
        if owns_db:
            local_db.close()

    for call_id, arr_sess_id in expired_calls:
        publish_user_event(
            event_type="call_ended",
            alert_id=f"call:{call_id}",
            payload={
                "category": "call_state",
                "behavior": "silence",
                "burstCount": 0,
                "forceMaxAlarmVolume": False,
                "title": "Missed Voice Call",
                "bodyLines": [],
                "ackEndpoint": None,
                "deepLinkPath": f"/arrivals?session={arr_sess_id}",
                "sessionId": arr_sess_id,
                "callId": call_id,
                "callStatus": "missed",
            },
        )
    return len(expired_calls)


def get_active_arrival_call(db: Session, session_id: str) -> Optional[ArrivalCallSession]:
    expire_stale_arrival_calls(db, session_id=session_id)
    return (
        db.query(ArrivalCallSession)
        .filter(
            ArrivalCallSession.arrival_session_id == session_id,
            ArrivalCallSession.status.in_(["ringing", "connected"]),
        )
        .order_by(ArrivalCallSession.created_at.desc())
        .first()
    )


def close_open_calls_for_session(db: Session, session_id: str, now_utc: Optional[datetime] = None) -> List[str]:
    """End any ringing or connected calls on session_id and return their call IDs."""
    now = now_utc or datetime.utcnow()
    closed_ids: List[str] = []
    with WEBRTC_SIGNAL_LOCK:
        open_calls = (
            db.query(ArrivalCallSession)
            .filter(
                ArrivalCallSession.arrival_session_id == session_id,
                ArrivalCallSession.status.in_(["ringing", "connected"]),
            )
            .all()
        )
        for call in open_calls:
            call.status = "ended"
            call.ended_at = now
            call.updated_at = now
            closed_ids.append(call.id)
    return closed_ids


def close_arrival_sessions_for_booking(
    db: Session,
    booking_id: str,
    now_utc: Optional[datetime] = None,
) -> List[str]:
    """Close non-closed ArrivalSessions and open AppointmentWorkflowCases for a booking.

    Does not commit or emit SSE events; callers must commit first and then emit
    ``emit_arrival_silence_event`` / ``emit_booking_end_silence_event`` for each
    returned session ID to avoid SQLite self-deadlocks.
    """
    now = now_utc or datetime.utcnow()
    sessions = (
        db.query(ArrivalSession)
        .filter(
            ArrivalSession.booking_id == booking_id,
            ArrivalSession.status != "closed",
        )
        .all()
    )
    closed_session_ids: List[str] = []
    for session in sessions:
        session.status = "closed"
        session.closed_at = now
        session.last_activity_at = now
        session.next_alert_at = None
        session.deferred_loud_alert_at = None
        session.deferred_wait_msg_due_at = None
        session.deferred_ai_reply_due_at = None
        session.followup_alert_at = None
        session.followup_reason = None
        session.followup_alert_active = False
        session.booking_end_alarm_at = None
        session.booking_end_alarm_active = False
        session.voice_guard_until = None
        close_open_calls_for_session(db, session.id, now_utc=now)
        closed_session_ids.append(session.id)

    terminal_states = (
        "resolved_arrived",
        "resolved_no_show",
        "resolved_cancelled",
        "resolved_dismissed",
    )
    open_cases = (
        db.query(AppointmentWorkflowCase)
        .filter(
            AppointmentWorkflowCase.booking_id == booking_id,
            ~AppointmentWorkflowCase.state.in_(terminal_states),
        )
        .all()
    )
    for case in open_cases:
        case.state = "resolved_cancelled"
        case.requires_user_attention = False
        case.next_followup_at = None
        case.proposed_start_time = None
        case.proposed_end_time = None
        case.closed_at = case.closed_at or now
        case.updated_at = now

    return closed_session_ids


def expire_arrival_sessions_if_due(
    db: Session,
    now: Optional[datetime] = None,
    session_ids: Optional[Sequence[str]] = None,
) -> List[str]:
    """Transition due invited/active ArrivalSessions to expired, commit, and emit silence/call-ended events."""
    eff_now = now or datetime.utcnow()
    query = db.query(ArrivalSession).filter(
        ArrivalSession.status.in_(["invited", "active"]),
        ArrivalSession.expires_at <= eff_now,
    )
    if session_ids is not None:
        id_list = [sid for sid in session_ids if sid]
        if not id_list:
            return []
        query = query.filter(ArrivalSession.id.in_(id_list))

    due_sessions = query.all()
    if not due_sessions:
        return []

    expired_ids: List[str] = []
    active_transitions: List[Tuple[str, Optional[str], List[str]]] = []
    for session in due_sessions:
        was_active = session.status == "active"
        session.status = "expired"
        session.next_alert_at = None
        session.deferred_wait_msg_due_at = None
        session.deferred_ai_reply_due_at = None
        session.followup_alert_at = None
        session.followup_reason = None
        session.followup_alert_active = False
        expired_ids.append(session.id)
        if was_active:
            closed_call_ids = close_open_calls_for_session(db, session.id, now_utc=eff_now)
            active_transitions.append((session.id, session.booking_id, closed_call_ids))

    db.commit()

    for sid, booking_id, closed_call_ids in active_transitions:
        emit_arrival_silence_event(sid, booking_id)
        for cid in closed_call_ids:
            publish_user_event(
                event_type="call_ended",
                alert_id=f"call:{cid}",
                payload={
                    "category": "call_state",
                    "behavior": "silence",
                    "burstCount": 0,
                    "forceMaxAlarmVolume": False,
                    "title": "Call Ended",
                    "bodyLines": [],
                    "ackEndpoint": None,
                    "deepLinkPath": f"/arrivals?session={sid}",
                    "sessionId": sid,
                    "callId": cid,
                    "callStatus": "ended",
                },
            )

    return expired_ids


_UNSET = object()


def session_ids_with_client_messages(db: Session, session_ids: Sequence[str]) -> set[str]:
    """Return subset of session_ids that have at least one non-empty client message."""
    id_list = [sid for sid in session_ids if sid]
    if not id_list:
        return set()
    return {
        row[0]
        for row in (
            db.query(ArrivalChatMessage.session_id)
            .filter(
                ArrivalChatMessage.session_id.in_(id_list),
                ArrivalChatMessage.sender == "client",
                or_(
                    func.trim(func.coalesce(ArrivalChatMessage.text, "")) != "",
                    func.trim(func.coalesce(ArrivalChatMessage.image_url, "")) != "",
                ),
            )
            .distinct()
            .all()
        )
        if row[0]
    }


def _arrival_payload(
    db: Session,
    session: ArrivalSession,
    *,
    include_messages: bool = True,
    viewer_role: str = "admin",
    booking: Any = _UNSET,
    active_call: Any = _UNSET,
    has_client_message: Any = _UNSET,
    cfg: Optional[Dict[str, Any]] = None,
    line_services_cache: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    cfg = cfg if cfg is not None else load_user_app_config()
    if booking is _UNSET:
        booking = _arrival_booking(db, session.booking_id)
    win = compute_arrival_window_info(booking, session, cfg=cfg)
    if active_call is _UNSET:
        active_call = get_active_arrival_call(db, session.id)
    client_name, service_name, provider_name = _parse_summary_parts(booking.summary if booking else "Appointment")

    is_restricted = viewer_role in {"client", "user"}

    resolved_amount = _resolve_booking_amount(
        booking,
        service_name,
        fallback_account_key=session.sms_account_key,
        line_services_cache=line_services_cache,
    )
    reschedule_count = int(getattr(booking, "reschedule_count", 0) or 0) if booking else 0
    if viewer_role == "client":
        booking_dict = sanitized_client_booking_view(
            booking,
            fallback_account_key=session.sms_account_key,
            line_services_cache=line_services_cache,
        )
    elif viewer_role == "user":
        booking_dict = {
            "id": booking.id if booking else session.booking_id,
            "summary": redact_phone_numbers(booking.summary if booking else "Appointment"),
            "clientName": redact_phone_numbers(client_name),
            "serviceName": redact_phone_numbers(service_name),
            "providerName": provider_name,
            "startTime": format_hobart_iso(booking.start_time) if booking else None,
            "endTime": format_hobart_iso(booking.end_time) if booking else None,
            "status": (getattr(booking, "status", "scheduled") or "scheduled") if booking else "scheduled",
            "amount": resolved_amount,
            "rescheduleCount": reschedule_count,
            "alreadyRescheduled": bool(reschedule_count >= 1),
        }
    else:
        booking_dict = {
            "id": booking.id if booking else session.booking_id,
            "summary": booking.summary if booking else "Appointment",
            "clientName": client_name,
            "serviceName": service_name,
            "providerName": provider_name,
            "customerPhone": booking.customer_phone if booking else None,
            "startTime": format_hobart_iso(booking.start_time) if booking else None,
            "endTime": format_hobart_iso(booking.end_time) if booking else None,
            "status": (getattr(booking, "status", "scheduled") or "scheduled") if booking else "scheduled",
            "amount": resolved_amount,
            "rescheduleCount": reschedule_count,
            "alreadyRescheduled": bool(reschedule_count >= 1),
        }

    client_online = bool(
        session.client_last_seen_at
        and (datetime.utcnow() - session.client_last_seen_at).total_seconds() <= CLIENT_ONLINE_THRESHOLD_SECONDS
    )

    messages_list: Optional[List[Dict[str, Any]]] = None
    if include_messages:
        messages_list = _arrival_messages(db, session.id, scrub_phones=is_restricted)

    if has_client_message is not _UNSET:
        has_client_msg = bool(has_client_message)
    elif messages_list is not None:
        has_client_msg = any(
            m["sender"] == "client"
            and (bool((m.get("text") or "").strip()) or bool((m.get("imageUrl") or "").strip()))
            for m in messages_list
        )
    elif session.activated_at is None:
        has_client_msg = False
    else:
        has_client_msg = session.id in session_ids_with_client_messages(db, [session.id])

    confirmed_arrived = bool(session.activated_at is not None and has_client_msg)

    payload: Dict[str, Any] = {
        "id": session.id,
        "bookingId": session.booking_id,
        "arrivalEventId": session.arrival_event_id,
        "status": session.status,
        "windowState": win["windowState"],
        "windowOpensAt": win["windowOpensAt"],
        "windowClosesAt": win["windowClosesAt"],
        "canMessage": win["canMessage"],
        "canVoiceCall": win["canVoiceCall"],
        "arrivalChatEnabled": win["arrivalChatEnabled"],
        "requireCheckinForChatAndCall": True,
        "clientOnline": client_online,
        "expiresAt": session.expires_at.isoformat() + "Z",
        "activatedAt": session.activated_at.isoformat() + "Z" if session.activated_at else None,
        "confirmedArrived": confirmed_arrived,
        "roomDetailsSentAt": session.room_details_sent_at.isoformat() + "Z" if session.room_details_sent_at else None,
        "acknowledgedAt": session.acknowledged_at.isoformat() + "Z" if session.acknowledged_at else None,
        "lastAlertAt": session.last_alert_at.isoformat() + "Z" if session.last_alert_at else None,
        "nextAlertAt": session.next_alert_at.isoformat() + "Z" if session.next_alert_at else None,
        "deferredLoudAlertAt": session.deferred_loud_alert_at.isoformat() + "Z" if session.deferred_loud_alert_at else None,
        "followupAlertAt": session.followup_alert_at.isoformat() + "Z" if session.followup_alert_at else None,
        "followupReason": session.followup_reason,
        "followupAlertActive": bool(session.followup_alert_active),
        "alertCount": session.alert_count or 0,
        "bookingEndAlarmAt": session.booking_end_alarm_at.isoformat() + "Z" if session.booking_end_alarm_at else None,
        "bookingEndAlarmActive": bool(session.booking_end_alarm_active),
        "bookingEndAlarmAckedAt": session.booking_end_alarm_acked_at.isoformat() + "Z" if session.booking_end_alarm_acked_at else None,
        "bookingEndAlarmCount": session.booking_end_alarm_count or 0,
        "voiceGuardUntil": session.voice_guard_until.isoformat() + "Z" if session.voice_guard_until else None,
        "closedAt": session.closed_at.isoformat() + "Z" if session.closed_at else None,
        "lastActivityAt": session.last_activity_at.isoformat() + "Z",
        "booking": booking_dict,
        "activeCall": serialize_arrival_call(active_call),
    }
    if not is_restricted:
        payload["threadId"] = session.thread_id
        payload["smsAccountKey"] = session.sms_account_key
    if messages_list is not None:
        payload["messages"] = messages_list
    return payload


def _require_arrival_client(
    request: Request,
    db: Session,
    session_id: str,
    *,
    allow_invited_in_window: bool = True,
) -> ArrivalSession:
    authorization = request.headers.get("Authorization", "")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "arrival" or not token:
        raise HTTPException(status_code=401, detail="Arrival session token required.")
    token_hash = _hash_arrival_token(token)
    session = db.query(ArrivalSession).filter(
        ArrivalSession.id == session_id,
        or_(
            ArrivalSession.client_token_hash == token_hash,
            ArrivalSession.invite_token_hash == token_hash,
        ),
    ).first()
    if not session:
        raise HTTPException(status_code=401, detail="This arrival session is not valid.")
    now = datetime.utcnow()
    if expire_arrival_sessions_if_due(db, now, session_ids=[session.id]):
        db.refresh(session)
    if session.expires_at <= now or session.status == "expired":
        raise HTTPException(status_code=410, detail="This arrival session has expired.")
    if session.status == "closed":
        raise HTTPException(status_code=410, detail="This arrival session is closed.")
    if session.status == "active":
        return session
    if session.status == "invited" and allow_invited_in_window:
        booking = _arrival_booking(db, session.booking_id)
        win = compute_arrival_window_info(booking, session, now_utc=now)
        if win["windowState"] == "open":
            return session
        raise HTTPException(status_code=409, detail="Arrival window is not currently open.")
    raise HTTPException(status_code=410, detail="This arrival session is closed.")


def strip_url_scheme_for_message(url: str) -> str:
    """Strip http(s):// and trailing slash on a bare host for SMS/AI messages."""
    raw = (url or "").strip()
    if not raw:
        return ""
    stripped = re.sub(r"^https?://", "", raw, flags=re.IGNORECASE)
    if stripped.count("/") == 1 and stripped.endswith("/"):
        return stripped[:-1]
    return stripped


def _arrival_link_origin(base_url: Optional[str] = None) -> str:
    configured = os.getenv("PUBLIC_APP_URL", "").strip().rstrip("/")
    if configured:
        return configured
    if base_url:
        return base_url.rstrip("/")
    fly_app_name = os.getenv("FLY_APP_NAME", "").strip()
    return f"https://{fly_app_name}.fly.dev" if fly_app_name else "http://localhost:5190"


def _arrival_public_link(
    invite_token: str,
    base_url: Optional[str] = None,
    include_scheme: bool = True,
) -> str:
    origin = _arrival_link_origin(base_url)
    full_url = f"{origin}/a/{invite_token}"
    return full_url if include_scheme else strip_url_scheme_for_message(full_url)


def _arrival_call_link(
    invite_token: str,
    base_url: Optional[str] = None,
    *,
    include_scheme: bool = True,
) -> str:
    origin = _arrival_link_origin(base_url)
    full_url = f"{origin}/c/{invite_token}"
    return full_url if include_scheme else strip_url_scheme_for_message(full_url)


def _arrival_thread_for_invite(
    db: Session,
    *,
    customer_phone: Optional[str],
    sms_account_key: str,
    thread_id: Optional[str],
    start_time: datetime,
) -> Thread:
    """Resolve one exact account-scoped conversation without crossing SMS lines."""
    if sms_account_key not in FIRST_CONTACT_ACCOUNT_KEYS:
        raise ValueError("A valid SMS account is required for an arrival link.")

    normalized_destination = mobilemessage_service.normalize_sms_destination(customer_phone or "")
    if not normalized_destination:
        raise ValueError("A valid customer phone number is required for an arrival link.")
    canonical_phone = canonical_phone_number(normalized_destination)
    if thread_id:
        thread = db.query(Thread).filter(Thread.id == thread_id).first()
        if not thread or thread.sms_account_key != sms_account_key:
            raise ValueError("The selected conversation does not belong to that SMS account.")
        if canonical_phone and canonical_phone_number(thread.customer_phone) != canonical_phone:
            raise ValueError("The selected conversation does not belong to that customer.")
        return thread

    finder = _dyn("find_thread_by_phone", None)
    if finder is None:
        try:
            from backend.services.sms_service import find_thread_by_phone as finder
        except ImportError:
            from services.sms_service import find_thread_by_phone as finder

    thread = finder(db, canonical_phone, sms_account_key)
    if thread:
        return thread

    now = datetime.utcnow()
    sla_base = hobart_naive_to_utc_naive(start_time)
    thread = Thread(
        id=str(uuid.uuid4()),
        customer_phone=canonical_phone,
        sms_account_key=sms_account_key,
        state="resolved",
        priority="medium",
        sla_due_at=sla_base + timedelta(hours=24),
        unread_count=0,
        created_at=now,
        updated_at=now,
    )
    db.add(thread)
    db.flush()
    return thread


def _issue_arrival_invite(
    db: Session,
    *,
    booking_id: str,
    summary: str,
    customer_phone: Optional[str],
    sms_account_key: str,
    thread_id: Optional[str] = None,
    start_time: datetime,
    end_time: datetime,
) -> tuple[ArrivalSession, str]:
    """Create one account-bound invitation while revoking older booking links."""
    now = datetime.utcnow()
    local_start = to_hobart_naive(start_time)
    local_end = to_hobart_naive(end_time)
    if local_end <= local_start:
        raise ValueError("Booking end time must be after its start time.")

    thread = _arrival_thread_for_invite(
        db,
        customer_phone=customer_phone,
        sms_account_key=sms_account_key,
        thread_id=thread_id,
        start_time=local_start,
    )
    booking = _arrival_booking(db, booking_id)
    if not booking:
        booking = CalendarEvent(
            id=booking_id,
            summary=summary,
            customer_phone=customer_phone,
            sms_account_key=sms_account_key,
            thread_id=thread.id,
            start_time=local_start,
            end_time=local_end,
            status="scheduled",
            notes="",
        )
        db.add(booking)
    else:
        if booking.sms_account_key and booking.sms_account_key != sms_account_key:
            raise ValueError("This booking is already tied to another SMS line.")
        if booking.thread_id and booking.thread_id != thread.id:
            raise ValueError("This booking is already tied to another SMS conversation.")
        booking.summary = summary
        booking.customer_phone = customer_phone
        booking.sms_account_key = sms_account_key
        booking.thread_id = thread.id
        booking.start_time = local_start
        booking.end_time = local_end

    cleared_voice_guard = False
    for old_session in db.query(ArrivalSession).filter(
        ArrivalSession.booking_id == booking_id,
        ArrivalSession.status.in_(["invited", "active"]),
    ).all():
        old_session.status = "closed"
        old_session.closed_at = now
        old_session.next_alert_at = None
        old_session.deferred_loud_alert_at = None
        old_session.deferred_wait_msg_due_at = None
        old_session.deferred_ai_reply_due_at = None
        old_session.followup_alert_at = None
        old_session.followup_reason = None
        old_session.followup_alert_active = False
        had_end_alarm = bool(old_session.booking_end_alarm_at or old_session.booking_end_alarm_active)
        old_session.booking_end_alarm_at = None
        old_session.booking_end_alarm_active = False
        if old_session.voice_guard_until and old_session.voice_guard_until > now:
            cleared_voice_guard = True
        old_session.voice_guard_until = None
        old_session.last_activity_at = now
        close_open_calls_for_session(db, old_session.id, now_utc=now)
        if had_end_alarm:
            emit_booking_end_silence_event(old_session.id, old_session.booking_id)

    session_id = str(uuid.uuid4())
    link_nonce = secrets.token_urlsafe(24)
    invite_token = _derive_arrival_short_code(session_id, link_nonce)
    end_utc = hobart_naive_to_utc_naive(local_end)
    expires_at = min(
        max(end_utc + timedelta(hours=6), now + timedelta(hours=1)),
        now + timedelta(days=30),
    )
    session = ArrivalSession(
        id=session_id,
        booking_id=booking_id,
        thread_id=thread.id,
        sms_account_key=sms_account_key,
        link_nonce=link_nonce,
        invite_token_hash=_hash_arrival_token(invite_token),
        status="invited",
        expires_at=expires_at,
        created_at=now,
        last_activity_at=now,
    )
    db.add(session)
    db.flush()
    if cleared_voice_guard:
        publish_user_event(
            event_type="config_updated",
            payload=get_active_voice_guard_state(db, now=now),
        )
    return session, invite_token


def _bind_legacy_arrival_session(db: Session, session: ArrivalSession) -> bool:
    """Bind historical links only when their account-scoped thread is unambiguous."""
    booking = _arrival_booking(db, session.booking_id)
    canonical_phone = canonical_phone_number(booking.customer_phone if booking else "")

    if session.thread_id:
        thread = db.query(Thread).filter(Thread.id == session.thread_id).first()
        if not thread:
            return False
        if session.sms_account_key and thread.sms_account_key != session.sms_account_key:
            return False
        if canonical_phone and canonical_phone_number(thread.customer_phone) != canonical_phone:
            return False
        session.sms_account_key = thread.sms_account_key
        return True

    if not canonical_phone:
        return False
    matches = [
        thread
        for thread in db.query(Thread).all()
        if canonical_phone_number(thread.customer_phone) == canonical_phone
        and (not session.sms_account_key or thread.sms_account_key == session.sms_account_key)
    ]
    if len(matches) != 1:
        return False
    session.thread_id = matches[0].id
    session.sms_account_key = matches[0].sms_account_key
    return True


def _record_arrival_link_thread_event(
    db: Session,
    session: ArrivalSession,
    at: datetime,
) -> ThreadEvent:
    """Create the one normal-conversation event associated with a link check-in."""
    thread = db.query(Thread).filter(
        Thread.id == session.thread_id,
        Thread.sms_account_key == session.sms_account_key,
    ).first()
    if not thread:
        raise ValueError("The arrival link is not bound to its SMS conversation.")

    if session.arrival_event_id:
        existing = db.query(ThreadEvent).filter(
            ThreadEvent.id == session.arrival_event_id,
            ThreadEvent.thread_id == thread.id,
            ThreadEvent.type == "customer-arrived",
        ).first()
        if existing:
            return existing

    arrival_event = ThreadEvent(
        id=str(uuid.uuid4()),
        thread_id=thread.id,
        type="customer-arrived",
        agent_id=None,
        meta=json.dumps({
            "arrival_session_id": session.id,
            "booking_id": session.booking_id,
            "detection_method": "arrival-link",
        }),
        at=at,
    )
    db.add(arrival_event)
    db.flush()
    session.arrival_event_id = arrival_event.id
    thread.updated_at = at
    return arrival_event


def find_in_room_arrival_session(
    db: Session,
    exclude_session_id: Optional[str],
    now_utc: Optional[datetime] = None,
) -> Optional[Tuple[ArrivalSession, datetime, int]]:
    """Return (session, room_end, remaining_minutes) if another client is currently in the room."""
    now = now_utc or datetime.utcnow()
    query = (
        db.query(ArrivalSession, CalendarEvent)
        .join(CalendarEvent, CalendarEvent.id == ArrivalSession.booking_id)
        .filter(
            ArrivalSession.room_details_sent_at.isnot(None),
            ArrivalSession.status != "closed",
            ArrivalSession.closed_at.is_(None),
            or_(
                CalendarEvent.status.is_(None),
                CalendarEvent.status.notin_(["cancelled", "canceled"]),
            ),
        )
    )
    if exclude_session_id:
        query = query.filter(ArrivalSession.id != exclude_session_id)

    best_session: Optional[ArrivalSession] = None
    best_room_end: Optional[datetime] = None
    for sess, booking in query.all():
        if booking and booking.start_time and booking.end_time and booking.end_time > booking.start_time:
            duration_mins = max(1, int((booking.end_time - booking.start_time).total_seconds() // 60))
        else:
            duration_mins = 60
        room_end = sess.room_details_sent_at + timedelta(minutes=duration_mins)
        if room_end > now and (best_room_end is None or room_end > best_room_end):
            best_session = sess
            best_room_end = room_end

    if best_session is None or best_room_end is None:
        return None
    remaining_minutes = max(1, math.ceil((best_room_end - now).total_seconds() / 60.0))
    return best_session, best_room_end, remaining_minutes


def format_approximate_wait_phrase(remaining_minutes: int) -> str:
    """Format remaining wait time into a natural 5-minute rounded phrase (never odd exact numbers)."""
    mins = max(1, int(remaining_minutes))
    if mins <= 5:
        return "a few minutes"
    rounded = max(5, int((mins + 2) // 5) * 5)
    return f"about {rounded} minutes"


def build_busy_wait_message(remaining_minutes: int) -> str:
    """Build a natural wait message with a casual excuse (never mentioning another client)."""
    mins = max(1, int(remaining_minutes))
    wait_phrase = format_approximate_wait_phrase(mins)
    if mins <= 12:
        return (
            f"Thanks for letting me know you're here! I'm just hopping out of the shower and will be ready in "
            f"{wait_phrase}. Hang tight in your car and I'll message you as soon as I'm ready for you."
        )
    return (
        f"Thanks for letting me know you're here! I'm running a little behind — just ducked out to grab a "
        f"bottle of wine and will be back in {wait_phrase}. Hang tight in your car and I'll message you "
        f"as soon as I'm ready for you."
    )


def _extract_openai_response_text(response: Any) -> str:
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
    return ""


def _generate_deferred_waiting_ai_reply(history_lines: List[str], remaining_minutes: int) -> str:
    """Generate a concise first-person Tori reply for a waiting client. Fail closed on any error."""
    ai_client = _dyn("openai_client", openai_client)
    if ai_client is None:
        raise RuntimeError("OpenAI client is not configured.")
    model = os.getenv("APPOINTMENT_ASSISTANT_MODEL", "gpt-5.6-terra")
    wait_phrase = format_approximate_wait_phrase(remaining_minutes)
    system_prompt = (
        "You are Tori, a sole operator texting your client directly. "
        "ALWAYS write in first person as Tori ('I', 'me', 'my', 'you'). "
        "NEVER refer to Tori in third person, and NEVER use 'Tori', 'she', 'her', "
        "'they', 'we', 'us', 'our', 'the provider', 'on behalf of', or speak as a "
        "receptionist or assistant. "
        "The client is waiting in their car (in the car park or out on the street) — NEVER say 'waiting outside the door' or 'at the front door'. "
        "NEVER mention, hint at, or allude to another client or being busy with someone else. "
        "Stick to the exact casual excuse/story already used in the conversation history "
        "(for example, hopping out of the shower or ducking out to grab a bottle of wine) so the story stays consistent. "
        "Use ONLY natural rounded 5-minute estimates (the rounded wait phrase provided — NEVER exact odd numbers like 11 or 14 minutes). "
        "Reply warmly, naturally, and concisely in 220 characters or fewer. "
        "Never reveal any room number or room details."
    )
    transcript = "\n".join(history_lines) if history_lines else "(No prior messages)"
    user_prompt = (
        f"Rounded estimated wait time until I am ready: {wait_phrase}.\n\n"
        f"Recent messages with this waiting client:\n{transcript}\n\n"
        "Write my next short SMS/chat reply directly to the client, sticking to the same casual excuse already used."
    )
    response = ai_client.responses.create(
        model=model,
        input=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    )
    reply_text = _extract_openai_response_text(response).strip()
    if not reply_text:
        raise RuntimeError("OpenAI returned an empty response.")
    return reply_text


def send_deferred_arrival_wait_sms(session_id: str, text: str) -> None:
    """Send outbound busy-wait SMS for a deferred arrival session and persist it on the client's thread."""
    clean_text = str(text or "").strip()
    if not clean_text:
        return
    session_factory = _dyn("SessionLocal", SessionLocal)
    db = session_factory()
    try:
        session = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
        if not session:
            return
        thread = db.query(Thread).filter(Thread.id == session.thread_id).first() if session.thread_id else None
        booking = _arrival_booking(db, session.booking_id)
        customer_phone = (
            (thread.customer_phone if thread and thread.customer_phone else None)
            or (booking.customer_phone if booking and booking.customer_phone else None)
        )
        if not customer_phone or str(customer_phone).startswith("demo:"):
            return
        account_key = session.sms_account_key or (booking.sms_account_key if booking else None) or "primary"
        ms = _dyn("mobilemessage_service", mobilemessage_service)
        idempotency_key = f"arrival-busy-wait:{session.id}"

        with OUTBOUND_SMS_SEND_LOCK:
            dispatch_result = ms.send_sms(
                customer_phone,
                clean_text,
                idempotency_key=idempotency_key,
                account_key=account_key,
            )
            failure = ms.delivery_error(dispatch_result)
            if failure:
                logger.warning(
                    "Deferred arrival wait SMS failed for session %s: %s",
                    session.id,
                    redact_phone_numbers(failure)[:200],
                )
                return
            if thread is not None:
                existing_msg = (
                    db.query(Message.id)
                    .filter(
                        Message.thread_id == thread.id,
                        Message.provider_message_id == idempotency_key,
                    )
                    .first()
                )
                if not existing_msg:
                    now = datetime.utcnow()
                    outbound_msg = Message(
                        id=str(uuid.uuid4()),
                        thread_id=thread.id,
                        role="agent",
                        text=clean_text,
                        provider_message_id=idempotency_key,
                        at=now,
                    )
                    if hasattr(ms, "apply_gateway_dispatch_metadata"):
                        ms.apply_gateway_dispatch_metadata(outbound_msg, dispatch_result)
                    db.add(outbound_msg)
                    thread.updated_at = now
                    db.commit()
    except Exception:
        db.rollback()
        logger.exception("Deferred arrival wait SMS dispatch failed for session %s", session_id)
    finally:
        db.close()


def _prepare_active_arrival_session(db: Session, session: ArrivalSession, now: datetime) -> bool:
    """Safely attach pre-migration active sessions to the normal conversation alert flow."""
    if session.status != "active" or not session.activated_at or session.expires_at <= now:
        return False
    if not _bind_legacy_arrival_session(db, session):
        return False
    if not session.arrival_event_id:
        _record_arrival_link_thread_event(db, session, session.activated_at)
    if session.acknowledged_at is None and session.next_alert_at is None and session.deferred_loud_alert_at is None:
        session.next_alert_at = now
    session.last_activity_at = max(session.last_activity_at or now, session.activated_at)
    return True


def emit_arrival_alarm_event(db: Session, session: ArrivalSession) -> None:
    now = datetime.utcnow()
    booking = _arrival_booking(db, session.booking_id)
    client_name, service_name, _ = _parse_summary_parts(booking.summary if booking else "Appointment")
    label = redact_phone_numbers(f"{client_name} · {service_name}")
    is_deferred = bool(session.deferred_loud_alert_at is not None and session.deferred_loud_alert_at > now)
    if is_deferred:
        remaining_minutes = max(1, math.ceil((session.deferred_loud_alert_at - now).total_seconds() / 60.0))
        wait_phrase = format_approximate_wait_phrase(remaining_minutes)
        publish_user_event(
            event_type="customer_arrival_deferred",
            alert_id=f"arrival_deferred:{session.id}",
            # This intentionally quiet burst exists specifically while another
            # client is in-room, so the general active-booking audio guard must
            # not discard it.  Its payload remains non-audible/max-volume false.
            bypass_quiet_rules=True,
            payload={
                "category": "customer_arrival_deferred",
                "behavior": "burst",
                "burstCount": 1,
                "forceMaxAlarmVolume": False,
                "title": "Next Client Arrived (Waiting)",
                "bodyLines": [
                    label,
                    f"Waiting in car — loud alarm in {wait_phrase}.",
                ],
                "ackEndpoint": f"/api/arrival/admin/sessions/{session.id}/acknowledge",
                "alertMode": "ack_or_message",
                "allowAck": True,
                "deepLinkPath": f"/arrivals?session={session.id}",
                "sessionId": session.id,
                "bookingId": session.booking_id,
                "deferredLoudAlertAt": session.deferred_loud_alert_at.isoformat() + "Z",
            },
        )
        return

    is_followup = bool(session.followup_alert_active)
    waited_seconds = (now - session.activated_at).total_seconds() if session.activated_at is not None else 0.0
    waited_minutes = max(1, int(round(waited_seconds / 60.0))) if waited_seconds >= 60.0 else 0
    if waited_minutes > 0:
        waiting_phrase = redact_phone_numbers(f"{client_name} is here — waiting {waited_minutes} min")
        title = "You must message the client" if is_followup else waiting_phrase
        body_lines = [label, waiting_phrase]
    else:
        title = "You must message the client" if is_followup else "Customer Has Arrived"
        body_lines = [label, "Customer is waiting in their car."]

    publish_user_event(
        event_type="customer_arrival",
        alert_id=f"arrival:{session.id}",
        # Arrival alarms have their own acknowledgement/defer state machine.
        # Suppressing the event here loses the alarm entirely after promotion.
        bypass_quiet_rules=True,
        payload={
            "category": "customer_arrival",
            "behavior": "continuous_until_ack",
            "burstCount": 0,
            "forceMaxAlarmVolume": True,
            "title": title,
            "bodyLines": body_lines,
            "ackEndpoint": None if is_followup else f"/api/arrival/admin/sessions/{session.id}/acknowledge",
            "alertMode": "require_message" if is_followup else "ack_or_message",
            "allowAck": not is_followup,
            "deepLinkPath": f"/arrivals?session={session.id}",
            "sessionId": session.id,
            "bookingId": session.booking_id,
        },
    )


def emit_arrival_silence_event(session_id: str, booking_id: Optional[str] = None) -> None:
    publish_user_event(
        event_type="alert_silenced",
        alert_id=f"arrival:{session_id}",
        payload={
            "category": "customer_arrival",
            "behavior": "silence",
            "burstCount": 0,
            "forceMaxAlarmVolume": False,
            "title": "Arrival Alert Acknowledged",
            "bodyLines": [],
            "ackEndpoint": None,
            "deepLinkPath": f"/arrivals?session={session_id}",
            "sessionId": session_id,
            "bookingId": booking_id,
        },
    )


def emit_booking_end_silence_event(session_id: str, booking_id: Optional[str] = None) -> None:
    publish_user_event(
        event_type="alert_silenced",
        alert_id=f"booking_end:{session_id}",
        payload={
            "category": "booking_end_warning",
            "behavior": "silence",
            "burstCount": 0,
            "forceMaxAlarmVolume": False,
            "title": "Booking End Warning Acknowledged",
            "bodyLines": [],
            "ackEndpoint": None,
            "deepLinkPath": f"/arrivals?session={session_id}",
            "sessionId": session_id,
            "bookingId": booking_id,
        },
    )


def emit_arrival_message_burst_event(
    session_id: str,
    booking_summary: Optional[str],
    message_id: str,
    message_text: str,
) -> None:
    client_name, _, _ = _parse_summary_parts(booking_summary)
    snippet = redact_phone_numbers(f"{client_name}: {(message_text or '')[:140]}")
    publish_user_event(
        event_type="arrival_message",
        alert_id=f"msg:{message_id}",
        payload={
            "category": "arrival_message",
            "behavior": "burst",
            "burstCount": 1,
            "forceMaxAlarmVolume": True,
            "title": "Customer Arrival Message",
            "bodyLines": [snippet],
            "ackEndpoint": None,
            "deepLinkPath": f"/arrivals?session={session_id}",
            "sessionId": session_id,
        },
    )


def _ensure_persistent_vapid_keypair() -> tuple[Optional[str], str]:
    """Generate the app's signing identity once and retain it on the existing data volume."""
    data_dir = _dyn("DATA_DIR", DATA_DIR)
    private_path = os.path.join(data_dir, "vapid_private.pem")
    public_path = os.path.join(data_dir, "vapid_public.txt")
    vapid_lock = _dyn("_vapid_key_lock", _vapid_key_lock)
    with vapid_lock:
        try:
            from cryptography.hazmat.primitives import serialization
            from cryptography.hazmat.primitives.asymmetric import ec

            if os.path.exists(private_path):
                private_key = serialization.load_pem_private_key(Path(private_path).read_bytes(), password=None)
            else:
                private_key = ec.generate_private_key(ec.SECP256R1())
                private_pem = private_key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                )
                temporary_path = f"{private_path}.{uuid.uuid4().hex}.tmp"
                Path(temporary_path).write_bytes(private_pem)
                try:
                    os.chmod(temporary_path, 0o600)
                except OSError:
                    pass
                os.replace(temporary_path, private_path)

            public_raw = private_key.public_key().public_bytes(
                serialization.Encoding.X962,
                serialization.PublicFormat.UncompressedPoint,
            )
            public_key = base64.urlsafe_b64encode(public_raw).decode("ascii").rstrip("=")
            if not os.path.exists(public_path) or Path(public_path).read_text(encoding="utf-8").strip() != public_key:
                Path(public_path).write_text(public_key, encoding="utf-8")
            return private_path, public_key
        except Exception:
            logger.exception("Could not initialize the persistent Web Push signing key")
            return None, ""


def _vapid_private_key() -> Optional[str]:
    configured_path = os.getenv("VAPID_PRIVATE_KEY", "").strip()
    if configured_path:
        return configured_path
    encoded = os.getenv("VAPID_PRIVATE_KEY_B64", "").strip()
    if encoded:
        tmp_dir = _dyn("TMP_DIR", TMP_DIR)
        key_path = os.path.join(tmp_dir, "vapid_private.pem")
        try:
            decoded = base64.b64decode(encoded, validate=True)
            if b"PRIVATE KEY" not in decoded:
                return None
            if not os.path.exists(key_path) or Path(key_path).read_bytes() != decoded:
                Path(key_path).write_bytes(decoded)
                try:
                    os.chmod(key_path, 0o600)
                except OSError:
                    pass
            return key_path
        except (ValueError, OSError):
            return None
    return _ensure_persistent_vapid_keypair()[0]


def _vapid_public_key() -> str:
    configured = os.getenv("VAPID_PUBLIC_KEY", "").strip()
    return configured or _ensure_persistent_vapid_keypair()[1]


def _push_configured() -> bool:
    vapid_key_fn = _dyn("_vapid_private_key", _vapid_private_key)
    return bool(
        _dyn("WEB_PUSH_AVAILABLE", WEB_PUSH_AVAILABLE)
        and _vapid_public_key()
        and (vapid_key_fn() if callable(vapid_key_fn) else None)
    )


def send_arrival_push_notifications(session_id: str, clear: bool = False) -> None:
    """Best-effort delivery: emits SSE alarm/silence and dispatches ntfy + Web Push."""
    wp = _dyn("webpush", webpush)
    session_factory = _dyn("SessionLocal", SessionLocal)
    db = session_factory()
    try:
        session = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
        if not session:
            return
        if clear:
            emit_arrival_silence_event(session.id, session.booking_id)
            remaining_count = db.query(ArrivalSession).filter(
                ArrivalSession.status == "active",
                or_(
                    ArrivalSession.acknowledged_at.is_(None),
                    ArrivalSession.followup_alert_active.is_(True),
                ),
                ArrivalSession.expires_at > datetime.utcnow(),
            ).count()
            payload = json.dumps({
                "type": "customer-arrival-cleared",
                "tag": f"arrival-{session.id}",
                "sessionId": session.id,
                "remainingCount": remaining_count,
            })
        else:
            now_dispatch = datetime.utcnow()
            is_followup = bool(session.followup_alert_active)
            if (
                session.status != "active"
                or (session.acknowledged_at is not None and not is_followup)
                or session.expires_at <= now_dispatch
            ):
                return
            emit_arrival_alarm_event(db, session)
            destination = (
                f"/chat?thread={session.thread_id}&arrival={session.id}"
                if session.thread_id
                else f"/arrivals?session={session.id}"
            )
            booking = _arrival_booking(db, session.booking_id)
            client_name, _, _ = _parse_summary_parts(booking.summary if booking else "Appointment")
            is_deferred = bool(
                session.deferred_loud_alert_at is not None and session.deferred_loud_alert_at > now_dispatch
            )
            waited_seconds = (
                (now_dispatch - session.activated_at).total_seconds()
                if session.activated_at is not None
                else 0.0
            )
            waited_minutes = max(1, int(round(waited_seconds / 60.0))) if waited_seconds >= 60.0 else 0

            if is_deferred:
                remaining_minutes = max(
                    1, math.ceil((session.deferred_loud_alert_at - now_dispatch).total_seconds() / 60.0)
                )
                unit = "min" if remaining_minutes == 1 else "mins"
                payload = json.dumps({
                    "type": "customer-arrival-deferred",
                    "title": "Next Client Arrived (Waiting)",
                    "body": f"{client_name} is waiting outside (~{remaining_minutes} {unit} until room is free).",
                    "url": destination,
                    "tag": f"arrival-deferred-{session.id}",
                    "sessionId": session.id,
                    "threadId": session.thread_id,
                    "deferred": True,
                })
            elif waited_minutes > 0:
                waiting_phrase = redact_phone_numbers(f"{client_name} is here — waiting {waited_minutes} min")
                payload = json.dumps({
                    "type": "customer-arrival",
                    "title": "You must message the client" if is_followup else waiting_phrase,
                    "body": f"{waiting_phrase}. Tap to open the conversation.",
                    "url": destination,
                    "tag": f"arrival-{session.id}",
                    "sessionId": session.id,
                    "threadId": session.thread_id,
                })
            else:
                payload = json.dumps({
                    "type": "customer-arrival",
                    "title": "You must message the client" if is_followup else "Customer has arrived",
                    "body": "A customer is waiting. Tap to open the conversation.",
                    "url": destination,
                    "tag": f"arrival-{session.id}",
                    "sessionId": session.id,
                    "threadId": session.thread_id,
                })
            notify_fn = _dyn("send_notification", None)
            if notify_fn is None:
                try:
                    from backend.services.notification_service import (
                        build_notification_url,
                        send_notification as notify_fn,
                    )
                except ImportError:
                    from services.notification_service import (
                        build_notification_url,
                        send_notification as notify_fn,
                    )
            else:
                build_notification_url = _dyn("build_notification_url", None)
            if callable(notify_fn):
                label = (booking.summary if booking else "Customer")[:160]
                line_label = "SMS"
                click_url = (
                    build_notification_url("/chat", thread=session.thread_id)
                    if callable(build_notification_url) and session.thread_id
                    else build_notification_url("/arrivals") if callable(build_notification_url)
                    else destination
                )
                if is_deferred:
                    remaining_minutes = max(
                        1, math.ceil((session.deferred_loud_alert_at - now_dispatch).total_seconds() / 60.0)
                    )
                    wait_phrase = format_approximate_wait_phrase(remaining_minutes)
                    notify_fn(
                        notification_type="customer_arrival_deferred",
                        title="Next Client Arrived (Waiting)",
                        message=f"{label}\n{line_label} · Waiting in car ({wait_phrase} remaining).",
                        click_url=click_url,
                        priority=3,
                        dedupe_key=f"customer-arrival-deferred:{session.id}",
                        metadata={"arrival_session_id": session.id, "deferred": True},
                    )
                elif waited_minutes > 0:
                    waiting_phrase = redact_phone_numbers(f"{client_name} is here — waiting {waited_minutes} min")
                    notify_fn(
                        notification_type="customer_arrival",
                        title="You must message the client" if is_followup else waiting_phrase,
                        message=f"{label}\n{line_label} · {waiting_phrase}.",
                        click_url=click_url,
                        priority=5,
                        dedupe_key=(
                            f"customer-arrival-followup:{session.id}:{session.alert_count or 1}"
                            if is_followup
                            else f"customer-arrival:{session.id}"
                        ),
                        metadata={"arrival_session_id": session.id},
                    )
                else:
                    notify_fn(
                        notification_type="customer_arrival",
                        title="You must message the client" if is_followup else "Customer Arrived",
                        message=f"{label}\n{line_label} · Customer is waiting.",
                        click_url=click_url,
                        priority=5,
                        dedupe_key=(
                            f"customer-arrival-followup:{session.id}:{session.alert_count or 1}"
                            if is_followup
                            else f"customer-arrival:{session.id}"
                        ),
                        metadata={"arrival_session_id": session.id},
                    )

        if not _push_configured() or wp is None:
            return
        vapid_key_fn = _dyn("_vapid_private_key", _vapid_private_key)
        private_key = vapid_key_fn() if callable(vapid_key_fn) else None
        vapid_contact = os.getenv("VAPID_CONTACT", "mailto:admin@tori.passistant.biz")
        now = datetime.utcnow()
        for subscription in db.query(PushSubscription).filter(PushSubscription.active.is_(True)).all():
            if not clear:
                db.refresh(session)
                if session.status != "active" or (
                    session.acknowledged_at is not None and not session.followup_alert_active
                ):
                    break
            try:
                wp(
                    subscription_info={
                        "endpoint": subscription.endpoint,
                        "keys": {"p256dh": subscription.p256dh, "auth": subscription.auth},
                    },
                    data=payload,
                    vapid_private_key=private_key,
                    vapid_claims={"sub": vapid_contact},
                    timeout=10,
                )
                subscription.failure_count = 0
                subscription.last_success_at = now
                subscription.updated_at = now
            except Exception as exc:
                response = getattr(exc, "response", None)
                status_code = getattr(response, "status_code", None)
                if status_code in {404, 410}:
                    subscription.active = False
                else:
                    subscription.failure_count = (subscription.failure_count or 0) + 1
                subscription.updated_at = now
                logger.warning("Web Push delivery failed (status=%s)", status_code or "unknown")
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Arrival Web Push dispatch failed")
    finally:
        db.close()


def send_arrival_clear_notifications(session_id: str) -> None:
    send_arrival_push_notifications(session_id, clear=True)


def process_due_arrival_alerts() -> int:
    """Claim and dispatch each due reminder once across concurrent workers."""
    expire_stale_arrival_calls()
    now = datetime.utcnow()
    session_factory = _dyn("SessionLocal", SessionLocal)
    db = session_factory()
    dispatched = 0
    try:
        expire_arrival_sessions_if_due(db, now)

        legacy_active_sessions = db.query(ArrivalSession).filter(
            ArrivalSession.status == "active",
            ~ArrivalSession.id.like("demo-sandbox-%"),
            ArrivalSession.activated_at.isnot(None),
            ArrivalSession.acknowledged_at.is_(None),
            ArrivalSession.deferred_loud_alert_at.is_(None),
            ArrivalSession.expires_at > now,
            or_(
                ArrivalSession.thread_id.is_(None),
                ArrivalSession.sms_account_key.is_(None),
                ArrivalSession.arrival_event_id.is_(None),
                ArrivalSession.next_alert_at.is_(None),
            ),
        ).all()
        for legacy_session in legacy_active_sessions:
            _prepare_active_arrival_session(db, legacy_session, now)
        db.commit()

        deferred_due_ids = [
            row.id
            for row in db.query(ArrivalSession.id)
            .filter(
                ArrivalSession.status == "active",
                ~ArrivalSession.id.like("demo-sandbox-%"),
                ArrivalSession.acknowledged_at.is_(None),
                ArrivalSession.deferred_loud_alert_at.isnot(None),
                ArrivalSession.deferred_loud_alert_at <= now,
                ArrivalSession.expires_at > now,
            )
            .order_by(ArrivalSession.deferred_loud_alert_at.asc())
            .limit(100)
            .all()
        ]
        for session_id in deferred_due_ids:
            claim_time = datetime.utcnow()
            promoted = db.query(ArrivalSession).filter(
                ArrivalSession.id == session_id,
                ArrivalSession.status == "active",
                ArrivalSession.acknowledged_at.is_(None),
                ArrivalSession.deferred_loud_alert_at.isnot(None),
                ArrivalSession.deferred_loud_alert_at <= claim_time,
                ArrivalSession.expires_at > claim_time,
            ).update({
                ArrivalSession.deferred_loud_alert_at: None,
                ArrivalSession.deferred_wait_msg_due_at: None,
                ArrivalSession.deferred_ai_reply_due_at: None,
                ArrivalSession.last_alert_at: claim_time,
                ArrivalSession.next_alert_at: claim_time + timedelta(seconds=ARRIVAL_ALERT_INTERVAL_SECONDS),
                ArrivalSession.alert_count: ArrivalSession.alert_count + 1,
                ArrivalSession.last_activity_at: claim_time,
            }, synchronize_session=False)
            db.commit()
            if promoted != 1:
                continue
            send_push_fn = _dyn("send_arrival_push_notifications", send_arrival_push_notifications)
            send_push_fn(session_id)
            dispatched += 1

        due_rows = (
            db.query(
                ArrivalSession.id,
                ArrivalSession.acknowledged_at,
                ArrivalSession.next_alert_at,
                ArrivalSession.followup_alert_at,
            )
            .join(Thread, Thread.id == ArrivalSession.thread_id)
            .filter(
                ArrivalSession.status == "active",
                ~ArrivalSession.id.like("demo-sandbox-%"),
                ArrivalSession.expires_at > now,
                ArrivalSession.sms_account_key == Thread.sms_account_key,
                or_(
                    and_(
                        ArrivalSession.acknowledged_at.is_(None),
                        ArrivalSession.next_alert_at.isnot(None),
                        ArrivalSession.next_alert_at <= now,
                    ),
                    and_(
                        ArrivalSession.followup_alert_at.isnot(None),
                        ArrivalSession.followup_alert_at <= now,
                    ),
                ),
            )
            .order_by(ArrivalSession.activated_at.asc())
            .limit(100)
            .all()
        )
        for row in due_rows:
            session_id = row.id
            claim_time = datetime.utcnow()
            lease_until = claim_time + timedelta(seconds=ARRIVAL_ALERT_LEASE_SECONDS)
            if (
                row.acknowledged_at is None
                and row.next_alert_at is not None
                and row.next_alert_at <= claim_time
            ):
                claimed = db.query(ArrivalSession).filter(
                    ArrivalSession.id == session_id,
                    ArrivalSession.status == "active",
                    ArrivalSession.acknowledged_at.is_(None),
                    ArrivalSession.next_alert_at.isnot(None),
                    ArrivalSession.next_alert_at <= claim_time,
                    ArrivalSession.expires_at > claim_time,
                ).update({
                    ArrivalSession.next_alert_at: lease_until,
                }, synchronize_session=False)
                db.commit()
                if claimed != 1:
                    continue
                send_push_fn = _dyn("send_arrival_push_notifications", send_arrival_push_notifications)
                send_push_fn(session_id)
                completed_at = datetime.utcnow()
                db.query(ArrivalSession).filter(
                    ArrivalSession.id == session_id,
                    ArrivalSession.status == "active",
                    ArrivalSession.acknowledged_at.is_(None),
                    ArrivalSession.next_alert_at == lease_until,
                    ArrivalSession.expires_at > completed_at,
                ).update({
                    ArrivalSession.last_alert_at: completed_at,
                    ArrivalSession.next_alert_at: completed_at + timedelta(seconds=ARRIVAL_ALERT_INTERVAL_SECONDS),
                    ArrivalSession.alert_count: ArrivalSession.alert_count + 1,
                    ArrivalSession.last_activity_at: completed_at,
                }, synchronize_session=False)
                db.commit()
                dispatched += 1
            elif row.followup_alert_at is not None and row.followup_alert_at <= claim_time:
                claimed = db.query(ArrivalSession).filter(
                    ArrivalSession.id == session_id,
                    ArrivalSession.status == "active",
                    ArrivalSession.followup_alert_at.isnot(None),
                    ArrivalSession.followup_alert_at <= claim_time,
                    ArrivalSession.expires_at > claim_time,
                ).update({
                    ArrivalSession.followup_alert_at: lease_until,
                    ArrivalSession.followup_alert_active: True,
                }, synchronize_session=False)
                db.commit()
                if claimed != 1:
                    continue
                send_push_fn = _dyn("send_arrival_push_notifications", send_arrival_push_notifications)
                send_push_fn(session_id)
                completed_at = datetime.utcnow()
                db.query(ArrivalSession).filter(
                    ArrivalSession.id == session_id,
                    ArrivalSession.status == "active",
                    ArrivalSession.followup_alert_at == lease_until,
                    ArrivalSession.followup_alert_active.is_(True),
                    ArrivalSession.expires_at > completed_at,
                ).update({
                    ArrivalSession.last_alert_at: completed_at,
                    ArrivalSession.followup_alert_at: completed_at + timedelta(seconds=60),
                    ArrivalSession.alert_count: ArrivalSession.alert_count + 1,
                    ArrivalSession.last_activity_at: completed_at,
                }, synchronize_session=False)
                db.commit()
                dispatched += 1

        end_alarm_rows = (
            db.query(
                ArrivalSession.id,
                ArrivalSession.booking_id,
                ArrivalSession.booking_end_alarm_at,
                ArrivalSession.booking_end_alarm_count,
                CalendarEvent.summary,
                CalendarEvent.end_time,
            )
            .join(CalendarEvent, CalendarEvent.id == ArrivalSession.booking_id)
            .filter(
                ~ArrivalSession.id.like("demo-sandbox-%"),
                ArrivalSession.booking_end_alarm_at.isnot(None),
                ArrivalSession.booking_end_alarm_at <= now,
                ArrivalSession.booking_end_alarm_acked_at.is_(None),
                CalendarEvent.status.notin_(["cancelled", "canceled"]),
            )
            .order_by(ArrivalSession.booking_end_alarm_at.asc())
            .limit(100)
            .all()
        )
        for row in end_alarm_rows:
            current_count = int(row.booking_end_alarm_count or 0)
            past_grace = (
                current_count >= 1
                and row.end_time is not None
                and hobart_naive_to_utc_naive(row.end_time)
                + timedelta(minutes=BOOKING_END_ALARM_GRACE_MINUTES)
                <= now
            )
            if current_count >= MAX_BOOKING_END_ALARM_COUNT or past_grace:
                db.query(ArrivalSession).filter(
                    ArrivalSession.id == row.id,
                    ArrivalSession.booking_end_alarm_at.isnot(None),
                    ArrivalSession.booking_end_alarm_acked_at.is_(None),
                ).update({
                    ArrivalSession.booking_end_alarm_at: None,
                    ArrivalSession.booking_end_alarm_active: False,
                }, synchronize_session=False)
                db.commit()
                continue

            claim_time = datetime.utcnow()
            lease_until = claim_time + timedelta(seconds=ARRIVAL_ALERT_LEASE_SECONDS)
            claimed = db.query(ArrivalSession).filter(
                ArrivalSession.id == row.id,
                ArrivalSession.booking_end_alarm_at.isnot(None),
                ArrivalSession.booking_end_alarm_at <= claim_time,
                ArrivalSession.booking_end_alarm_acked_at.is_(None),
            ).update({
                ArrivalSession.booking_end_alarm_at: lease_until,
            }, synchronize_session=False)
            db.commit()
            if claimed != 1:
                continue

            completed_at = datetime.utcnow()
            next_count = int(row.booking_end_alarm_count or 0) + 1
            updated = db.query(ArrivalSession).filter(
                ArrivalSession.id == row.id,
                ArrivalSession.booking_end_alarm_at == lease_until,
                ArrivalSession.booking_end_alarm_acked_at.is_(None),
            ).update({
                ArrivalSession.booking_end_alarm_active: True,
                ArrivalSession.booking_end_alarm_count: next_count,
                ArrivalSession.booking_end_alarm_at: completed_at + timedelta(seconds=90),
                ArrivalSession.last_activity_at: completed_at,
            }, synchronize_session=False)
            if updated != 1:
                db.rollback()
                continue

            db.add(ArrivalChatMessage(
                id=str(uuid.uuid4()),
                session_id=row.id,
                sender="system",
                text="Booking 5-minute warning alarm triggered.",
                created_at=completed_at,
            ))
            db.commit()

            client_name, service_name, _ = _parse_summary_parts(row.summary or "Appointment")
            label = redact_phone_numbers(f"{client_name} · {service_name}")
            end_str = row.end_time.strftime("%I:%M %p").lstrip("0") if row.end_time else ""
            detail_line = f"Ends at {end_str} (5m warning)" if end_str else "5 minutes remaining in booking."
            publish_user_event(
                event_type="booking_end_warning",
                alert_id=f"booking_end:{row.id}",
                payload={
                    "category": "booking_end_warning",
                    "behavior": "continuous_until_ack",
                    "burstCount": 0,
                    "maxDurationMs": 30000,
                    "forceMaxAlarmVolume": True,
                    "title": "Booking Ending Soon (5m)",
                    "bodyLines": [label, detail_line],
                    "ackEndpoint": f"/api/arrival/admin/sessions/{row.id}/ack-end-warning",
                    "deepLinkPath": f"/arrivals?session={row.id}",
                    "sessionId": row.id,
                    "bookingId": row.booking_id,
                    "dedupeKey": f"booking-end-warning:{row.id}:{next_count}",
                },
            )
            dispatched += 1

        expired_guard_sessions = db.query(ArrivalSession).filter(
            ArrivalSession.voice_guard_until.isnot(None),
            ArrivalSession.voice_guard_until <= now,
        ).all()
        if expired_guard_sessions:
            for guard_session in expired_guard_sessions:
                guard_session.voice_guard_until = None
            db.commit()
            publish_user_event(
                event_type="config_updated",
                payload=get_active_voice_guard_state(db, now=now),
            )

        # A. Process due delayed busy-wait messages (60-90s after deferred check-in)
        wait_msg_due_ids = [
            row.id
            for row in db.query(ArrivalSession.id)
            .filter(
                ArrivalSession.status == "active",
                ArrivalSession.deferred_wait_msg_due_at.isnot(None),
                ArrivalSession.deferred_wait_msg_due_at <= now,
                ArrivalSession.deferred_loud_alert_at.isnot(None),
                ArrivalSession.deferred_loud_alert_at > now,
                ArrivalSession.provider_manual_reply_at.is_(None),
                ArrivalSession.expires_at > now,
            )
            .order_by(ArrivalSession.deferred_wait_msg_due_at.asc())
            .limit(50)
            .all()
        ]
        for session_id in wait_msg_due_ids:
            claim_time = datetime.utcnow()
            claimed = db.query(ArrivalSession).filter(
                ArrivalSession.id == session_id,
                ArrivalSession.status == "active",
                ArrivalSession.deferred_wait_msg_due_at.isnot(None),
                ArrivalSession.deferred_wait_msg_due_at <= claim_time,
                ArrivalSession.deferred_loud_alert_at.isnot(None),
                ArrivalSession.deferred_loud_alert_at > claim_time,
                ArrivalSession.provider_manual_reply_at.is_(None),
                ArrivalSession.expires_at > claim_time,
            ).update({
                ArrivalSession.deferred_wait_msg_due_at: None,
            }, synchronize_session=False)
            db.commit()
            if claimed != 1:
                continue

            try:
                session = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
                if not session:
                    continue
                provider_msg_query = db.query(ArrivalChatMessage.id).filter(
                    ArrivalChatMessage.session_id == session.id,
                    ArrivalChatMessage.sender == "provider",
                )
                if session.activated_at is not None:
                    provider_msg_query = provider_msg_query.filter(
                        ArrivalChatMessage.created_at >= session.activated_at
                    )
                if provider_msg_query.first() is not None:
                    continue

                thread = db.query(Thread).filter(Thread.id == session.thread_id).first() if session.thread_id else None
                if thread is not None and thread.state == "taken-over":
                    continue

                in_room = find_in_room_arrival_session(db, exclude_session_id=session.id, now_utc=claim_time)
                if in_room is None:
                    continue
                _, _, remaining_minutes = in_room
                wait_msg = build_busy_wait_message(remaining_minutes)

                booking = _arrival_booking(db, session.booking_id)
                customer_phone = (
                    (thread.customer_phone if thread and thread.customer_phone else None)
                    or (booking.customer_phone if booking and booking.customer_phone else None)
                )
                if not customer_phone or str(customer_phone).startswith("demo:"):
                    if not customer_phone:
                        logger.warning(
                            "Deferred arrival wait SMS skipped for session %s: no customer phone",
                            session.id,
                        )
                    continue

                account_key = session.sms_account_key or (booking.sms_account_key if booking else None) or "primary"
                ms = _dyn("mobilemessage_service", mobilemessage_service)
                idempotency_key = f"arrival-busy-wait:{session.id}"

                with OUTBOUND_SMS_SEND_LOCK:
                    dispatch_result = ms.send_sms(
                        customer_phone,
                        wait_msg,
                        idempotency_key=idempotency_key,
                        account_key=account_key,
                    )
                    failure = ms.delivery_error(dispatch_result)
                    if failure:
                        logger.warning(
                            "Deferred arrival wait SMS failed for session %s: %s",
                            session.id,
                            redact_phone_numbers(failure)[:200],
                        )
                        continue
                    sent_at = datetime.utcnow()
                    db.add(ArrivalChatMessage(
                        id=str(uuid.uuid4()),
                        session_id=session.id,
                        sender="provider",
                        text=wait_msg,
                        created_at=sent_at,
                    ))
                    if thread is not None:
                        existing_msg = (
                            db.query(Message.id)
                            .filter(
                                Message.thread_id == thread.id,
                                Message.provider_message_id == idempotency_key,
                            )
                            .first()
                        )
                        if not existing_msg:
                            outbound_msg = Message(
                                id=str(uuid.uuid4()),
                                thread_id=thread.id,
                                role="agent",
                                text=wait_msg,
                                provider_message_id=idempotency_key,
                                at=sent_at,
                            )
                            if hasattr(ms, "apply_gateway_dispatch_metadata"):
                                ms.apply_gateway_dispatch_metadata(outbound_msg, dispatch_result)
                            db.add(outbound_msg)
                            thread.updated_at = sent_at
                    session.last_activity_at = sent_at
                    db.commit()
                    dispatched += 1
            except Exception:
                db.rollback()
                logger.exception("Delayed busy-wait dispatch failed for session %s", session_id)

        # B. Process due debounced AI replies for waiting clients (30-45s after client message)
        ai_reply_due_rows = (
            db.query(ArrivalSession.id, ArrivalSession.deferred_ai_reply_due_at)
            .filter(
                ArrivalSession.status == "active",
                ArrivalSession.deferred_ai_reply_due_at.isnot(None),
                ArrivalSession.deferred_ai_reply_due_at <= now,
                ArrivalSession.deferred_loud_alert_at.isnot(None),
                ArrivalSession.deferred_loud_alert_at > now,
                ArrivalSession.provider_manual_reply_at.is_(None),
                ArrivalSession.expires_at > now,
            )
            .order_by(ArrivalSession.deferred_ai_reply_due_at.asc())
            .limit(50)
            .all()
        )

        def _clear_ai_lease(sid: str, expected_lease: datetime) -> None:
            db.query(ArrivalSession).filter(
                ArrivalSession.id == sid,
                ArrivalSession.deferred_ai_reply_due_at == expected_lease,
            ).update({
                ArrivalSession.deferred_ai_reply_due_at: None,
            }, synchronize_session=False)
            db.commit()

        for row in ai_reply_due_rows:
            session_id = row.id
            orig_due_at = row.deferred_ai_reply_due_at
            claim_time = datetime.utcnow()
            lease_until = claim_time + timedelta(seconds=60)
            claimed = db.query(ArrivalSession).filter(
                ArrivalSession.id == session_id,
                ArrivalSession.status == "active",
                ArrivalSession.deferred_ai_reply_due_at == orig_due_at,
                ArrivalSession.deferred_loud_alert_at.isnot(None),
                ArrivalSession.deferred_loud_alert_at > claim_time,
                ArrivalSession.provider_manual_reply_at.is_(None),
                ArrivalSession.expires_at > claim_time,
            ).update({
                ArrivalSession.deferred_ai_reply_due_at: lease_until,
            }, synchronize_session=False)
            db.commit()
            if claimed != 1:
                continue

            try:
                session = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
                if not session:
                    continue
                thread = db.query(Thread).filter(Thread.id == session.thread_id).first() if session.thread_id else None
                in_room = find_in_room_arrival_session(db, exclude_session_id=session.id, now_utc=claim_time)
                if in_room is None or (thread is not None and thread.state == "taken-over"):
                    _clear_ai_lease(session_id, lease_until)
                    continue

                _, _, remaining_minutes = in_room
                recent_chat = (
                    db.query(ArrivalChatMessage)
                    .filter(
                        ArrivalChatMessage.session_id == session.id,
                        ArrivalChatMessage.sender.in_(["client", "provider"]),
                    )
                    .order_by(ArrivalChatMessage.created_at.desc(), ArrivalChatMessage.id.desc())
                    .limit(12)
                    .all()
                )
                recent_chat.reverse()
                history_lines = [
                    f"{'Client' if m.sender == 'client' else 'Me'}: {m.text}"
                    for m in recent_chat
                    if (m.text or "").strip()
                ]

                # Call OpenAI outside all locks; fail closed with zero fallback prose on any error
                try:
                    reply_text = _generate_deferred_waiting_ai_reply(history_lines, remaining_minutes)
                except Exception as exc:
                    logger.warning(
                        "Deferred waiting AI reply failed closed for session %s: %s",
                        session_id,
                        redact_phone_numbers(str(exc))[:200],
                    )
                    _clear_ai_lease(session_id, lease_until)
                    continue

                # Post-OpenAI re-check
                db.expire_all()
                recheck_now = datetime.utcnow()
                session = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
                if not session or session.deferred_ai_reply_due_at != lease_until:
                    # Newer client message arrived or session disappeared; let new schedule handle it
                    continue
                thread = db.query(Thread).filter(Thread.id == session.thread_id).first() if session.thread_id else None
                in_room_after = find_in_room_arrival_session(db, exclude_session_id=session.id, now_utc=recheck_now)
                if (
                    session.status != "active"
                    or session.expires_at <= recheck_now
                    or session.provider_manual_reply_at is not None
                    or session.deferred_loud_alert_at is None
                    or session.deferred_loud_alert_at <= recheck_now
                    or (thread is not None and thread.state == "taken-over")
                    or in_room_after is None
                ):
                    _clear_ai_lease(session_id, lease_until)
                    continue

                booking = _arrival_booking(db, session.booking_id)
                customer_phone = (
                    (thread.customer_phone if thread and thread.customer_phone else None)
                    or (booking.customer_phone if booking and booking.customer_phone else None)
                )
                if str(customer_phone or "").startswith("demo:"):
                    _clear_ai_lease(session_id, lease_until)
                    continue
                account_key = session.sms_account_key or (booking.sms_account_key if booking else None) or "primary"
                ms = _dyn("mobilemessage_service", mobilemessage_service)
                reply_msg_id = str(uuid.uuid4())
                idempotency_key = f"arrival-ai-wait:{session.id}:{reply_msg_id}"

                if customer_phone:
                    with OUTBOUND_SMS_SEND_LOCK:
                        db.expire_all()
                        session = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
                        if not session or session.deferred_ai_reply_due_at != lease_until:
                            continue
                        thread = db.query(Thread).filter(Thread.id == session.thread_id).first() if session.thread_id else None
                        if session.provider_manual_reply_at is not None or (thread is not None and thread.state == "taken-over"):
                            _clear_ai_lease(session_id, lease_until)
                            continue
                        dispatch_result = ms.send_sms(
                            customer_phone,
                            reply_text,
                            idempotency_key=idempotency_key,
                            account_key=account_key,
                        )
                        failure = ms.delivery_error(dispatch_result)
                        if failure:
                            logger.warning(
                                "Deferred waiting AI SMS failed for session %s: %s",
                                session.id,
                                redact_phone_numbers(failure)[:200],
                            )
                            _clear_ai_lease(session_id, lease_until)
                            continue
                        sent_at = datetime.utcnow()
                        db.add(ArrivalChatMessage(
                            id=reply_msg_id,
                            session_id=session.id,
                            sender="provider",
                            text=reply_text,
                            created_at=sent_at,
                        ))
                        if thread is not None:
                            outbound_msg = Message(
                                id=str(uuid.uuid4()),
                                thread_id=thread.id,
                                role="agent",
                                text=reply_text,
                                provider_message_id=idempotency_key,
                                at=sent_at,
                            )
                            if hasattr(ms, "apply_gateway_dispatch_metadata"):
                                ms.apply_gateway_dispatch_metadata(outbound_msg, dispatch_result)
                            db.add(outbound_msg)
                            thread.updated_at = sent_at
                        session.deferred_ai_reply_due_at = None
                        session.deferred_wait_msg_due_at = None
                        session.last_activity_at = sent_at
                        db.commit()
                        dispatched += 1
                else:
                    sent_at = datetime.utcnow()
                    db.add(ArrivalChatMessage(
                        id=reply_msg_id,
                        session_id=session.id,
                        sender="provider",
                        text=reply_text,
                        created_at=sent_at,
                    ))
                    session.deferred_ai_reply_due_at = None
                    session.deferred_wait_msg_due_at = None
                    session.last_activity_at = sent_at
                    db.commit()
                    dispatched += 1
            except Exception:
                db.rollback()
                logger.exception("Deferred waiting AI reply processing failed for session %s", session_id)
                try:
                    _clear_ai_lease(session_id, lease_until)
                except Exception:
                    db.rollback()

        return dispatched
    except Exception:
        db.rollback()
        logger.exception("Repeated customer-arrival alert failed")
        return dispatched
    finally:
        db.close()


async def arrival_alert_worker() -> None:
    while True:
        await asyncio.to_thread(process_due_arrival_alerts)
        await asyncio.sleep(5)


def is_clear_customer_arrival(message: str) -> bool:
    """Detect unambiguous customer arrival SMS while rejecting questions and future/negative statements."""
    raw = str(message or "").strip()
    if not raw or "?" in raw:
        return False
    lowered = raw.casefold().replace("’", "'")
    words_only = " ".join(re.sub(r"[^a-z0-9' ]+", " ", lowered).split())
    if not words_only:
        return False
    if ARRIVAL_INTERROGATIVE_LEAD_RE.match(words_only):
        return False
    if any(re.search(pattern, words_only) for pattern in ARRIVAL_NEGATIVE_PATTERNS):
        return False
    return any(re.search(pattern, words_only) for pattern in ARRIVAL_POSITIVE_PATTERNS)


def customer_arrival_has_been_recorded(db: Session, thread_id: str) -> bool:
    """Return whether an arrival blocks automated replies for the next two hours."""
    cutoff = datetime.utcnow() - ARRIVAL_AUTO_REPLY_BLOCK_WINDOW
    return db.query(ThreadEvent.id).filter(
        ThreadEvent.thread_id == thread_id,
        ThreadEvent.type == "customer-arrived",
        ThreadEvent.at >= cutoff,
    ).first() is not None


def record_customer_arrival_event(
    db: Session,
    thread: Thread,
    source_message_id: str,
    detection_method: str,
) -> bool:
    marker = source_message_id or ""
    existing_events = db.query(ThreadEvent).filter(
        ThreadEvent.thread_id == thread.id,
        ThreadEvent.type == "customer-arrived",
    ).all()
    for event in existing_events:
        try:
            event_meta = json.loads(event.meta or "{}")
        except (TypeError, json.JSONDecodeError):
            continue
        if marker and event_meta.get("source_message_id") == marker:
            return False

    db.add(ThreadEvent(
        id=str(uuid.uuid4()),
        thread_id=thread.id,
        type="customer-arrived",
        agent_id=None,
        meta=json.dumps({
            "source_message_id": marker or None,
            "detection_method": detection_method,
        }),
        at=datetime.utcnow(),
    ))
    return True


def ensure_session_for_booking(db: Session, booking: CalendarEvent) -> ArrivalSession:
    """Idempotently fetch or create an ArrivalSession for a scheduled CalendarEvent."""
    now = datetime.utcnow()
    existing = (
        db.query(ArrivalSession)
        .filter(
            ArrivalSession.booking_id == booking.id,
            ArrivalSession.status.in_(["invited", "active"]),
            ArrivalSession.expires_at > now,
        )
        .order_by(ArrivalSession.created_at.desc())
        .first()
    )
    if existing:
        return existing

    session_id = str(uuid.uuid4())
    nonce = secrets.token_urlsafe(24)
    token = _derive_arrival_short_code(session_id, nonce)
    end_utc = hobart_naive_to_utc_naive(booking.end_time)
    expires_at = min(max(end_utc + timedelta(hours=6), now + timedelta(hours=1)), now + timedelta(days=30))
    account_key = booking.sms_account_key or "primary"
    thread_id = booking.thread_id
    if not thread_id and booking.customer_phone:
        c_phone = canonical_phone_number(booking.customer_phone)
        matched_thread = (
            db.query(Thread)
            .filter(Thread.sms_account_key == account_key, Thread.customer_phone == c_phone)
            .first()
        )
        if matched_thread:
            thread_id = matched_thread.id
            booking.thread_id = thread_id

    created = ArrivalSession(
        id=session_id,
        booking_id=booking.id,
        thread_id=thread_id,
        sms_account_key=account_key,
        link_nonce=nonce,
        invite_token_hash=_hash_arrival_token(token),
        status="invited",
        expires_at=expires_at,
        created_at=now,
        last_activity_at=now,
    )
    db.add(created)
    db.flush()
    return created


def handle_inbound_sms_arrival_tunnel(
    db: Session,
    thread: Thread,
    customer_message_id: str,
    body: Optional[str],
    received_at_naive: datetime,
    *,
    is_simulation: bool = False,
) -> Dict[str, Any]:
    """Evaluate inbound SMS against booking arrival windows, activating or mirroring into ArrivalSession."""
    text = str(body or "").strip()
    now = received_at_naive or datetime.utcnow()
    emp_cfg = load_user_app_config()
    arrival_check_fn = _dyn("is_clear_customer_arrival", is_clear_customer_arrival)
    arrival_record_fn = _dyn("record_customer_arrival_event", record_customer_arrival_event)
    clear_phrase = bool(callable(arrival_check_fn) and arrival_check_fn(text))

    thread_due_ids = [
        row.id
        for row in db.query(ArrivalSession.id).filter(
            ArrivalSession.thread_id == thread.id,
            ArrivalSession.status.in_(["invited", "active"]),
            ArrivalSession.expires_at <= now,
        ).all()
    ]
    if thread_due_ids:
        expire_arrival_sessions_if_due(db, now, session_ids=thread_due_ids)

    c_phone = canonical_phone_number(thread.customer_phone)
    candidate_bookings = (
        db.query(CalendarEvent)
        .filter(
            or_(
                CalendarEvent.thread_id == thread.id,
                CalendarEvent.customer_phone == c_phone,
                CalendarEvent.customer_phone == thread.customer_phone,
            ),
            or_(
                CalendarEvent.status.is_(None),
                ~CalendarEvent.status.in_(["cancelled", "canceled"]),
            ),
        )
        .order_by(CalendarEvent.start_time.asc())
        .all()
    )

    active_session = (
        db.query(ArrivalSession)
        .filter(
            ArrivalSession.thread_id == thread.id,
            ArrivalSession.sms_account_key == thread.sms_account_key,
            ArrivalSession.status == "active",
            ArrivalSession.expires_at > now,
        )
        .order_by(ArrivalSession.activated_at.desc())
        .first()
    )

    in_window_booking: Optional[CalendarEvent] = None
    in_window_session: Optional[ArrivalSession] = active_session
    if not in_window_session:
        before_min = int(emp_cfg.get("arrivalWindowBeforeMinutes", 30))
        after_min = int(emp_cfg.get("arrivalWindowAfterMinutes", 30))
        for b in candidate_bookings:
            s_utc = hobart_naive_to_utc_naive(b.start_time)
            if (s_utc - timedelta(minutes=before_min)) <= now <= (s_utc + timedelta(minutes=after_min)):
                existing_live = (
                    db.query(ArrivalSession)
                    .filter(
                        ArrivalSession.booking_id == b.id,
                        ArrivalSession.status.in_(["invited", "active"]),
                        ArrivalSession.expires_at > now,
                    )
                    .order_by(ArrivalSession.created_at.desc())
                    .first()
                )
                if existing_live is not None:
                    in_window_booking = b
                    in_window_session = existing_live
                    break
                has_ended_session = (
                    db.query(ArrivalSession.id)
                    .filter(
                        ArrivalSession.booking_id == b.id,
                        ArrivalSession.status.in_(["closed", "expired"]),
                    )
                    .first()
                    is not None
                )
                if has_ended_session:
                    continue
                in_window_booking = b
                in_window_session = ensure_session_for_booking(db, b)
                break
    elif in_window_session:
        in_window_booking = _arrival_booking(db, in_window_session.booking_id)

    result: Dict[str, Any] = {
        "customer_arrived": False,
        "activated_session_id": None,
        "mirrored_session_id": None,
        "mirrored_message_id": None,
        "mirrored_booking_summary": in_window_booking.summary if in_window_booking else None,
        "arrival_notification_key": "",
    }

    if clear_phrase:
        if in_window_session is not None:
            arrival_record_fn(db, thread, customer_message_id, "clear-phrase")
            was_already_active = in_window_session.status == "active"
            if not was_already_active:
                in_window_session.status = "active"
                in_window_session.activated_at = now
                one_hour_cap = now + timedelta(hours=1)
                capped_expires_at = (
                    min(in_window_session.expires_at, one_hour_cap)
                    if in_window_session.expires_at
                    else one_hour_cap
                )
                in_window_session.acknowledged_at = None
                in_window_session.followup_alert_at = None
                in_window_session.followup_reason = None
                in_window_session.followup_alert_active = False
                in_window_session.last_alert_at = now
                in_room = find_in_room_arrival_session(db, exclude_session_id=in_window_session.id, now_utc=now)
                if in_room is not None:
                    _, room_end, _ = in_room
                    in_window_session.expires_at = max(capped_expires_at, room_end + timedelta(minutes=30))
                    in_window_session.deferred_loud_alert_at = room_end
                    in_window_session.deferred_wait_msg_due_at = (
                        now + timedelta(seconds=random.randint(60, 90))
                        if not is_simulation
                        else None
                    )
                    in_window_session.deferred_ai_reply_due_at = None
                    in_window_session.provider_manual_reply_at = None
                    in_window_session.next_alert_at = None
                    in_window_session.alert_count = 1
                else:
                    in_window_session.expires_at = capped_expires_at
                    in_window_session.deferred_loud_alert_at = None
                    in_window_session.deferred_wait_msg_due_at = None
                    in_window_session.deferred_ai_reply_due_at = None
                    in_window_session.provider_manual_reply_at = None
                    in_window_session.next_alert_at = now + timedelta(seconds=ARRIVAL_ALERT_INTERVAL_SECONDS)
                    in_window_session.alert_count = (in_window_session.alert_count or 0) + 1
                _record_arrival_link_thread_event(db, in_window_session, now)
                db.add(ArrivalChatMessage(
                    id=str(uuid.uuid4()),
                    session_id=in_window_session.id,
                    sender="system",
                    text="Customer has arrived via SMS.",
                    created_at=now,
                ))
            else:
                if in_window_session.acknowledged_at is not None:
                    in_window_session.acknowledged_at = None
                    in_window_session.followup_alert_at = None
                    in_window_session.followup_reason = None
                    in_window_session.followup_alert_active = False
                    if (
                        in_window_session.deferred_loud_alert_at is not None
                        and in_window_session.deferred_loud_alert_at > now
                    ):
                        in_window_session.next_alert_at = None
                    else:
                        in_window_session.next_alert_at = now + timedelta(seconds=ARRIVAL_ALERT_INTERVAL_SECONDS)
                if (
                    not is_simulation
                    and in_window_session.deferred_loud_alert_at is not None
                    and in_window_session.deferred_loud_alert_at > now
                    and in_window_session.provider_manual_reply_at is None
                    and thread.state != "taken-over"
                ):
                    in_window_session.deferred_ai_reply_due_at = now + timedelta(seconds=random.randint(30, 45))

            chat_msg = ArrivalChatMessage(
                id=str(uuid.uuid4()),
                session_id=in_window_session.id,
                sender="client",
                text=redact_phone_numbers(text),
                created_at=now,
            )
            db.add(chat_msg)
            in_window_session.last_activity_at = now
            result["customer_arrived"] = True
            result["activated_session_id"] = in_window_session.id
            result["mirrored_session_id"] = in_window_session.id
            result["mirrored_message_id"] = chat_msg.id
            result["arrival_notification_key"] = in_window_session.id
            return result

        if not candidate_bookings:
            recorded = arrival_record_fn(db, thread, customer_message_id, "clear-phrase")
            result["customer_arrived"] = True
            if recorded:
                result["arrival_notification_key"] = customer_message_id
            return result

        # Customer has scheduled booking(s), all outside the arrival window -> do not false-trigger arrival
        return result

    if (
        in_window_session is not None
        and in_window_session.status == "active"
        and in_window_session.expires_at > now
        and text
    ):
        chat_msg = ArrivalChatMessage(
            id=str(uuid.uuid4()),
            session_id=in_window_session.id,
            sender="client",
            text=redact_phone_numbers(text),
            created_at=now,
        )
        db.add(chat_msg)
        if (
            not is_simulation
            and in_window_session.deferred_loud_alert_at is not None
            and in_window_session.deferred_loud_alert_at > now
            and in_window_session.provider_manual_reply_at is None
            and thread.state != "taken-over"
        ):
            in_window_session.deferred_ai_reply_due_at = now + timedelta(seconds=random.randint(30, 45))
        in_window_session.last_activity_at = now
        result["mirrored_session_id"] = in_window_session.id
        result["mirrored_message_id"] = chat_msg.id
        result["customer_arrived"] = True

    return result


def normalize_simulator_customer_phone(phone: str) -> str:
    """Apply the SMS transport's phone rules and return the app's canonical form."""
    normalized = mobilemessage_service.normalize_sms_destination(phone)
    if not normalized:
        raise HTTPException(
            status_code=422,
            detail="Customer phone must be a valid Australian mobile or E.164 phone number.",
        )
    return f"+{normalized}"


__all__ = [
    "to_hobart_naive",
    "hobart_naive_to_utc_naive",
    "format_hobart_iso",
    "_hash_arrival_token",
    "_arrival_booking",
    "_resolve_booking_show_duration",
    "_arrival_messages",
    "session_ids_with_client_messages",
    "_arrival_payload",
    "_arrival_public_link",
    "_arrival_call_link",
    "_base62_encode",
    "_derive_arrival_short_code",
    "_new_arrival_short_code",
    "ensure_arrival_invite_token",
    "is_session_superseded",
    "sanitized_client_booking_view",
    "compute_arrival_window_info",
    "_arrival_thread_for_invite",
    "_issue_arrival_invite",
    "_prepare_active_arrival_session",
    "_bind_legacy_arrival_session",
    "_record_arrival_link_thread_event",
    "_require_arrival_client",
    "emit_arrival_alarm_event",
    "emit_arrival_silence_event",
    "emit_booking_end_silence_event",
    "emit_arrival_message_burst_event",
    "ensure_session_for_booking",
    "expire_arrival_sessions_if_due",
    "handle_inbound_sms_arrival_tunnel",
    "expire_stale_arrival_calls",
    "serialize_arrival_call",
    "get_active_arrival_call",
    "close_open_calls_for_session",
    "close_arrival_sessions_for_booking",
    "is_clear_customer_arrival",
    "customer_arrival_has_been_recorded",
    "record_customer_arrival_event",
    "process_due_arrival_alerts",
    "arrival_alert_worker",
    "send_arrival_push_notifications",
    "send_arrival_clear_notifications",
    "find_in_room_arrival_session",
    "format_approximate_wait_phrase",
    "build_busy_wait_message",
    "send_deferred_arrival_wait_sms",
    "normalize_simulator_customer_phone",
    "ARRIVAL_INTERROGATIVE_LEAD_RE",
    "ARRIVAL_NEGATIVE_PATTERNS",
    "ARRIVAL_POSITIVE_PATTERNS",
    "ARRIVAL_ALERT_INTERVAL_SECONDS",
    "ARRIVAL_ALERT_LEASE_SECONDS",
    "ARRIVAL_AUTO_REPLY_BLOCK_WINDOW",
    "CLIENT_ONLINE_THRESHOLD_SECONDS",
    "_ensure_persistent_vapid_keypair",
    "_vapid_private_key",
    "_vapid_public_key",
    "_push_configured",
    "WEB_PUSH_AVAILABLE",
    "webpush",
]
