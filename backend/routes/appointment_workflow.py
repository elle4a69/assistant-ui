"""Appointment Assistant & Autonomous Appointment Workflow API routes."""

from __future__ import annotations

import asyncio
from datetime import datetime
import json
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

try:
    from backend.core.database import get_db
    from backend.core.utils import format_dt
    from backend.models.domain import CalendarEvent, Message, Thread, ThreadEvent
    from backend.schemas.domain import (
        AppointmentAlertAckInput,
        AppointmentAssistantMessageInput,
        AppointmentCaseActionInput,
        AppointmentInformationRequestRespondInput,
        InformationRequestResponseInput,
    )
    from backend.routes.phone import (
        dismiss_information_request,
        respond_to_information_request,
    )
    from backend.services.appointment_workflow_service import (
        acknowledge_assistant_alerts,
        execute_user_case_action,
        get_assistant_thread_state,
        get_booking_audit_trail,
        handle_user_enquiry_message,
    )
    from backend.services.assistant_simulation_service import run_assistant_simulation
    from backend.services.arrival_service import _parse_summary_parts
    from backend.services.rachel_memory_service import resolve_thread_scope
    from backend.services.user_service import redact_phone_numbers, sanitize_user_payload
except ImportError:
    from core.database import get_db
    from core.utils import format_dt
    from models.domain import CalendarEvent, Message, Thread, ThreadEvent
    from schemas.domain import (
        AppointmentAlertAckInput,
        AppointmentAssistantMessageInput,
        AppointmentCaseActionInput,
        AppointmentInformationRequestRespondInput,
        InformationRequestResponseInput,
    )
    from routes.phone import (
        dismiss_information_request,
        respond_to_information_request,
    )
    from services.appointment_workflow_service import (
        acknowledge_assistant_alerts,
        execute_user_case_action,
        get_assistant_thread_state,
        get_booking_audit_trail,
        handle_user_enquiry_message,
    )
    from services.assistant_simulation_service import run_assistant_simulation
    from services.arrival_service import _parse_summary_parts
    from services.rachel_memory_service import resolve_thread_scope
    from services.user_service import redact_phone_numbers, sanitize_user_payload

router = APIRouter()


def _viewer_role(request: Request) -> str:
    return "user" if getattr(getattr(request, "state", None), "auth_role", None) == "user" else "admin"


def _viewer_thread_context(request: Request) -> tuple[str, Optional[str], Optional[str]]:
    """Return (role, username, thread_scope) from request.state."""
    state = getattr(request, "state", None)
    role = "user" if getattr(state, "auth_role", None) == "user" else "admin"
    username = getattr(state, "auth_username", None)
    is_test_user = bool(getattr(state, "is_test_user", False))
    thread_scope = resolve_thread_scope(username, is_test_user=is_test_user)
    return role, username, thread_scope


def _maybe_sanitize_for_role(request: Request, payload: Dict[str, Any]) -> Dict[str, Any]:
    if getattr(getattr(request, "state", None), "auth_role", None) == "user":
        return sanitize_user_payload(payload)
    return payload


@router.get("/api/appointment-assistant/messages")
def list_appointment_assistant_messages(
    request: Request,
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
):
    _, _, thread_scope = _viewer_thread_context(request)
    payload = get_assistant_thread_state(db, limit=limit, thread_scope=thread_scope)
    return _maybe_sanitize_for_role(request, payload)


