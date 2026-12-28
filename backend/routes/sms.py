"""SMS webhook, simulator, and confirmation settings routes."""

from __future__ import annotations

import asyncio
import base64
from datetime import datetime, timezone, timedelta
import hmac
import json
import logging
import os
import re
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Request, BackgroundTasks, Response
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

try:
    from backend.core.config import PROMPTS_DIR
    from backend.core.database import get_db, init_db
    from backend.core.clients import mobilemessage_service, canonical_phone_number
    from backend.core.utils import _dyn
    from backend.models.domain import Thread, Message, OutboundQueueMessage, DeviceTelemetry, EmergencyEvent
    from backend.schemas.domain import (
        WebhookSMSInput, AdminSmsSimulationInput, SmsConfirmationInput,
        RetryFailedOutboundSmsInput,
    )
    from backend.services.arrival_service import normalize_simulator_customer_phone
    from backend.services.sms_service import (
        get_configured_own_phone_numbers,
        is_allowed_au_mobile_sender,
        process_inbound_sms,
        run_sms_reply_logic,
    )
    from backend.services.relay_service import trigger_gateway_wakeup
    from backend.services.sms_retry_service import retry_failed_outbound_sms
except ImportError:
    from core.config import PROMPTS_DIR
    from core.database import get_db, init_db
    from core.clients import mobilemessage_service, canonical_phone_number
    from core.utils import _dyn
    from models.domain import Thread, Message, OutboundQueueMessage, DeviceTelemetry, EmergencyEvent
    from schemas.domain import (
        WebhookSMSInput, AdminSmsSimulationInput, SmsConfirmationInput,
        RetryFailedOutboundSmsInput,
    )
    from services.arrival_service import normalize_simulator_customer_phone
    from services.sms_service import (
        get_configured_own_phone_numbers,
        is_allowed_au_mobile_sender,
        process_inbound_sms,
        run_sms_reply_logic,
    )
    try:
        from backend.services.relay_service import trigger_gateway_wakeup
    except ImportError:
        from services.relay_service import trigger_gateway_wakeup
    from services.sms_retry_service import retry_failed_outbound_sms

router = APIRouter()


def _require_admin_role(request: Request) -> None:
    if getattr(getattr(request, "state", None), "auth_role", None) != "admin":
        raise HTTPException(status_code=403, detail="Admin access required.")


@router.post("/api/admin/sms/retry-failures")
def retry_recent_sms_failures(
    request: Request,
    payload: RetryFailedOutboundSmsInput,
    db: Session = Depends(get_db),
):
    """Dry-run or execute a bounded, one-shot retry for an incident window."""
    _require_admin_role(request)
    return retry_failed_outbound_sms(
        db,
        _dyn("mobilemessage_service", mobilemessage_service),
        incident_start=payload.incidentStart,
        incident_end=payload.incidentEnd,
        limit=payload.limit,
        dry_run=payload.dryRun,
    )

