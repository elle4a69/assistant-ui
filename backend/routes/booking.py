"""Booking, calendar, and availability routes."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone, timedelta
import json
import logging
import os
from typing import Any, Dict, List, Optional
import uuid
from zoneinfo import ZoneInfo

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request
from sqlalchemy import func, or_
from sqlalchemy.orm import Session

try:
    from backend.core.config import BOOKING_REMINDER_CONFIG_PATH, PROMPTS_DIR
    from backend.core.constants import DAY_NAMES
    from backend.core.database import get_db
    from backend.core.clients import calendar_service, mobilemessage_service
    from backend.core.state import CALENDAR_MUTATION_LOCK
    from backend.core.utils import format_dt, strip_business_url_variables, _dyn
    from backend.services.user_service import (
        get_active_voice_guard_state,
        load_user_app_config,
        publish_user_event,
        redact_phone_numbers,
    )
    from backend.models.domain import ArrivalChatMessage, ArrivalSession, CalendarEvent, Thread, Message, ThreadEvent
    from backend.schemas.domain import (
        ALLOWED_BOOKING_STATUSES,
        UpdateBookingInput,
        BookingReminderInput,
        ManualBookingInput,
    )
    from backend.services.booking_service import (
        BOOKING_PROVIDERS,
        load_working_hours,
        load_availability_config,
        get_max_booking_days_ahead,
        normalize_min_booking_notice_minutes,
        _booking_reminder_parts,
        build_booking_time_tokens,
        parse_business_datetime,
        booking_availability_error,
        get_service_for_booking,
        load_booking_services,
        load_booking_reminder_config,
        queue_booking_notification as _queue_booking_notification,
        booking_notification_snapshot as _booking_notification_snapshot,
    )
    from backend.services.settings_service import (
        get_business_variable_values, load_business_variables, load_line_services,
        load_service_addons,
    )
    from backend.services.sms_service import find_thread_by_phone
    from backend.services.arrival_service import (
        _issue_arrival_invite,
        _arrival_booking,
        _arrival_public_link,
        close_arrival_sessions_for_booking,
        emit_arrival_silence_event,
        emit_booking_end_silence_event,
    )
    from backend.knowledge import render_template_variables
except ImportError:
    from core.config import BOOKING_REMINDER_CONFIG_PATH, PROMPTS_DIR
    from core.constants import DAY_NAMES
    from core.database import get_db
    from core.clients import calendar_service, mobilemessage_service
    from core.state import CALENDAR_MUTATION_LOCK
    from core.utils import format_dt, strip_business_url_variables, _dyn
    from services.user_service import (
        get_active_voice_guard_state,
        load_user_app_config,
        publish_user_event,
        redact_phone_numbers,
    )
    from models.domain import ArrivalChatMessage, ArrivalSession, CalendarEvent, Thread, Message, ThreadEvent
    from schemas.domain import (
        ALLOWED_BOOKING_STATUSES,
        UpdateBookingInput,
        BookingReminderInput,
        ManualBookingInput,
    )
    from services.booking_service import (
        BOOKING_PROVIDERS,
        load_working_hours,
        load_availability_config,
        get_max_booking_days_ahead,
        normalize_min_booking_notice_minutes,
        _booking_reminder_parts,
        build_booking_time_tokens,
        parse_business_datetime,
        booking_availability_error,
        get_service_for_booking,
        load_booking_services,
        load_booking_reminder_config,
        queue_booking_notification as _queue_booking_notification,
        booking_notification_snapshot as _booking_notification_snapshot,
    )
    from services.settings_service import (
        get_business_variable_values, load_business_variables, load_line_services,
        load_service_addons,
    )
    from services.sms_service import find_thread_by_phone
    from services.arrival_service import (
        _issue_arrival_invite,
        _arrival_booking,
        _arrival_public_link,
        close_arrival_sessions_for_booking,
        emit_arrival_silence_event,
        emit_booking_end_silence_event,
    )
    from knowledge import render_template_variables

router = APIRouter()
logger = logging.getLogger(__name__)


def _compute_booking_arrived(status: Optional[str], arrived_at: Optional[datetime]) -> bool:
    """Compute whether a booking counts as arrived, honoring explicit Admin status overrides."""
    normalized = str(status or "scheduled").strip().casefold()
    if normalized == "arrived":
        return True
    if normalized in ("not_arrived", "no_show", "cancelled", "canceled"):
        return False
    return bool(arrived_at is not None)


def _fetch_arrived_at_by_booking_ids(db: Session, booking_ids: List[str]) -> Dict[str, datetime]:
    """Return latest activated_at timestamp per booking that has an activated session with a client message."""
    arrived_at_by_booking_id: Dict[str, datetime] = {}
    if not booking_ids:
        return arrived_at_by_booking_id
    for booking_id_val, max_activated_at in (
        db.query(
            ArrivalSession.booking_id,
            func.max(ArrivalSession.activated_at),
        )
        .join(
            ArrivalChatMessage,
            ArrivalChatMessage.session_id == ArrivalSession.id,
        )
        .filter(
            ArrivalSession.booking_id.in_(booking_ids),
            ArrivalSession.activated_at.isnot(None),
            ArrivalChatMessage.sender == "client",
            or_(
                func.trim(func.coalesce(ArrivalChatMessage.text, "")) != "",
                func.trim(func.coalesce(ArrivalChatMessage.image_url, "")) != "",
            ),
        )
        .group_by(ArrivalSession.booking_id)
        .all()
    ):
        if booking_id_val and max_activated_at is not None:
            arrived_at_by_booking_id[booking_id_val] = max_activated_at
    return arrived_at_by_booking_id


def _resolve_booking_addons(
    service: Dict[str, Any],
    service_id: str,
    requested_addon_ids: List[str],
    addon_catalogue: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Return only add-ons explicitly configured for the selected service."""
    available_addon_ids = {
        str(addon_id).strip()
        for addon_id in service.get("addonIds", [])
        if str(addon_id).strip()
    }
    addons_by_id = {
        str(addon.get("id") or "").strip(): addon
        for addon in addon_catalogue
        if isinstance(addon, dict) and str(addon.get("id") or "").strip()
    }
    selected_addons = []
    for addon_id in requested_addon_ids:
        addon = addons_by_id.get(addon_id)
        applies_to_service = addon_id in available_addon_ids or service_id in (
            addon.get("serviceIds", []) if addon else []
        )
        if addon is None or not applies_to_service:
            raise HTTPException(
                status_code=422,
                detail="One or more selected add-ons are unavailable for this service.",
            )
        selected_addons.append(addon)
    return selected_addons

