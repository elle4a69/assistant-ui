"""Bulk SMS campaign, rate-limiting, scheduling window, and opt-out service."""

from __future__ import annotations

import asyncio
from datetime import datetime, time, timedelta, timezone
import json
import logging
import random
import re
from typing import Any, Dict, List, Optional, Tuple
import uuid

try:
    from zoneinfo import ZoneInfo
except ImportError:
    from backports.zoneinfo import ZoneInfo  # type: ignore

from fastapi import HTTPException
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

try:
    from backend.core.clients import canonical_phone_number, mobilemessage_service
    from backend.core.database import SessionLocal
    from backend.core.state import OUTBOUND_SMS_SEND_LOCK
    from backend.core.utils import _dyn, format_dt
    from backend.models.domain import (
        BlockedContact,
        BulkSmsCampaign,
        BulkSmsOptOut,
        BulkSmsRecipient,
        Message,
        Thread,
        ThreadEvent,
    )
    from backend.schemas.domain import BulkSmsSendInput
except ImportError:
    from core.clients import canonical_phone_number, mobilemessage_service
    from core.database import SessionLocal
    from core.state import OUTBOUND_SMS_SEND_LOCK
    from core.utils import _dyn, format_dt
    from models.domain import (
        BlockedContact,
        BulkSmsCampaign,
        BulkSmsOptOut,
        BulkSmsRecipient,
        Message,
        Thread,
        ThreadEvent,
    )
    from schemas.domain import BulkSmsSendInput

logger = logging.getLogger(__name__)

HOBART_TZ = ZoneInfo("Australia/Hobart")
_HHMM_RE = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
_OPT_OUT_RE = re.compile(
    r"^\s*(?:stop|stop\s+all|stopall|unsubscribe|opt[\s-]*out)\s*[.!?]*\s*$",
    re.IGNORECASE,
)
_OPT_OUT_PHRASE_RE = re.compile(
    r"""
    \b(?:stop|quit|cease)\s+(?:all\s+|the\s+|with\s+the\s+|sending(?:\s+me)?\s+)?
        (?:calling|messaging|texting|contacting|sending|sms|texts?|messages?|calls?|promos?|promotions?|marketing)\b
    | \b(?:don'?t|do\s+not|never)\s+(?:ever\s+)?(?:message|text|call|contact)\b
    | \b(?:don'?t|do\s+not|never)\s+(?:ever\s+)?send\s+(?:me\s+)?(?:any\s+)?(?:more\s+)?
        (?:messages?|texts?|sms|promos?|promotions?|marketing)\b
    | \bno\s+more\s+(?:messages?|texts?|sms|calls?|promos?|promotions?)\b
    | \b(?:unsubscribe|opt[\s-]*out|opt\s+me\s+out)\b
    | \btake\s+(?:me|my\s+number|this\s+number)\s+off\b
    | \b(?:remove\s+me(?:\s+from)?|(?:remove|delete|lose)\s+(?:my|this)\s+number)\b
    | \bleave\s+me\s+alone\b
    | \bdo\s+not\s+disturb\b
    | \b(?:do\s+not\s+call|do\s+not\s+contact|do\s+not\s+text|do\s+not\s+message|dnc)\s+list\b
    | \b(?:put|add|place)\s+(?:me|my\s+number|this\s+number)\s+(?:on|to)\s+
        (?:the\s+|your\s+)?(?:do\s+not\s+call|dnc|opt[\s-]*out|no[\s-]*contact)\b
    """,
    re.IGNORECASE | re.VERBOSE,
)
_APOSTROPHE_TRANS = str.maketrans({"\u2018": "'", "\u2019": "'", "`": "'"})
_OPT_OUT_FOOTER = "\n\nReply STOP to opt out"
_OPT_OUT_FOOTER_STRIP_RE = re.compile(r"\s*reply\s+stop\s+to\s+opt\s+out\.?\s*$", re.IGNORECASE)
_BULK_INSERT_CHUNK_SIZE = 500
_ACTIVE_CAMPAIGN_STATUSES = ("scheduled", "waiting_window", "running")
_PAUSABLE_CAMPAIGN_STATUSES = ("scheduled", "waiting_window", "running")
_CANCELLABLE_CAMPAIGN_STATUSES = ("scheduled", "waiting_window", "running", "paused")


def _now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _compute_jittered_interval_seconds(rate_per_minute: int) -> float:
    """Return a jittered pacing delay around the base interval (never below 1.0s)."""
    base = 60.0 / max(1, int(rate_per_minute))
    max_jitter = min(3.0, base * 0.45)
    return max(1.0, base + random.uniform(-max_jitter, max_jitter))


def is_bulk_sms_opt_out_message(text: Optional[str]) -> bool:
    """Return True for standalone opt-out keywords or explicit do-not-contact phrases."""
    normalized = " ".join(str(text or "").translate(_APOSTROPHE_TRANS).split())
    if not normalized:
        return False
    return bool(_OPT_OUT_RE.match(normalized) or _OPT_OUT_PHRASE_RE.search(normalized))