@router.post("/api/appointment-assistant/messages")
def send_appointment_assistant_message(
    payload: AppointmentAssistantMessageInput,
    request: Request,
    db: Session = Depends(get_db),
):
    role, username, thread_scope = _viewer_thread_context(request)
    try:
        result = handle_user_enquiry_message(
            db,
            message=payload.message,
            booking_id=payload.bookingId,
            sender_role=role,
            username=username,
            thread_scope=thread_scope,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return _maybe_sanitize_for_role(request, result)


@router.post("/api/appointment-assistant/cases/{case_id}/action")
def run_appointment_workflow_case_action(
    case_id: str,
    payload: AppointmentCaseActionInput,
    request: Request,
    db: Session = Depends(get_db),
):
    role = _viewer_role(request)
    try:
        result = execute_user_case_action(
            db,
            case_id=case_id,
            action=payload.action,
            proposed_start_time=payload.proposedStartTime,
            note=payload.note,
            actor_role=role,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return _maybe_sanitize_for_role(request, result)


@router.post("/api/appointment-assistant/alerts/ack")
def ack_appointment_assistant_alerts(
    payload: AppointmentAlertAckInput,
    request: Request,
    db: Session = Depends(get_db),
):
    result = acknowledge_assistant_alerts(
        db,
        alert_id=payload.alertId,
        case_id=payload.caseId,
        ack_all=payload.ackAll,
    )
    return _maybe_sanitize_for_role(request, result)


@router.get("/api/appointment-assistant/bookings/{booking_id}/audit")
def get_appointment_booking_audit(
    booking_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    result = get_booking_audit_trail(db, booking_id=booking_id)
    return _maybe_sanitize_for_role(request, result)


def _extract_client_first_name_for_thread(db: Session, thread_id: str) -> Optional[str]:
    now = datetime.utcnow()
    booking = (
        db.query(CalendarEvent)
        .filter(
            CalendarEvent.thread_id == thread_id,
            CalendarEvent.end_time >= now,
            CalendarEvent.status.notin_(["cancelled", "canceled"]),
        )
        .order_by(CalendarEvent.start_time.asc())
        .first()
    )
    if not booking:
        thread = db.query(Thread).filter(Thread.id == thread_id).first()
        if thread and thread.customer_phone:
            booking = (
                db.query(CalendarEvent)
                .filter(
                    CalendarEvent.customer_phone == thread.customer_phone,
                    CalendarEvent.end_time >= now,
                    CalendarEvent.status.notin_(["cancelled", "canceled"]),
                )
                .order_by(CalendarEvent.start_time.asc())
                .first()
            )
    if not booking or not booking.summary:
        return None
    client_label, _, _ = _parse_summary_parts(booking.summary)
    cleaned = redact_phone_numbers(client_label or "").strip()
    if not cleaned or cleaned.lower() in {"client", "anonymous", "booking", "appointment", "[redacted-phone]"}:
        return None
    first_token = cleaned.split()[0].strip()
    if not first_token or "[redacted-phone]" in first_token.lower():
        return None
    return first_token


@router.get("/api/appointment-assistant/information-requests")
def list_pending_information_requests_for_assistant(
    db: Session = Depends(get_db),
):
    """Return strictly phone-scrubbed pending Information Requests for Tori / Assistant."""
    events = (
        db.query(ThreadEvent)
        .filter(ThreadEvent.type.in_(["information-request", "catch-up-handoff"]))
        .order_by(ThreadEvent.at.desc(), ThreadEvent.id.desc())
        .limit(100)
        .all()
    )
    items: List[Dict[str, Any]] = []
    for event in events:
        try:
            meta = json.loads(event.meta or "{}")
        except (TypeError, json.JSONDecodeError):
            meta = {}
        if not isinstance(meta, dict) or meta.get("status") == "resolved":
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
        if not customer_message:
            customer_message = (
                db.query(Message)
                .filter(
                    Message.thread_id == event.thread_id,
                    Message.role == "customer",
                )
                .order_by(Message.at.desc(), Message.id.desc())
                .first()
            )

        question = redact_phone_numbers(customer_message.text.strip() if customer_message and customer_message.text else "")
        reason = redact_phone_numbers(str(meta.get("reason") or "More business information is needed to answer this question."))
        client_name = _extract_client_first_name_for_thread(db, event.thread_id)
        items.append({
            "requestEventId": event.id,
            "question": question,
            "reason": reason,
            "clientName": client_name,
            "createdAt": format_dt(event.at),
        })

    return sanitize_user_payload({"items": items})


@router.post("/api/appointment-assistant/information-requests/{request_event_id}/respond")
def respond_to_forwarded_information_request(
    request_event_id: str,
    payload: AppointmentInformationRequestRespondInput,
    request: Request,
    db: Session = Depends(get_db),
):
    """Allow Tori (or Admin) to answer a pending Information Request without exposing threadId or phone."""
    request_event = (
        db.query(ThreadEvent)
        .filter(
            ThreadEvent.id == request_event_id,
            ThreadEvent.type.in_(["information-request", "catch-up-handoff"]),
        )
        .first()
    )
    if not request_event:
        raise HTTPException(status_code=404, detail="Information request not found.")
    role = _viewer_role(request)
    result = respond_to_information_request(
        request_event.thread_id,
        InformationRequestResponseInput(
            agentId=f"appointment-assistant-{role}",
            information=payload.answer,
            requestEventId=request_event.id,
        ),
        db,
    )
    return sanitize_user_payload(result)


@router.delete("/api/appointment-assistant/information-requests/{request_event_id}")
def delete_forwarded_information_request(
    request_event_id: str,
    request: Request,
    db: Session = Depends(get_db),
):
    """Admin-only: dismiss/delete a pending forwarded Information Request."""
    if _viewer_role(request) != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    request_event = (
        db.query(ThreadEvent)
        .filter(
            ThreadEvent.id == request_event_id,
            ThreadEvent.type.in_(["information-request", "catch-up-handoff"]),
        )
        .first()
    )
    if not request_event:
        raise HTTPException(status_code=404, detail="Information request not found.")
    dismiss_information_request(
        thread_id=request_event.thread_id,
        request_event_id=request_event.id,
        db=db,
    )
    return {"ok": True, "requestEventId": request_event_id}


@router.post("/api/admin/assistant-simulation/run")
async def run_admin_assistant_simulation(request: Request):
    """Admin-only: run the isolated 6-scenario live Assistant simulation."""
    if _viewer_role(request) != "admin":
        raise HTTPException(status_code=403, detail="Admin access required")
    return await asyncio.to_thread(run_assistant_simulation)


__all__ = [
    "router",
    "list_appointment_assistant_messages",
    "send_appointment_assistant_message",
    "run_appointment_workflow_case_action",
    "ack_appointment_assistant_alerts",
    "get_appointment_booking_audit",
    "list_pending_information_requests_for_assistant",
    "respond_to_forwarded_information_request",
    "delete_forwarded_information_request",
    "run_admin_assistant_simulation",
]