@router.post("/webhooks/sms")
def webhook_sms(payload: WebhookSMSInput, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    ms = _dyn("mobilemessage_service", mobilemessage_service)
    supplied_destination = (payload.to or "").strip()
    matched_account = ms.matched_account_key_for_inbound_number(supplied_destination)
    if not supplied_destination or not matched_account:
        print("[Webhook Rejected] Inbound destination is not assigned to an enabled SMS account.")
        raise HTTPException(status_code=422, detail="Inbound SMS destination is not configured.")
    # An inbound message can enter only through an explicitly configured line.
    # Missing, malformed, or unknown destinations must never default to primary.
    if not is_allowed_au_mobile_sender(payload.from_phone):
        logger.warning(
            "[Inbound SMS Ignored] Rejected non-AU-mobile sender=%r on /webhooks/sms",
            payload.from_phone,
        )
        return {"status": "ignored", "reason": "invalid_sender_prefix"}

    canonical_fn = _dyn("canonical_phone_number", canonical_phone_number)
    from_phone = canonical_fn(payload.from_phone)
    to_phone = (
        canonical_fn(supplied_destination)
        if len(re.sub(r"\D", "", supplied_destination)) >= 8
        else ""
    )
    own_numbers = get_configured_own_phone_numbers(ms)
    if from_phone and (from_phone == to_phone or from_phone in own_numbers):
        logger.warning(
            "[Inbound SMS Ignored] Rejected self-sender=%s on /webhooks/sms",
            from_phone,
        )
        return {"status": "ignored", "reason": "self_sender"}

    process_fn = _dyn("process_inbound_sms", process_inbound_sms)
    return process_fn(payload, background_tasks, db, matched_account)




IPHONE_SENDER_FIELDS = ("sender", "from", "phone", "from_phone", "phonenumber", "phone_number", "contact", "source")
IPHONE_BODY_FIELDS = ("message", "body", "text", "msg", "content")
ALLOWED_INBOUND_GATEWAY_EVENTS = frozenset({"sms:received", "mms:downloaded"})
_INBOUND_CARRIER_TAG_SUFFIX_RE = re.compile(r"\*/=[A-Za-z0-9+/=_-]{4,16}\s*$")


def _extract_mms_body(lookup: Dict[str, Any]) -> Optional[str]:
    """Extract readable body text from an mms:downloaded webhook payload."""
    parts: List[str] = []

    subject = lookup.get("subject")
    if subject is not None and str(subject).strip():
        parts.append(str(subject).strip())

    attachments = lookup.get("attachments")
    if isinstance(attachments, list):
        for attachment in attachments:
            if not isinstance(attachment, dict):
                continue
            content_type = str(
                attachment.get("contentType") or attachment.get("content_type") or ""
            ).strip().lower()
            if not content_type.startswith("text/plain"):
                continue
            raw_data = attachment.get("data")
            if raw_data is None or not str(raw_data).strip():
                continue
            try:
                decoded = base64.b64decode(
                    re.sub(r"\s+", "", str(raw_data)), validate=True
                ).decode("utf-8")
            except Exception as exc:
                logger.warning(
                    "[Inbound MMS] Failed to base64-decode text/plain attachment: %s",
                    exc,
                )
                continue
            if decoded.strip():
                parts.append(decoded.strip())

    if parts:
        return "\n".join(parts)

    if isinstance(attachments, list) and len(attachments) > 0:
        return "[MMS attachment received]"

    return None


@router.get("/webhook/inbound")
@router.get("/weebhook/inbound")
@router.get("/webhook")
@router.get("/weebhook")
def get_iphone_shortcuts_inbound_info():
    return {
        "status": "ok",
        "endpoint": "inbound_sms_webhook",
        "supported_methods": ["POST"],
        "message": "Inbound SMS webhook is active. Post JSON or form data with sender/message.",
    }


_inbound_dedupe_cache: Dict[Tuple[str, str], float] = {}
_inbound_dedupe_lock = threading.Lock()


@router.post("/webhook/inbound")
@router.post("/weebhook/inbound")
@router.post("/weebhook")
@router.post("/webhook")
async def iphone_shortcuts_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    content_type = request.headers.get("content-type", "").lower()
    data: Dict[str, Any] = {}
    if "application/json" in content_type:
        try:
            data = await request.json()
        except Exception:
            data = {}
    elif "application/x-www-form-urlencoded" in content_type or "multipart/form-data" in content_type:
        try:
            form = await request.form()
            data = dict(form)
        except Exception:
            data = {}
    else:
        try:
            data = await request.json()
        except Exception:
            try:
                form = await request.form()
                data = dict(form)
            except Exception:
                data = {}

    if not isinstance(data, dict):
        data = {}

    inner = data.get("payload")
    if isinstance(inner, dict):
        merged = dict(data)
        merged.update(inner)
        data = merged

    lookup = {str(k).lower(): v for k, v in data.items()}

    ms = _dyn("mobilemessage_service", mobilemessage_service)
    gw_cfg = ms.load_config() if hasattr(ms, "load_config") else {}
    if not gw_cfg.get("androidGatewayEnabled", True):
        return {"status": "ignored", "reason": "android_gateway_disabled"}

    expected_secret = str(gw_cfg.get("androidGatewayWebhookSecret") or "").strip()
    if expected_secret:
        auth_header = request.headers.get("authorization", "").strip()
        bearer_secret = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
        supplied_secret = (
            request.headers.get("x-webhook-secret")
            or request.headers.get("x-gateway-secret")
            or bearer_secret
            or request.query_params.get("secret")
            or request.query_params.get("webhook_secret")
            or str(lookup.get("secret") or lookup.get("webhooksecret") or lookup.get("webhook_secret") or "")
        ).strip()
        if not supplied_secret or not hmac.compare_digest(supplied_secret, expected_secret):
            raise HTTPException(status_code=401, detail="Invalid inbound webhook secret.")

    event_val = lookup.get("event")
    if event_val and str(event_val).strip().lower() not in ALLOWED_INBOUND_GATEWAY_EVENTS:
        return {"status": "ignored", "event": event_val}

    raw_sender: Optional[str] = None
    for key in IPHONE_SENDER_FIELDS:
        val = lookup.get(key)
        if val is not None and str(val).strip():
            val_str = str(val).strip()
            if key == "source" and val_str.lower() in ("ios_shortcut", "android", "shortcut", "relay"):
                continue
            raw_sender = val_str
            break

    raw_body: Optional[str] = None
    for key in IPHONE_BODY_FIELDS:
        val = lookup.get(key)
        if val is not None and str(val).strip():
            raw_body = str(val).strip()
            break

    if not raw_body and str(event_val or "").strip().lower() == "mms:downloaded":
        raw_body = _extract_mms_body(lookup)

    if raw_body:
        cleaned_body = _INBOUND_CARRIER_TAG_SUFFIX_RE.sub("", raw_body).strip()
        if cleaned_body:
            raw_body = cleaned_body

    is_ios_shortcut = (
        lookup.get("source") == "ios_shortcut"
        or "shortcuts" in request.headers.get("user-agent", "").lower()
    )

    if not raw_sender or not raw_body:
        if is_ios_shortcut:
            logger.warning("[iPhone Shortcuts Webhook] Missing sender or body in shortcut payload; returning graceful 200.")
            return {"status": "received", "action": "none", "detail": "Missing sender or body"}
        raise HTTPException(
            status_code=422,
            detail="Missing or empty sender phone number or message body.",
        )

    # Filter out Doorbell wake-up ping SMS from Central Gateway
    if "doorbell" in raw_body.lower():
        logger.info("[Doorbell Ping Filtered] Acknowledging gateway wake-up text without creating customer thread.")
        print("[Doorbell Ping Filtered] Acknowledging gateway wake-up text without creating customer thread.", flush=True)
        return {"status": "success", "event": "doorbell_ack"}

    if not is_allowed_au_mobile_sender(raw_sender):
        logger.warning(
            "[Inbound SMS Ignored] Rejected non-AU-mobile sender=%r on /webhook/inbound",
            raw_sender,
        )
        return {"status": "ignored", "reason": "invalid_sender_prefix"}

    canonical_fn = _dyn("canonical_phone_number", canonical_phone_number)
    from_phone = canonical_fn(raw_sender)
    if not from_phone:
        if is_ios_shortcut:
            logger.warning("[iPhone Shortcuts Webhook] Invalid sender phone %s; returning graceful 200.", raw_sender)
            return {"status": "received", "action": "none", "detail": "Invalid sender phone number"}
        raise HTTPException(
            status_code=422,
            detail="Invalid sender phone number.",
        )

    raw_recipient = lookup.get("recipient") or lookup.get("to")
    if raw_recipient is not None and str(raw_recipient).strip():
        recipient_str = str(raw_recipient).strip()
        if len(re.sub(r"\D", "", recipient_str)) >= 8 and canonical_fn(recipient_str) == from_phone:
            logger.warning(
                "[Inbound SMS Ignored] Rejected self-sender=%s (sender == recipient) on /webhook/inbound",
                from_phone,
            )
            return {"status": "ignored", "reason": "self_sender"}

    own_numbers = get_configured_own_phone_numbers(ms)
    if from_phone in own_numbers:
        logger.warning(
            "[Inbound SMS Ignored] Rejected self-sender=%s (matches configured own line) on /webhook/inbound",
            from_phone,
        )
        return {"status": "ignored", "reason": "self_sender"}

    client_token = _extract_client_token(data, request)

    # 15-second sliding window deduplication for identical sender + message body
    now_ts = time.time()
    is_duplicate = False
    existing_thread_id = None

    with _inbound_dedupe_lock:
        expired = [k for k, ts in _inbound_dedupe_cache.items() if now_ts - ts > 60.0]
        for k in expired:
            _inbound_dedupe_cache.pop(k, None)

        cache_key = (from_phone, raw_body.strip())
        last_seen = _inbound_dedupe_cache.get(cache_key)
        if last_seen is not None and (now_ts - last_seen) < 15.0:
            is_duplicate = True
        else:
            _inbound_dedupe_cache[cache_key] = now_ts

    thread_cls = _dyn("Thread", Thread)
    existing_thread = (
        db.query(thread_cls)
        .filter(thread_cls.sms_account_key == "primary", thread_cls.customer_phone == from_phone)
        .first()
    )
    if existing_thread:
        existing_thread_id = existing_thread.id

    if not is_duplicate and existing_thread:
        cutoff = datetime.utcnow() - timedelta(seconds=15)
        message_cls = _dyn("Message", Message)
        existing_recent_msg = (
            db.query(message_cls)
            .filter(
                message_cls.thread_id == existing_thread.id,
                message_cls.role == "customer",
                message_cls.text == raw_body,
                message_cls.at >= cutoff,
            )
            .first()
        )
        if existing_recent_msg:
            is_duplicate = True

    if is_duplicate:
        log_msg = f"[iPhone Inbound Deduplicated] Ignoring duplicate trigger for from_phone={from_phone} (received within dedupe window)"
        logger.info("%s", log_msg)
        print(log_msg, flush=True)
        resp = {
            "status": "success",
            "thread_id": existing_thread_id,
            "duplicate": True,
        }
        if client_token:
            resp["token"] = client_token
        return resp

    parsed_received_at = datetime.now(timezone.utc)
    raw_received_at = lookup.get("receivedat") or lookup.get("received_at")
    if raw_received_at is not None and str(raw_received_at).strip():
        try:
            candidate_dt = datetime.fromisoformat(str(raw_received_at).strip().replace("Z", "+00:00"))
            parsed_received_at = candidate_dt if candidate_dt.tzinfo else candidate_dt.replace(tzinfo=timezone.utc)
        except ValueError:
            parsed_received_at = datetime.now(timezone.utc)

    raw_msg_id = lookup.get("messageid") or lookup.get("message_id")
    inbound_dict: Dict[str, Any] = {
        "from": from_phone,
        "body": raw_body,
        "to": "primary",
        "receivedAt": parsed_received_at,
        "webhookType": "iphone_shortcuts",
    }
    if raw_msg_id is not None and str(raw_msg_id).strip():
        inbound_dict["providerMessageId"] = str(raw_msg_id).strip()
    payload = WebhookSMSInput.model_validate(inbound_dict)

    process_fn = _dyn("process_inbound_sms", process_inbound_sms)
    try:
        result = process_fn(payload, background_tasks, db, sms_account_key="primary")
    except Exception as exc:
        logger.exception("[iPhone Shortcuts Webhook] Inbound message processing failed: %s", exc)
        if is_ios_shortcut:
            return {"status": "received", "action": "none", "error": "Processing error suppressed for shortcut client"}
        raise

    if isinstance(result, dict) and result.get("status") == "ignored":
        return result

    thread_id = result.get("thread_id") if isinstance(result, dict) else None
    client_token = _extract_client_token(data, request)
    resp = {
        "status": "success",
        "thread_id": thread_id,
    }
    if client_token:
        resp["token"] = client_token
    return resp

IPHONE_OUTBOUND_PHONE_FIELDS = ("phone", "to", "recipient", "customer_phone", "sender", "destination")
IPHONE_OUTBOUND_MESSAGE_FIELDS = ("message", "reply", "body", "text", "msg", "content")
IPHONE_OUTBOUND_IMAGE_FIELDS = ("image_url", "media_url", "attachment_url", "image")
IPHONE_CLIENT_ID_FIELDS = ("token", "client_id", "clientId", "client", "tenant_id", "tenant")


def _extract_client_token(data: Dict[str, Any], request: Optional[Request] = None) -> Optional[str]:
    """Extract client/tenant token from body, query parameters, or HTTP headers."""
    def _normalize(val: Any) -> Optional[str]:
        if val is None:
            return None
        token_str = str(val).strip()
        if not token_str:
            return None
        # If token looks like a phone number where '+' might have been decoded as space or omitted
        if token_str.replace("+", "").replace(" ", "").isdigit():
            # Normalize spaces to empty and preserve/standardize phone format
            clean_digits = token_str.replace("+", "").replace(" ", "")
            if len(clean_digits) >= 8:
                # Match standard E.164 if starts with country code or add +
                token_str = "+" + clean_digits if not token_str.startswith("+") else token_str.replace(" ", "")
        return token_str

    for key in IPHONE_CLIENT_ID_FIELDS:
        val = data.get(key)
        norm = _normalize(val)
        if norm:
            return norm
    if request is not None:
        for qkey in IPHONE_CLIENT_ID_FIELDS:
            val = request.query_params.get(qkey)
            norm = _normalize(val)
            if norm:
                return norm
        for hkey in ("x-client-id", "x-client-token", "x-token", "x-tenant-id"):
            val = request.headers.get(hkey)
            norm = _normalize(val)
            if norm:
                return norm
    return None


def _dequeue_pending_outbound_messages(db: Session, client_id: Optional[str] = None) -> Dict[str, Any]:
    outbound_cls = _dyn("OutboundQueueMessage", OutboundQueueMessage)
    query = (
        db.query(outbound_cls)
        .filter(outbound_cls.status == "pending")
        .order_by(outbound_cls.created_at.asc())
    )
    if client_id:
        clean = client_id.strip()
        alt_id = clean.lstrip("+") if clean.startswith("+") else ("+" + clean)
        query = query.filter(outbound_cls.client_id.in_([clean, alt_id]))
    else:
        # General pending queue: messages without a specific tenant client_id
        query = query.filter(outbound_cls.client_id.is_(None))

    try:
        try:
            pending_rows = query.with_for_update(skip_locked=True).all()
        except Exception:
            db.rollback()
            pending_rows = query.all()
    except Exception:
        # Gracefully handle missing client_id column during cold startup
        db.rollback()
        init_db_fn = _dyn("init_db", init_db)
        if callable(init_db_fn):
            try:
                init_db_fn()
            except Exception:
                pass
        try:
            pending_rows = query.all()
        except Exception:
            try:
                fallback_query = (
                    db.query(outbound_cls)
                    .filter(outbound_cls.status == "pending")
                    .order_by(outbound_cls.created_at.asc())
                )
                pending_rows = fallback_query.all()
            except Exception:
                pending_rows = []

    # Resilient fallback: if no matching messages are found for this client_id (or if no client_id was given),
    # always fall back to draining any pending messages in outbound_sms so a query NEVER leaves messages stranded!
    if not pending_rows:
        try:
            fallback_query = (
                db.query(outbound_cls)
                .filter(outbound_cls.status == "pending")
                .order_by(outbound_cls.created_at.asc())
            )
            try:
                pending_rows = fallback_query.with_for_update(skip_locked=True).all()
            except Exception:
                db.rollback()
                pending_rows = fallback_query.all()
        except Exception:
            pass

    if not pending_rows:
        return {
            "has_message": "no",
            "messages": [],
        }

    now = datetime.utcnow()
    for r in pending_rows:
        r.status = "dispatched"
        r.dispatched_at = now
        if hasattr(r, "retry_count"):
            r.retry_count = (r.retry_count or 0) + 1
    db.commit()

    def _parse_cal(row):
        if hasattr(row, "calendar_data") and row.calendar_data:
            try:
                return json.loads(row.calendar_data)
            except Exception:
                return None
        return None

    first = pending_rows[0]
    first_cal = _parse_cal(first)
    first_image = first.image_url if (first.image_url and str(first.image_url).strip()) else None
    return {
        "has_message": "yes",
        "messages": [
            {
                "id": r.id,
                "message_id": r.id,
                "phone": r.phone,
                "recipient": r.phone,
                "reply": r.message,
                "body": r.message,
                "message": r.message,
                "image_url": r.image_url if (r.image_url and str(r.image_url).strip()) else None,
                "client_id": getattr(r, "client_id", "") or "",
                "calendar_event": _parse_cal(r),
            }
            for r in pending_rows
        ],
        "id": first.id,
        "message_id": first.id,
        "phone": first.phone,
        "recipient": first.phone,
        "reply": first.message,
        "body": first.message,
        "message": first.message,
        "image_url": first_image,
        "calendar_event": first_cal,
        "client_id": getattr(first, "client_id", "") or "",
    }


@router.get("/api/v1/relay/sms/pending")
@router.get("/webhook/outbound")
@router.get("/weebhook/outbound")
def get_iphone_shortcuts_outbound(
    request: Request,
    token: Optional[str] = None,
    client_id: Optional[str] = None,
    db: Session = Depends(get_db),
):
    effective_client_id = _extract_client_token({"token": token, "client_id": client_id}, request)
    return _dequeue_pending_outbound_messages(db, client_id=effective_client_id)


@router.post("/webhook/outbound")
@router.post("/weebhook/outbound")
async def post_iphone_shortcuts_outbound(
    request: Request,
    db: Session = Depends(get_db),
):
    content_type = request.headers.get("content-type", "").lower()
    data: Dict[str, Any] = {}
    if "application/json" in content_type:
        try:
            data = await request.json()
        except Exception:
            data = {}
    elif "application/x-www-form-urlencoded" in content_type or "multipart/form-data" in content_type:
        try:
            form = await request.form()
            data = dict(form)
        except Exception:
            data = {}
    else:
        try:
            data = await request.json()
        except Exception:
            try:
                form = await request.form()
                data = dict(form)
            except Exception:
                data = {}

    if not isinstance(data, dict):
        data = {}

    effective_client_id = _extract_client_token(data, request)

    raw_phone: Optional[str] = None
    for key in IPHONE_OUTBOUND_PHONE_FIELDS:
        val = data.get(key)
        if val is not None and str(val).strip():
            raw_phone = str(val).strip()
            break

    raw_msg: Optional[str] = None
    for key in IPHONE_OUTBOUND_MESSAGE_FIELDS:
        val = data.get(key)
        if val is not None and str(val).strip():
            raw_msg = str(val).strip()
            break

    raw_image: Optional[str] = None
    for key in IPHONE_OUTBOUND_IMAGE_FIELDS:
        val = data.get(key)
        if val is not None and str(val).strip():
            raw_image = str(val).strip()
            break

    # If payload provided with both phone and message -> Enqueue
    if raw_phone and raw_msg:
        canonical_fn = _dyn("canonical_phone_number", canonical_phone_number)
        phone = canonical_fn(raw_phone) or raw_phone
        outbound_cls = _dyn("OutboundQueueMessage", OutboundQueueMessage)
        cal_input = data.get("calendar_event")
        cal_str = json.dumps(cal_input) if isinstance(cal_input, dict) else None

        new_msg = outbound_cls(
            id=str(uuid.uuid4()),
            phone=phone,
            message=raw_msg,
            image_url=raw_image,
            client_id=effective_client_id,
            calendar_data=cal_str,
            status="pending",
            created_at=datetime.utcnow(),
        )
        db.add(new_msg)
        db.commit()
        db.refresh(new_msg)

        wakeup_fn = _dyn("trigger_gateway_wakeup", trigger_gateway_wakeup)
        should_wakeup = data.get("trigger_wakeup") is True or str(data.get("trigger_wakeup", "")).lower() in ("true", "1")
        if callable(wakeup_fn) and should_wakeup:
            try:
                wakeup_fn()
            except Exception:
                pass

        resp = {
            "status": "queued",
            "id": new_msg.id,
        }
        if effective_client_id:
            resp["client_id"] = effective_client_id
        return resp

    # Otherwise called without payload (polling for pending messages) -> Dequeue
    return _dequeue_pending_outbound_messages(db, client_id=effective_client_id)


@router.get("/api/v1/relay/sms/sent")
@router.get("/api/v1/relay/sms/ack")
@router.get("/webhook/sent")
@router.get("/weebhook/sent")
def get_delivery_receipt_info():
    return {
        "status": "ok",
        "endpoint": "delivery_receipt",
        "supported_methods": ["POST"],
    }


@router.post("/api/v1/relay/sms/sent")
@router.post("/api/v1/relay/sms/ack")
@router.post("/webhook/sent")
@router.post("/weebhook/sent")
async def post_delivery_receipt(
    request: Request,
    db: Session = Depends(get_db),
):
    content_type = request.headers.get("content-type", "").lower()
    data: Dict[str, Any] = {}
    if "application/json" in content_type:
        try:
            data = await request.json()
        except Exception:
            data = {}
    elif "application/x-www-form-urlencoded" in content_type or "multipart/form-data" in content_type:
        try:
            form = await request.form()
            data = dict(form)
        except Exception:
            data = {}
    else:
        try:
            data = await request.json()
        except Exception:
            try:
                form = await request.form()
                data = dict(form)
            except Exception:
                data = {}

    if not isinstance(data, dict):
        data = {}

    token = _extract_client_token(data, request)

    raw_ids = []
    if "ids" in data:
        val = data["ids"]
        if isinstance(val, list):
            raw_ids.extend(str(x).strip() for x in val if str(x).strip())
        elif isinstance(val, str):
            raw_ids.extend(part.strip() for part in val.split(",") if part.strip())
    if "id" in data and str(data["id"]).strip():
        for part in str(data["id"]).split(","):
            if part.strip():
                raw_ids.append(part.strip())
    if "message_id" in data and str(data["message_id"]).strip():
        for part in str(data["message_id"]).split(","):
            if part.strip():
                raw_ids.append(part.strip())

    target_ids = list(dict.fromkeys(raw_ids))
    outbound_cls = _dyn("OutboundQueueMessage", OutboundQueueMessage)
    now = datetime.utcnow()
    delivered_ids = []
    if target_ids:
        records = db.query(outbound_cls).filter(outbound_cls.id.in_(target_ids)).all()
        for rec in records:
            rec.status = "delivered"
            rec.delivered_at = now
            delivered_ids.append(rec.id)
        db.commit()

    if token:
        logger.info("Delivery receipt ack for token=%s, ids=%s", token, delivered_ids)
        print(f"[{now.isoformat()}] [DELIVERY_ACK][token={token}] ids={delivered_ids}", flush=True)

    resp = {
        "status": "success",
        "delivered_count": len(delivered_ids),
        "ids": delivered_ids,
    }
    if token:
        resp["token"] = token
    return resp


@router.get("/api/v1/relay/log")
@router.get("/webhook/log")
@router.get("/weebhook/log")
def get_webhook_log_info():
    return {
        "status": "ok",
        "endpoint": "shortcut_telemetry",
        "supported_methods": ["POST"],
    }


@router.post("/api/v1/relay/log")
@router.post("/webhook/log")
@router.post("/weebhook/log")
async def post_shortcut_telemetry_log(request: Request):
    ts = datetime.utcnow().isoformat()
    raw_bytes = await request.body()
    payload = None
    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except Exception:
        payload = raw_bytes.decode("utf-8", errors="replace")

    token = None
    if isinstance(payload, dict):
        for k in ("token", "client_id"):
            if k in payload and isinstance(payload[k], str):
                payload[k] = payload[k].strip()
        token = _extract_client_token(payload, request)
    else:
        token = _extract_client_token({}, request)

    token_prefix = f"[token={token}]" if token else ""
    log_msg = f"[{ts}] [SHORTCUT_TELEMETRY]{token_prefix} {json.dumps(payload) if isinstance(payload, (dict, list)) else payload}"
    print(log_msg, flush=True)
    logger.info("%s", log_msg)

    # Persist or update device health & battery telemetry
    if isinstance(payload, dict):
        battery_raw = payload.get("battery_level") or payload.get("battery")
        wifi_raw = payload.get("wifi_network") or payload.get("wifi") or payload.get("network")
        phone_raw = payload.get("phone") or payload.get("sender")
        source_raw = payload.get("source") or "ios_shortcut"
        ip = request.client.host if request.client else None

        eff_token = token or phone_raw or "CLIENT_01"
        try:
            from backend.core.database import SessionLocal
            with SessionLocal() as db_session:
                telem_cls = _dyn("DeviceTelemetry", DeviceTelemetry)
                rec = db_session.query(telem_cls).filter(telem_cls.token == eff_token).first()
                try:
                    bat_val = float(battery_raw) if battery_raw is not None else None
                except (ValueError, TypeError):
                    bat_val = None

                if not rec:
                    rec = telem_cls(
                        id=str(uuid.uuid4()),
                        token=eff_token,
                        phone=str(phone_raw) if phone_raw else None,
                        battery_level=bat_val,
                        wifi_network=str(wifi_raw) if wifi_raw else None,
                        ip_address=ip,
                        source=source_raw,
                        last_seen_at=datetime.utcnow(),
                        raw_payload=json.dumps(payload),
                    )
                    db_session.add(rec)
                else:
                    if bat_val is not None:
                        rec.battery_level = bat_val
                    if wifi_raw is not None:
                        rec.wifi_network = str(wifi_raw)
                    if phone_raw:
                        rec.phone = str(phone_raw)
                    rec.ip_address = ip
                    rec.source = source_raw
                    rec.last_seen_at = datetime.utcnow()
                    rec.raw_payload = json.dumps(payload)
                db_session.commit()
        except Exception as telem_err:
            logger.debug("Failed to record device telemetry: %s", telem_err)

    resp = {
        "status": "logged",
        "timestamp": ts,
    }
    if token:
        resp["token"] = token
    return resp



GATEWAY_VCARD_RAW = """BEGIN:VCARD
VERSION:3.0
FN:AI Booking Sync
ORG:Booking System Relay
TEL;TYPE=CELL:+61432172148
NOTE:System sync line for your AI Booking Agent. Keep alerts muted so background updates stay silent.
END:VCARD
"""


@router.get("/api/v1/relay/assets/gateway.vcf")
def get_gateway_vcf():
    """Return the vCard contact card for the Central Android Gateway."""
    return Response(
        content=GATEWAY_VCARD_RAW,
        media_type="text/vcard",
        headers={
            "Content-Disposition": 'inline; filename="gateway.vcf"',
            "Cache-Control": "public, max-age=86400",
        },
    )


@router.post("/api/v1/relay/onboarding/send-contact")
async def send_onboarding_contact(
    request: Request,
    db: Session = Depends(get_db),
):
    """Trigger delivery of the welcome message with vCard link to the tenant's mobile."""
    data = {}
    content_type = request.headers.get("content-type", "").lower()
    if "application/json" in content_type:
        try:
            data = await request.json()
        except Exception:
            data = {}
    elif "application/x-www-form-urlencoded" in content_type or "multipart/form-data" in content_type:
        try:
            form = await request.form()
            data = dict(form)
        except Exception:
            data = {}
    else:
        try:
            data = await request.json()
        except Exception:
            try:
                form = await request.form()
                data = dict(form)
            except Exception:
                data = {}

    if not isinstance(data, dict):
        data = {}

    query_params = dict(request.query_params)
    merged_data = dict(query_params)
    merged_data.update(data)

    raw_phone = (
        merged_data.get("phone")
        or merged_data.get("customer_phone")
        or merged_data.get("to")
        or os.getenv("ANDROID_GATEWAY_WAKEUP_PHONE", "").strip()
        or "+61436281573"
    )

    canonical_fn = _dyn("canonical_phone_number", canonical_phone_number)
    phone = canonical_fn(raw_phone) or raw_phone

    token = _extract_client_token(merged_data, request) or "CLIENT_01"

    base_url = str(request.base_url).rstrip("/")
    default_vcf_url = f"{base_url}/api/v1/relay/assets/gateway.vcf"
    vcard_url = (
        merged_data.get("vcard_url")
        or merged_data.get("vcf_url")
        or default_vcf_url
    )

    import urllib.parse
    install_url = f"{base_url}/api/v1/relay/install?phone={urllib.parse.quote(phone)}"

    welcome_msg = (
        merged_data.get("message")
        or f"AI Booking Sync:\n1. Save contact: {vcard_url}\n2. Install shortcut: {install_url}"
    )

    outbound_cls = _dyn("OutboundQueueMessage", OutboundQueueMessage)
    new_msg = outbound_cls(
        id=str(uuid.uuid4()),
        phone=phone,
        message=welcome_msg,
        image_url=None,
        client_id=token,
        status="pending",
        created_at=datetime.utcnow(),
    )
    db.add(new_msg)
    db.commit()
    db.refresh(new_msg)

    try:
        trigger_gateway_wakeup(force=True)
    except Exception:
        pass

    logger.info(
        "[Relay Onboarding] Enqueued welcome vCard message to %s (token=%s, id=%s)",
        phone,
        token,
        new_msg.id,
    )

    return {
        "status": "success",
        "delivery": "queued",
        "id": new_msg.id,
        "phone": phone,
        "token": token,
        "vcard_url": vcard_url,
        "install_url": install_url,
        "message": welcome_msg,
    }


@router.get("/api/v1/relay/install")
@router.get("/relay/install")
def install_baked_shortcut(
    request: Request,
    phone: Optional[str] = None,
    token: Optional[str] = None,
    client_id: Optional[str] = None,
):
    """Dynamically bake tenant phone / token into AI_Booking_Relay.shortcut on the fly.

    Clears WFWorkflowImportQuestions so iOS imports the shortcut in 1-tap with ZERO questions!
    """
    import copy
    import os
    import plistlib

    raw_identifier = (
        phone
        or token
        or client_id
        or request.query_params.get("phone")
        or request.query_params.get("token")
        or "CLIENT_01"
    )

    clean_id = str(raw_identifier).strip()
    canonical_fn = _dyn("canonical_phone_number", canonical_phone_number)
    if clean_id.startswith("+"):
        norm = canonical_fn(clean_id)
    elif clean_id.isdigit() and len(clean_id) >= 9:
        norm = canonical_fn("+" + clean_id)
    else:
        norm = canonical_fn(clean_id)
    baked_token = norm or clean_id or "CLIENT_01"

    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
    candidates = [
        os.path.join(repo_root, "AI_Booking_Relay.plist"),
        os.path.join(repo_root, "data", "static", "AI_Booking_Relay.plist"),
        os.path.join(repo_root, "frontend", "public", "AI_Booking_Relay.plist"),
        os.path.join(repo_root, "AI_Booking_Relay.shortcut"),
    ]
    template_path = None
    for c in candidates:
        if os.path.exists(c) and os.path.isfile(c):
            template_path = c
            break

    if not template_path:
        raise HTTPException(status_code=500, detail="Base shortcut template not found")

    with open(template_path, "rb") as f:
        workflow = plistlib.load(f)

    actions = workflow.get("WFWorkflowActions", [])
    if not actions:
        raise HTTPException(status_code=500, detail="Invalid shortcut template actions")

    # 1. Action 0: Set Token Text to baked_token
    actions[0]["WFWorkflowActionParameters"]["WFTextActionText"] = baked_token

    # 2. Recalculate dynamic URL offset for Action 6 (GET Outbound)
    url_prefix = "https://tori.passistant.biz/webhook/outbound?token="
    range_key = f"{{{len(url_prefix)}, 1}}"
    for act in actions:
        params = act.get("WFWorkflowActionParameters", {})
        if act.get("WFWorkflowActionIdentifier") == "is.workflow.actions.downloadurl":
            if params.get("WFHTTPMethod") == "GET" and "webhook/outbound" in str(params.get("WFURL", "")):
                params["WFURL"] = {
                    "Value": {
                        "attachmentsByRange": {
                            range_key: {
                                "Type": "Variable",
                                "VariableName": "Tenant Token",
                            }
                        },
                        "string": f"{url_prefix}\ufffc",
                    },
                    "WFSerializationType": "WFTextTokenString",
                }
                break

    # 3. Clear Import Questions so iOS prompts for 1-tap installation without questions
    workflow["WFWorkflowImportQuestions"] = []

    # 4. Serialize to binary bplist
    binary_data = plistlib.dumps(workflow, fmt=plistlib.FMT_BINARY)

    safe_filename = "AI_Booking_Relay.shortcut"
    return Response(
        content=binary_data,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{safe_filename}"',
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "X-Baked-Token": baked_token,
        },
    )