def _skip_pending_recipients_for_opt_out(
    db: Session,
    sms_account_key: str,
    canonical_phone: str,
    now_utc: datetime,
) -> int:
    """Mark pending bulk SMS recipients for an opted-out phone as skipped_opted_out."""
    pending_rows = (
        db.query(BulkSmsRecipient)
        .join(BulkSmsCampaign, BulkSmsCampaign.id == BulkSmsRecipient.campaign_id)
        .filter(
            BulkSmsCampaign.sms_account_key == sms_account_key,
            BulkSmsRecipient.customer_phone == canonical_phone,
            BulkSmsRecipient.status == "pending",
        )
        .all()
    )
    if not pending_rows:
        return 0
    affected_campaign_ids = set()
    for recipient in pending_rows:
        recipient.status = "skipped_opted_out"
        recipient.updated_at = now_utc
        affected_campaign_ids.add(recipient.campaign_id)
    db.flush()
    campaigns = (
        db.query(BulkSmsCampaign)
        .filter(BulkSmsCampaign.id.in_(list(affected_campaign_ids)))
        .all()
    )
    for campaign in campaigns:
        _finalize_if_done(db, campaign, now_utc)
    db.flush()
    return len(pending_rows)


def is_bulk_sms_opted_out(db: Session, sms_account_key: str, customer_phone: str) -> bool:
    canonical_phone = canonical_phone_number(customer_phone)
    if not canonical_phone:
        return False
    return (
        db.query(BulkSmsOptOut.id)
        .filter(
            BulkSmsOptOut.sms_account_key == sms_account_key,
            BulkSmsOptOut.customer_phone == canonical_phone,
        )
        .first()
        is not None
    )


def record_bulk_sms_opt_out(
    db: Session,
    sms_account_key: str,
    customer_phone: str,
    *,
    source: str = "inbound_stop",
    trigger_text: Optional[str] = None,
) -> BulkSmsOptOut:
    canonical_phone = canonical_phone_number(customer_phone)
    if not canonical_phone:
        raise HTTPException(status_code=422, detail="Invalid phone number.")
    now_utc = _now_utc()
    existing = (
        db.query(BulkSmsOptOut)
        .filter(
            BulkSmsOptOut.sms_account_key == sms_account_key,
            BulkSmsOptOut.customer_phone == canonical_phone,
        )
        .first()
    )
    if existing:
        existing.source = source
        existing.trigger_text = trigger_text
        existing.opted_out_at = now_utc
        db.flush()
        _skip_pending_recipients_for_opt_out(db, sms_account_key, canonical_phone, now_utc)
        return existing

    row = BulkSmsOptOut(
        id=str(uuid.uuid4()),
        sms_account_key=sms_account_key,
        customer_phone=canonical_phone,
        source=source,
        trigger_text=trigger_text,
        opted_out_at=now_utc,
    )
    db.add(row)
    try:
        db.flush()
        _skip_pending_recipients_for_opt_out(db, sms_account_key, canonical_phone, now_utc)
        return row
    except IntegrityError:
        db.rollback()
        existing = (
            db.query(BulkSmsOptOut)
            .filter(
                BulkSmsOptOut.sms_account_key == sms_account_key,
                BulkSmsOptOut.customer_phone == canonical_phone,
            )
            .first()
        )
        if existing is None:
            raise
        _skip_pending_recipients_for_opt_out(db, sms_account_key, canonical_phone, now_utc)
        return existing


def remove_bulk_sms_opt_out(db: Session, sms_account_key: str, customer_phone: str) -> bool:
    canonical_phone = canonical_phone_number(customer_phone)
    if not canonical_phone:
        return False
    existing = (
        db.query(BulkSmsOptOut)
        .filter(
            BulkSmsOptOut.sms_account_key == sms_account_key,
            BulkSmsOptOut.customer_phone == canonical_phone,
        )
        .first()
    )
    if not existing:
        return False
    db.delete(existing)
    db.flush()
    return True


def list_bulk_sms_opt_outs(
    db: Session,
    *,
    sms_account_key: Optional[str] = None,
    limit: int = 100,
    offset: int = 0,
) -> Dict[str, Any]:
    clamped_limit = max(1, min(int(limit), 200))
    clamped_offset = max(0, int(offset))
    query = db.query(BulkSmsOptOut)
    if sms_account_key:
        query = query.filter(BulkSmsOptOut.sms_account_key == sms_account_key)
    total = query.count()
    rows = (
        query.order_by(BulkSmsOptOut.opted_out_at.desc(), BulkSmsOptOut.id.desc())
        .offset(clamped_offset)
        .limit(clamped_limit)
        .all()
    )
    return {
        "optOuts": [
            {
                "id": row.id,
                "smsAccountKey": row.sms_account_key,
                "customerPhone": row.customer_phone,
                "source": row.source,
                "triggerText": row.trigger_text,
                "optedOutAt": format_dt(row.opted_out_at),
            }
            for row in rows
        ],
        "total": total,
        "limit": clamped_limit,
        "offset": clamped_offset,
    }


def _parse_hhmm(value: str) -> time:
    hh, mm = value.split(":", 1)
    return time(int(hh), int(mm))


