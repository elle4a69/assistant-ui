"""Operator-triggered recovery of recent SMS gateway submission failures."""

from __future__ import annotations

from datetime import datetime
import json
import threading
import uuid
from typing import Any, Dict, List

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

try:
    from backend.models.domain import Message, OutboundSmsRetry, Thread, ThreadEvent
except ImportError:
    from models.domain import Message, OutboundSmsRetry, Thread, ThreadEvent


_RETRY_LOCK = threading.Lock()
_ACCEPTED_DELIVERY_STATES = frozenset({"pending", "sent", "delivered", "processed", "accepted"})
_FAILURE_EVENT_SOURCES = frozenset({"sms-delivery-failed", "first-contact-sms-delivery-failed"})


def _event_meta(event: ThreadEvent) -> Dict[str, Any]:
    try:
        value = json.loads(event.meta or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _has_submission_failure_event(message: Message, events: List[ThreadEvent]) -> bool:
    """Require durable evidence of an immediate gateway submission failure."""
    for event in events:
        meta = _event_meta(event)
        linked_id = str(meta.get("message_id") or "")
        if linked_id:
            if linked_id != message.id:
                continue
            return (
                event.type == "sms-delivery-failed"
                or str(meta.get("source") or "") in _FAILURE_EVENT_SOURCES
            )
        # Older booking/arrival failure events did not store message_id. They
        # were written in the same transaction and use the message timestamp.
        if event.type == "sms-delivery-failed" and event.at and message.at:
            if abs((event.at - message.at).total_seconds()) <= 2:
                return True
    return False


def select_retryable_sms_failures(
    db: Session,
    *,
    incident_start: datetime,
    incident_end: datetime,
    limit: int,
) -> tuple[List[Message], bool]:
    """Return at most ``limit`` safe candidates and whether more exist."""
    scan_limit = min(max(limit, 1), 100) + 1
    drafts = (
        db.query(Message)
        .filter(
            Message.role == "draft",
            Message.at >= incident_start,
            Message.at <= incident_end,
            (Message.delivery_status.is_(None) | (Message.delivery_status == "failed")),
        )
        .order_by(Message.at.asc(), Message.id.asc())
        .limit(1001)
        .all()
    )
    selected: List[Message] = []
    for message in drafts:
        thread = db.query(Thread).filter(Thread.id == message.thread_id).first()
        if thread is None or not message.text.strip() or thread.customer_phone.startswith("locanto_"):
            continue
        if db.query(OutboundSmsRetry.id).filter(
            OutboundSmsRetry.source_message_id == message.id
        ).first():
            continue
        if db.query(Message.id).filter(
            Message.provider_message_id == f"retry-of:{message.id}"
        ).first():
            continue
        events = db.query(ThreadEvent).filter(
            ThreadEvent.thread_id == message.thread_id,
            ThreadEvent.at >= message.at.replace(microsecond=0),
            ThreadEvent.at <= incident_end,
        ).all()
        if not _has_submission_failure_event(message, events):
            continue
        later = db.query(Message).filter(
            Message.thread_id == message.thread_id,
            Message.id != message.id,
            Message.text == message.text,
            Message.at > message.at,
            Message.role.in_(("agent", "system")),
        ).all()
        if any(
            (candidate.delivery_status or "").lower() in _ACCEPTED_DELIVERY_STATES
            or bool(candidate.gateway_message_id)
            or candidate.delivery_status is None
            for candidate in later
        ):
            continue
        selected.append(message)
        if len(selected) >= scan_limit:
            break
    return selected[:limit], len(selected) > limit


def retry_failed_outbound_sms(
    db: Session,
    gateway: Any,
    *,
    incident_start: datetime,
    incident_end: datetime,
    limit: int = 25,
    dry_run: bool = True,
) -> Dict[str, Any]:
    """Claim and retry each candidate once, retaining its exact text and route."""
    with _RETRY_LOCK:
        candidates, has_more = select_retryable_sms_failures(
            db,
            incident_start=incident_start,
            incident_end=incident_end,
            limit=limit,
        )
        if dry_run:
            return {
                "dryRun": True,
                "eligibleCount": len(candidates),
                "hasMore": has_more,
                "outcomes": [
                    {"sourceMessageId": item.id, "status": "eligible"}
                    for item in candidates
                ],
            }

        outcomes: List[Dict[str, str]] = []
        for source in candidates:
            thread = db.query(Thread).filter(Thread.id == source.thread_id).first()
            if thread is None:
                continue
            retry_message_id = str(uuid.uuid4())
            attempt = OutboundSmsRetry(
                id=str(uuid.uuid4()),
                source_message_id=source.id,
                retry_message_id=retry_message_id,
                thread_id=thread.id,
                sms_account_key=thread.sms_account_key,
                status="claimed",
                created_at=datetime.utcnow(),
            )
            db.add(attempt)
            try:
                db.commit()  # Durable claim precedes the external side effect.
            except IntegrityError:
                db.rollback()
                outcomes.append({
                    "sourceMessageId": source.id,
                    "retryMessageId": retry_message_id,
                    "status": "already-claimed",
                })
                continue

            dispatch_result: Dict[str, Any] = {}
            failure = None
            try:
                dispatch_result = gateway.send_sms(
                    thread.customer_phone,
                    source.text,
                    idempotency_key=retry_message_id,
                    account_key=attempt.sms_account_key,
                )
                failure = gateway.delivery_error(dispatch_result)
            except Exception as exc:
                failure = str(exc) or "Gateway submission failed."

            completed_at = datetime.utcnow()
            if failure:
                attempt.status = "failed"
                attempt.error = str(failure)[:1000]
            else:
                retry_message = Message(
                    id=retry_message_id,
                    thread_id=thread.id,
                    role="agent",
                    text=source.text,
                    provider_message_id=f"retry-of:{source.id}",
                    at=completed_at,
                )
                gateway.apply_gateway_dispatch_metadata(retry_message, dispatch_result)
                db.add(retry_message)
                attempt.status = "accepted"
                attempt.gateway_message_id = retry_message.gateway_message_id
            attempt.completed_at = completed_at
            db.add(ThreadEvent(
                id=str(uuid.uuid4()),
                thread_id=thread.id,
                type="sms-retry-accepted" if not failure else "sms-retry-failed",
                agent_id="operator",
                at=completed_at,
                meta=json.dumps({
                    "source_message_id": source.id,
                    "retry_message_id": retry_message_id,
                    "retry_attempt_id": attempt.id,
                    "account_key": attempt.sms_account_key,
                    **({"reason": attempt.error} if failure else {}),
                }),
            ))
            db.commit()
            outcomes.append({
                "sourceMessageId": source.id,
                "retryMessageId": retry_message_id,
                "status": attempt.status,
            })

        return {
            "dryRun": False,
            "eligibleCount": len(candidates),
            "hasMore": has_more,
            "outcomes": outcomes,
        }


__all__ = ["select_retryable_sms_failures", "retry_failed_outbound_sms"]
