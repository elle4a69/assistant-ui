"""Customer arrival, self-service booking management, SMS tunnel, and WebRTC signaling routes."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import json
import os
import random
from typing import Any, Dict, List, Optional
from urllib.parse import quote_plus
import uuid
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, Body, Depends, File, HTTPException, Path, Request, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session

try:
    from backend.core.config import AUTH_COOKIE_NAME, BOOKING_REMINDER_LOCK, DAY_NAMES
    from backend.core.database import get_db
    from backend.core.clients import (
        calendar_service,
        canonical_phone_number,
        get_line_profile,
        mobilemessage_service,
    )
    from backend.core.state import (
        CALENDAR_MUTATION_LOCK,
        OUTBOUND_SMS_SEND_LOCK,
        WEBRTC_SIGNAL_LOCK,
    )
    from backend.core.utils import _dyn, format_dt
    from backend.models.domain import (
        ArrivalCallSession,
        ArrivalChatMessage,
        ArrivalSession,
        CalendarEvent,
        Message,
        Thread,
        ThreadEvent,
    )
    from backend.schemas.domain import (
        ArrivalActivateInput,
        ArrivalInviteInput,
        ArrivalMessageInput,
        ArrivalRescheduleInput,
        ArrivalTokenInput,
        ProviderArrivalMessageInput,
        WebRtcIceInput,
        WebRtcSignalAnswerInput,
        WebRtcSignalOfferInput,
    )
    from backend.services.arrival_service import (
        _arrival_booking,
        _arrival_call_link,
        _arrival_messages,
        _arrival_payload,
        _arrival_public_link,
        _bind_legacy_arrival_session,
        _hash_arrival_token,
        _issue_arrival_invite,
        _parse_summary_parts,
        _prepare_active_arrival_session,
        _record_arrival_link_thread_event,
        _require_arrival_client,
        _resolve_booking_show_duration,
        build_busy_wait_message,
        close_open_calls_for_session,
        compute_arrival_window_info,
        emit_arrival_alarm_event,
        emit_arrival_message_burst_event,
        emit_arrival_silence_event,
        emit_booking_end_silence_event,
        ensure_arrival_invite_token,
        ensure_session_for_booking,
        expire_arrival_sessions_if_due,
        expire_stale_arrival_calls,
        find_in_room_arrival_session,
        format_hobart_iso,
        get_active_arrival_call,
        hobart_naive_to_utc_naive,
        is_session_superseded,
        sanitized_client_booking_view,
        send_arrival_clear_notifications,
        send_arrival_push_notifications,
        send_deferred_arrival_wait_sms,
        serialize_arrival_call,
        session_ids_with_client_messages,
    )
    from backend.services.booking_service import (
        _booking_reminder_parts,
        _read_sent_booking_reminders,
        _write_sent_booking_reminders,
        booking_availability_error,
        booking_notification_snapshot,
        has_overlapping_other_booking,
        get_max_booking_days_ahead,
        load_availability_config,
        load_working_hours,
        normalize_min_booking_notice_minutes,
        parse_business_datetime,
        queue_booking_notification,
        subtract_busy_interval,
    )
    from backend.services.user_service import (
        build_webrtc_ice_servers,
        compute_frontend_build_id,
        get_active_voice_guard_state,
        load_user_app_config,
        publish_user_event,
        redact_phone_numbers,
        save_arrival_quick_replies,
    )
    from backend.services.sms_service import find_thread_by_phone
    from backend.services.media_asset_service import (
        MAX_IMAGE_ASSET_BYTES,
        ImageTooLargeError,
        UnsupportedImageError,
        delete_quick_reply_image,
        get_arrival_chat_image_state,
        get_parking_image_state,
        get_quick_reply_image_state,
        read_quick_reply_image_bytes,
        save_arrival_chat_image,
        save_quick_reply_image,
    )
except ImportError:
    from core.config import AUTH_COOKIE_NAME, BOOKING_REMINDER_LOCK, DAY_NAMES
    from core.database import get_db
    from core.clients import (
        calendar_service,
        canonical_phone_number,
        get_line_profile,
        mobilemessage_service,
    )
    from core.state import (
        CALENDAR_MUTATION_LOCK,
        OUTBOUND_SMS_SEND_LOCK,
        WEBRTC_SIGNAL_LOCK,
    )
    from core.utils import _dyn, format_dt
    from models.domain import (
        ArrivalCallSession,
        ArrivalChatMessage,
        ArrivalSession,
        CalendarEvent,
        Message,
        Thread,
        ThreadEvent,
    )
    from schemas.domain import (
        ArrivalActivateInput,
        ArrivalInviteInput,
        ArrivalMessageInput,
        ArrivalRescheduleInput,
        ArrivalTokenInput,
        ProviderArrivalMessageInput,
        WebRtcIceInput,
        WebRtcSignalAnswerInput,
        WebRtcSignalOfferInput,
    )
    from services.arrival_service import (
        _arrival_booking,
        _arrival_call_link,
        _arrival_messages,
        _arrival_payload,
        _arrival_public_link,
        _bind_legacy_arrival_session,
        _hash_arrival_token,
        _issue_arrival_invite,
        _parse_summary_parts,
        _prepare_active_arrival_session,
        _record_arrival_link_thread_event,
        _require_arrival_client,
        _resolve_booking_show_duration,
        build_busy_wait_message,
        close_open_calls_for_session,
        compute_arrival_window_info,
        emit_arrival_alarm_event,
        emit_arrival_message_burst_event,
        emit_arrival_silence_event,
        emit_booking_end_silence_event,
        ensure_arrival_invite_token,
        ensure_session_for_booking,
        expire_arrival_sessions_if_due,
        expire_stale_arrival_calls,
        find_in_room_arrival_session,
        format_hobart_iso,
        get_active_arrival_call,
        hobart_naive_to_utc_naive,
        is_session_superseded,
        sanitized_client_booking_view,
        send_arrival_clear_notifications,
        send_arrival_push_notifications,
        send_deferred_arrival_wait_sms,
        serialize_arrival_call,
        session_ids_with_client_messages,
    )
    from services.booking_service import (
        _booking_reminder_parts,
        _read_sent_booking_reminders,
        _write_sent_booking_reminders,
        booking_availability_error,
        booking_notification_snapshot,
        has_overlapping_other_booking,
        get_max_booking_days_ahead,
        load_availability_config,
        load_working_hours,
        normalize_min_booking_notice_minutes,
        parse_business_datetime,
        queue_booking_notification,
        subtract_busy_interval,
    )
    from services.user_service import (
        build_webrtc_ice_servers,
        compute_frontend_build_id,
        get_active_voice_guard_state,
        load_user_app_config,
        publish_user_event,
        redact_phone_numbers,
        save_arrival_quick_replies,
    )
    from services.sms_service import find_thread_by_phone
    from services.media_asset_service import (
        MAX_IMAGE_ASSET_BYTES,
        ImageTooLargeError,
        UnsupportedImageError,
        delete_quick_reply_image,
        get_arrival_chat_image_state,
        get_parking_image_state,
        get_quick_reply_image_state,
        read_quick_reply_image_bytes,
        save_arrival_chat_image,
        save_quick_reply_image,
    )

router = APIRouter()


def _viewer_role_from_request(request: Optional[Request]) -> str:
    role = getattr(getattr(request, "state", None), "auth_role", None)
    return "user" if role == "user" else "admin"


def _find_session_by_token(db: Session, token: str) -> Optional[ArrivalSession]:
    token_hash = _hash_arrival_token(token)
    return (
        db.query(ArrivalSession)
        .filter(
            or_(
                ArrivalSession.invite_token_hash == token_hash,
                ArrivalSession.client_token_hash == token_hash,
            )
        )
        .first()
    )


def _clear_booking_reminder_marker(booking_id: str) -> None:
    reminder_lock = _dyn("BOOKING_REMINDER_LOCK", BOOKING_REMINDER_LOCK)
    with reminder_lock:
        sent = _read_sent_booking_reminders()
        if booking_id in sent:
            sent.discard(booking_id)
            _write_sent_booking_reminders(sent)


def _resolve_session_customer_phone(db: Session, session: ArrivalSession) -> Optional[str]:
    if session.thread_id:
        thread = db.query(Thread).filter(Thread.id == session.thread_id).first()
        if thread and thread.customer_phone:
            return thread.customer_phone
    booking = _arrival_booking(db, session.booking_id)
    if booking and booking.customer_phone:
        return booking.customer_phone
    return None


def _resolve_session_thread(
    db: Session,
    session: ArrivalSession,
    customer_phone: Optional[str],
    account_key: str,
) -> Optional[Thread]:
    if session.thread_id:
        thread = db.query(Thread).filter(Thread.id == session.thread_id).first()
        if thread:
            return thread
    if customer_phone:
        find_thread_fn = _dyn("find_thread_by_phone", find_thread_by_phone)
        if callable(find_thread_fn):
            return find_thread_fn(db, customer_phone, account_key)
    return None


@router.post("/api/arrival/admin/bookings/{booking_id}/invite")
def create_arrival_invite(
    booking_id: str,
    payload: ArrivalInviteInput,
    request: Request,
    db: Session = Depends(get_db),
):
    """Issue one account-bound invitation and revoke older links for the booking."""
    booking = _arrival_booking(db, booking_id)
    sms_account_key = payload.smsAccountKey
    thread_id = payload.threadId

    if booking and booking.sms_account_key:
        if sms_account_key and sms_account_key != booking.sms_account_key:
            raise HTTPException(status_code=422, detail="This booking belongs to another SMS line.")
        sms_account_key = booking.sms_account_key
    if booking and booking.thread_id:
        if thread_id and thread_id != booking.thread_id:
            raise HTTPException(status_code=422, detail="This booking belongs to another SMS conversation.")
        thread_id = booking.thread_id

    if thread_id:
        selected_thread = db.query(Thread).filter(Thread.id == thread_id).first()
        if not selected_thread:
            if booking and booking.thread_id == thread_id:
                booking.thread_id = None
                thread_id = None
            else:
                raise HTTPException(status_code=422, detail="The selected SMS conversation no longer exists.")
    if thread_id:
        selected_thread = db.query(Thread).filter(Thread.id == thread_id).one()
        if sms_account_key and selected_thread.sms_account_key != sms_account_key:
            raise HTTPException(status_code=422, detail="The selected conversation belongs to another SMS line.")
        sms_account_key = selected_thread.sms_account_key

    if not sms_account_key:
        canonical_phone = canonical_phone_number(payload.customerPhone or "")
        matching_accounts = {
            thread.sms_account_key
            for thread in db.query(Thread).all()
            if canonical_phone
            and canonical_phone_number(thread.customer_phone) == canonical_phone
        }
        if len(matching_accounts) == 1:
            sms_account_key = next(iter(matching_accounts))
        else:
            raise HTTPException(
                status_code=422,
                detail="Select the SMS conversation before creating this arrival link.",
            )

    try:
        session, invite_token = _issue_arrival_invite(
            db,
            booking_id=booking_id,
            summary=payload.summary,
            customer_phone=payload.customerPhone,
            sms_account_key=sms_account_key,
            thread_id=thread_id,
            start_time=payload.startTime,
            end_time=payload.endTime,
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    db.commit()
    link = _arrival_public_link(invite_token, str(request.base_url))
    return {"session": _arrival_payload(db, session, viewer_role="admin"), "link": link}


@router.post("/api/arrival/admin/sessions/for-booking/{booking_id}")
def get_or_create_booking_arrival_session(
    booking_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    """Idempotently fetch or initialize an ArrivalSession without revoking existing SMS links."""
    viewer = _viewer_role_from_request(request)
    booking = _arrival_booking(db, booking_id)
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found.")
    if str(getattr(booking, "status", "") or "").casefold() in {"cancelled", "canceled"}:
        raise HTTPException(status_code=409, detail="Cancelled bookings cannot open an arrival session.")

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
        return {"session": _arrival_payload(db, existing, viewer_role=viewer), "created": False}

    session = ensure_session_for_booking(db, booking)
    db.commit()
    db.refresh(session)
    return {"session": _arrival_payload(db, session, viewer_role=viewer), "created": True}


@router.post("/api/arrival/activate")
def activate_arrival(
    payload: ArrivalActivateInput,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """Record arrival once inside the arrival window while allowing reopening."""
    now = datetime.utcnow()
    candidate = _find_session_by_token(db, payload.inviteToken)
    if not candidate or candidate.expires_at <= now or is_session_superseded(db, candidate):
        raise HTTPException(status_code=410, detail="This arrival link has expired or is no longer valid.")

    booking = _arrival_booking(db, candidate.booking_id)
    win = compute_arrival_window_info(booking, candidate, now_utc=now)

    if candidate.status == "active" and candidate.activated_at:
        if not _prepare_active_arrival_session(db, candidate, now):
            db.rollback()
            raise HTTPException(
                status_code=409,
                detail="This older arrival link is not safely tied to an SMS conversation. Please issue a new link.",
            )
        candidate.client_last_seen_at = now
        db.commit()
        return {
            "alreadyActivated": True,
            "clientToken": payload.inviteToken,
            "session": _arrival_payload(db, candidate, viewer_role="client"),
        }

    if candidate.status != "invited" or win["windowState"] == "closed":
        raise HTTPException(status_code=410, detail="This arrival link is closed or no longer valid.")
    if win["windowState"] == "expired":
        raise HTTPException(status_code=410, detail="The check-in window for this appointment has passed.")
    if win["windowState"] == "too_early":
        before_min = int(win.get("beforeMinutes", 30))
        raise HTTPException(
            status_code=400,
            detail=f"Check-in is not open yet. Earliest check-in is {before_min} minutes before your booking time.",
        )

    if not _bind_legacy_arrival_session(db, candidate):
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="This older arrival link is not safely tied to an SMS conversation. Please issue a new link.",
        )

    token_hash = _hash_arrival_token(payload.inviteToken)
    one_hour_cap = now + timedelta(hours=1)
    capped_expires_at = (
        min(candidate.expires_at, one_hour_cap)
        if candidate.expires_at
        else one_hour_cap
    )
    in_room = find_in_room_arrival_session(db, exclude_session_id=candidate.id, now_utc=now)
    if in_room is not None:
        _, room_end, _ = in_room
        deferred_loud_alert_at = room_end
        deferred_wait_msg_due_at = now + timedelta(seconds=random.randint(60, 90))
        next_alert_at = None
        capped_expires_at = max(capped_expires_at, room_end + timedelta(minutes=30))
    else:
        deferred_loud_alert_at = None
        deferred_wait_msg_due_at = None
        next_alert_at = now + timedelta(seconds=60)

    updated = db.query(ArrivalSession).filter(
        ArrivalSession.id == candidate.id,
        ArrivalSession.status == "invited",
        ArrivalSession.activated_at.is_(None),
    ).update({
        ArrivalSession.status: "active",
        ArrivalSession.activated_at: now,
        ArrivalSession.expires_at: capped_expires_at,
        ArrivalSession.last_activity_at: now,
        ArrivalSession.client_last_seen_at: now,
        ArrivalSession.client_token_hash: candidate.client_token_hash or token_hash,
        ArrivalSession.acknowledged_at: None,
        ArrivalSession.last_alert_at: now,
        ArrivalSession.next_alert_at: next_alert_at,
        ArrivalSession.deferred_loud_alert_at: deferred_loud_alert_at,
        ArrivalSession.deferred_wait_msg_due_at: deferred_wait_msg_due_at,
        ArrivalSession.deferred_ai_reply_due_at: None,
        ArrivalSession.provider_manual_reply_at: None,
        ArrivalSession.followup_alert_at: None,
        ArrivalSession.followup_reason: None,
        ArrivalSession.followup_alert_active: False,
        ArrivalSession.alert_count: 1,
    }, synchronize_session=False)
    if updated != 1:
        db.rollback()
        current = db.query(ArrivalSession).filter(ArrivalSession.id == candidate.id).first()
        if current and current.status == "active" and current.activated_at and current.expires_at > now:
            return {
                "alreadyActivated": True,
                "clientToken": payload.inviteToken,
                "session": _arrival_payload(db, current, viewer_role="client"),
            }
        raise HTTPException(status_code=410, detail="This arrival link is closed or no longer valid.")

    session = db.query(ArrivalSession).filter(ArrivalSession.id == candidate.id).one()
    _record_arrival_link_thread_event(db, session, now)
    resolve_wf_fn = _dyn("resolve_case_on_arrival", None)
    if resolve_wf_fn is None:
        try:
            from backend.services.appointment_workflow_service import resolve_case_on_arrival as resolve_wf_fn
        except ImportError:
            from services.appointment_workflow_service import resolve_case_on_arrival as resolve_wf_fn
    if callable(resolve_wf_fn):
        resolve_wf_fn(db, booking_id=session.booking_id, thread_id=session.thread_id, actor="client")
    db.add(ArrivalChatMessage(
        id=str(uuid.uuid4()),
        session_id=candidate.id,
        sender="system",
        text="Customer has arrived.",
        created_at=now,
    ))
    db.commit()
    session = db.query(ArrivalSession).filter(ArrivalSession.id == candidate.id).one()
    background_tasks.add_task(send_arrival_push_notifications, session.id)
    return {
        "alreadyActivated": False,
        "clientToken": payload.inviteToken,
        "session": _arrival_payload(db, session, viewer_role="client"),
    }


def _build_client_status_payload(
    db: Session,
    session: ArrivalSession,
    invite_token: str,
    now_utc: datetime,
) -> Dict[str, Any]:
    cfg = load_user_app_config()
    booking = _arrival_booking(db, session.booking_id)
    win = compute_arrival_window_info(booking, session, now_utc=now_utc, cfg=cfg)
    is_active = session.status == "active" and session.expires_at > now_utc and win["windowState"] != "closed"
    expose_session = is_active or win["windowState"] == "open"
    active_call = get_active_arrival_call(db, session.id) if expose_session else None
    reschedule_count = int(getattr(booking, "reschedule_count", 0) or 0) if booking else 0
    arrival_address = (cfg.get("arrivalAddress") or "").strip()
    arrival_parking = cfg.get("arrivalParkingInstructions") or ""
    explicit_maps_url = (cfg.get("arrivalGoogleMapsUrl") or "").strip()
    arrival_maps_url = (
        explicit_maps_url
        if explicit_maps_url
        else (f"https://www.google.com/maps/search/?api=1&query={quote_plus(arrival_address)}" if arrival_address else "")
    )
    arrival_welcome = cfg.get("arrivalWelcomeMessage") or ""
    return {
        "active": is_active,
        "windowState": win["windowState"],
        "windowOpensAt": win["windowOpensAt"],
        "windowClosesAt": win["windowClosesAt"],
        "arrivalWindowBeforeMinutes": win["beforeMinutes"],
        "arrivalWindowAfterMinutes": win["afterMinutes"],
        "canCheckIn": win["canCheckIn"],
        "canModifyBooking": win["canModifyBooking"],
        "canMessage": win["canMessage"],
        "canVoiceCall": win["canVoiceCall"],
        "arrivalChatEnabled": win["arrivalChatEnabled"],
        "allowCallBeforeCheckin": False,
        "requireCheckinForChatAndCall": True,
        "rescheduleCount": reschedule_count,
        "alreadyRescheduled": bool(reschedule_count >= 1),
        "arrivalAddress": arrival_address,
        "arrivalParkingInstructions": arrival_parking,
        "arrivalGoogleMapsUrl": arrival_maps_url,
        "arrivalWelcomeMessage": arrival_welcome,
        "parkingImageUrl": get_parking_image_state()["url"],
        "webrtcIceServers": build_webrtc_ice_servers(cfg) if win["canVoiceCall"] else [],
        "webrtcForceRelay": bool(cfg.get("webrtcForceRelay", False)),
        "sessionId": session.id if expose_session else None,
        "clientToken": invite_token if expose_session else None,
        "booking": sanitized_client_booking_view(booking, fallback_account_key=session.sms_account_key),
        "session": _arrival_payload(db, session, viewer_role="client") if expose_session else None,
        "activeCall": serialize_arrival_call(active_call) if active_call else None,
    }


@router.post("/api/arrival/status")
def get_arrival_invite_status(payload: ArrivalActivateInput, db: Session = Depends(get_db)):
    """Return 200 OK booking & arrival window state for any valid non-superseded token."""
    now = datetime.utcnow()
    session = _find_session_by_token(db, payload.inviteToken)
    if not session or is_session_superseded(db, session):
        raise HTTPException(status_code=410, detail="This arrival link has expired or is no longer valid.")

    if expire_arrival_sessions_if_due(db, now, session_ids=[session.id]):
        db.refresh(session)

    session.client_last_seen_at = now
    if session.status == "active" and session.expires_at > now:
        if not _prepare_active_arrival_session(db, session, now):
            db.rollback()
            raise HTTPException(status_code=409, detail="Please request a new arrival link.")
    db.commit()
    return _build_client_status_payload(db, session, payload.inviteToken, now)


@router.post("/api/arrival/slots")
def get_arrival_reschedule_slots(payload: ArrivalTokenInput, db: Session = Depends(get_db)):
    """Return live available slots for rescheduling, subtracting the customer's current booking interval."""
    now_utc = datetime.utcnow()
    session = _find_session_by_token(db, payload.inviteToken)
    if not session or is_session_superseded(db, session):
        raise HTTPException(status_code=410, detail="This arrival link is no longer valid.")
    booking = _arrival_booking(db, session.booking_id)
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found.")
    if (booking.reschedule_count or 0) >= 1:
        raise HTTPException(
            status_code=409,
            detail="You have already changed this booking once. Please contact us if you need further assistance.",
        )

    win = compute_arrival_window_info(booking, session, now_utc=now_utc)
    if not win["canModifyBooking"]:
        raise HTTPException(status_code=409, detail="This booking can no longer be changed online.")

    duration = max(15, int((booking.end_time - booking.start_time).total_seconds() // 60))
    old_buffer = max(0, int(getattr(booking, "buffer_minutes", 0) or 0))
    account_key = session.sms_account_key or booking.sms_account_key or "primary"
    tz_hobart = ZoneInfo("Australia/Hobart")

    avail_loader = _dyn("load_availability_config", load_availability_config)
    avail_config = avail_loader() if callable(avail_loader) else {}
    max_days_ahead = _dyn("get_max_booking_days_ahead", get_max_booking_days_ahead)()
    min_notice = normalize_min_booking_notice_minutes(
        avail_config.get("minBookingNoticeMinutes")
    )
    weekly_hours = avail_config.get("weeklyHours") or []
    wh_by_day = {
        entry["day"]: entry for entry in weekly_hours
        if isinstance(entry, dict) and entry.get("day")
    }
    for entry in _dyn("load_working_hours", load_working_hours)():
        if isinstance(entry, dict) and entry.get("day"):
            d = entry["day"]
            if d not in wh_by_day:
                wh_by_day[d] = entry
            elif "slots" not in wh_by_day[d] and "slots" in entry:
                wh_by_day[d]["slots"] = entry["slots"]

    now_local = datetime.now(tz_hobart)
    earliest = now_local + timedelta(minutes=min_notice)
    if earliest.second or earliest.microsecond:
        earliest = earliest.replace(second=0, microsecond=0) + timedelta(minutes=1)
    minutes = 15 * ((earliest.minute + 14) // 15)
    cursor = earliest.replace(minute=0, second=0, microsecond=0) + timedelta(minutes=minutes)
    limit_dt = cursor + timedelta(days=max_days_ahead)

    cs = _dyn("calendar_service", calendar_service)
    try:
        if hasattr(cs, "get_busy_slots_for_account"):
            busy_slots = cs.get_busy_slots_for_account(
                cursor, limit_dt + timedelta(minutes=old_buffer), account_key, require_authoritative=True
            )
        else:
            busy_slots = cs.get_busy_slots(cursor, limit_dt + timedelta(minutes=old_buffer))
    except OSError as exc:
        raise HTTPException(status_code=502, detail="Live calendar availability could not be verified.") from exc

    old_start_aware = booking.start_time.replace(tzinfo=tz_hobart)
    old_end_aware = booking.end_time.replace(tzinfo=tz_hobart)
    old_effective_end = old_end_aware + timedelta(minutes=old_buffer)
    if not has_overlapping_other_booking(booking.id, old_start_aware, old_effective_end, db=db):
        busy_slots = subtract_busy_interval(busy_slots, old_start_aware, old_effective_end)

    free_slots: List[Dict[str, str]] = []
    dt = cursor
    while dt < limit_dt and len(free_slots) < 500:
        day_name = DAY_NAMES[dt.weekday()]
        day_cfg = wh_by_day.get(day_name)
        if not day_cfg or not day_cfg.get("enabled", True):
            dt += timedelta(minutes=15)
            continue

        slot_start = dt
        slot_end = dt + timedelta(minutes=duration)
        if slot_start.date() != slot_end.date() or slot_start == old_start_aware:
            dt += timedelta(minutes=15)
            continue

        slot_available = True
        if day_cfg.get("slots") is not None:
            slots_set = set(day_cfg.get("slots") or [])
            if not slots_set:
                slot_available = False
            else:
                start_min = slot_start.hour * 60 + slot_start.minute
                end_min = slot_end.hour * 60 + slot_end.minute
                for k in range(start_min // 30, ((end_min - 1) // 30) + 1):
                    chunk_m = k * 30
                    if f"{chunk_m // 60:02d}:{chunk_m % 60:02d}" not in slots_set:
                        slot_available = False
                        break
        else:
            try:
                open_h, open_m = map(int, str(day_cfg.get("open", "09:00")).split(":"))
                close_h, close_m = map(int, str(day_cfg.get("close", "17:00")).split(":"))
                if (slot_start.hour * 60 + slot_start.minute) < (open_h * 60 + open_m) or (
                    slot_end.hour * 60 + slot_end.minute
                ) > (close_h * 60 + close_m):
                    slot_available = False
            except Exception:
                slot_available = False

        if slot_available and not any(
            slot_start < b["end"] and (slot_end + timedelta(minutes=old_buffer)) > b["start"]
            for b in busy_slots
        ):
            free_slots.append({
                "startTime": slot_start.isoformat(),
                "endTime": slot_end.isoformat(),
            })
        dt += timedelta(minutes=15)

    return {
        "durationMinutes": duration,
        "slots": free_slots,
    }


@router.post("/api/arrival/reschedule")
def reschedule_arrival_booking(
    payload: ArrivalRescheduleInput,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """Self-service reschedule under CALENDAR_MUTATION_LOCK with fail-closed Google Calendar sync."""
    cal_lock = _dyn("CALENDAR_MUTATION_LOCK", CALENDAR_MUTATION_LOCK)
    with cal_lock:
        now_utc = datetime.utcnow()
        session = _find_session_by_token(db, payload.inviteToken)
        if not session or is_session_superseded(db, session):
            raise HTTPException(status_code=410, detail="This arrival link is no longer valid.")
        booking = _arrival_booking(db, session.booking_id)
        if not booking:
            raise HTTPException(status_code=404, detail="Booking not found.")
        if (booking.reschedule_count or 0) >= 1:
            raise HTTPException(
                status_code=409,
                detail="You have already changed this booking once. Please contact us if you need further assistance.",
            )

        win = compute_arrival_window_info(booking, session, now_utc=now_utc)
        if not win["canModifyBooking"]:
            raise HTTPException(status_code=409, detail="This booking can no longer be rescheduled online.")

        try:
            new_start = parse_business_datetime(payload.startTime)
        except Exception as exc:
            raise HTTPException(status_code=422, detail="Invalid appointment start time.") from exc

        tz_hobart = ZoneInfo("Australia/Hobart")
        duration = max(15, int((booking.end_time - booking.start_time).total_seconds() // 60))
        old_buffer = max(0, int(getattr(booking, "buffer_minutes", 0) or 0))
        new_end = new_start + timedelta(minutes=duration)
        old_start_aware = booking.start_time.replace(tzinfo=tz_hobart)
        old_end_aware = booking.end_time.replace(tzinfo=tz_hobart)
        old_effective_end = old_end_aware + timedelta(minutes=old_buffer)
        account_key = session.sms_account_key or booking.sms_account_key or "primary"

        cs = _dyn("calendar_service", calendar_service)
        if hasattr(cs, "_cache"):
            cs._cache.clear()

        avail_fn = _dyn("booking_availability_error", booking_availability_error)
        avail_err = avail_fn(
            new_start,
            duration,
            account_key,
            buffer_minutes=old_buffer,
            exclude_booking_id=booking.id,
            exclude_interval=(old_start_aware, old_effective_end),
            db=db,
        )
        if avail_err:
            if avail_err.startswith("Live calendar availability could not be verified"):
                raise HTTPException(status_code=502, detail=avail_err)
            raise HTTPException(status_code=409, detail=avail_err)

        if getattr(cs, "service", None):
            try:
                patch_body = {
                    "start": {"dateTime": new_start.isoformat()},
                    "end": {"dateTime": new_end.isoformat()},
                }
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
                raise HTTPException(
                    status_code=502,
                    detail="Calendar provider could not reschedule this booking. Please try again.",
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

        booking.start_time = new_start.replace(tzinfo=None)
        booking.end_time = new_end.replace(tzinfo=None)
        booking.status = "scheduled"
        booking.reschedule_count = (booking.reschedule_count or 0) + 1

        new_end_utc = hobart_naive_to_utc_naive(booking.end_time)
        session.status = "invited"
        session.activated_at = None
        session.acknowledged_at = None
        session.last_alert_at = None
        session.next_alert_at = None
        session.deferred_loud_alert_at = None
        session.deferred_wait_msg_due_at = None
        session.deferred_ai_reply_due_at = None
        session.provider_manual_reply_at = None
        session.followup_alert_at = None
        session.followup_reason = None
        session.followup_alert_active = False
        session.booking_end_alarm_at = None
        session.booking_end_alarm_active = False
        session.booking_end_alarm_acked_at = None
        session.booking_end_alarm_count = 0
        had_voice_guard = bool(session.voice_guard_until and session.voice_guard_until > now_utc)
        session.voice_guard_until = None
        session.expires_at = min(
            max(new_end_utc + timedelta(hours=6), now_utc + timedelta(hours=1)),
            now_utc + timedelta(days=30),
        )
        session.last_activity_at = now_utc
        session.client_last_seen_at = now_utc

        closed_call_ids = close_open_calls_for_session(db, session.id, now_utc=now_utc)
        db.add(ArrivalChatMessage(
            id=str(uuid.uuid4()),
            session_id=session.id,
            sender="system",
            text=f"Booking rescheduled to {new_start.strftime('%a %d %b, %I:%M %p')}.",
            created_at=now_utc,
        ))
        db.commit()
        db.refresh(booking)
        db.refresh(session)

    _clear_booking_reminder_marker(booking.id)
    emit_arrival_silence_event(session.id, booking.id)
    emit_booking_end_silence_event(session.id, booking.id)
    if had_voice_guard:
        publish_user_event(
            event_type="config_updated",
            payload=get_active_voice_guard_state(db),
        )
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
                "deepLinkPath": f"/arrivals?session={session.id}",
                "sessionId": session.id,
                "callId": cid,
                "callStatus": "ended",
            },
        )
    publish_user_event(
        event_type="calendar_refresh",
        payload={
            "category": "system",
            "behavior": "none",
            "burstCount": 0,
            "forceMaxAlarmVolume": False,
            "title": "Booking Rescheduled",
            "bodyLines": [],
            "ackEndpoint": None,
            "deepLinkPath": "/bookings",
            "bookingId": booking.id,
        },
    )
    queue_booking_notification(
        background_tasks,
        booking,
        notification_type="booking_updated",
        title="Booking Rescheduled",
        priority=3,
    )

    formatted_time = new_start.astimezone(tz_hobart).strftime("%a %d %b, %I:%M %p")
    arrival_link = _arrival_public_link(payload.inviteToken, str(request.base_url), include_scheme=False)
    sms_text = (
        f"Your appointment has been rescheduled to {formatted_time}. "
        f"View your updated booking & arrival link: {arrival_link}"
    )
    customer_phone = _resolve_session_customer_phone(db, session)
    ms = _dyn("mobilemessage_service", mobilemessage_service)
    failure: Optional[str] = None
    dispatch_result: Optional[Dict[str, Any]] = None
    if customer_phone:
        try:
            with OUTBOUND_SMS_SEND_LOCK:
                dispatch_result = ms.send_sms(
                    customer_phone,
                    sms_text,
                    idempotency_key=f"arrival-reschedule:{session.id}:{new_start.isoformat()}",
                    account_key=account_key,
                )
            failure = ms.delivery_error(dispatch_result)
        except Exception as exc:
            failure = str(exc) or "SMS delivery failed."
    else:
        failure = "Customer SMS destination is unavailable for this booking."

    thread = _resolve_session_thread(db, session, customer_phone, account_key)
    if thread:
        outbound_msg = Message(
            id=str(uuid.uuid4()),
            thread_id=thread.id,
            role="draft" if failure else "agent",
            text=sms_text,
            provider_message_id=f"arrival-reschedule:{session.id}:{new_start.isoformat()}",
            at=now_utc,
        )
        if not failure:
            ms.apply_gateway_dispatch_metadata(outbound_msg, dispatch_result)
        db.add(outbound_msg)
        db.add(ThreadEvent(
            id=str(uuid.uuid4()),
            thread_id=thread.id,
            type="sms-delivery-failed" if failure else "booking-rescheduled",
            agent_id="arrival_reschedule",
            at=now_utc,
            meta=json.dumps({
                "bookingId": booking.id,
                "newStartTime": new_start.isoformat(),
                "error": redact_phone_numbers(failure) if failure else None,
            }),
        ))
        thread.updated_at = now_utc
        db.commit()

    emp_cfg = load_user_app_config()
    client_label, service_name, _ = _parse_summary_parts(booking.summary)
    publish_user_event(
        event_type="booking_rescheduled",
        alert_id=f"reschedule:{booking.id}:{int(now_utc.timestamp())}",
        payload={
            "category": "booking_rescheduled",
            "behavior": "burst",
            "burstCount": int(emp_cfg.get("newBookingChimeCount", 2)),
            "forceMaxAlarmVolume": True,
            "title": "Booking Rescheduled",
            "bodyLines": [
                redact_phone_numbers(f"{client_label} · {service_name}"),
                f"Moved to {formatted_time}",
            ],
            "ackEndpoint": None,
            "deepLinkPath": "/bookings",
            "bookingId": booking.id,
        },
    )

    status_payload = _build_client_status_payload(db, session, payload.inviteToken, now_utc)
    return {
        "status": "rescheduled",
        "smsSent": bool(customer_phone and not failure),
        "smsError": redact_phone_numbers(failure) if failure else None,
        **status_payload,
    }


@router.post("/api/arrival/cancel")
def cancel_arrival_booking(
    payload: ArrivalTokenInput,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """Self-service cancellation under CALENDAR_MUTATION_LOCK with fail-closed Google Calendar sync."""
    cal_lock = _dyn("CALENDAR_MUTATION_LOCK", CALENDAR_MUTATION_LOCK)
    with cal_lock:
        now_utc = datetime.utcnow()
        session = _find_session_by_token(db, payload.inviteToken)
        if not session or is_session_superseded(db, session):
            raise HTTPException(status_code=410, detail="This arrival link is no longer valid.")
        booking = _arrival_booking(db, session.booking_id)
        if not booking:
            raise HTTPException(status_code=404, detail="Booking not found.")

        already_cancelled = str(getattr(booking, "status", "") or "").casefold() in {"cancelled", "canceled"}
        if already_cancelled and session.status == "closed":
            return {
                "status": "cancelled",
                "windowState": "closed",
                "booking": sanitized_client_booking_view(booking),
            }

        win = compute_arrival_window_info(booking, session, now_utc=now_utc)
        if not win["canModifyBooking"]:
            raise HTTPException(status_code=409, detail="This booking can no longer be cancelled online.")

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
                        detail="Calendar provider could not cancel this booking. Please try again.",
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
        session.status = "closed"
        session.closed_at = now_utc
        session.next_alert_at = None
        session.deferred_loud_alert_at = None
        session.deferred_wait_msg_due_at = None
        session.deferred_ai_reply_due_at = None
        session.followup_alert_at = None
        session.followup_reason = None
        session.followup_alert_active = False
        session.booking_end_alarm_at = None
        session.booking_end_alarm_active = False
        had_voice_guard = bool(session.voice_guard_until and session.voice_guard_until > now_utc)
        session.voice_guard_until = None
        session.last_activity_at = now_utc
        session.client_last_seen_at = now_utc
        closed_call_ids = close_open_calls_for_session(db, session.id, now_utc=now_utc)
        snapshot = booking_notification_snapshot(booking)
        db.commit()
        db.refresh(booking)

    _clear_booking_reminder_marker(booking.id)
    emit_arrival_silence_event(session.id, booking.id)
    emit_booking_end_silence_event(session.id, booking.id)
    if had_voice_guard:
        publish_user_event(
            event_type="config_updated",
            payload=get_active_voice_guard_state(db),
        )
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
                "deepLinkPath": f"/arrivals?session={session.id}",
                "sessionId": session.id,
                "callId": cid,
                "callStatus": "ended",
            },
        )
    publish_user_event(
        event_type="calendar_refresh",
        payload={
            "category": "system",
            "behavior": "none",
            "burstCount": 0,
            "forceMaxAlarmVolume": False,
            "title": "Booking Cancelled",
            "bodyLines": [],
            "ackEndpoint": None,
            "deepLinkPath": "/bookings",
            "bookingId": booking.id,
        },
    )
    queue_booking_notification(
        background_tasks,
        snapshot,
        notification_type="booking_cancelled",
        title="Booking Cancelled",
        priority=3,
    )

    tz_hobart = ZoneInfo("Australia/Hobart")
    account_key = session.sms_account_key or booking.sms_account_key or "primary"
    client_label, _, _ = _parse_summary_parts(booking.summary)
    clean_client_name = (client_label or "").strip()
    if clean_client_name.lower() in {"", "client", "anonymous", "booking", "appointment"}:
        clean_client_name = ""
    if booking.start_time is not None:
        formatted_time = booking.start_time.replace(tzinfo=tz_hobart).strftime("%a %d %b, %I:%M %p")
        if clean_client_name:
            sms_text = f"Hi {clean_client_name}, your booking for {formatted_time} has been cancelled as requested."
        else:
            sms_text = f"Your booking for {formatted_time} has been cancelled as requested."
    else:
        if clean_client_name:
            sms_text = f"Hi {clean_client_name}, your booking has been cancelled as requested."
        else:
            sms_text = "Your booking has been cancelled as requested."

    customer_phone = _resolve_session_customer_phone(db, session)
    ms = _dyn("mobilemessage_service", mobilemessage_service)
    failure: Optional[str] = None
    dispatch_result: Optional[Dict[str, Any]] = None
    if customer_phone:
        try:
            with OUTBOUND_SMS_SEND_LOCK:
                dispatch_result = ms.send_sms(
                    customer_phone,
                    sms_text,
                    idempotency_key=f"arrival-cancel:{session.id}",
                    account_key=account_key,
                )
            failure = ms.delivery_error(dispatch_result)
        except Exception as exc:
            failure = str(exc) or "SMS delivery failed."
    else:
        failure = "Customer SMS destination is unavailable for this booking."

    thread = _resolve_session_thread(db, session, customer_phone, account_key)
    if thread:
        outbound_msg = Message(
            id=str(uuid.uuid4()),
            thread_id=thread.id,
            role="draft" if failure else "agent",
            text=sms_text,
            provider_message_id=f"arrival-cancel:{session.id}",
            at=now_utc,
        )
        if not failure:
            ms.apply_gateway_dispatch_metadata(outbound_msg, dispatch_result)
        db.add(outbound_msg)
        db.add(ThreadEvent(
            id=str(uuid.uuid4()),
            thread_id=thread.id,
            type="sms-delivery-failed" if failure else "booking-cancelled",
            agent_id="arrival_cancel",
            at=now_utc,
            meta=json.dumps({
                "bookingId": booking.id,
                "error": redact_phone_numbers(failure) if failure else None,
            }),
        ))
        thread.updated_at = now_utc
        db.commit()

    return {
        "status": "cancelled",
        "windowState": "closed",
        "smsSent": bool(customer_phone and not failure),
        "smsError": redact_phone_numbers(failure) if failure else None,
        "booking": sanitized_client_booking_view(booking),
    }


@router.get("/api/arrival/client/{session_id}")
def get_client_arrival_session(session_id: str, request: Request, db: Session = Depends(get_db)):
    session = _require_arrival_client(request, db, session_id)
    session.client_last_seen_at = datetime.utcnow()
    db.commit()
    return _arrival_payload(db, session, viewer_role="client")


@router.post("/api/arrival/client/{session_id}/messages")
def send_client_arrival_message(
    session_id: str,
    payload: ArrivalMessageInput,
    request: Request,
    db: Session = Depends(get_db),
):
    session = _require_arrival_client(request, db, session_id)
    now = datetime.utcnow()
    booking = _arrival_booking(db, session.booking_id)
    win = compute_arrival_window_info(booking, session, now_utc=now)
    if not win["canMessage"]:
        if not win.get("arrivalChatEnabled", True):
            detail = "Arrival chat is disabled."
        elif session.status == "invited":
            detail = "Chat and calling unlock after check-in."
        else:
            detail = "Arrival chat is only available during the arrival window."
        raise HTTPException(status_code=409, detail=detail)

    message = ArrivalChatMessage(
        id=str(uuid.uuid4()),
        session_id=session.id,
        sender="client",
        text=payload.text,
        created_at=now,
    )
    db.add(message)
    thread = None
    if session.thread_id:
        thread = db.query(Thread).filter(Thread.id == session.thread_id).first()
        if thread:
            db.add(Message(
                id=str(uuid.uuid4()),
                thread_id=thread.id,
                role="customer",
                text=payload.text,
                provider_message_id=f"arrival-web:{message.id}",
                at=now,
            ))
            thread.unread_count = (thread.unread_count or 0) + 1
            thread.updated_at = now

    if (
        session.deferred_loud_alert_at is not None
        and session.deferred_loud_alert_at > now
        and session.provider_manual_reply_at is None
        and (thread is None or thread.state != "taken-over")
    ):
        session.deferred_ai_reply_due_at = now + timedelta(seconds=random.randint(30, 45))

    session.last_activity_at = now
    session.client_last_seen_at = now
    db.commit()

    emit_arrival_message_burst_event(
        session.id,
        booking.summary if booking else "Appointment",
        message.id,
        payload.text,
    )
    return {"message": _arrival_messages(db, session.id, scrub_phones=True)[-1]}


def _publish_config_updated_event() -> Dict[str, Any]:
    cfg = load_user_app_config()
    publish_user_event(
        event_type="config_updated",
        alert_id=None,
        payload={
            "category": "system",
            "behavior": "none",
            "burstCount": 0,
            "forceMaxAlarmVolume": False,
            "title": "App Configuration Updated",
            "bodyLines": [],
            "ackEndpoint": None,
            "deepLinkPath": "/bookings",
            "configVersion": cfg["configVersion"],
            "frontendBuildId": compute_frontend_build_id(),
        },
    )
    return cfg


@router.put("/api/arrival/admin/quick-replies")
def update_arrival_quick_replies(payload: Any = Body(...)):
    """Validate and persist the 6 arrival quick-reply buttons (employee-safe endpoint)."""
    if isinstance(payload, dict):
        if "arrivalQuickReplies" not in payload:
            raise HTTPException(status_code=422, detail="Missing 'arrivalQuickReplies' field.")
        raw_items = payload["arrivalQuickReplies"]
    elif isinstance(payload, list):
        raw_items = payload
    else:
        raise HTTPException(status_code=422, detail="Payload must be a list or an object with 'arrivalQuickReplies'.")

    try:
        saved_items = save_arrival_quick_replies(raw_items)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    _publish_config_updated_event()
    return {"status": "ok", "arrivalQuickReplies": saved_items}


@router.post("/api/arrival/admin/quick-replies/{slot}/image")
async def upload_arrival_quick_reply_image(
    slot: int = Path(..., ge=0, le=5),
    file: UploadFile = File(...),
):
    """Upload or replace the image attached to a quick-reply slot (employee-safe endpoint)."""
    data = await file.read(MAX_IMAGE_ASSET_BYTES + 1)
    await file.close()
    try:
        state = save_quick_reply_image(slot, data)
    except ImageTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except UnsupportedImageError as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(status_code=500, detail="Could not save quick-reply image metadata.") from exc

    cfg = _publish_config_updated_event()
    return {
        "status": "ok",
        "slot": slot,
        "imageUrl": state["url"],
        "arrivalQuickReplies": cfg["arrivalQuickReplies"],
    }


@router.delete("/api/arrival/admin/quick-replies/{slot}/image")
def delete_arrival_quick_reply_image(slot: int = Path(..., ge=0, le=5)):
    """Idempotently delete the image attached to a quick-reply slot (employee-safe endpoint)."""
    delete_quick_reply_image(slot)
    cfg = _publish_config_updated_event()
    return {
        "status": "ok",
        "slot": slot,
        "imageUrl": "",
        "arrivalQuickReplies": cfg["arrivalQuickReplies"],
    }


@router.api_route("/api/public/arrival-quick-reply-image/{slot}", methods=["GET", "HEAD"])
def get_public_arrival_quick_reply_image(slot: int = Path(..., ge=0, le=5)):
    """Serve the image for a quick-reply slot publicly with Cache-Control: no-store."""
    state = get_quick_reply_image_state(slot)
    file_path = state.get("filePath")
    if state.get("hasImage") and file_path:
        return FileResponse(
            file_path,
            media_type=state.get("mediaType"),
            headers={"Cache-Control": "no-store"},
        )
    raise HTTPException(status_code=404, detail="Quick-reply image not found")


@router.api_route("/api/public/arrival-chat-image/{message_id}", methods=["GET", "HEAD"])
def get_public_arrival_chat_image(message_id: str):
    """Serve an immutable arrival chat message image snapshot publicly with Cache-Control: no-store."""
    try:
        state = get_arrival_chat_image_state(message_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Arrival chat image not found") from exc
    file_path = state.get("filePath")
    if state.get("hasImage") and file_path:
        return FileResponse(
            file_path,
            media_type=state.get("mediaType"),
            headers={"Cache-Control": "no-store"},
        )
    raise HTTPException(status_code=404, detail="Arrival chat image not found")


@router.get("/api/arrival/admin/sessions")
def list_arrival_sessions(request: Request, db: Session = Depends(get_db)):
    viewer = _viewer_role_from_request(request)
    now = datetime.utcnow()
    expire_arrival_sessions_if_due(db, now)
    expire_stale_arrival_calls(db)
    cfg = load_user_app_config()
    line_services_cache: Dict[str, List[Dict[str, Any]]] = {}
    sessions = db.query(ArrivalSession).order_by(ArrivalSession.last_activity_at.desc()).limit(100).all()
    if not sessions:
        return []
    booking_ids = [s.booking_id for s in sessions if s.booking_id]
    bookings_by_id: Dict[str, CalendarEvent] = {}
    if booking_ids:
        bookings_by_id = {
            b.id: b
            for b in db.query(CalendarEvent).filter(CalendarEvent.id.in_(booking_ids)).all()
        }
    session_ids = [s.id for s in sessions]
    calls_by_session_id: Dict[str, ArrivalCallSession] = {}
    if session_ids:
        active_calls = (
            db.query(ArrivalCallSession)
            .filter(
                ArrivalCallSession.arrival_session_id.in_(session_ids),
                ArrivalCallSession.status.in_(["ringing", "connected"]),
            )
            .order_by(ArrivalCallSession.created_at.desc())
            .all()
        )
        for call in active_calls:
            calls_by_session_id.setdefault(call.arrival_session_id, call)
    activated_session_ids = [s.id for s in sessions if s.activated_at is not None]
    client_msg_session_ids = session_ids_with_client_messages(db, activated_session_ids)
    return [
        _arrival_payload(
            db,
            session,
            include_messages=False,
            viewer_role=viewer,
            booking=bookings_by_id.get(session.booking_id),
            active_call=calls_by_session_id.get(session.id),
            has_client_message=(session.id in client_msg_session_ids),
            cfg=cfg,
            line_services_cache=line_services_cache,
        )
        for session in sessions
    ]


@router.get("/api/arrival/admin/sessions/{session_id}")
def get_admin_arrival_session(session_id: str, request: Request, db: Session = Depends(get_db)):
    viewer = _viewer_role_from_request(request)
    expire_arrival_sessions_if_due(db, session_ids=[session_id])
    session = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Arrival session not found.")
    return _arrival_payload(db, session, viewer_role=viewer)


@router.post("/api/arrival/admin/sessions/{session_id}/acknowledge")
def acknowledge_admin_arrival_session(
    session_id: str,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """Employee-safe arrival acknowledgement endpoint (does not expose or require threadId)."""
    session = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Arrival session not found.")
    now = datetime.utcnow()
    if session.status != "active" or session.activated_at is None or session.expires_at <= now:
        raise HTTPException(status_code=409, detail="This customer has not checked in.")

    if session.acknowledged_at is None:
        if session.thread_id:
            thread = db.query(Thread).filter(Thread.id == session.thread_id).first()
            if thread:
                thread.unread_count = 0
                thread.updated_at = now

            ack_event_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"customer-arrival-acknowledged:{session.id}"))
            existing_ev = db.query(ThreadEvent.id).filter(ThreadEvent.id == ack_event_id).first()
            if not existing_ev:
                db.add(ThreadEvent(
                    id=ack_event_id,
                    thread_id=session.thread_id,
                    type="customer-arrival-acknowledged",
                    agent_id="provider",
                    meta=json.dumps({
                        "arrival_session_id": session.id,
                        "arrival_event_id": session.arrival_event_id,
                    }),
                    at=now,
                ))

        session.acknowledged_at = now
        session.next_alert_at = None
        session.deferred_loud_alert_at = None
        session.deferred_wait_msg_due_at = None
        session.deferred_ai_reply_due_at = None
        session.followup_alert_at = now + timedelta(minutes=2)
        session.followup_reason = "no_reply_after_ack"
        session.followup_alert_active = False
        session.last_activity_at = now
        db.commit()
        background_tasks.add_task(send_arrival_clear_notifications, session.id)
    elif not session.followup_alert_active:
        background_tasks.add_task(send_arrival_clear_notifications, session.id)

    return {
        "status": "acknowledged",
        "sessionId": session.id,
        "acknowledgedAt": session.acknowledged_at.isoformat() + "Z" if session.acknowledged_at else None,
    }


@router.post("/api/arrival/admin/sessions/{session_id}/ack-end-warning")
def acknowledge_booking_end_warning(
    session_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    """Acknowledge and silence the 5-minute booking end warning alarm."""
    viewer = _viewer_role_from_request(request)
    session = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Arrival session not found.")
    now = datetime.utcnow()
    if session.booking_end_alarm_acked_at is None:
        session.booking_end_alarm_acked_at = now
        session.booking_end_alarm_at = None
        session.booking_end_alarm_active = False
        session.last_activity_at = now
        db.add(ArrivalChatMessage(
            id=str(uuid.uuid4()),
            session_id=session.id,
            sender="system",
            text="Booking end warning acknowledged.",
            created_at=now,
        ))
    session.booking_end_alarm_at = None
    session.booking_end_alarm_active = False
    db.commit()
    emit_booking_end_silence_event(session.id, session.booking_id)
    return _arrival_payload(db, session, viewer_role=viewer)


@router.post("/api/arrival/admin/sessions/{session_id}/messages")
def send_admin_arrival_message(
    session_id: str,
    payload: ProviderArrivalMessageInput,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """Send provider arrival reply via fail-closed outbound SMS/MMS before persisting ArrivalChatMessage."""
    viewer = _viewer_role_from_request(request)
    session = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Arrival session not found.")

    now = datetime.utcnow()
    if expire_arrival_sessions_if_due(db, now, session_ids=[session.id]):
        db.refresh(session)
    booking = _arrival_booking(db, session.booking_id)
    win = compute_arrival_window_info(booking, session, now_utc=now)
    if session.expires_at <= now or session.status in {"closed", "expired"}:
        raise HTTPException(status_code=410, detail="Arrival chat is no longer active.")
    if not win["canMessage"]:
        if not win.get("arrivalChatEnabled", True):
            detail = "Arrival chat is disabled."
        elif session.status == "invited":
            detail = "Chat and calling unlock after check-in."
        else:
            detail = "Arrival chat is only available during the arrival window."
        raise HTTPException(status_code=409, detail=detail)

    customer_phone = _resolve_session_customer_phone(db, session)
    if not customer_phone:
        raise HTTPException(status_code=502, detail="Customer SMS destination is unavailable for this booking.")

    chat_msg_id = str(uuid.uuid4())
    account_key = session.sms_account_key or (booking.sms_account_key if booking else None) or "primary"
    ms = _dyn("mobilemessage_service", mobilemessage_service)
    image_payload = (
        read_quick_reply_image_bytes(payload.quickReplySlot)
        if payload.quickReplySlot is not None
        else None
    )

    is_demo_sandbox = (customer_phone or "").startswith("demo:")
    with OUTBOUND_SMS_SEND_LOCK:
        dispatch_result = None
        if not is_demo_sandbox:
            if image_payload is not None:
                raw_bytes, media_type, filename = image_payload
                attachment = {
                    "contentType": media_type,
                    "name": filename,
                    "data": base64.b64encode(raw_bytes).decode("ascii"),
                }
                dispatch_result = ms.send_mms(
                    customer_phone,
                    payload.text,
                    [attachment],
                    idempotency_key=f"arrival-reply:{chat_msg_id}",
                    account_key=account_key,
                )
            else:
                dispatch_result = ms.send_sms(
                    customer_phone,
                    payload.text,
                    idempotency_key=f"arrival-reply:{chat_msg_id}",
                    account_key=account_key,
                )
            failure = ms.delivery_error(dispatch_result)
            if failure:
                db.rollback()
                safe_detail = redact_phone_numbers(failure)[:400]
                raise HTTPException(status_code=502, detail=f"SMS delivery failed: {safe_detail}")

        image_url: Optional[str] = None
        if image_payload is not None:
            snapshot_state = save_arrival_chat_image(chat_msg_id, image_payload[0])
            image_url = snapshot_state["url"]

        message = ArrivalChatMessage(
            id=chat_msg_id,
            session_id=session.id,
            sender="provider",
            text=payload.text,
            image_url=image_url,
            created_at=now,
        )
        db.add(message)
        if session.thread_id:
            thread = db.query(Thread).filter(Thread.id == session.thread_id).first()
            if thread:
                outbound_msg = Message(
                    id=str(uuid.uuid4()),
                    thread_id=thread.id,
                    role="agent",
                    text=payload.text,
                    provider_message_id=f"arrival-reply:{chat_msg_id}",
                    at=now,
                )
                if not is_demo_sandbox and dispatch_result is not None:
                    ms.apply_gateway_dispatch_metadata(outbound_msg, dispatch_result)
                db.add(outbound_msg)
                thread.unread_count = 0
                thread.updated_at = now
        if payload.quickReplySlot == 3:
            if not session.room_details_sent_at:
                session.room_details_sent_at = now
                fifteen_min_cap = now + timedelta(minutes=15)
                session.expires_at = (
                    min(session.expires_at, fifteen_min_cap)
                    if session.expires_at
                    else fifteen_min_cap
                )
            duration_mins = (
                max(1, int((booking.end_time - booking.start_time).total_seconds() // 60))
                if booking and booking.start_time and booking.end_time
                else 60
            )
            session.voice_guard_until = now + timedelta(minutes=duration_mins)
            if (
                _resolve_booking_show_duration(booking)
                and not session.booking_end_alarm_at
                and not session.booking_end_alarm_acked_at
            ):
                session.booking_end_alarm_at = now + timedelta(minutes=max(1, duration_mins - 5))
        session.deferred_loud_alert_at = None
        session.deferred_wait_msg_due_at = None
        session.deferred_ai_reply_due_at = None
        session.provider_manual_reply_at = now
        if session.acknowledged_at is None:
            session.acknowledged_at = now
            session.next_alert_at = None
            if session.thread_id:
                ack_event_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"customer-arrival-acknowledged:{session.id}"))
                existing_ev = db.query(ThreadEvent.id).filter(ThreadEvent.id == ack_event_id).first()
                if not existing_ev:
                    db.add(ThreadEvent(
                        id=ack_event_id,
                        thread_id=session.thread_id,
                        type="customer-arrival-acknowledged",
                        agent_id="provider",
                        meta=json.dumps({
                            "arrival_session_id": session.id,
                            "arrival_event_id": session.arrival_event_id,
                        }),
                        at=now,
                    ))
        if payload.quickReplySlot == 0:
            session.followup_alert_active = False
            session.followup_alert_at = now + timedelta(minutes=6)
            session.followup_reason = "five_min_followup"
        else:
            session.followup_alert_active = False
            session.followup_alert_at = None
            session.followup_reason = None
        session.last_activity_at = now
        db.commit()

    emit_arrival_silence_event(session.id, session.booking_id)
    if payload.quickReplySlot == 3 and session.voice_guard_until:
        publish_user_event(
            event_type="config_updated",
            payload={
                "voiceGuardActive": True,
                "voiceGuardUntil": session.voice_guard_until.isoformat() + "Z",
            },
        )
    background_tasks.add_task(send_arrival_clear_notifications, session.id)

    return {
        "message": _arrival_messages(db, session.id, scrub_phones=(viewer == "user"))[-1],
        "voiceGuardUntil": session.voice_guard_until.isoformat() + "Z" if session.voice_guard_until else None,
    }


@router.post("/api/arrival/admin/sessions/{session_id}/close")
def close_arrival_session(
    session_id: str,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    viewer = _viewer_role_from_request(request)
    session = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Arrival session not found.")
    now = datetime.utcnow()
    has_active_room_timer = False
    if session.status == "expired" and session.room_details_sent_at is not None and session.closed_at is None:
        booking = _arrival_booking(db, session.booking_id)
        duration_mins = (
            max(1, int((booking.end_time - booking.start_time).total_seconds() // 60))
            if booking and booking.start_time and booking.end_time and booking.end_time > booking.start_time
            else 60
        )
        has_active_room_timer = (session.room_details_sent_at + timedelta(minutes=duration_mins)) > now

    closed_call_ids: List[str] = []
    promoted_ids: List[str] = []
    had_voice_guard = False
    if session.status not in {"closed", "expired"} or has_active_room_timer:
        session.status = "closed"
        session.closed_at = now
        session.next_alert_at = None
        session.deferred_loud_alert_at = None
        session.deferred_wait_msg_due_at = None
        session.deferred_ai_reply_due_at = None
        session.followup_alert_at = None
        session.followup_reason = None
        session.followup_alert_active = False
        had_voice_guard = bool(session.voice_guard_until and session.voice_guard_until > now)
        session.voice_guard_until = None
        session.last_activity_at = now
        closed_call_ids = close_open_calls_for_session(db, session.id, now_utc=now)
        db.flush()

        if find_in_room_arrival_session(db, exclude_session_id=session.id, now_utc=now) is None:
            waiting_sessions = (
                db.query(ArrivalSession)
                .filter(
                    ArrivalSession.id != session.id,
                    ArrivalSession.status == "active",
                    ArrivalSession.acknowledged_at.is_(None),
                    ArrivalSession.deferred_loud_alert_at.isnot(None),
                    ArrivalSession.expires_at > now,
                )
                .order_by(ArrivalSession.activated_at.asc())
                .all()
            )
            for waiting in waiting_sessions:
                waiting.deferred_loud_alert_at = None
                waiting.deferred_wait_msg_due_at = None
                waiting.deferred_ai_reply_due_at = None
                waiting.last_alert_at = now
                waiting.next_alert_at = now + timedelta(seconds=60)
                waiting.alert_count = (waiting.alert_count or 0) + 1
                waiting.last_activity_at = now
                promoted_ids.append(waiting.id)

        db.commit()
        emit_arrival_silence_event(session.id, session.booking_id)
        if had_voice_guard:
            publish_user_event(
                event_type="config_updated",
                payload=get_active_voice_guard_state(db, now=now),
            )
        for pid in promoted_ids:
            background_tasks.add_task(send_arrival_push_notifications, pid)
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
                    "deepLinkPath": f"/arrivals?session={session.id}",
                    "sessionId": session.id,
                    "callId": cid,
                    "callStatus": "ended",
                },
            )
    return _arrival_payload(db, session, viewer_role=viewer)


# ===========================================================================
# Anonymized WebRTC Voice Call Signaling (Client & Provider)
# ===========================================================================


def _require_composite_call(db: Session, session_id: str, call_id: str) -> ArrivalCallSession:
    call = (
        db.query(ArrivalCallSession)
        .filter(
            ArrivalCallSession.id == call_id,
            ArrivalCallSession.arrival_session_id == session_id,
        )
        .first()
    )
    if not call:
        raise HTTPException(status_code=404, detail="Voice call session not found.")
    return call


@router.get("/api/arrival/client/{session_id}/call")
def get_client_arrival_call(session_id: str, request: Request, db: Session = Depends(get_db)):
    session = _require_arrival_client(request, db, session_id)
    session.client_last_seen_at = datetime.utcnow()
    db.commit()
    cfg = load_user_app_config()
    call = get_active_arrival_call(db, session.id)
    if not call:
        call = (
            db.query(ArrivalCallSession)
            .filter(ArrivalCallSession.arrival_session_id == session.id)
            .order_by(ArrivalCallSession.updated_at.desc(), ArrivalCallSession.created_at.desc())
            .first()
        )
    return {
        "call": serialize_arrival_call(call),
        "webrtcIceServers": build_webrtc_ice_servers(cfg),
        "webrtcForceRelay": bool(cfg.get("webrtcForceRelay", False)),
    }


@router.post("/api/arrival/client/{session_id}/call/offer")
def create_client_call_offer(
    session_id: str,
    payload: WebRtcSignalOfferInput,
    request: Request,
    db: Session = Depends(get_db),
):
    _require_arrival_client(request, db, session_id)
    raise HTTPException(status_code=403, detail="Only the provider can initiate a voice call.")


@router.post("/api/arrival/client/{session_id}/call/{call_id}/answer")
def answer_client_arrival_call(
    session_id: str,
    call_id: str,
    payload: WebRtcSignalAnswerInput,
    request: Request,
    db: Session = Depends(get_db),
):
    session = _require_arrival_client(request, db, session_id)
    now = datetime.utcnow()
    with WEBRTC_SIGNAL_LOCK:
        expire_stale_arrival_calls(db, session_id=session.id)
        call = _require_composite_call(db, session.id, call_id)
        if call.caller != "provider":
            raise HTTPException(status_code=409, detail="Cannot answer a call initiated by the client.")
        if call.status != "ringing":
            raise HTTPException(status_code=409, detail=f"Call is no longer ringing (status={call.status}).")
        call.answer_sdp = payload.sdp
        call.status = "connected"
        call.answered_at = now
        call.updated_at = now
        session.client_last_seen_at = now
        session.last_activity_at = now
        db.commit()
        db.refresh(call)

    publish_user_event(
        event_type="call_updated",
        alert_id=f"call:{call.id}",
        payload={
            "category": "call_state",
            "behavior": "silence",
            "burstCount": 0,
            "forceMaxAlarmVolume": False,
            "title": "Customer Answered Call",
            "bodyLines": [],
            "ackEndpoint": None,
            "deepLinkPath": f"/arrivals?session={session.id}&call={call.id}",
            "sessionId": session.id,
            "callId": call.id,
            "callStatus": "connected",
        },
    )
    return {"call": serialize_arrival_call(call)}


@router.post("/api/arrival/client/{session_id}/call/{call_id}/ice")
def add_client_call_ice(
    session_id: str,
    call_id: str,
    payload: WebRtcIceInput,
    request: Request,
    db: Session = Depends(get_db),
):
    session = _require_arrival_client(request, db, session_id)
    now = datetime.utcnow()
    with WEBRTC_SIGNAL_LOCK:
        expire_stale_arrival_calls(db, session_id=session.id)
        call = _require_composite_call(db, session.id, call_id)
        if call.status not in {"ringing", "connected"}:
            raise HTTPException(status_code=409, detail="Call is no longer active.")
        existing = json.loads(call.client_candidates_json or "[]")
        merged = (existing + list(payload.candidates or []))[:256]
        call.client_candidates_json = json.dumps(merged)
        call.updated_at = now
        session.client_last_seen_at = now
        db.commit()
        db.refresh(call)

    publish_user_event(
        event_type="call_updated",
        alert_id=None,
        payload={
            "category": "call_state",
            "behavior": "none",
            "burstCount": 0,
            "forceMaxAlarmVolume": False,
            "title": "Call ICE Updated",
            "bodyLines": [],
            "ackEndpoint": None,
            "deepLinkPath": f"/arrivals?session={session.id}&call={call.id}",
            "sessionId": session.id,
            "callId": call.id,
            "callStatus": call.status,
        },
    )
    return {"call": serialize_arrival_call(call)}


@router.post("/api/arrival/client/{session_id}/call/{call_id}/hangup")
def hangup_client_arrival_call(
    session_id: str,
    call_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    session = _require_arrival_client(request, db, session_id)
    now = datetime.utcnow()
    with WEBRTC_SIGNAL_LOCK:
        call = _require_composite_call(db, session.id, call_id)
        if call.status in {"ringing", "connected"}:
            call.status = "declined" if (call.status == "ringing" and call.caller == "provider") else "ended"
            call.ended_at = now
            call.updated_at = now
            session.client_last_seen_at = now
            db.commit()
            db.refresh(call)

    publish_user_event(
        event_type="call_ended",
        alert_id=f"call:{call.id}",
        payload={
            "category": "call_state",
            "behavior": "silence",
            "burstCount": 0,
            "forceMaxAlarmVolume": False,
            "title": "Call Ended",
            "bodyLines": [],
            "ackEndpoint": None,
            "deepLinkPath": f"/arrivals?session={session.id}",
            "sessionId": session.id,
            "callId": call.id,
            "callStatus": call.status,
        },
    )
    return {"call": serialize_arrival_call(call)}


@router.get("/api/arrival/admin/sessions/{session_id}/call")
def get_admin_arrival_call(session_id: str, db: Session = Depends(get_db)):
    session = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Arrival session not found.")
    cfg = load_user_app_config()
    call = get_active_arrival_call(db, session.id)
    if not call:
        call = (
            db.query(ArrivalCallSession)
            .filter(ArrivalCallSession.arrival_session_id == session.id)
            .order_by(ArrivalCallSession.updated_at.desc(), ArrivalCallSession.created_at.desc())
            .first()
        )
    return {
        "call": serialize_arrival_call(call),
        "webrtcIceServers": build_webrtc_ice_servers(cfg),
        "webrtcForceRelay": bool(cfg.get("webrtcForceRelay", False)),
    }


@router.post("/api/arrival/admin/sessions/{session_id}/call/offer")
def create_admin_call_offer(
    session_id: str,
    payload: WebRtcSignalOfferInput,
    request: Request,
    db: Session = Depends(get_db),
):
    session = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Arrival session not found.")
    now = datetime.utcnow()
    cfg = load_user_app_config()
    booking = _arrival_booking(db, session.booking_id)
    win = compute_arrival_window_info(booking, session, now_utc=now, cfg=cfg)
    if session.expires_at <= now or session.status == "closed":
        raise HTTPException(status_code=410, detail="Arrival session is closed.")
    if not win["canVoiceCall"]:
        raise HTTPException(status_code=409, detail="Voice calling is not currently enabled or outside the arrival window.")

    with WEBRTC_SIGNAL_LOCK:
        expire_stale_arrival_calls(db, session_id=session.id)
        existing_open = (
            db.query(ArrivalCallSession)
            .filter(
                ArrivalCallSession.arrival_session_id == session.id,
                ArrivalCallSession.status.in_(["ringing", "connected"]),
            )
            .first()
        )
        if existing_open:
            raise HTTPException(status_code=409, detail="A voice call is already in progress for this arrival session.")

        call_id = str(uuid.uuid4())
        customer_phone = _resolve_session_customer_phone(db, session)
        if not customer_phone:
            db.rollback()
            raise HTTPException(status_code=502, detail="Customer SMS destination is unavailable for wake-up link.")
        invite_token = ensure_arrival_invite_token(db, session)
        call_link = _arrival_call_link(invite_token, str(request.base_url), include_scheme=False)
        account_key = session.sms_account_key or (booking.sms_account_key if booking else None) or "primary"
        profile = get_line_profile(account_key)
        provider_name = str(profile.get("providerName") or "Tori").strip() or "Tori"
        wake_text = f"{provider_name} is calling you about your appointment. Tap to answer: {call_link}"

        ms = _dyn("mobilemessage_service", mobilemessage_service)
        with OUTBOUND_SMS_SEND_LOCK:
            dispatch_result = ms.send_sms(
                customer_phone,
                wake_text,
                idempotency_key=f"call-wake:{call_id}",
                account_key=account_key,
            )
        failure = ms.delivery_error(dispatch_result)
        if failure:
            db.rollback()
            safe_detail = redact_phone_numbers(failure)[:400]
            raise HTTPException(status_code=502, detail=f"Wake-up SMS delivery failed: {safe_detail}")
        sms_wake_sent = True

        call = ArrivalCallSession(
            id=call_id,
            arrival_session_id=session.id,
            caller="provider",
            status="ringing",
            offer_sdp=payload.sdp,
            client_candidates_json="[]",
            provider_candidates_json="[]",
            sms_wake_sent=sms_wake_sent,
            created_at=now,
            updated_at=now,
        )
        db.add(call)
        session.last_activity_at = now
        db.commit()
        db.refresh(call)

    publish_user_event(
        event_type="call_updated",
        alert_id=None,
        payload={
            "category": "call_state",
            "behavior": "none",
            "burstCount": 0,
            "forceMaxAlarmVolume": False,
            "title": "Outgoing Call Ringing",
            "bodyLines": [],
            "ackEndpoint": None,
            "deepLinkPath": f"/arrivals?session={session.id}&call={call.id}",
            "sessionId": session.id,
            "callId": call.id,
            "callStatus": "ringing",
        },
    )
    return {
        "call": serialize_arrival_call(call),
        "webrtcIceServers": build_webrtc_ice_servers(cfg),
        "webrtcForceRelay": bool(cfg.get("webrtcForceRelay", False)),
    }


@router.post("/api/arrival/admin/sessions/{session_id}/call/{call_id}/answer")
def answer_admin_arrival_call(
    session_id: str,
    call_id: str,
    payload: WebRtcSignalAnswerInput,
    db: Session = Depends(get_db),
):
    session = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Arrival session not found.")
    now = datetime.utcnow()
    with WEBRTC_SIGNAL_LOCK:
        expire_stale_arrival_calls(db, session_id=session.id)
        call = _require_composite_call(db, session.id, call_id)
        if call.caller != "client":
            raise HTTPException(status_code=409, detail="Cannot answer a call initiated by the provider.")
        if call.status != "ringing":
            raise HTTPException(status_code=409, detail=f"Call is no longer ringing (status={call.status}).")
        call.answer_sdp = payload.sdp
        call.status = "connected"
        call.answered_at = now
        call.updated_at = now
        session.last_activity_at = now
        db.commit()
        db.refresh(call)

    publish_user_event(
        event_type="call_updated",
        alert_id=f"call:{call.id}",
        payload={
            "category": "call_state",
            "behavior": "silence",
            "burstCount": 0,
            "forceMaxAlarmVolume": False,
            "title": "Call Connected",
            "bodyLines": [],
            "ackEndpoint": None,
            "deepLinkPath": f"/arrivals?session={session.id}&call={call.id}",
            "sessionId": session.id,
            "callId": call.id,
            "callStatus": "connected",
        },
    )
    return {"call": serialize_arrival_call(call)}


@router.post("/api/arrival/admin/sessions/{session_id}/call/{call_id}/ice")
def add_admin_call_ice(
    session_id: str,
    call_id: str,
    payload: WebRtcIceInput,
    db: Session = Depends(get_db),
):
    session = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Arrival session not found.")
    now = datetime.utcnow()
    with WEBRTC_SIGNAL_LOCK:
        expire_stale_arrival_calls(db, session_id=session.id)
        call = _require_composite_call(db, session.id, call_id)
        if call.status not in {"ringing", "connected"}:
            raise HTTPException(status_code=409, detail="Call is no longer active.")
        existing = json.loads(call.provider_candidates_json or "[]")
        merged = (existing + list(payload.candidates or []))[:256]
        call.provider_candidates_json = json.dumps(merged)
        call.updated_at = now
        db.commit()
        db.refresh(call)
    return {"call": serialize_arrival_call(call)}


@router.post("/api/arrival/admin/sessions/{session_id}/call/{call_id}/hangup")
def hangup_admin_arrival_call(
    session_id: str,
    call_id: str,
    db: Session = Depends(get_db),
):
    session = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="Arrival session not found.")
    now = datetime.utcnow()
    with WEBRTC_SIGNAL_LOCK:
        call = _require_composite_call(db, session.id, call_id)
        if call.status in {"ringing", "connected"}:
            call.status = "declined" if (call.status == "ringing" and call.caller == "client") else "ended"
            call.ended_at = now
            call.updated_at = now
            db.commit()
            db.refresh(call)

    publish_user_event(
        event_type="call_ended",
        alert_id=f"call:{call.id}",
        payload={
            "category": "call_state",
            "behavior": "silence",
            "burstCount": 0,
            "forceMaxAlarmVolume": False,
            "title": "Call Ended",
            "bodyLines": [],
            "ackEndpoint": None,
            "deepLinkPath": f"/arrivals?session={session.id}",
            "sessionId": session.id,
            "callId": call.id,
            "callStatus": call.status,
        },
    )
    return {"call": serialize_arrival_call(call)}


@router.post("/api/threads/{thread_id}/arrivals/{session_id}/acknowledge")
def acknowledge_thread_arrival(
    thread_id: str,
    session_id: str,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """Stop one arrival alert only when its exact account-scoped conversation is opened."""
    thread = db.query(Thread).filter(Thread.id == thread_id).first()
    if not thread:
        raise HTTPException(status_code=404, detail="Thread not found")
    session = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
    if (
        not session
        or session.thread_id != thread.id
        or session.sms_account_key != thread.sms_account_key
    ):
        raise HTTPException(status_code=404, detail="Arrival alert not found for this conversation.")

    now = datetime.utcnow()
    if (
        session.status != "active"
        or session.activated_at is None
        or session.arrival_event_id is None
        or session.expires_at <= now
    ):
        raise HTTPException(status_code=409, detail="This customer has not activated that arrival link.")

    if session.acknowledged_at is None:
        acknowledged_at = now
        updated = db.query(ArrivalSession).filter(
            ArrivalSession.id == session.id,
            ArrivalSession.thread_id == thread.id,
            ArrivalSession.sms_account_key == thread.sms_account_key,
            ArrivalSession.status == "active",
            ArrivalSession.activated_at.isnot(None),
            ArrivalSession.arrival_event_id.isnot(None),
            ArrivalSession.acknowledged_at.is_(None),
            ArrivalSession.expires_at > acknowledged_at,
        ).update({
            ArrivalSession.acknowledged_at: acknowledged_at,
            ArrivalSession.next_alert_at: None,
            ArrivalSession.last_activity_at: acknowledged_at,
        }, synchronize_session=False)
        if updated != 1:
            db.rollback()
            session = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).one()
            if session.acknowledged_at is not None:
                return {
                    "status": "acknowledged",
                    "sessionId": session.id,
                    "acknowledgedAt": session.acknowledged_at.isoformat() + "Z",
                }
            raise HTTPException(status_code=409, detail="This arrival alert could not be acknowledged.")
        db.add(ThreadEvent(
            id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"customer-arrival-acknowledged:{session.id}")),
            thread_id=thread.id,
            type="customer-arrival-acknowledged",
            agent_id="user",
            meta=json.dumps({
                "arrival_session_id": session.id,
                "arrival_event_id": session.arrival_event_id,
            }),
            at=acknowledged_at,
        ))
        db.commit()
        session = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).one()
        background_tasks.add_task(send_arrival_clear_notifications, session.id)
    return {
        "status": "acknowledged",
        "sessionId": session.id,
        "acknowledgedAt": session.acknowledged_at.isoformat() + "Z" if session.acknowledged_at else None,
    }


__all__ = [
    "router",
    "create_arrival_invite",
    "get_or_create_booking_arrival_session",
    "activate_arrival",
    "get_arrival_invite_status",
    "get_arrival_reschedule_slots",
    "reschedule_arrival_booking",
    "cancel_arrival_booking",
    "get_client_arrival_session",
    "send_client_arrival_message",
    "get_client_arrival_call",
    "create_client_call_offer",
    "answer_client_arrival_call",
    "add_client_call_ice",
    "hangup_client_arrival_call",
    "list_arrival_sessions",
    "update_arrival_quick_replies",
    "upload_arrival_quick_reply_image",
    "delete_arrival_quick_reply_image",
    "get_public_arrival_quick_reply_image",
    "get_public_arrival_chat_image",
    "get_admin_arrival_session",
    "acknowledge_admin_arrival_session",
    "acknowledge_booking_end_warning",
    "send_admin_arrival_message",
    "close_arrival_session",
    "get_admin_arrival_call",
    "create_admin_call_offer",
    "answer_admin_arrival_call",
    "add_admin_call_ice",
    "hangup_admin_arrival_call",
    "acknowledge_thread_arrival",
]