def _validate_window(window_start: Optional[str], window_end: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    start = (window_start or "").strip() or None
    end = (window_end or "").strip() or None
    if start is None and end is None:
        return None, None
    if start is None or end is None:
        raise HTTPException(
            status_code=422,
            detail="Both windowStartTime and windowEndTime must be provided together.",
        )
    if not _HHMM_RE.match(start) or not _HHMM_RE.match(end):
        raise HTTPException(
            status_code=422,
            detail="Window times must use 24-hour HH:MM format.",
        )
    if start >= end:
        raise HTTPException(
            status_code=422,
            detail="windowStartTime must be strictly earlier than windowEndTime.",
        )
    return start, end


def _parse_scheduled_start_at(raw_value: Optional[str]) -> Optional[datetime]:
    raw = (raw_value or "").strip()
    if not raw:
        return None
    if "T" not in raw and " " not in raw:
        raise HTTPException(
            status_code=422,
            detail="scheduledStartAt must include both date and time (ISO-8601).",
        )
    iso_candidate = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        parsed = datetime.fromisoformat(iso_candidate)
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail="scheduledStartAt must be a valid ISO-8601 datetime.",
        ) from exc
    if parsed.tzinfo is not None:
        return parsed.astimezone(timezone.utc).replace(tzinfo=None)
    return parsed.replace(tzinfo=HOBART_TZ).astimezone(timezone.utc).replace(tzinfo=None)


def _render_campaign_message(message: str, include_opt_out_footer: bool) -> str:
    rendered = message
    if include_opt_out_footer and "reply stop" not in rendered.lower():
        rendered = f"{rendered}{_OPT_OUT_FOOTER}"
    if len(rendered) > 1600:
        raise HTTPException(
            status_code=422,
            detail="Rendered message exceeds 1600 characters after adding the opt-out footer.",
        )
    return rendered


def _normalize_recipients(raw_recipients: List[str]) -> List[str]:
    mm = _dyn("mobilemessage_service", mobilemessage_service)
    recipients: List[str] = []
    invalid_positions: List[int] = []
    seen = set()
    for position, raw_phone in enumerate(raw_recipients, start=1):
        normalized = mm.normalize_sms_destination(raw_phone)
        if not normalized:
            invalid_positions.append(position)
            continue
        customer_phone = canonical_phone_number(normalized)
        if customer_phone and customer_phone not in seen:
            seen.add(customer_phone)
            recipients.append(customer_phone)

    if invalid_positions:
        shown = ", ".join(map(str, invalid_positions[:20]))
        if len(invalid_positions) > 20:
            shown = f"{shown} ... and {len(invalid_positions) - 20} more"
        raise HTTPException(
            status_code=422,
            detail=f"Invalid Australian mobile number on line or entry: {shown}.",
        )
    if not recipients:
        raise HTTPException(status_code=422, detail="Add at least one valid Australian mobile number.")
    return recipients


def _is_in_hobart_window(now_utc: datetime, window_start: str, window_end: str) -> bool:
    now_hobart = now_utc.replace(tzinfo=timezone.utc).astimezone(HOBART_TZ)
    current_t = now_hobart.time()
    return _parse_hhmm(window_start) <= current_t < _parse_hhmm(window_end)


def _next_window_open_utc(now_utc: datetime, window_start: str) -> datetime:
    now_hobart = now_utc.replace(tzinfo=timezone.utc).astimezone(HOBART_TZ)
    start_t = _parse_hhmm(window_start)
    target_date = now_hobart.date() if now_hobart.time() < start_t else (now_hobart.date() + timedelta(days=1))
    target_hobart = datetime.combine(target_date, start_t, tzinfo=HOBART_TZ)
    return target_hobart.astimezone(timezone.utc).replace(tzinfo=None)


def _compute_schedule_state(
    now_utc: datetime,
    scheduled_start_at: Optional[datetime],
    window_start_time: Optional[str],
    window_end_time: Optional[str],
    last_sent_at: Optional[datetime],
    rate_per_minute: int,
) -> Tuple[str, Optional[datetime]]:
    if scheduled_start_at is not None and scheduled_start_at > now_utc:
        return "scheduled", scheduled_start_at
    if window_start_time and window_end_time and not _is_in_hobart_window(now_utc, window_start_time, window_end_time):
        next_open = _next_window_open_utc(now_utc, window_start_time)
        return "waiting_window", max(scheduled_start_at or now_utc, next_open)
    interval_seconds = 60.0 / max(1, rate_per_minute)
    if last_sent_at is not None:
        due_at = last_sent_at + timedelta(seconds=interval_seconds)
        if due_at > now_utc:
            return "running", due_at
    return "running", now_utc


def _serialize_campaign_summary(campaign: BulkSmsCampaign) -> Dict[str, Any]:
    pending_count = max(
        0,
        int(campaign.total_recipients)
        - int(campaign.sent_count)
        - int(campaign.failed_count)
        - int(campaign.skipped_count),
    )
    return {
        "id": campaign.id,
        "clientRequestId": campaign.client_request_id,
        "smsAccountKey": campaign.sms_account_key,
        "message": campaign.message,
        "renderedMessage": campaign.rendered_message,
        "includeOptOutFooter": bool(campaign.include_opt_out_footer),
        "hideFromThread": bool(campaign.hide_from_thread),
        "ratePerMinute": int(campaign.rate_per_minute),
        "scheduledStartAt": format_dt(campaign.scheduled_start_at),
        "windowStartTime": campaign.window_start_time,
        "windowEndTime": campaign.window_end_time,
        "status": campaign.status,
        "totalRecipients": int(campaign.total_recipients),
        "sentCount": int(campaign.sent_count),
        "failedCount": int(campaign.failed_count),
        "skippedCount": int(campaign.skipped_count),
        "pendingCount": pending_count,
        "lastSentAt": format_dt(campaign.last_sent_at),
        "nextSendAt": format_dt(campaign.next_send_at),
        "createdAt": format_dt(campaign.created_at),
        "updatedAt": format_dt(campaign.updated_at),
        "completedAt": format_dt(campaign.completed_at),
    }


