"""Employee App bootstrap configuration and pool-safe Server-Sent Events (SSE) routes."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse

try:
    from backend.services.employee_service import (
        build_employee_app_config_response,
        stream_employee_events,
    )
except ImportError:
    from services.employee_service import (
        build_employee_app_config_response,
        stream_employee_events,
    )

router = APIRouter()


@router.get("/api/employee/app-config")
def get_employee_app_config():
    """Return thin-shell bootstrap config, build hash, SMS trigger rules, and ICE servers."""
    return build_employee_app_config_response()


@router.get("/api/employee/events")
async def get_employee_events_stream(
    request: Request,
    last_event_id: Optional[int] = Query(default=None, alias="lastEventId", ge=0),
    stream_timeout_seconds: Optional[float] = Query(default=None, alias="streamTimeoutSeconds", ge=0.0, le=60.0),
):
    """Stream phone-scrubbed declarative employee events without holding a pooled DB session."""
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
        stream_employee_events(
            request=request,
            last_event_id=cursor,
            stream_timeout_seconds=stream_timeout_seconds,
        ),
        media_type="text/event-stream",
        headers=headers,
    )


__all__ = [
    "router",
    "get_employee_app_config",
    "get_employee_events_stream",
]