@router.get("/api/calendar/bookings")
def get_bookings(
    request: Request = None,
    db: Session = Depends(get_db),
    include_past: bool = Query(False, alias="includePast"),
):
    from zoneinfo import ZoneInfo
    tz_hobart = ZoneInfo("Australia/Hobart")
    now_utc = datetime.now(timezone.utc)
    now_hobart = now_utc.astimezone(tz_hobart).replace(tzinfo=None)

    def format_booking_dt(dt: datetime) -> str:
        """Return an ISO timestamp with the real Hobart UTC offset."""
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=tz_hobart)
        return dt.astimezone(tz_hobart).isoformat()

    line_services_cache: Dict[str, List[Dict[str, Any]]] = {}

    def financial_details(
        summary: str,
        sms_account_key: Optional[str],
        saved_amount: Optional[int] = None,
    ) -> tuple[str, Optional[int]]:
        _, service_name, provider_name, account_key = _booking_reminder_parts(
            summary,
            sms_account_key,
        )
        if saved_amount is not None:
            return provider_name, saved_amount
        normalized_service_name = " ".join(service_name.casefold().split())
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
            return provider_name, verified_legacy_prices[normalized_service_name]
        # Compatibility for bookings created before price snapshots existed.
        services = line_services_cache.get(account_key)
        if services is None:
            services = load_line_services(account_key)
            line_services_cache[account_key] = services
        for service in services:
            if str(service.get("name") or "").strip().casefold() == service_name.casefold():
                try:
                    return provider_name, int(service.get("price"))
                except (TypeError, ValueError):
                    break
        return provider_name, None

    results = []
    
    if calendar_service._get_service():
        try:
            events = calendar_service.list_bookings_events(include_past=include_past)
            for e in events:
                start_raw = e["start"].get("dateTime", e["start"].get("date"))
                end_raw = e["end"].get("dateTime", e["end"].get("date"))
                
                # Parse as timezone-aware datetime
                b_start = datetime.fromisoformat(start_raw.replace("Z", "+00:00"))
                b_end = datetime.fromisoformat(end_raw.replace("Z", "+00:00"))
                
                if b_end.tzinfo is None:
                    b_end = b_end.replace(tzinfo=tz_hobart)
                if not include_past and b_end.astimezone(timezone.utc) <= now_utc:
                    continue

                # Convert to Hobart local time; the response formatter restores the explicit offset.
                b_start_local = b_start.astimezone(tz_hobart).replace(tzinfo=None)
                b_end_local = b_end.astimezone(tz_hobart).replace(tzinfo=None)
                
                desc = e.get("description", "")
                customer_phone = desc.replace("Customer phone: ", "") if "Customer phone: " in desc else None
                provider_name, amount = financial_details(e.get("summary") or "", None)
                results.append({
                    "id": e.get("id"),
                    "customerPhone": customer_phone,
                    "summary": e.get("summary"),
                    "smsAccountKey": None,
                    "threadId": None,
                    "startTime": format_booking_dt(b_start_local),
                    "endTime": format_booking_dt(b_end_local),
                    "status": "scheduled",
                    "notes": desc,
                    "providerName": provider_name,
                    "amount": amount,
                    "bufferMinutes": 0,
                })
        except Exception as ex:
            print(f"Error listing Google Calendar events: {ex}")
            
    results_by_id: Dict[str, Dict[str, Any]] = {}
    results_by_slot: Dict[tuple[str, Optional[str]], Dict[str, Any]] = {}
    for item in results:
        item_id = item.get("id")
        if item_id:
            results_by_id.setdefault(item_id, item)
        results_by_slot.setdefault((item.get("startTime"), item.get("customerPhone")), item)

    db_events_query = db.query(CalendarEvent)
    if not include_past:
        db_events_query = db_events_query.filter(CalendarEvent.end_time > now_hobart)
    db_events = db_events_query.order_by(CalendarEvent.start_time.asc()).all()
    for de in db_events:
        # de.start_time and de.end_time are naive local Hobart times in database.
        # Return them with an explicit Hobart offset so browsers preserve the booked time.
        de_start_str = format_booking_dt(de.start_time)
        existing_result = results_by_id.get(de.id) or results_by_slot.get((de_start_str, de.customer_phone))
        if existing_result:
            existing_result["smsAccountKey"] = de.sms_account_key
            existing_result["threadId"] = de.thread_id
            existing_result["status"] = getattr(de, "status", "scheduled") or "scheduled"
            existing_result["notes"] = getattr(de, "notes", "") or existing_result.get("notes", "")
            provider_name, amount = financial_details(de.summary, de.sms_account_key, de.amount)
            existing_result["providerName"] = provider_name
            existing_result["amount"] = amount
            existing_result["bufferMinutes"] = max(0, int(getattr(de, "buffer_minutes", 0) or 0))
        else:
            provider_name, amount = financial_details(de.summary, de.sms_account_key, de.amount)
            new_item = {
                "id": de.id,
                "customerPhone": de.customer_phone,
                "summary": de.summary,
                "smsAccountKey": de.sms_account_key,
                "threadId": de.thread_id,
                "startTime": de_start_str,
                "endTime": format_booking_dt(de.end_time),
                "status": getattr(de, "status", "scheduled") or "scheduled",
                "notes": getattr(de, "notes", "") or "",
                "providerName": provider_name,
                "amount": amount,
                "bufferMinutes": max(0, int(getattr(de, "buffer_minutes", 0) or 0)),
            }
            results.append(new_item)
            results_by_id.setdefault(de.id, new_item)
            results_by_slot.setdefault((de_start_str, de.customer_phone), new_item)
            
    booking_ids = [item["id"] for item in results if item.get("id")]
    arrived_at_by_booking_id = _fetch_arrived_at_by_booking_ids(db, booking_ids)

    is_user = getattr(getattr(request, "state", None), "auth_role", None) == "user"
    for item in results:
        raw_summary = str(item.get("summary") or "Appointment")
        raw_name, raw_service, _, _ = _booking_reminder_parts(raw_summary, item.get("smsAccountKey"))
        client_name = "Client" if raw_name == "there" else raw_name
        item["clientName"] = client_name
        item["serviceName"] = raw_service
        arrived_at = arrived_at_by_booking_id.get(item.get("id"))
        item["arrived"] = _compute_booking_arrived(item.get("status"), arrived_at)
        item["arrivedAt"] = (arrived_at.isoformat() + "Z") if arrived_at is not None else None
        if is_user:
            item["summary"] = redact_phone_numbers(raw_summary)
            item["clientName"] = redact_phone_numbers(client_name)
            item["serviceName"] = redact_phone_numbers(raw_service)
            item["customerPhone"] = None
            item["notes"] = ""
            item["threadId"] = None
            item["smsAccountKey"] = None
    return results