def _recompute_campaign_counts(db: Session, campaign: BulkSmsCampaign) -> Tuple[int, int, int, int]:
    rows = (
        db.query(BulkSmsRecipient.status, func.count(BulkSmsRecipient.id))
        .filter(BulkSmsRecipient.campaign_id == campaign.id)
        .group_by(BulkSmsRecipient.status)
        .all()
    )
    counts = {status_name: int(count_val) for status_name, count_val in rows}
    sent_count = counts.get("sent", 0)
    failed_count = counts.get("failed", 0)
    skipped_count = (
        counts.get("skipped_opted_out", 0)
        + counts.get("skipped_blocked", 0)
        + counts.get("cancelled", 0)
    )
    remaining_active = counts.get("pending", 0) + counts.get("sending", 0)
    campaign.sent_count = sent_count
    campaign.failed_count = failed_count
    campaign.skipped_count = skipped_count
    return sent_count, failed_count, skipped_count, remaining_active


def create_bulk_sms_campaign(db: Session, payload: BulkSmsSendInput) -> Dict[str, Any]:
    """Validate, deduplicate, pre-filter opt-outs/blocks, and persist a bulk SMS campaign."""
    recipients = _normalize_recipients(payload.recipients)
    window_start_time, window_end_time = _validate_window(payload.windowStartTime, payload.windowEndTime)
    scheduled_start_at = _parse_scheduled_start_at(payload.scheduledStartAt)
    rendered_message = _render_campaign_message(payload.message, bool(payload.includeOptOutFooter))

    existing = (
        db.query(BulkSmsCampaign)
        .filter(BulkSmsCampaign.client_request_id == payload.clientRequestId)
        .first()
    )
    if existing:
        summary = _serialize_campaign_summary(existing)
        summary["duplicate"] = True
        return summary

    opted_out_phones = {
        row[0]
        for row in db.query(BulkSmsOptOut.customer_phone)
        .filter(BulkSmsOptOut.sms_account_key == payload.smsAccountKey)
        .all()
    }
    blocked_phones = {
        row[0]
        for row in db.query(BlockedContact.customer_phone)
        .filter(BlockedContact.sms_account_key == payload.smsAccountKey)
        .all()
    }

    now_utc = _now_utc()
    recipient_mappings: List[Dict[str, Any]] = []
    skipped_count = 0
    pending_count = 0
    campaign_id = str(uuid.uuid4())

    for position, customer_phone in enumerate(recipients, start=1):
        if customer_phone in opted_out_phones:
            r_status = "skipped_opted_out"
            skipped_count += 1
        elif customer_phone in blocked_phones:
            r_status = "skipped_blocked"
            skipped_count += 1
        else:
            r_status = "pending"
            pending_count += 1
        recipient_mappings.append({
            "id": str(uuid.uuid4()),
            "campaign_id": campaign_id,
            "customer_phone": customer_phone,
            "position": position,
            "status": r_status,
            "attempt_count": 0,
            "updated_at": now_utc,
        })

    if pending_count == 0:
        initial_status = "completed"
        next_send_at = None
        completed_at = now_utc
    else:
        initial_status, next_send_at = _compute_schedule_state(
            now_utc,
            scheduled_start_at,
            window_start_time,
            window_end_time,
            last_sent_at=None,
            rate_per_minute=payload.ratePerMinute,
        )
        completed_at = None

    campaign = BulkSmsCampaign(
        id=campaign_id,
        client_request_id=payload.clientRequestId,
        sms_account_key=payload.smsAccountKey,
        message=payload.message,
        rendered_message=rendered_message,
        include_opt_out_footer=bool(payload.includeOptOutFooter),
        hide_from_thread=bool(payload.hideFromThread),
        rate_per_minute=int(payload.ratePerMinute),
        scheduled_start_at=scheduled_start_at,
        window_start_time=window_start_time,
        window_end_time=window_end_time,
        status=initial_status,
        total_recipients=len(recipients),
        sent_count=0,
        failed_count=0,
        skipped_count=skipped_count,
        last_sent_at=None,
        next_send_at=next_send_at,
        created_at=now_utc,
        updated_at=now_utc,
        completed_at=completed_at,
    )
    db.add(campaign)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        existing = (
            db.query(BulkSmsCampaign)
            .filter(BulkSmsCampaign.client_request_id == payload.clientRequestId)
            .first()
        )
        if existing:
            summary = _serialize_campaign_summary(existing)
            summary["duplicate"] = True
            return summary
        raise

    for offset in range(0, len(recipient_mappings), _BULK_INSERT_CHUNK_SIZE):
        chunk = recipient_mappings[offset : offset + _BULK_INSERT_CHUNK_SIZE]
        db.bulk_insert_mappings(BulkSmsRecipient, chunk)

    db.commit()
    db.refresh(campaign)
    summary = _serialize_campaign_summary(campaign)
    summary["duplicate"] = False
    return summary


