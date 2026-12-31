"""User App bootstrap configuration and pool-safe Server-Sent Events (SSE) routes."""

from __future__ import annotations

from datetime import datetime, timedelta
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
    from backend.models.domain import ArrivalSession, UserNotificationTestRun
    from backend.schemas.domain import (
        TestNotificationAckInput,
        TriggerTestNotificationsInput,
        UserAppDiagnosticReportInput,
        VoiceTriggerSettingsInput,
    )
    from backend.services.arrival_service import send_arrival_clear_notifications
    from backend.services.user_service import (
        _summarize_user_agent,
        build_user_app_config_response,
        get_user_audio_suppression_reason,
        get_user_connection_count,
        list_user_diagnostic_events,
        load_user_app_config,
        publish_user_event,
        record_user_diagnostic_event,
        record_user_session_event,
        save_voice_trigger_settings,
        serialize_notification_test_run,
        serialize_user_diagnostic_event,
        stream_user_events,
    )
except ImportError:
    from core.database import get_db
    from models.domain import ArrivalSession, UserNotificationTestRun
    from schemas.domain import (
        TestNotificationAckInput,
        TriggerTestNotificationsInput,
        UserAppDiagnosticReportInput,
        VoiceTriggerSettingsInput,
    )
    from services.arrival_service import send_arrival_clear_notifications
    from services.user_service import (
        _summarize_user_agent,
        build_user_app_config_response,
        get_user_audio_suppression_reason,
        get_user_connection_count,
        list_user_diagnostic_events,
        load_user_app_config,
        publish_user_event,
        record_user_diagnostic_event,
        record_user_session_event,
        save_voice_trigger_settings,
        serialize_notification_test_run,
        serialize_user_diagnostic_event,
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
    is_test_user = bool(getattr(getattr(request, "state", None), "is_test_user", False))
    return StreamingResponse(
        stream_user_events(
            request=request,
            last_event_id=cursor,
            stream_timeout_seconds=stream_timeout_seconds,
            track_presence=not is_test_user,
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


GUIDED_TEST_SEQUENCE_STEPS = (
    (1, "new_booking"),
    (2, "customer_arrival"),
    (3, "booking_end_warning"),
)


def _build_test_notification_payload(
    event_type: str,
    test_id: str,
    new_booking_chime_count: int,
    *,
    sequence_id: Optional[str] = None,
    step_index: Optional[int] = None,
    step_total: Optional[int] = None,
) -> dict:
    ack_endpoint = f"/api/user/test-notification-receipt/{test_id}/ack"
    guided_meta: dict = {}
    if sequence_id is not None:
        guided_meta["sequenceId"] = sequence_id
    if step_index is not None:
        guided_meta["stepIndex"] = int(step_index)
    if step_total is not None:
        guided_meta["stepTotal"] = int(step_total)

    if event_type == "test_notification_invite":
        return {
            "category": "appointment_assistant",
            "behavior": "burst",
            "burstCount": 1,
            "forceMaxAlarmVolume": True,
            "title": "Quick Notification Test",
            "bodyLines": [
                "Can we conduct a quick notification test?",
            ],
            "ackEndpoint": ack_endpoint,
            "allowAck": True,
            "deepLinkPath": "/bookings",
            "isTest": True,
            "testId": test_id,
            **guided_meta,
        }
    if event_type == "new_booking":
        return {
            "category": "new_booking",
            "behavior": "burst",
            "burstCount": max(1, min(10, int(new_booking_chime_count))),
            "forceMaxAlarmVolume": True,
            "title": "[TEST] New Booking",
            "bodyLines": [
                "Test Client — 60m Booking",
                "Admin notification test (no real booking created)",
            ],
            "ackEndpoint": ack_endpoint,
            "allowAck": True,
            "deepLinkPath": "/bookings",
            "isTest": True,
            "testId": test_id,
            **guided_meta,
        }
    if event_type == "customer_arrival":
        return {
            "category": "customer_arrival",
            "behavior": "continuous_until_ack",
            "burstCount": 0,
            "forceMaxAlarmVolume": True,
            "title": "[TEST] Customer Has Arrived",
            "bodyLines": [
                "Test Client is waiting",
                "Tap Acknowledge to confirm receipt",
            ],
            "ackEndpoint": ack_endpoint,
            "alertMode": "ack_or_message",
            "allowAck": True,
            "deepLinkPath": "/arrivals",
            "isTest": True,
            "testId": test_id,
            **guided_meta,
        }
    if event_type == "booking_end_warning":
        return {
            "category": "booking_end_warning",
            "behavior": "continuous_until_ack",
            "burstCount": 0,
            "maxDurationMs": 30000,
            "forceMaxAlarmVolume": True,
            "title": "[TEST] Booking Ending Soon (5m)",
            "bodyLines": [
                "Test Client — 5 minutes remaining",
                "End-of-booking alarm test",
            ],
            "ackEndpoint": ack_endpoint,
            "allowAck": True,
            "deepLinkPath": "/arrivals",
            "isTest": True,
            "testId": test_id,
            **guided_meta,
        }
    if event_type == "arrival_message":
        return {
            "category": "arrival_message",
            "behavior": "burst",
            "burstCount": 1,
            "forceMaxAlarmVolume": True,
            "title": "[TEST] New Client Message",
            "bodyLines": [
                "Test Client: Just parked outside!",
                "Admin notification test",
            ],
            "ackEndpoint": ack_endpoint,
            "allowAck": True,
            "deepLinkPath": "/arrivals",
            "isTest": True,
            "testId": test_id,
            **guided_meta,
        }
    if event_type == "appointment_assistant_alert":
        return {
            "category": "appointment_assistant",
            "behavior": "burst",
            "burstCount": 1,
            "forceMaxAlarmVolume": True,
            "title": "[TEST] Appointment Assistant Alert",
            "bodyLines": [
                "Test alert requiring quick review",
                "Admin notification test",
            ],
            "ackEndpoint": ack_endpoint,
            "allowAck": True,
            "deepLinkPath": "/assistant",
            "isTest": True,
            "testId": test_id,
            **guided_meta,
        }
    raise HTTPException(status_code=400, detail=f"Unsupported test notification trigger: {event_type}")


@router.post("/api/admin/test-notifications/trigger")
def trigger_admin_test_notifications(
    request: Request,
    payload: TriggerTestNotificationsInput,
    db: Session = Depends(get_db),
):
    """Admin-only trigger for testing User App phone notifications with live SSE delivery/ack tracking."""
    _require_admin_role(request)
    cfg = load_user_app_config()
    chime_count = int(cfg.get("newBookingChimeCount", 2))
    created_runs: List[UserNotificationTestRun] = []

    for event_type in payload.triggers:
        now_utc = datetime.utcnow()
        test_id = str(uuid.uuid4())
        alert_id = f"test-notif:{test_id}"
        suppression_reason = get_user_audio_suppression_reason(
            event_type,
            now_utc=now_utc,
            cfg=cfg,
            db=db,
            simulate_active_booking=payload.simulateInBooking,
            bypass_quiet_rules=payload.bypassQuietRules,
        )
        if suppression_reason is not None:
            run = UserNotificationTestRun(
                id=test_id,
                event_type=event_type,
                alert_id=alert_id,
                user_app_event_id=None,
                simulate_in_booking=bool(payload.simulateInBooking),
                bypass_quiet_rules=bool(payload.bypassQuietRules),
                status="suppressed",
                suppression_reason=suppression_reason,
                created_at=now_utc,
            )
            db.add(run)
            db.commit()
            db.refresh(run)
            created_runs.append(run)
            continue

        envelope = _build_test_notification_payload(event_type, test_id, chime_count)
        # Commit test run before publishing so immediate SSE wakeup can find and mark it delivered by alert_id.
        run = UserNotificationTestRun(
            id=test_id,
            event_type=event_type,
            alert_id=alert_id,
            user_app_event_id=None,
            simulate_in_booking=bool(payload.simulateInBooking),
            bypass_quiet_rules=bool(payload.bypassQuietRules),
            status="sent",
            suppression_reason=None,
            created_at=now_utc,
        )
        db.add(run)
        db.commit()

        event_id = publish_user_event(
            event_type=event_type,
            payload=envelope,
            alert_id=alert_id,
            simulate_active_booking=payload.simulateInBooking,
            bypass_quiet_rules=payload.bypassQuietRules,
        )
        if event_id is None:
            db.query(UserNotificationTestRun).filter(UserNotificationTestRun.id == test_id).delete()
            db.commit()
            logger.error("Failed to publish test notification SSE event (event_type=%s, test_id=%s)", event_type, test_id)
            raise HTTPException(
                status_code=500,
                detail=f"Failed to publish test notification event for '{event_type}'.",
            )

        db.query(UserNotificationTestRun).filter(UserNotificationTestRun.id == test_id).update(
            {"user_app_event_id": int(event_id)}
        )
        db.commit()
        db.expire(run)
        refreshed = db.query(UserNotificationTestRun).filter(UserNotificationTestRun.id == test_id).first()
        created_runs.append(refreshed or run)

    active_conns = get_user_connection_count()
    return {
        "ok": True,
        "activeUserConnections": active_conns,
        "userOnline": active_conns > 0,
        "runs": [serialize_notification_test_run(r) for r in created_runs],
    }


@router.post("/api/admin/test-notifications/guided/start")
def start_admin_guided_notification_test(
    request: Request,
    db: Session = Depends(get_db),
):
    """Admin-only 1-click guided phone notification test sequence (Invite -> New Booking -> Arrival -> End Warning)."""
    _require_admin_role(request)
    cfg = load_user_app_config()
    chime_count = int(cfg.get("newBookingChimeCount", 2))
    sequence_id = str(uuid.uuid4())
    step_total = len(GUIDED_TEST_SEQUENCE_STEPS)
    now_utc = datetime.utcnow()

    invite_id = str(uuid.uuid4())
    invite_alert_id = f"test-notif:{invite_id}"
    invite_run = UserNotificationTestRun(
        id=invite_id,
        event_type="test_notification_invite",
        alert_id=invite_alert_id,
        user_app_event_id=None,
        simulate_in_booking=False,
        bypass_quiet_rules=True,
        status="sent",
        suppression_reason=None,
        ack_mode=None,
        sequence_id=sequence_id,
        step_index=0,
        step_total=step_total,
        created_at=now_utc,
    )

    queued_runs: List[UserNotificationTestRun] = []
    for step_idx, event_type in GUIDED_TEST_SEQUENCE_STEPS:
        step_id = str(uuid.uuid4())
        queued_runs.append(
            UserNotificationTestRun(
                id=step_id,
                event_type=event_type,
                alert_id=f"test-notif:{step_id}",
                user_app_event_id=None,
                simulate_in_booking=False,
                bypass_quiet_rules=True,
                status="queued",
                suppression_reason=None,
                ack_mode=None,
                sequence_id=sequence_id,
                step_index=step_idx,
                step_total=step_total,
                created_at=now_utc,
            )
        )

    all_runs = [invite_run, *queued_runs]
    db.add_all(all_runs)
    db.commit()

    envelope = _build_test_notification_payload(
        "test_notification_invite",
        invite_id,
        chime_count,
        sequence_id=sequence_id,
        step_index=0,
        step_total=step_total,
    )
    event_id = publish_user_event(
        event_type="test_notification_invite",
        payload=envelope,
        alert_id=invite_alert_id,
        bypass_quiet_rules=True,
    )
    if event_id is None:
        db.query(UserNotificationTestRun).filter(
            UserNotificationTestRun.sequence_id == sequence_id
        ).delete()
        db.commit()
        logger.error("Failed to publish guided test invite SSE event (sequence_id=%s)", sequence_id)
        raise HTTPException(
            status_code=500,
            detail="Failed to publish guided notification test invite event.",
        )

    db.query(UserNotificationTestRun).filter(UserNotificationTestRun.id == invite_id).update(
        {"user_app_event_id": int(event_id)}
    )
    db.commit()

    refreshed_runs = (
        db.query(UserNotificationTestRun)
        .filter(UserNotificationTestRun.sequence_id == sequence_id)
        .order_by(UserNotificationTestRun.step_index.asc())
        .all()
    )
    active_conns = get_user_connection_count()
    return {
        "ok": True,
        "sequenceId": sequence_id,
        "activeUserConnections": active_conns,
        "userOnline": active_conns > 0,
        "runs": [serialize_notification_test_run(r) for r in refreshed_runs],
    }


@router.post("/api/admin/user-guided-tour/trigger")
def trigger_admin_user_guided_tour(
    request: Request,
    db: Session = Depends(get_db),
):
    """Admin-only remote trigger to invite Tori to start Rachel's Full Guided Voice Tour on her phone."""
    _require_admin_role(request)
    cfg = load_user_app_config()
    if not bool(cfg.get("userAssistantAiEnabled", True)):
        raise HTTPException(
            status_code=409,
            detail="User Assistant AI is currently disabled in Settings. Enable it before sending Rachel's guided tour.",
        )

    now_utc = datetime.utcnow()
    test_id = str(uuid.uuid4())
    alert_id = f"guided-tour:{test_id}"
    ack_endpoint = f"/api/user/test-notification-receipt/{test_id}/ack"

    run = UserNotificationTestRun(
        id=test_id,
        event_type="guided_voice_tour_invite",
        alert_id=alert_id,
        user_app_event_id=None,
        simulate_in_booking=False,
        bypass_quiet_rules=True,
        status="sent",
        suppression_reason=None,
        created_at=now_utc,
    )
    db.add(run)
    db.commit()

    envelope = {
        "category": "appointment_assistant",
        "behavior": "burst",
        "burstCount": 1,
        "forceMaxAlarmVolume": False,
        "title": "Rachel — Guided Voice Tour",
        "bodyLines": [
            "Rachel is ready to give you a guided voice tour of how your app, notifications, arrivals, and assistant work.",
        ],
        "ackEndpoint": ack_endpoint,
        "allowAck": True,
        "deepLinkPath": "/assistant",
        "isTest": True,
        "testId": test_id,
    }
    event_id = publish_user_event(
        event_type="guided_voice_tour_invite",
        payload=envelope,
        alert_id=alert_id,
        bypass_quiet_rules=True,
    )
    if event_id is None:
        db.query(UserNotificationTestRun).filter(UserNotificationTestRun.id == test_id).delete()
        db.commit()
        logger.error("Failed to publish guided_voice_tour_invite SSE event (test_id=%s)", test_id)
        raise HTTPException(
            status_code=500,
            detail="Failed to publish Rachel's guided voice tour invite event.",
        )

    db.query(UserNotificationTestRun).filter(UserNotificationTestRun.id == test_id).update(
        {"user_app_event_id": int(event_id)}
    )
    db.commit()
    db.expire(run)
    refreshed = db.query(UserNotificationTestRun).filter(UserNotificationTestRun.id == test_id).first()
    active_conns = get_user_connection_count()
    return {
        "ok": True,
        "activeUserConnections": active_conns,
        "userOnline": active_conns > 0,
        "run": serialize_notification_test_run(refreshed or run),
    }


@router.get("/api/admin/test-notifications/status")
def get_admin_test_notifications_status(
    request: Request,
    db: Session = Depends(get_db),
):
    """Admin-only status polling endpoint returning live phone connection state and recent test runs."""
    _require_admin_role(request)
    rows = (
        db.query(UserNotificationTestRun)
        .order_by(UserNotificationTestRun.created_at.desc(), UserNotificationTestRun.step_index.asc())
        .limit(20)
        .all()
    )
    active_conns = get_user_connection_count()
    return {
        "activeUserConnections": active_conns,
        "userOnline": active_conns > 0,
        "runs": [serialize_notification_test_run(r) for r in rows],
    }


@router.get("/api/user/test-notifications/pending")
@router.get("/api/employee/test-notifications/pending")
def get_pending_user_test_notifications(
    db: Session = Depends(get_db),
):
    """Return unacknowledged test notifications created in the last 10 minutes for the User App modal."""
    now_utc = datetime.utcnow()
    cutoff = now_utc - timedelta(minutes=10)
    rows = (
        db.query(UserNotificationTestRun)
        .filter(
            UserNotificationTestRun.created_at >= cutoff,
            UserNotificationTestRun.status.in_(("sent", "delivered_to_phone")),
        )
        .order_by(UserNotificationTestRun.step_index.asc(), UserNotificationTestRun.created_at.asc())
        .all()
    )
    updated = False
    for row in rows:
        if row.status == "sent":
            row.status = "delivered_to_phone"
            if row.delivered_at is None:
                row.delivered_at = now_utc
            updated = True
    if updated:
        db.commit()
        for row in rows:
            db.refresh(row)

    return {
        "runs": [serialize_notification_test_run(r) for r in rows],
    }


@router.post("/api/user/test-notification-receipt/{test_id}/ack")
@router.post("/api/employee/test-notification-receipt/{test_id}/ack")
def acknowledge_user_test_notification(
    test_id: str,
    payload: Optional[TestNotificationAckInput] = Body(default=None),
    db: Session = Depends(get_db),
):
    """Phone receipt endpoint hit by User App modal or Android AlarmEngine.dispatchAckPost()."""
    run = db.query(UserNotificationTestRun).filter(UserNotificationTestRun.id == test_id).first()
    if run is None:
        raise HTTPException(status_code=404, detail="Notification test run not found.")

    ack_mode = payload.ackMode if payload is not None else None
    effective_ack_mode = ack_mode if ack_mode is not None else run.ack_mode

    now_utc = datetime.utcnow()
    if ack_mode is not None:
        run.ack_mode = ack_mode
    if run.acknowledged_at is None:
        run.acknowledged_at = now_utc
    if run.delivered_at is None:
        run.delivered_at = run.acknowledged_at
    run.status = "declined_by_user" if effective_ack_mode == "declined" else "acknowledged_on_phone"
    db.commit()
    db.refresh(run)

    publish_user_event(
        event_type="alert_silenced",
        alert_id=run.alert_id,
        payload={
            "category": "system",
            "behavior": "silence",
            "targetAlertId": run.alert_id,
            "title": "Test Notification Acknowledged",
            "bodyLines": [],
        },
    )

    next_step_serialized = None
    if run.sequence_id and run.step_index is not None:
        if effective_ack_mode == "declined":
            db.query(UserNotificationTestRun).filter(
                UserNotificationTestRun.sequence_id == run.sequence_id,
                UserNotificationTestRun.status == "queued",
            ).update({"status": "cancelled_by_decline"}, synchronize_session=False)
            db.commit()
        else:
            next_step = (
                db.query(UserNotificationTestRun)
                .filter(
                    UserNotificationTestRun.sequence_id == run.sequence_id,
                    UserNotificationTestRun.step_index == int(run.step_index) + 1,
                    UserNotificationTestRun.status == "queued",
                )
                .first()
            )
            if next_step is not None:
                cfg = load_user_app_config()
                chime_count = int(cfg.get("newBookingChimeCount", 2))
                step_now = datetime.utcnow()
                next_step.status = "sent"
                next_step.created_at = step_now
                db.commit()

                next_envelope = _build_test_notification_payload(
                    next_step.event_type,
                    next_step.id,
                    chime_count,
                    sequence_id=next_step.sequence_id,
                    step_index=next_step.step_index,
                    step_total=next_step.step_total,
                )
                next_event_id = publish_user_event(
                    event_type=next_step.event_type,
                    payload=next_envelope,
                    alert_id=next_step.alert_id,
                    bypass_quiet_rules=True,
                )
                if next_event_id is None:
                    next_step.status = "queued"
                    db.commit()
                    logger.error(
                        "Failed to publish guided test next step SSE event (sequence_id=%s, step_index=%s)",
                        next_step.sequence_id,
                        next_step.step_index,
                    )
                    raise HTTPException(
                        status_code=500,
                        detail=f"Failed to publish guided test step '{next_step.event_type}'.",
                    )

                db.query(UserNotificationTestRun).filter(
                    UserNotificationTestRun.id == next_step.id
                ).update({"user_app_event_id": int(next_event_id)})
                db.commit()
                db.expire(next_step)
                refreshed_next = (
                    db.query(UserNotificationTestRun)
                    .filter(UserNotificationTestRun.id == next_step.id)
                    .first()
                )
                next_step_serialized = serialize_notification_test_run(refreshed_next or next_step)

    return {
        "ok": True,
        "run": serialize_notification_test_run(run),
        "nextStep": next_step_serialized,
    }


_DIAGNOSTIC_TO_SESSION_EVENT = {
    "android_crash": "crash",
    "android_exit_reason": "app_exit",
    "android_task_removed": "app_exit",
    "webview_error": "js_error",
    "webview_unhandled_rejection": "js_error",
}


@router.post("/api/user/app-diagnostics")
@router.post("/api/employee/app-diagnostics")
def report_user_app_diagnostic(
    payload: UserAppDiagnosticReportInput,
    request: Request,
    db: Session = Depends(get_db),
):
    """Persist a phone-scrubbed User App crash, OS exit reason, or WebView error report."""
    if bool(getattr(getattr(request, "state", None), "is_test_user", False)):
        return {"recorded": False, "skipped": "test_user"}
    cfg = load_user_app_config()
    auth_username = str(getattr(getattr(request, "state", None), "auth_username", None) or "").strip()
    auth_role = getattr(getattr(request, "state", None), "auth_role", None)
    username = auth_username or str(cfg.get("userUsername") or "user").strip() or "user"
    device = (
        str(payload.device or "").strip()[:160]
        or _summarize_user_agent(request.headers.get("user-agent"))
    )
    row = record_user_diagnostic_event(
        db,
        event_type=payload.eventType,
        severity=payload.severity,
        reason=payload.reason,
        detail=payload.detail,
        username=username,
        device=device,
        app_version=payload.appVersion,
        os_version=payload.osVersion,
        occurred_at=payload.occurredAt,
    )
    log_fn = logger.error if row.severity == "error" else logger.warning
    log_fn(
        "User App diagnostic recorded: type=%s severity=%s reason=%s device=%s appVersion=%s osVersion=%s",
        row.event_type,
        row.severity,
        row.reason or "-",
        row.device or "Unknown device",
        row.app_version or "-",
        row.os_version or "-",
    )
    session_event = _DIAGNOSTIC_TO_SESSION_EVENT.get(row.event_type)
    if session_event and auth_role != "admin":
        summary_detail = row.reason or (row.detail or "")[:160]
        try:
            record_user_session_event(
                session_event,
                username,
                device,
                detail=summary_detail,
            )
        except Exception:
            logger.exception("Failed to mirror diagnostic event into userLoginHistory")
    return {
        "ok": True,
        "item": serialize_user_diagnostic_event(row),
    }


@router.get("/api/admin/user-diagnostics")
def get_admin_user_diagnostics(
    request: Request,
    limit: int = Query(default=100, ge=1, le=250),
    category: str = Query(default="all"),
    db: Session = Depends(get_db),
):
    """Admin-only unified timeline of User App crashes, OS exit reasons, WebView errors, and logins/logouts."""
    _require_admin_role(request)
    items, total = list_user_diagnostic_events(db, limit=limit, category=category)
    return {
        "items": items,
        "total": total,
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
    "trigger_admin_test_notifications",
    "start_admin_guided_notification_test",
    "trigger_admin_user_guided_tour",
    "get_admin_test_notifications_status",
    "get_pending_user_test_notifications",
    "acknowledge_user_test_notification",
    "report_user_app_diagnostic",
    "get_admin_user_diagnostics",
]