def _clear_booking_voice_guard(db: Session, booking_id: str, now_utc: Optional[datetime] = None) -> bool:
    """Clear voice_guard_until on all arrival sessions for booking_id; return True if an active guard was cleared."""
    eff_now = now_utc or datetime.utcnow()
    cleared_active = False
    for arr_sess in (
        db.query(ArrivalSession)
        .filter(
            ArrivalSession.booking_id == booking_id,
            ArrivalSession.voice_guard_until.isnot(None),
        )
        .all()
    ):
        if arr_sess.voice_guard_until and arr_sess.voice_guard_until > eff_now:
            cleared_active = True
        arr_sess.voice_guard_until = None
    return cleared_active


@router.put("/api/calendar/bookings/{booking_id}")
def update_booking_endpoint(
    booking_id: str,
    payload: UpdateBookingInput,
    db: Session = Depends(get_db),
    background_tasks: BackgroundTasks = None,
):
    from zoneinfo import ZoneInfo
    tz_hobart = ZoneInfo("Australia/Hobart")

    def format_booking_dt(dt: datetime) -> str:
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=tz_hobart)
        return dt.astimezone(tz_hobart).isoformat()

    booking = db.query(CalendarEvent).filter(CalendarEvent.id == booking_id).first()
    existed = booking is not None
    before = (
        booking.summary, booking.customer_phone, booking.status,
        booking.start_time, booking.end_time,
    ) if booking else None
    
    if not booking:
        dt_now = datetime.utcnow()
        booking = CalendarEvent(
            id=booking_id,
            summary=payload.summary or "Scheduled Appointment",
            customer_phone=payload.customerPhone,
            start_time=dt_now,
            end_time=dt_now + timedelta(minutes=30),
            status=payload.status or "scheduled",
            notes=payload.notes or ""
        )
        db.add(booking)

    if payload.summary is not None:
        booking.summary = payload.summary
    if payload.customerPhone is not None:
        booking.customer_phone = payload.customerPhone
    if payload.status is not None:
        if payload.status not in ALLOWED_BOOKING_STATUSES:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid booking status: {payload.status}",
            )
        booking.status = payload.status
    if payload.notes is not None:
        booking.notes = payload.notes
    if "amount" in payload.model_fields_set:
        if payload.amount is None:
            booking.amount = None
        else:
            if payload.amount < 0:
                raise HTTPException(status_code=422, detail="Booking amount must be zero or greater")
            booking.amount = payload.amount
        
    if payload.startTime is not None:
        try:
            dt_start = parse_business_datetime(payload.startTime)
            booking.start_time = dt_start.replace(tzinfo=None)
        except Exception:
            pass
            
    if payload.endTime is not None:
        try:
            dt_end = parse_business_datetime(payload.endTime)
            booking.end_time = dt_end.replace(tzinfo=None)
        except Exception:
            pass

    cancelled = str(booking.status or "").casefold() in {"cancelled", "canceled"}
    closed_session_ids = close_arrival_sessions_for_booking(db, booking_id) if cancelled else []

    db.commit()
    db.refresh(booking)

    for sid in closed_session_ids:
        emit_arrival_silence_event(sid, booking_id)
        emit_booking_end_silence_event(sid, booking_id)
    if closed_session_ids:
        publish_user_event(
            event_type="config_updated",
            payload=get_active_voice_guard_state(db),
        )

    if existed:
        after = (booking.summary, booking.customer_phone, booking.status, booking.start_time, booking.end_time)
        if before != after:
            cancelled = str(booking.status or "").casefold() in {"cancelled", "canceled"}
            _queue_booking_notification(
                background_tasks,
                booking,
                notification_type="booking_cancelled" if cancelled else "booking_updated",
                title="Booking Cancelled" if cancelled else "Booking Updated",
                priority=3,
            )

    calendar_service.invalidate_bookings_cache()
    if calendar_service._get_service():
        try:
            body = {}
            if payload.summary is not None:
                body["summary"] = payload.summary
            if payload.customerPhone is not None:
                body["description"] = f"Customer phone: {payload.customerPhone}"
            if payload.startTime is not None:
                body["start"] = {"dateTime": format_booking_dt(booking.start_time)}
            if payload.endTime is not None:
                body["end"] = {"dateTime": format_booking_dt(booking.end_time)}
            if body:
                calendar_service.patch_booking_event(booking_id, body)
        except Exception as e:
            print(f"Google Calendar patch failed/skipped: {e}")

    publish_user_event(
        event_type="calendar_refresh",
        payload={
            "category": "system",
            "behavior": "none",
            "burstCount": 0,
            "forceMaxAlarmVolume": False,
            "title": "Booking Updated",
            "bodyLines": [],
            "ackEndpoint": None,
            "deepLinkPath": "/bookings",
            "bookingId": str(booking.id),
        },
    )
    booking_status = getattr(booking, "status", "scheduled") or "scheduled"
    arrived_at = _fetch_arrived_at_by_booking_ids(db, [str(booking.id)]).get(str(booking.id))
    return {
        "id": booking.id,
        "customerPhone": booking.customer_phone,
        "summary": booking.summary,
        "smsAccountKey": booking.sms_account_key,
        "threadId": booking.thread_id,
        "startTime": format_booking_dt(booking.start_time),
        "endTime": format_booking_dt(booking.end_time),
        "status": booking_status,
        "notes": getattr(booking, "notes", "") or "",
        "providerName": _booking_reminder_parts(booking.summary, booking.sms_account_key)[2],
        "amount": booking.amount,
        "bufferMinutes": max(0, int(getattr(booking, "buffer_minutes", 0) or 0)),
        "arrived": _compute_booking_arrived(booking_status, arrived_at),
        "arrivedAt": (arrived_at.isoformat() + "Z") if arrived_at is not None else None,
    }