def _record_bulk_sms_in_thread(
    db: Session,
    campaign: BulkSmsCampaign,
    recipient: BulkSmsRecipient,
    dispatch_result: Any,
    idempotency_key: str,
    sent_at: datetime,
) -> None:
    mm = _dyn("mobilemessage_service", mobilemessage_service)
    thread = (
        db.query(Thread)
        .filter(
            Thread.sms_account_key == campaign.sms_account_key,
            Thread.customer_phone == recipient.customer_phone,
        )
        .first()
    )
    if not thread:
        thread = Thread(
            id=str(uuid.uuid4()),
            customer_phone=recipient.customer_phone,
            sms_account_key=campaign.sms_account_key,
            state="auto-reply",
            priority="medium",
            sla_due_at=sent_at + timedelta(hours=24),
            unread_count=0,
            created_at=sent_at,
            updated_at=sent_at,
        )
        db.add(thread)
        db.flush()

    outbound_msg = Message(
        id=idempotency_key,
        thread_id=thread.id,
        role="agent",
        text=campaign.rendered_message,
        provider_message_id=f"bulk-send:{campaign.client_request_id}",
        at=sent_at,
    )
    mm.apply_gateway_dispatch_metadata(outbound_msg, dispatch_result)
    db.add(outbound_msg)
    db.add(
        ThreadEvent(
            id=str(uuid.uuid4()),
            thread_id=thread.id,
            type="bulk-sms-sent",
            agent_id="settings-bulk-sms",
            meta=json.dumps({
                "request_id": campaign.client_request_id,
                "campaign_id": campaign.id,
            }),
            at=sent_at,
        )
    )
    thread.updated_at = sent_at
    thread.unread_count = 0


def _finalize_if_done(db: Session, campaign: BulkSmsCampaign, now_utc: datetime) -> bool:
    _, failed_count, _, remaining_active = _recompute_campaign_counts(db, campaign)
    if remaining_active == 0:
        if campaign.status not in ("paused", "cancelled"):
            campaign.status = "completed_with_failures" if failed_count > 0 else "completed"
            campaign.completed_at = now_utc
            campaign.next_send_at = None
        campaign.updated_at = now_utc
        return True
    return False


def process_bulk_sms_tick() -> int:
    """Process one pacing tick across active bulk SMS campaigns. Returns dispatches attempted."""
    session_factory = _dyn("SessionLocal", SessionLocal)
    mm = _dyn("mobilemessage_service", mobilemessage_service)
    send_lock = _dyn("OUTBOUND_SMS_SEND_LOCK", OUTBOUND_SMS_SEND_LOCK)
    dispatched = 0
    db = session_factory()
    try:
        campaigns = (
            db.query(BulkSmsCampaign)
            .filter(BulkSmsCampaign.status.in_(list(_ACTIVE_CAMPAIGN_STATUSES)))
            .order_by(BulkSmsCampaign.created_at.asc())
            .all()
        )
        for campaign in campaigns:
            now_utc = _now_utc()
            db.refresh(campaign)
            if campaign.status not in _ACTIVE_CAMPAIGN_STATUSES:
                continue

            if campaign.scheduled_start_at is not None and campaign.scheduled_start_at > now_utc:
                campaign.status = "scheduled"
                campaign.next_send_at = campaign.scheduled_start_at
                campaign.updated_at = now_utc
                db.commit()
                continue

            if (
                campaign.window_start_time
                and campaign.window_end_time
                and not _is_in_hobart_window(now_utc, campaign.window_start_time, campaign.window_end_time)
            ):
                next_open = _next_window_open_utc(now_utc, campaign.window_start_time)
                campaign.status = "waiting_window"
                campaign.next_send_at = max(campaign.scheduled_start_at or now_utc, next_open)
                campaign.updated_at = now_utc
                db.commit()
                continue

            interval_seconds = 60.0 / max(1, int(campaign.rate_per_minute))
            due_at: Optional[datetime] = None
            if campaign.next_send_at is not None and campaign.next_send_at > now_utc:
                due_at = campaign.next_send_at
            elif campaign.last_sent_at is not None and campaign.next_send_at is None:
                fallback_due_at = campaign.last_sent_at + timedelta(seconds=interval_seconds)
                if fallback_due_at > now_utc:
                    due_at = fallback_due_at
            if due_at is not None:
                campaign.status = "running"
                campaign.next_send_at = due_at
                campaign.updated_at = now_utc
                db.commit()
                continue

            campaign.status = "running"
            campaign.updated_at = now_utc
            db.commit()

            while True:
                db.refresh(campaign)
                if campaign.status not in _ACTIVE_CAMPAIGN_STATUSES:
                    break

                recipient = (
                    db.query(BulkSmsRecipient)
                    .filter(
                        BulkSmsRecipient.campaign_id == campaign.id,
                        BulkSmsRecipient.status == "pending",
                    )
                    .order_by(BulkSmsRecipient.position.asc(), BulkSmsRecipient.id.asc())
                    .first()
                )
                if not recipient:
                    _finalize_if_done(db, campaign, _now_utc())
                    db.commit()
                    break

                if is_bulk_sms_opted_out(db, campaign.sms_account_key, recipient.customer_phone):
                    skip_now = _now_utc()
                    recipient.status = "skipped_opted_out"
                    recipient.updated_at = skip_now
                    _finalize_if_done(db, campaign, skip_now)
                    db.commit()
                    continue

                blocked = (
                    db.query(BlockedContact.id)
                    .filter(
                        BlockedContact.sms_account_key == campaign.sms_account_key,
                        BlockedContact.customer_phone == recipient.customer_phone,
                    )
                    .first()
                    is not None
                )
                if blocked:
                    skip_now = _now_utc()
                    recipient.status = "skipped_blocked"
                    recipient.updated_at = skip_now
                    _finalize_if_done(db, campaign, skip_now)
                    db.commit()
                    continue

                # Commit transitional 'sending' state BEFORE acquiring OUTBOUND_SMS_SEND_LOCK
                sending_now = _now_utc()
                recipient.status = "sending"
                recipient.attempt_count = int(recipient.attempt_count or 0) + 1
                recipient.updated_at = sending_now
                db.commit()

                idempotency_key = str(
                    uuid.uuid5(
                        uuid.NAMESPACE_URL,
                        f"assistant-ui:bulk-sms:{campaign.id}:{recipient.id}:{recipient.attempt_count}",
                    )
                )
                with send_lock:
                    dispatch_result = mm.send_sms(
                        recipient.customer_phone,
                        campaign.rendered_message,
                        idempotency_key=idempotency_key,
                        account_key=campaign.sms_account_key,
                    )
                delivery_failure = mm.delivery_error(dispatch_result)
                send_now = _now_utc()
                dispatched += 1

                if delivery_failure:
                    recipient.status = "failed"
                    recipient.error = delivery_failure[:300]
                    recipient.updated_at = send_now
                else:
                    recipient.status = "sent"
                    recipient.error = None
                    recipient.sent_at = send_now
                    recipient.updated_at = send_now
                    recipient.provider_message_id = f"bulk-campaign:{campaign.id}:{recipient.id}"
                    if isinstance(dispatch_result, dict):
                        gw_id = str(dispatch_result.get("gatewayMessageId") or "").strip()
                        if gw_id:
                            recipient.gateway_message_id = gw_id
                    if not campaign.hide_from_thread:
                        _record_bulk_sms_in_thread(
                            db, campaign, recipient, dispatch_result, idempotency_key, send_now
                        )

                # Re-read campaign status so concurrent pause/cancel is never overwritten
                db.refresh(campaign)
                if not delivery_failure:
                    campaign.last_sent_at = send_now
                _, failed_count, _, remaining_active = _recompute_campaign_counts(db, campaign)
                if campaign.status not in ("paused", "cancelled"):
                    if remaining_active == 0:
                        campaign.status = "completed_with_failures" if failed_count > 0 else "completed"
                        campaign.completed_at = send_now
                        campaign.next_send_at = None
                    else:
                        campaign.status = "running"
                        delay_seconds = _compute_jittered_interval_seconds(campaign.rate_per_minute)
                        campaign.next_send_at = send_now + timedelta(seconds=delay_seconds)
                campaign.updated_at = send_now
                db.commit()
                break
    except Exception:
        db.rollback()
        logger.exception("Error during process_bulk_sms_tick")
    finally:
        db.close()
    return dispatched


