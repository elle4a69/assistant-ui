"""User App bootstrap configuration and pool-safe Server-Sent Events (SSE) routes."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

try:
    from backend.core.database import get_db
    from backend.schemas.domain import VoiceTriggerSettingsInput
    from backend.services.user_service import (
        build_user_app_config_response,
        load_user_app_config,
        save_voice_trigger_settings,
        stream_user_events,
    )
except ImportError:
    from core.database import get_db
    from schemas.domain import VoiceTriggerSettingsInput
    from services.user_service import (
        build_user_app_config_response,
        load_user_app_config,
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


__all__ = [
    "router",
    "get_user_app_config",
    "get_user_events_stream",
    "get_user_voice_trigger_settings",
    "update_user_voice_trigger_settings",
]