@router.delete("/api/calendar/bookings/{booking_id}")
def delete_booking_endpoint(
    booking_id: str,
    db: Session = Depends(get_db),
    background_tasks: BackgroundTasks = None,
):
    current_booking = db.query(CalendarEvent).filter(CalendarEvent.id == booking_id).first()
    booking_snapshot = _booking_notification_snapshot(current_booking) if current_booking else None
    success = calendar_service.delete_booking(booking_id)
    if not success:
        booking = db.query(CalendarEvent).filter(CalendarEvent.id == booking_id).first()
        if booking:
            closed_session_ids = close_arrival_sessions_for_booking(db, booking_id)
            db.delete(booking)
            db.commit()
            for sid in closed_session_ids:
                emit_arrival_silence_event(sid, booking_id)
                emit_booking_end_silence_event(sid, booking_id)
            if closed_session_ids:
                publish_user_event(
                    event_type="config_updated",
                    payload=get_active_voice_guard_state(db),
                )
            calendar_service.invalidate_bookings_cache()
            _queue_booking_notification(
                background_tasks, booking_snapshot, notification_type="booking_cancelled",
                title="Booking Cancelled", priority=3,
            )
            return {"status": "success"}
        raise HTTPException(status_code=404, detail="Booking not found or could not be deleted.")
    closed_session_ids = close_arrival_sessions_for_booking(db, booking_id)
    db.commit()
    for sid in closed_session_ids:
        emit_arrival_silence_event(sid, booking_id)
        emit_booking_end_silence_event(sid, booking_id)
    if closed_session_ids:
        publish_user_event(
            event_type="config_updated",
            payload=get_active_voice_guard_state(db),
        )
    if booking_snapshot:
        _queue_booking_notification(
            background_tasks, booking_snapshot, notification_type="booking_cancelled",
            title="Booking Cancelled", priority=3,
        )
    publish_user_event(
        event_type="calendar_refresh",
        payload={
            "category": "system",
            "behavior": "none",
            "burstCount": 0,
            "forceMaxAlarmVolume": False,
            "title": "Booking Deleted",
            "bodyLines": [],
            "ackEndpoint": None,
            "deepLinkPath": "/bookings",
            "bookingId": str(booking_id),
        },
    )
    return {"status": "success"}