def recover_interrupted_bulk_sms_recipients() -> int:
    """Mark any orphaned 'sending' recipients from a crash/restart as failed."""
    session_factory = _dyn("SessionLocal", SessionLocal)
    db = session_factory()
    recovered = 0
    try:
        orphaned = (
            db.query(BulkSmsRecipient)
            .filter(BulkSmsRecipient.status == "sending")
            .all()
        )
        if not orphaned:
            return 0
        now_utc = _now_utc()
        affected_campaign_ids = set()
        for recipient in orphaned:
            recipient.status = "failed"
            recipient.error = "Interrupted by server restart during send; verify delivery before retrying"
            recipient.updated_at = now_utc
            affected_campaign_ids.add(recipient.campaign_id)
            recovered += 1
        db.flush()

        for cid in affected_campaign_ids:
            campaign = db.query(BulkSmsCampaign).filter(BulkSmsCampaign.id == cid).first()
            if campaign is None:
                continue
            _finalize_if_done(db, campaign, now_utc)
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Error during recover_interrupted_bulk_sms_recipients")
    finally:
        db.close()
    return recovered


async def start_bulk_sms_worker() -> None:
    """Background 1-second pacing loop for bulk SMS campaigns."""
    while True:
        try:
            await asyncio.to_thread(process_bulk_sms_tick)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Bulk SMS worker tick failed")
        await asyncio.sleep(1.0)


def list_bulk_sms_campaigns(
    db: Session,
    *,
    limit: int = 50,
    offset: int = 0,
) -> Dict[str, Any]:
    clamped_limit = max(1, min(int(limit), 200))
    clamped_offset = max(0, int(offset))
    query = db.query(BulkSmsCampaign)
    total = query.count()
    rows = (
        query.order_by(BulkSmsCampaign.created_at.desc(), BulkSmsCampaign.id.desc())
        .offset(clamped_offset)
        .limit(clamped_limit)
        .all()
    )
    return {
        "campaigns": [_serialize_campaign_summary(c) for c in rows],
        "total": total,
        "limit": clamped_limit,
        "offset": clamped_offset,
    }