@router.get("/api/v1/relay/telemetry/{token}")
@router.get("/api/v1/relay/telemetry")
def get_relay_telemetry(
    token: Optional[str] = None,
    db: Session = Depends(get_db),
):
    """Fetch device health, battery level, and network status for React frontend and admin."""
    telem_cls = _dyn("DeviceTelemetry", DeviceTelemetry)
    query = db.query(telem_cls)
    if token:
        rec = query.filter(telem_cls.token == token).first()
    else:
        rec = query.order_by(telem_cls.last_seen_at.desc()).first()

    if not rec:
        return {
            "status": "ok",
            "token": token or "CLIENT_01",
            "battery_level": None,
            "wifi_network": None,
            "ip_address": None,
            "last_seen_at": None,
            "online": False,
        }

    now = datetime.utcnow()
    is_online = (now - rec.last_seen_at).total_seconds() < 300 if rec.last_seen_at else False
    return {
        "status": "ok",
        "token": rec.token,
        "phone": rec.phone,
        "battery_level": rec.battery_level,
        "wifi_network": rec.wifi_network,
        "ip_address": rec.ip_address,
        "source": rec.source,
        "last_seen_at": rec.last_seen_at.isoformat() if rec.last_seen_at else None,
        "online": is_online,
    }


@router.post("/api/v1/relay/panic")
@router.post("/webhook/panic")
@router.post("/api/v1/relay/sos")
async def post_relay_panic(
    request: Request,
    db: Session = Depends(get_db),
):
    """Personal safety and emergency panic beacon with live GPS pin and auto-alert dispatch."""
    data = {}
    content_type = request.headers.get("content-type", "").lower()
    if "application/json" in content_type:
        try:
            data = await request.json()
        except Exception:
            data = {}
    elif "application/x-www-form-urlencoded" in content_type or "multipart/form-data" in content_type:
        try:
            form = await request.form()
            data = dict(form)
        except Exception:
            data = {}
    else:
        try:
            data = await request.json()
        except Exception:
            try:
                form = await request.form()
                data = dict(form)
            except Exception:
                data = {}

    if not isinstance(data, dict):
        data = {}

    merged = dict(request.query_params)
    merged.update(data)

    token = _extract_client_token(merged, request) or "CLIENT_01"
    raw_phone = (
        merged.get("phone")
        or merged.get("sender")
        or os.getenv("ANDROID_GATEWAY_WAKEUP_PHONE", "").strip()
        or "+61436281573"
    )
    canonical_fn = _dyn("canonical_phone_number", canonical_phone_number)
    phone = canonical_fn(raw_phone) or raw_phone

    raw_lat = merged.get("lat") or merged.get("latitude") or merged.get("location_lat") or 0.0
    raw_lon = merged.get("lon") or merged.get("lng") or merged.get("longitude") or merged.get("location_lon") or 0.0
    raw_alt = merged.get("altitude") or merged.get("alt")
    raw_bat = merged.get("battery") or merged.get("battery_level")

    try:
        lat = float(raw_lat)
    except (ValueError, TypeError):
        lat = 0.0
    try:
        lon = float(raw_lon)
    except (ValueError, TypeError):
        lon = 0.0
    try:
        alt = float(raw_alt) if raw_alt is not None else None
    except (ValueError, TypeError):
        alt = None
    try:
        battery = float(raw_bat) if raw_bat is not None else None
    except (ValueError, TypeError):
        battery = None

    maps_url = f"https://maps.google.com/?q={lat},{lon}"

    emergency_cls = _dyn("EmergencyEvent", EmergencyEvent)
    incident = emergency_cls(
        id=str(uuid.uuid4()),
        token=token,
        phone=phone,
        latitude=lat,
        longitude=lon,
        altitude=alt,
        battery_level=battery,
        maps_url=maps_url,
        status="active",
        created_at=datetime.utcnow(),
        raw_payload=json.dumps(merged),
    )
    db.add(incident)
    db.commit()
    db.refresh(incident)

    alert_phone = (
        os.getenv("EMERGENCY_CONTACT_PHONE", "").strip()
        or os.getenv("ANDROID_GATEWAY_WAKEUP_PHONE", "").strip()
        or phone
        or "+61436281573"
    )
    bat_str = f"{int(battery)}%" if battery is not None else "N/A"
    alt_str = f"{round(alt, 1)}m" if alt is not None else "N/A"
    alert_text = (
        f"EMERGENCY PANIC BEACON: Client {token} ({phone}) triggered SOS alert at "
        f"{maps_url} (Battery: {bat_str}, Altitude: {alt_str})"
    )

    outbound_cls = _dyn("OutboundQueueMessage", OutboundQueueMessage)
    alert_msg = outbound_cls(
        id=str(uuid.uuid4()),
        phone=alert_phone,
        message=alert_text,
        image_url=None,
        client_id=token,
        status="pending",
        created_at=datetime.utcnow(),
    )
    db.add(alert_msg)
    db.commit()
    db.refresh(alert_msg)

    incident.emergency_queue_id = alert_msg.id
    db.commit()

    try:
        trigger_gateway_wakeup(force=True)
    except Exception:
        pass

    logger.critical(
        "[EMERGENCY PANIC ALERT] Incident %s dispatched to %s. Maps: %s",
        incident.id,
        alert_phone,
        maps_url,
    )

    return {
        "status": "alert_dispatched",
        "incident_id": incident.id,
        "token": token,
        "phone": phone,
        "lat": lat,
        "lon": lon,
        "altitude": alt,
        "battery": battery,
        "maps_url": maps_url,
        "emergency_queue_id": alert_msg.id,
    }


