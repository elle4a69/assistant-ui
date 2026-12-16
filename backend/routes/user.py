"""User App bootstrap configuration and pool-safe Server-Sent Events (SSE) routes."""

from __future__ import annotations

from datetime import datetime
import logging
from typing import List, Optional
import uuid

from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import and_, or_
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

try:
    from backend.core.database import get_db
    from backend.models.domain import ArrivalSession
    from backend.schemas.domain import VoiceTriggerSettingsInput
    from backend.services.arrival_service import send_arrival_clear_notifications
    from backend.services.user_service import (
        build_user_app_config_response,
        get_user_connection_count,
        load_user_app_config,
        publish_user_event,
        save_voice_trigger_settings,
        stream_user_events,
    )
except ImportError:
    from core.database import get_db
    from models.domain import ArrivalSession
    from schemas.domain import VoiceTriggerSettingsInput
    from services.arrival_service import send_arrival_clear_notifications
    from services.user_service import (
        build_user_app_config_response,
        get_user_connection_count,
        load_user_app_config,
        publish_user_event,
        save_voice_trigger_settings,
        stream_user_events,
    )

router = APIRouter()


@router.get("/api/user/app-config")
@router.get("/api/employee/app-config")
def get_user_app_config(db: Session = Depends(get_db)):
    """Return thin-shell bootstrap config, build hash, SMS trigger rules, and ICE servers."""
    return build_user_app_config_response(db=db)


@router.get("/api/user/events")
@router.get("/api/employee/events")
async def get_user_events_stream(
    request: Request,
    last_event_id: Optional[int] = Query(default=None, alias="lastEventId", ge=0),
    stream_timeout_seconds: Optional[float] = Query(default=None, alias="streamTimeoutSeconds", ge=0.0, le=60.0),
):
    """Stream phone-scrubbed declarative user events without holding a pooled DB session."""
    header_val = (request.headers.get("Last-Event-ID") or "").strip()
    cursor = 0
    if last_event_id is not None:
        cursor = int(last_event_id)
    elif header_val.isdigit():
        cursor = int(header_val)

    headers = {
        "Cache-Control": "no-cache, no-transform",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
    }
    return StreamingResponse(
        stream_user_events(
            request=request,
            last_event_id=cursor,
            stream_timeout_seconds=stream_timeout_seconds,
        ),
        media_type="text/event-stream",
        headers=headers,
    )


@router.get("/api/user/voice-trigger-settings")
@router.get("/api/employee/voice-trigger-settings")
def get_user_voice_trigger_settings():
    """Return voice-activated offline deterrence alert settings and configVersion."""
    cfg = load_user_app_config()
    return {
        "voiceTriggerEnabled": bool(cfg["voiceTriggerEnabled"]),
        "voiceTriggerPhrase": cfg["voiceTriggerPhrase"],
        "voiceTriggerMessage1": cfg["voiceTriggerMessage1"],
        "voiceTriggerMessage2": cfg["voiceTriggerMessage2"],
        "configVersion": cfg["configVersion"],
    }