@router.get("/api/calendar/freebusy")
def get_free_slots_endpoint(
    duration: int = Query(30),
    buffer_minutes: int = Query(0, alias="bufferMinutes", ge=0, le=240),
    db: Session = Depends(get_db),
):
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
    for entry in load_working_hours():
        if isinstance(entry, dict) and entry.get("day"):
            d = entry["day"]
            if d not in wh_by_day:
                wh_by_day[d] = entry
            elif "slots" not in wh_by_day[d] and "slots" in entry:
                wh_by_day[d]["slots"] = entry["slots"]

    from zoneinfo import ZoneInfo
    tz_hobart = ZoneInfo("Australia/Hobart")

    now = datetime.now(tz_hobart)
    dt = now + timedelta(minutes=min_notice)
    if dt.second or dt.microsecond:
        dt = dt.replace(second=0, microsecond=0) + timedelta(minutes=1)

    minutes = 15 * ((dt.minute + 14) // 15)
    dt = dt.replace(minute=0, second=0, microsecond=0) + timedelta(minutes=minutes)

    limit_dt = dt + timedelta(days=max_days_ahead)
    busy_slots = calendar_service.get_busy_slots(dt, limit_dt + timedelta(minutes=buffer_minutes))
    free_slots = []

    while dt < limit_dt and len(free_slots) < 500:
        day_name = DAY_NAMES[dt.weekday()]
        day_cfg = wh_by_day.get(day_name)

        if not day_cfg or not day_cfg.get("enabled", True):
            dt += timedelta(minutes=15)
            continue

        slot_start = dt
        slot_end = dt + timedelta(minutes=duration)

        if slot_start.date() != slot_end.date():
            dt += timedelta(minutes=15)
            continue

        slot_available = True
        if day_cfg.get("slots") is not None:
            slots_list = set(day_cfg.get("slots") or [])
            if not slots_list:
                slot_available = False
            else:
                start_min = slot_start.hour * 60 + slot_start.minute
                end_min = slot_end.hour * 60 + slot_end.minute
                k_min = start_min // 30
                k_max = (end_min - 1) // 30
                for k in range(k_min, k_max + 1):
                    chunk_m = k * 30
                    chunk_str = f"{chunk_m // 60:02d}:{chunk_m % 60:02d}"
                    if chunk_str not in slots_list:
                        slot_available = False
                        break
        else:
            try:
                open_h, open_m = map(int, str(day_cfg.get("open", "09:00")).split(":"))
                close_h, close_m = map(int, str(day_cfg.get("close", "17:00")).split(":"))
                open_mins = open_h * 60 + open_m
                close_mins = close_h * 60 + close_m
                dt_mins = slot_start.hour * 60 + slot_start.minute
                slot_end_mins = slot_end.hour * 60 + slot_end.minute
                if not (open_mins <= dt_mins and slot_end_mins <= close_mins):
                    slot_available = False
            except Exception:
                slot_available = False

        if slot_available:
            effective_slot_end = slot_end + timedelta(minutes=buffer_minutes)
            overlap = False
            for busy in busy_slots:
                if slot_start < busy["end"] and effective_slot_end > busy["start"]:
                    overlap = True
                    break
            if not overlap:
                free_slots.append({
                    "startTime": format_dt(slot_start),
                    "endTime": format_dt(slot_end),
                })

        dt += timedelta(minutes=15)

    return free_slots


@router.get("/api/settings/booking-reminder")
def get_booking_reminder_settings():
    return load_booking_reminder_config()


@router.post("/api/settings/booking-reminder")
def save_booking_reminder_settings(payload: BookingReminderInput):
    os.makedirs(os.path.dirname(BOOKING_REMINDER_CONFIG_PATH), exist_ok=True)
    with open(BOOKING_REMINDER_CONFIG_PATH, "w", encoding="utf-8") as handle:
        json.dump(payload.model_dump(), handle, indent=2)
    return {"status": "success"}


@router.post("/api/calendar/bookings")
def create_manual_booking(
    payload: ManualBookingInput,
    db: Session = Depends(get_db),
    background_tasks: BackgroundTasks = None,
):
    mm_service = _dyn("mobilemessage_service", mobilemessage_service)
    normalized_destination = mm_service.normalize_sms_destination(payload.phone)
    if not normalized_destination:
        raise HTTPException(
            status_code=422,
            detail=(
                "Enter a valid Australian mobile number in 04xx xxx xxx "
                "or +614xx xxx xxx format."
            ),
        )

    try:
        customer_phone = "+" + normalized_destination
        provider = BOOKING_PROVIDERS[payload.providerKey]
        sms_account_key = provider["sms_account_key"]
        start_dt = parse_business_datetime(payload.startTime)
        
        services = load_line_services(sms_account_key)
                
        service = None
        for s in services:
            if s.get("id") == payload.serviceId:
                service = s
                break

        if service and service.get("isActive", True) is False:
            raise HTTPException(status_code=422, detail="That service is not currently available for booking.")

        if not service:
            service = {
                "name": "Custom Appointment",
                "duration": 60,
                "price": 100
            }
            
        addon_catalogue = _dyn("load_service_addons", load_service_addons)()
        selected_addons = _resolve_booking_addons(
            service, payload.serviceId, payload.addonIds, addon_catalogue,
        )

        duration = int(service.get("duration", 60) or 0) + sum(
            int(addon.get("duration", addon.get("extraTime", 0)) or 0)
            for addon in selected_addons
        )
        service_label = service["name"]
        if selected_addons:
            service_label += " + " + " + ".join(str(addon["name"]) for addon in selected_addons)
        total_price = int(service.get("price", 0) or 0) + sum(
            int(addon.get("price", 0) or 0) for addon in selected_addons
        )
        buffer_minutes = max(0, int(service.get("bufferMinutes") or 0))
        end_dt = start_dt + timedelta(minutes=duration)
        summary = f"{payload.name} - {service_label} ({provider['name']})"
        cal_lock = _dyn("CALENDAR_MUTATION_LOCK", CALENDAR_MUTATION_LOCK)
        with cal_lock:
            avail_err_fn = _dyn("booking_availability_error", booking_availability_error)
            try:
                availability_error = avail_err_fn(
                    start_dt, duration, sms_account_key, buffer_minutes=buffer_minutes
                )
            except TypeError:
                if buffer_minutes > 0:
                    raise
                availability_error = avail_err_fn(start_dt, duration, sms_account_key)
            if availability_error:
                raise HTTPException(status_code=409, detail=availability_error)
            cal_service = _dyn("calendar_service", calendar_service)
            booking_id = cal_service.create_booking(
                summary=summary,
                start=start_dt,
                end=end_dt,
                customer_phone=customer_phone,
                sms_account_key=sms_account_key,
            )
        if not booking_id:
            raise HTTPException(status_code=500, detail="Failed to create booking in calendar service.")

        arrival_session, arrival_token = _issue_arrival_invite(
            db,
            booking_id=str(booking_id),
            summary=summary,
            customer_phone=customer_phone,
            sms_account_key=sms_account_key,
            start_time=start_dt,
            end_time=end_dt,
        )
        local_booking = _arrival_booking(db, str(booking_id))
        if local_booking:
            local_booking.amount = total_price
            local_booking.buffer_minutes = buffer_minutes
            local_booking.show_duration = bool(service.get("showDuration", True) is not False)
        arrival_link = _arrival_public_link(arrival_token)
            
        template_path = os.path.join(PROMPTS_DIR, "sms_confirmation_template.txt")
        template = (
            "Hey {name},\n"
            "Just confirming your booking with me {when}.\n\n"
            "Please tap here for address & arrival instructions: {arrival_link}"
        )
        if os.path.exists(template_path):
            with open(template_path, "r", encoding="utf-8") as f:
                template = f.read()

        confirmation_variables = {
            **strip_business_url_variables(get_business_variable_values()),
            "name": payload.name,
            "service": service_label,
            "provider": provider["name"],
            **build_booking_time_tokens(start_dt),
            "arrival_link": arrival_link,
        }
        sms_text = render_template_variables(template, confirmation_variables)
        if "{arrival_link}" not in template:
            sms_text = f"{sms_text.rstrip()}\n\nPlease tap here for address & arrival instructions: {arrival_link}"
        
        # Load website-only display confirmation screen template
        screen_template_path = os.path.join(PROMPTS_DIR, "website_confirmation_template.txt")
        screen_template = (
            "Hi {name}, your {service} booking {when} is confirmed!\n\n"
            "You will receive an SMS from me shortly with the address details.\n\n"
            "If you do not receive it in the next 20 minutes, please send me a message. See you then! - {provider}"
        )
        if os.path.exists(screen_template_path):
            try:
                with open(screen_template_path, "r", encoding="utf-8") as f:
                    screen_template = f.read()
            except Exception:
                pass
        screen_text = render_template_variables(screen_template, confirmation_variables)

        thread = find_thread_by_phone(db, customer_phone, sms_account_key)
        if not thread:
            thread = Thread(
                id=str(uuid.uuid4()),
                customer_phone=customer_phone,
                sms_account_key=sms_account_key,
                state="resolved",
                priority="medium",
                sla_due_at=start_dt + timedelta(hours=24),
                unread_count=0,
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow()
            )
            db.add(thread)
            db.flush()
        else:
            thread.state = "resolved"
            
        confirmation_msg = Message(
            id=str(uuid.uuid4()),
            thread_id=thread.id,
            role="agent",
            text=sms_text,
            at=datetime.utcnow()
        )
        dispatch_result = mm_service.send_sms(
            customer_phone,
            sms_text,
            idempotency_key=confirmation_msg.id,
            account_key=sms_account_key,
        )
        delivery_failure = mm_service.delivery_error(dispatch_result)
        if delivery_failure:
            confirmation_msg.role = "draft"
            thread.state = "needs-review"
        else:
            mm_service.apply_gateway_dispatch_metadata(confirmation_msg, dispatch_result)
        db.add(confirmation_msg)
        
        event = ThreadEvent(
            id=str(uuid.uuid4()),
            thread_id=thread.id,
            type="sms-delivery-failed" if delivery_failure else "resolution",
            agent_id="system",
            meta=json.dumps({
                "detail": f"Booked {service_label} for {payload.name}",
                **({"reason": delivery_failure[:500]} if delivery_failure else {}),
            }),
            at=datetime.utcnow()
        )
        db.add(event)
        db.commit()
        # The calendar, arrival link, conversation, and confirmation record are
        # durable before this best-effort owner notification is scheduled.
        saved_booking = _arrival_booking(db, str(booking_id))
        if saved_booking:
            _queue_booking_notification(
                background_tasks, saved_booking, notification_type="new_booking",
                title="New Booking", priority=4,
            )
        try:
            emp_cfg = load_user_app_config()
            publish_user_event(
                event_type="new_booking",
                alert_id=f"booking:{booking_id}",
                payload={
                    "category": "new_booking",
                    "behavior": "burst",
                    "burstCount": int(emp_cfg.get("newBookingChimeCount", 2)),
                    "forceMaxAlarmVolume": True,
                    "title": "New Booking Confirmed",
                    "bodyLines": [
                        redact_phone_numbers(f"{payload.name} · {service_label}"),
                        start_dt.strftime("%a %d %b, %I:%M %p"),
                    ],
                    "ackEndpoint": None,
                    "deepLinkPath": "/bookings",
                    "bookingId": str(booking_id),
                },
            )
        except Exception:
            logger.exception("Failed to publish new_booking user event for booking %s", booking_id)
        
        return {
            "status": "partial" if delivery_failure else "success",
            "smsSent": "" if delivery_failure else screen_text,
            "smsError": "Booking saved, but the confirmation SMS was not sent." if delivery_failure else None,
            "arrivalLink": arrival_link,
            "arrivalSessionId": arrival_session.id,
            "addons": [
                {"id": addon["id"], "name": addon["name"]}
                for addon in selected_addons
            ],
        }
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Booking creation failed: {e}")


__all__ = [
    "router",
    "get_bookings",
    "update_booking_endpoint",
    "delete_booking_endpoint",
    "get_free_slots_endpoint",
    "get_booking_reminder_settings",
    "_resolve_booking_addons",
    "save_booking_reminder_settings",
    "create_manual_booking",
]
