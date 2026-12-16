"""Appointment Assistant & Autonomous Appointment Workflow API routes."""

from __future__ import annotations

from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

try:
    from backend.core.database import get_db
    from backend.schemas.domain import (
        AppointmentAlertAckInput,
        AppointmentAssistantMessageInput,
        AppointmentCaseActionInput,
    )
    from backend.services.appointment_workflow_service import (
        acknowledge_assistant_alerts,
        execute_user_case_action,
        get_assistant_thread_state,
        get_booking_audit_trail,
        handle_user_enquiry_message,
    )
    from backend.services.user_service import sanitize_user_payload
except ImportError:
    from core.database import get_db
    from schemas.domain import (
        AppointmentAlertAckInput,
        AppointmentAssistantMessageInput,
        AppointmentCaseActionInput,
    )
    from services.appointment_workflow_service import (
        acknowledge_assistant_alerts,
        execute_user_case_action,
        get_assistant_thread_state,
        get_booking_audit_trail,
        handle_user_enquiry_message,
    )
    from services.user_service import sanitize_user_payload

router = APIRouter()


def _viewer_role(request: Request) -> str:
    return "user" if getattr(getattr(request, "state", None), "auth_role", None) == "user" else "admin"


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
    payload = get_assistant_thread_state(db, limit=limit)
    return _maybe_sanitize_for_role(request, payload)


@router.post("/api/appointment-assistant/messages")
def send_appointment_assistant_message(
    payload: AppointmentAssistantMessageInput,
    request: Request,
    db: Session = Depends(get_db),
):
    role = _viewer_role(request)
    try:
        result = handle_user_enquiry_message(
            db,
            message=payload.message,
            booking_id=payload.bookingId,
            sender_role=role,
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


__all__ = [
    "router",
    "list_appointment_assistant_messages",
    "send_appointment_assistant_message",
    "run_appointment_workflow_case_action",
    "ack_appointment_assistant_alerts",
    "get_appointment_booking_audit",
]