@router.put("/api/user/voice-trigger-settings")
@router.put("/api/employee/voice-trigger-settings")
def update_user_voice_trigger_settings(payload: VoiceTriggerSettingsInput):
    """Persist voice-activated offline deterrence alert settings and broadcast config_updated SSE."""
    try:
        return save_voice_trigger_settings(
            enabled=payload.voiceTriggerEnabled,
            phrase=payload.voiceTriggerPhrase,
            message1=payload.voiceTriggerMessage1,
            message2=payload.voiceTriggerMessage2,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _require_admin_role(request: Request) -> None:
    if getattr(getattr(request, "state", None), "auth_role", None) != "admin":
        raise HTTPException(status_code=403, detail="Admin access required.")


class TriggerUserAlarmInput(BaseModel):
    message: Optional[str] = Field(default=None, max_length=240)


@router.post("/api/admin/user-alarm/trigger")
def trigger_user_phone_alarm(
    request: Request,
    payload: Optional[TriggerUserAlarmInput] = Body(default=None),
):
    """Admin-only remote trigger to sound a continuous loud alarm on the User App phone."""
    _require_admin_role(request)
    custom_msg = (payload.message or "").strip() if payload else ""
    body_line = custom_msg or "Admin needs your attention right now."
    alert_id = f"admin_alarm:{uuid.uuid4().hex[:12]}"
    event_id = publish_user_event(
        event_type="admin_manual_alarm",
        alert_id=alert_id,
        payload={
            "category": "admin_alarm",
            "behavior": "continuous_until_ack",
            "burstCount": 0,
            "forceMaxAlarmVolume": True,
            "title": "Admin Alarm",
            "bodyLines": [body_line],
            "message": body_line,
            "deepLinkPath": "/arrivals",
            "allowAck": True,
        },
    )
    if event_id is None:
        logger.error("Failed to publish admin_manual_alarm SSE event (alert_id=%s)", alert_id)
        raise HTTPException(status_code=500, detail="Failed to publish user phone alarm trigger event.")
    return {
        "ok": True,
        "action": "triggered",
        "alertId": alert_id,
        "message": body_line,
        "activeUserConnections": get_user_connection_count(),
    }


@router.post("/api/admin/user-alarm/silence")
def silence_user_phone_alarm(
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    """Admin-only remote silence that clears active arrival/end-warning DB alarm flags and kills phone audio."""
    _require_admin_role(request)
    now = datetime.utcnow()
    cleared_session_ids: List[str] = []
    try:
        sessions = (
            db.query(ArrivalSession)
            .filter(
                or_(
                    and_(
                        ArrivalSession.status == "active",
                        or_(
                            ArrivalSession.acknowledged_at.is_(None),
                            ArrivalSession.next_alert_at.isnot(None),
                        ),
                    ),
                    ArrivalSession.followup_alert_active.is_(True),
                    ArrivalSession.followup_alert_at.isnot(None),
                    ArrivalSession.booking_end_alarm_active.is_(True),
                    ArrivalSession.booking_end_alarm_at.isnot(None),
                )
            )
            .all()
        )
        for session in sessions:
            modified = False
            if session.status == "active" and (
                session.acknowledged_at is None or session.next_alert_at is not None
            ):
                if session.acknowledged_at is None:
                    session.acknowledged_at = now
                session.next_alert_at = None
                modified = True

            if session.followup_alert_active or session.followup_alert_at is not None:
                session.followup_alert_active = False
                session.followup_alert_at = None
                modified = True

            if session.booking_end_alarm_active or session.booking_end_alarm_at is not None:
                session.booking_end_alarm_active = False
                session.booking_end_alarm_at = None
                if session.booking_end_alarm_acked_at is None:
                    session.booking_end_alarm_acked_at = now
                modified = True

            if modified:
                session.last_activity_at = now
                cleared_session_ids.append(session.id)

        if cleared_session_ids:
            db.commit()
    except Exception as exc:
        db.rollback()
        logger.exception("Failed to clear active arrival alarm flags before silencing user phone alarm")
        raise HTTPException(
            status_code=500,
            detail="Failed to clear active arrival alarm state in database.",
        ) from exc

    for session_id in cleared_session_ids:
        background_tasks.add_task(send_arrival_clear_notifications, session_id)

    event_id = publish_user_event(
        event_type="alert_silenced",
        alert_id="*",
        payload={
            "category": "system",
            "behavior": "silence",
            "targetAlertId": "*",
            "title": "Alarms Silenced by Admin",
            "bodyLines": [],
        },
    )
    if event_id is None:
        logger.error("Failed to publish alert_silenced wildcard SSE event")
        raise HTTPException(status_code=500, detail="Failed to publish user phone alarm silence event.")

    return {
        "ok": True,
        "action": "silenced",
        "clearedSessions": len(cleared_session_ids),
        "activeUserConnections": get_user_connection_count(),
    }


__all__ = [
    "router",
    "TriggerUserAlarmInput",
    "get_user_app_config",
    "get_user_events_stream",
    "get_user_voice_trigger_settings",
    "update_user_voice_trigger_settings",
    "trigger_user_phone_alarm",
    "silence_user_phone_alarm",
]