@router.post("/api/admin/sms-simulator")
def simulate_inbound_sms(
    simulation: AdminSmsSimulationInput,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """Run an inbound SMS through the app without contacting the SMS provider."""
    customer_phone = normalize_simulator_customer_phone(simulation.customer_phone)
    if not simulation.body.strip():
        raise HTTPException(status_code=422, detail="Message body must not be empty.")

    payload = WebhookSMSInput.model_validate({
        "from": customer_phone,
        "body": simulation.body.strip(),
        "receivedAt": datetime.now(timezone.utc),
        "isSimulation": True,
    })
    try:
        process_fn = _dyn("process_inbound_sms", process_inbound_sms)
        result = process_fn(
            payload,
            background_tasks,
            db,
            simulation.sms_account_key,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Admin SMS simulation failed")
        # This endpoint is admin-only. Return actionable exception detail while
        # stripping common credential-bearing URL components and long tokens.
        safe_detail = re.sub(r"(?i)(api[_-]?key|token|password|secret)=([^&\s]+)", r"\1=[redacted]", str(exc))
        safe_detail = re.sub(r"\b[A-Za-z0-9_-]{40,}\b", "[redacted]", safe_detail)
        raise HTTPException(
            status_code=500,
            detail=f"SMS simulation failed: {safe_detail or type(exc).__name__}",
        ) from exc

    return {
        **result,
        "customer_phone": customer_phone,
        "sms_account_key": simulation.sms_account_key,
        "provider_sends": 0,
    }


@router.get("/api/settings/sms-confirmation")
def get_sms_confirmation():
    template_path = os.path.join(PROMPTS_DIR, "sms_confirmation_template.txt")
    template = "Hi {name}, your booking for {service} on {time} is confirmed! See you then. - Tori"
    if os.path.exists(template_path):
        try:
            with open(template_path, "r", encoding="utf-8") as f:
                template = f.read()
        except Exception:
            pass
    return {"template": template}


@router.post("/api/settings/sms-confirmation")
def save_sms_confirmation(payload: SmsConfirmationInput):
    template_path = os.path.join(PROMPTS_DIR, "sms_confirmation_template.txt")
    try:
        os.makedirs(os.path.dirname(template_path), exist_ok=True)
        with open(template_path, "w", encoding="utf-8") as f:
            f.write(payload.template)
        return {"status": "success"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to save SMS confirmation template: {e}")


__all__ = [
    "router",
    "webhook_sms",
    "iphone_shortcuts_webhook",
    "get_iphone_shortcuts_inbound_info",
    "get_iphone_shortcuts_outbound",
    "post_iphone_shortcuts_outbound",
    "get_delivery_receipt_info",
    "post_delivery_receipt",
    "get_webhook_log_info",
    "post_shortcut_telemetry_log",
    "simulate_inbound_sms",
    "get_sms_confirmation",
    "save_sms_confirmation",
]