def get_bulk_sms_campaign_detail(
    db: Session,
    campaign_id: str,
    *,
    limit: int = 50,
    offset: int = 0,
    status_filter: Optional[str] = None,
) -> Dict[str, Any]:
    if limit < 1 or limit > 200:
        raise HTTPException(status_code=422, detail="limit must be between 1 and 200.")
    if offset < 0:
        raise HTTPException(status_code=422, detail="offset must be >= 0.")

    campaign = db.query(BulkSmsCampaign).filter(BulkSmsCampaign.id == campaign_id).first()
    if not campaign:
        raise HTTPException(status_code=404, detail="Bulk SMS campaign not found.")

    r_query = db.query(BulkSmsRecipient).filter(BulkSmsRecipient.campaign_id == campaign_id)
    if status_filter:
        r_query = r_query.filter(BulkSmsRecipient.status == status_filter)
    recipients_total = r_query.count()
    recipients = (
        r_query.order_by(BulkSmsRecipient.position.asc(), BulkSmsRecipient.id.asc())
        .offset(offset)
        .limit(limit)
        .all()
    )
    detail = _serialize_campaign_summary(campaign)
    detail["recipients"] = [
        {
            "id": r.id,
            "customerPhone": r.customer_phone,
            "status": r.status,
            "error": r.error,
            "providerMessageId": r.provider_message_id,
            "gatewayMessageId": r.gateway_message_id,
            "attemptCount": int(r.attempt_count),
            "sentAt": format_dt(r.sent_at),
            "updatedAt": format_dt(r.updated_at),
        }
        for r in recipients
    ]
    detail["recipientsTotal"] = recipients_total
    detail["limit"] = limit
    detail["offset"] = offset
    return detail


def pause_bulk_sms_campaign(db: Session, campaign_id: str) -> Dict[str, Any]:
    campaign = db.query(BulkSmsCampaign).filter(BulkSmsCampaign.id == campaign_id).first()
    if not campaign:
        raise HTTPException(status_code=404, detail="Bulk SMS campaign not found.")
    if campaign.status not in _PAUSABLE_CAMPAIGN_STATUSES:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot pause campaign in status '{campaign.status}'.",
        )
    now_utc = _now_utc()
    campaign.status = "paused"
    campaign.next_send_at = None
    campaign.updated_at = now_utc
    db.commit()
    db.refresh(campaign)
    return _serialize_campaign_summary(campaign)


def resume_bulk_sms_campaign(db: Session, campaign_id: str) -> Dict[str, Any]:
    campaign = db.query(BulkSmsCampaign).filter(BulkSmsCampaign.id == campaign_id).first()
    if not campaign:
        raise HTTPException(status_code=404, detail="Bulk SMS campaign not found.")
    if campaign.status != "paused":
        raise HTTPException(
            status_code=409,
            detail=f"Cannot resume campaign in status '{campaign.status}'.",
        )
    now_utc = _now_utc()
    _, failed_count, _, remaining_active = _recompute_campaign_counts(db, campaign)
    if remaining_active == 0:
        campaign.status = "completed_with_failures" if failed_count > 0 else "completed"
        campaign.completed_at = now_utc
        campaign.next_send_at = None
    else:
        next_status, next_send_at = _compute_schedule_state(
            now_utc,
            campaign.scheduled_start_at,
            campaign.window_start_time,
            campaign.window_end_time,
            campaign.last_sent_at,
            int(campaign.rate_per_minute),
        )
        campaign.status = next_status
        campaign.next_send_at = next_send_at
    campaign.updated_at = now_utc
    db.commit()
    db.refresh(campaign)
    return _serialize_campaign_summary(campaign)


def cancel_bulk_sms_campaign(db: Session, campaign_id: str) -> Dict[str, Any]:
    campaign = db.query(BulkSmsCampaign).filter(BulkSmsCampaign.id == campaign_id).first()
    if not campaign:
        raise HTTPException(status_code=404, detail="Bulk SMS campaign not found.")
    if campaign.status not in _CANCELLABLE_CAMPAIGN_STATUSES:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot cancel campaign in status '{campaign.status}'.",
        )
    now_utc = _now_utc()
    (
        db.query(BulkSmsRecipient)
        .filter(
            BulkSmsRecipient.campaign_id == campaign.id,
            BulkSmsRecipient.status == "pending",
        )
        .update({"status": "cancelled", "updated_at": now_utc}, synchronize_session=False)
    )
    db.flush()
    _recompute_campaign_counts(db, campaign)
    campaign.status = "cancelled"
    campaign.next_send_at = None
    campaign.completed_at = now_utc
    campaign.updated_at = now_utc
    db.commit()
    db.refresh(campaign)
    return _serialize_campaign_summary(campaign)


def retry_failed_bulk_sms_campaign(db: Session, campaign_id: str) -> Dict[str, Any]:
    campaign = db.query(BulkSmsCampaign).filter(BulkSmsCampaign.id == campaign_id).first()
    if not campaign:
        raise HTTPException(status_code=404, detail="Bulk SMS campaign not found.")
    if campaign.status in _ACTIVE_CAMPAIGN_STATUSES:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot retry failed recipients while campaign is '{campaign.status}'.",
        )
    now_utc = _now_utc()
    updated = (
        db.query(BulkSmsRecipient)
        .filter(
            BulkSmsRecipient.campaign_id == campaign.id,
            BulkSmsRecipient.status == "failed",
        )
        .update({"status": "pending", "error": None, "updated_at": now_utc}, synchronize_session=False)
    )
    if not updated:
        raise HTTPException(status_code=409, detail="No failed recipients to retry.")
    db.flush()
    _recompute_campaign_counts(db, campaign)
    next_status, next_send_at = _compute_schedule_state(
        now_utc,
        campaign.scheduled_start_at,
        campaign.window_start_time,
        campaign.window_end_time,
        campaign.last_sent_at,
        int(campaign.rate_per_minute),
    )
    campaign.status = next_status
    campaign.next_send_at = next_send_at
    campaign.completed_at = None
    campaign.updated_at = now_utc
    db.commit()
    db.refresh(campaign)
    return _serialize_campaign_summary(campaign)


def _format_hobart_campaign_timestamp(dt: Optional[datetime]) -> str:
    if dt is None:
        return "recently"
    aware_utc = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return aware_utc.astimezone(HOBART_TZ).strftime("%a %d %b at %I:%M %p")


def _strip_opt_out_footer_for_context(text: Optional[str]) -> str:
    cleaned = _OPT_OUT_FOOTER_STRIP_RE.sub("", str(text or "")).strip()
    return cleaned


def has_recent_bulk_sms_sent_to_phone(
    db: Session,
    sms_account_key: str,
    customer_phone: str,
    *,
    lookback_days: int = 14,
) -> bool:
    """Return True if a bulk SMS campaign was recently sent to customer_phone on sms_account_key."""
    canonical_phone = canonical_phone_number(customer_phone)
    if not canonical_phone or not sms_account_key:
        return False
    cutoff = _now_utc() - timedelta(days=lookback_days)
    return (
        db.query(BulkSmsRecipient.id)
        .join(BulkSmsCampaign, BulkSmsRecipient.campaign_id == BulkSmsCampaign.id)
        .filter(
            BulkSmsCampaign.sms_account_key == sms_account_key,
            BulkSmsRecipient.customer_phone == canonical_phone,
            BulkSmsRecipient.status == "sent",
            BulkSmsRecipient.sent_at >= cutoff,
        )
        .first()
        is not None
    )


def build_recent_bulk_campaign_context(
    db: Session,
    sms_account_key: str,
    customer_phone: str,
    *,
    recipient_lookback_days: int = 14,
    general_lookback_days: int = 7,
) -> str:
    """Build prompt context describing recent outbound bulk SMS campaigns for this customer or line."""
    if not sms_account_key:
        return ""
    now_utc = _now_utc()
    canonical_phone = canonical_phone_number(customer_phone)

    if canonical_phone:
        recipient_cutoff = now_utc - timedelta(days=recipient_lookback_days)
        direct_rows = (
            db.query(BulkSmsCampaign.rendered_message, BulkSmsCampaign.message, BulkSmsRecipient.sent_at)
            .join(BulkSmsRecipient, BulkSmsRecipient.campaign_id == BulkSmsCampaign.id)
            .filter(
                BulkSmsCampaign.sms_account_key == sms_account_key,
                BulkSmsRecipient.customer_phone == canonical_phone,
                BulkSmsRecipient.status == "sent",
                BulkSmsRecipient.sent_at >= recipient_cutoff,
            )
            .order_by(BulkSmsRecipient.sent_at.desc(), BulkSmsCampaign.created_at.desc())
            .limit(3)
            .all()
        )
        if direct_rows:
            lines = [
                "[Recent Outbound Bulk SMS Campaign Context]",
                (
                    "You recently sent this customer the following message (hidden from the inbox thread "
                    "if hide-from-thread was enabled). Treat their reply as a natural response to it; "
                    "never refer to it as a 'bulk SMS', 'campaign', or 'blast'."
                ),
            ]
            for rendered_message, raw_message, sent_at in direct_rows:
                preview = _strip_opt_out_footer_for_context(rendered_message or raw_message)
                if preview:
                    lines.append(f'- Sent {_format_hobart_campaign_timestamp(sent_at)}: "{preview}"')
            return "\n".join(lines) if len(lines) > 2 else ""

    general_cutoff = now_utc - timedelta(days=general_lookback_days)
    general_rows = (
        db.query(BulkSmsCampaign.rendered_message, BulkSmsCampaign.message, BulkSmsCampaign.last_sent_at)
        .filter(
            BulkSmsCampaign.sms_account_key == sms_account_key,
            BulkSmsCampaign.sent_count > 0,
            BulkSmsCampaign.last_sent_at >= general_cutoff,
        )
        .order_by(BulkSmsCampaign.last_sent_at.desc(), BulkSmsCampaign.created_at.desc())
        .limit(2)
        .all()
    )
    if not general_rows:
        return ""

    lines = [
        "[Recent Outbound Bulk SMS Campaign Context]",
        (
            "A recent announcement/promo message was sent to clients on this line (this specific number "
            "was not matched as a direct recipient, so only reference it if the customer brings it up)."
        ),
    ]
    for rendered_message, raw_message, last_sent_at in general_rows:
        preview = _strip_opt_out_footer_for_context(rendered_message or raw_message)
        if preview:
            lines.append(f'- Sent {_format_hobart_campaign_timestamp(last_sent_at)}: "{preview}"')
    return "\n".join(lines) if len(lines) > 2 else ""


__all__ = [
    "HOBART_TZ",
    "_compute_jittered_interval_seconds",
    "is_bulk_sms_opt_out_message",
    "is_bulk_sms_opted_out",
    "record_bulk_sms_opt_out",
    "remove_bulk_sms_opt_out",
    "list_bulk_sms_opt_outs",
    "has_recent_bulk_sms_sent_to_phone",
    "build_recent_bulk_campaign_context",
    "create_bulk_sms_campaign",
    "process_bulk_sms_tick",
    "recover_interrupted_bulk_sms_recipients",
    "start_bulk_sms_worker",
    "list_bulk_sms_campaigns",
    "get_bulk_sms_campaign_detail",
    "pause_bulk_sms_campaign",
    "resume_bulk_sms_campaign",
    "cancel_bulk_sms_campaign",
    "retry_failed_bulk_sms_campaign",
]
