"""Programmable Demo Sandbox service.

Provides 6 deterministic, local-only sandbox actions for safe live demonstrations
and testing without ever touching Google Calendar, outbound SMS/MMS gateways, or
learned business knowledge.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import logging
from typing import Any, Dict, List, Optional, Tuple
import uuid

from sqlalchemy import or_
from sqlalchemy.orm import Session

try:
    from backend.models.domain import (
        AppointmentWorkflowCase,
        ArrivalChatMessage,
        ArrivalSession,
        CalendarEvent,
        Message,
        Thread,
        ThreadEvent,
        UserAppEvent,
    )
    from backend.services.arrival_service import to_hobart_naive
    from backend.services.user_service import load_user_app_config, publish_user_event
except ImportError:
    from models.domain import (
        AppointmentWorkflowCase,
        ArrivalChatMessage,
        ArrivalSession,
        CalendarEvent,
        Message,
        Thread,
        ThreadEvent,
        UserAppEvent,
    )
    from services.arrival_service import to_hobart_naive
    from services.user_service import load_user_app_config, publish_user_event

logger = logging.getLogger(__name__)

DEMO_ID_PREFIX = "demo-sandbox-"
DEMO_PHONE_PREFIX = "demo:"

DEMO_BOOKING_1_ID = "demo-sandbox-booking-1"
DEMO_THREAD_1_ID = "demo-sandbox-thread-1"
DEMO_SESSION_1_ID = "demo-sandbox-session-1"
DEMO_INVITE_1_HASH = "demo-sandbox-invite-1"

DEMO_BOOKING_2_ID = "demo-sandbox-booking-2"
DEMO_THREAD_2_ID = "demo-sandbox-thread-2"
DEMO_SESSION_2_ID = "demo-sandbox-session-2"
DEMO_INVITE_2_HASH = "demo-sandbox-invite-2"

DEMO_THREAD_Q_ID = "demo-sandbox-thread-q"
DEMO_MSG_Q_ID = "demo-sandbox-msg-q"
DEMO_EVT_Q_ID = "demo-sandbox-evt-q"

VALID_DEMO_SANDBOX_ACTIONS: Tuple[str, ...] = (
    "simulate_booking",
    "simulate_arrival",
    "simulate_overlap_arrival",
    "simulate_question",
    "simulate_end_of_booking",
    "reset_demo",
)


def _now_utc_and_hobart() -> Tuple[datetime, datetime]:
    now_utc = datetime.utcnow()
    now_hobart = to_hobart_naive(now_utc.replace(tzinfo=timezone.utc))
    return now_utc, now_hobart


def _publish_calendar_refresh(booking_id: Optional[str] = None) -> None:
    payload: Dict[str, Any] = {
        "category": "system",
        "behavior": "none",
        "burstCount": 0,
        "forceMaxAlarmVolume": False,
        "title": "Calendar Updated",
        "bodyLines": [],
        "ackEndpoint": None,
        "deepLinkPath": "/bookings",
        "demoSandbox": True,
    }
    if booking_id:
        payload["bookingId"] = booking_id
    publish_user_event(
        event_type="calendar_refresh",
        payload=payload,
        bypass_quiet_rules=True,
    )


def _upsert_demo_primary_booking_and_session(
    db: Session,
    *,
    now_utc: datetime,
    now_hobart: datetime,
    booking_status: str = "scheduled",
    session_status: str = "invited",
) -> Tuple[CalendarEvent, Thread, ArrivalSession]:
    """Ensure [DEMO] Sam booking, thread, and arrival session exist locally."""
    start_hobart = (now_hobart + timedelta(minutes=15)).replace(second=0, microsecond=0)
    end_hobart = start_hobart + timedelta(minutes=60)

    thread = db.query(Thread).filter(Thread.id == DEMO_THREAD_1_ID).first()
    if thread is None:
        thread = (
            db.query(Thread)
            .filter(
                Thread.sms_account_key == "primary",
                Thread.customer_phone == "demo:sandbox-sam",
            )
            .first()
        )
    if thread is None:
        thread = Thread(
            id=DEMO_THREAD_1_ID,
            customer_phone="demo:sandbox-sam",
            sms_account_key="primary",
            state="auto-reply",
            sla_due_at=now_utc + timedelta(hours=1),
            unread_count=0,
            auto_reply_enabled=True,
            created_at=now_utc,
            updated_at=now_utc,
        )
        db.add(thread)
    else:
        thread.state = "auto-reply"
        thread.sla_due_at = now_utc + timedelta(hours=1)
        thread.updated_at = now_utc

    booking = db.query(CalendarEvent).filter(CalendarEvent.id == DEMO_BOOKING_1_ID).first()
    if booking is None:
        booking = CalendarEvent(
            id=DEMO_BOOKING_1_ID,
            summary="[DEMO] Sam — 1 hr",
            customer_phone="demo:sandbox-sam",
            sms_account_key="primary",
            thread_id=thread.id,
            start_time=start_hobart,
            end_time=end_hobart,
            status=booking_status,
            amount=300,
            show_duration=True,
            notes="[DEMO] Simulated booking",
            created_at=now_utc,
        )
        db.add(booking)
    else:
        booking.summary = "[DEMO] Sam — 1 hr"
        booking.customer_phone = "demo:sandbox-sam"
        booking.sms_account_key = "primary"
        booking.thread_id = thread.id
        booking.start_time = start_hobart
        booking.end_time = end_hobart
        booking.status = booking_status
        booking.amount = 300
        booking.show_duration = True
        booking.notes = "[DEMO] Simulated booking"

    session = db.query(ArrivalSession).filter(ArrivalSession.id == DEMO_SESSION_1_ID).first()
    if session is None:
        session = ArrivalSession(
            id=DEMO_SESSION_1_ID,
            booking_id=DEMO_BOOKING_1_ID,
            thread_id=thread.id,
            sms_account_key="primary",
            invite_token_hash=DEMO_INVITE_1_HASH,
            status=session_status,
            expires_at=now_utc + timedelta(hours=12),
            created_at=now_utc,
            last_activity_at=now_utc,
        )
        db.add(session)
    else:
        session.booking_id = DEMO_BOOKING_1_ID
        session.thread_id = thread.id
        session.sms_account_key = "primary"
        session.status = session_status
        session.expires_at = now_utc + timedelta(hours=12)
        session.last_activity_at = now_utc

    db.flush()
    return booking, thread, session


def get_demo_sandbox_status(db: Session) -> Dict[str, Any]:
    """Return live counts and IDs of active [DEMO] sandbox rows."""
    bookings = (
        db.query(CalendarEvent)
        .filter(
            or_(
                CalendarEvent.id.like(f"{DEMO_ID_PREFIX}%"),
                CalendarEvent.customer_phone.like(f"{DEMO_PHONE_PREFIX}%"),
            )
        )
        .order_by(CalendarEvent.id.asc())
        .all()
    )
    sessions = (
        db.query(ArrivalSession)
        .filter(ArrivalSession.id.like(f"{DEMO_ID_PREFIX}%"))
        .order_by(ArrivalSession.id.asc())
        .all()
    )

    demo_thread_ids = [
        row[0]
        for row in db.query(Thread.id)
        .filter(
            or_(
                Thread.id.like(f"{DEMO_ID_PREFIX}%"),
                Thread.customer_phone.like(f"{DEMO_PHONE_PREFIX}%"),
            )
        )
        .all()
    ]
    pending_question_ids: List[str] = []
    if demo_thread_ids:
        q_events = (
            db.query(ThreadEvent)
            .filter(
                ThreadEvent.thread_id.in_(demo_thread_ids),
                ThreadEvent.type.in_(["information-request", "catch-up-handoff"]),
            )
            .order_by(ThreadEvent.at.desc(), ThreadEvent.id.desc())
            .all()
        )
        for ev in q_events:
            try:
                meta = json.loads(ev.meta or "{}")
            except (TypeError, json.JSONDecodeError):
                meta = {}
            if isinstance(meta, dict) and meta.get("status") != "resolved":
                pending_question_ids.append(ev.id)

    booking_ids = [b.id for b in bookings]
    session_ids = [s.id for s in sessions]
    active_demo = bool(booking_ids or session_ids or pending_question_ids)
    return {
        "activeDemo": active_demo,
        "counts": {
            "bookings": len(booking_ids),
            "arrivalSessions": len(session_ids),
            "pendingQuestions": len(pending_question_ids),
        },
        "bookingIds": booking_ids,
        "sessionIds": session_ids,
        "questionEventIds": pending_question_ids,
    }


def run_demo_sandbox_action(db: Session, action: str) -> Dict[str, Any]:
    """Execute one of the 6 local-only Programmable Demo Sandbox actions."""
    clean_action = (action or "").strip().lower()
    if clean_action not in VALID_DEMO_SANDBOX_ACTIONS:
        raise ValueError(
            f"Unknown demo sandbox action '{action}'. Must be one of: {', '.join(VALID_DEMO_SANDBOX_ACTIONS)}"
        )

    now_utc, now_hobart = _now_utc_and_hobart()

    if clean_action == "simulate_booking":
        booking, _thread, session = _upsert_demo_primary_booking_and_session(
            db,
            now_utc=now_utc,
            now_hobart=now_hobart,
            booking_status="scheduled",
            session_status="invited",
        )
        db.commit()

        emp_cfg = load_user_app_config()
        publish_user_event(
            event_type="new_booking",
            alert_id=f"booking:{booking.id}",
            payload={
                "category": "new_booking",
                "behavior": "burst",
                "burstCount": int(emp_cfg.get("newBookingChimeCount", 2)),
                "maxDurationMs": 1800,
                "forceMaxAlarmVolume": True,
                "title": "[DEMO] New Booking Confirmed",
                "bodyLines": [
                    "[DEMO] Sam · 1 hr ($300)",
                    booking.start_time.strftime("%a %d %b, %I:%M %p"),
                ],
                "ackEndpoint": None,
                "deepLinkPath": "/bookings",
                "bookingId": booking.id,
                "demoSandbox": True,
            },
            bypass_quiet_rules=True,
        )
        _publish_calendar_refresh(booking.id)
        status = get_demo_sandbox_status(db)
        return {
            "ok": True,
            "action": clean_action,
            "summary": "Simulated [DEMO] Sam 1-hour booking ($300) and fired New Booking chime.",
            "bookingId": booking.id,
            "sessionId": session.id,
            "status": status,
        }

    if clean_action == "simulate_arrival":
        booking, _thread, session = _upsert_demo_primary_booking_and_session(
            db,
            now_utc=now_utc,
            now_hobart=now_hobart,
            booking_status="arrived",
            session_status="active",
        )
        session.activated_at = now_utc
        session.last_activity_at = now_utc
        session.client_last_seen_at = now_utc
        session.acknowledged_at = None
        session.deferred_loud_alert_at = None
        session.deferred_wait_msg_due_at = None
        session.deferred_ai_reply_due_at = None

        existing_client_msg = (
            db.query(ArrivalChatMessage)
            .filter(
                ArrivalChatMessage.session_id == session.id,
                ArrivalChatMessage.sender == "client",
            )
            .first()
        )
        if existing_client_msg is None:
            db.add(
                ArrivalChatMessage(
                    id=str(uuid.uuid4()),
                    session_id=session.id,
                    sender="client",
                    text="Hi! I'm parked out front in the car [DEMO]",
                    created_at=now_utc,
                )
            )
        db.commit()

        publish_user_event(
            event_type="customer_arrival",
            alert_id=f"arrival:{session.id}",
            payload={
                "category": "customer_arrival",
                "behavior": "continuous_until_ack",
                "burstCount": 0,
                "maxDurationMs": 1800,
                "forceMaxAlarmVolume": True,
                "title": "[DEMO] Customer Has Arrived",
                "bodyLines": [
                    "[DEMO] Sam · 1 hr",
                    "Hi! I'm parked out front in the car [DEMO]",
                ],
                "ackEndpoint": f"/api/arrival/admin/sessions/{session.id}/acknowledge",
                "alertMode": "ack_or_message",
                "allowAck": True,
                "deepLinkPath": f"/arrivals?session={session.id}",
                "sessionId": session.id,
                "bookingId": booking.id,
                "demoSandbox": True,
            },
            bypass_quiet_rules=True,
        )
        _publish_calendar_refresh(booking.id)
        status = get_demo_sandbox_status(db)
        return {
            "ok": True,
            "action": clean_action,
            "summary": "Checked in [DEMO] Sam as ARRIVED with client message and $300 Daily Tally.",
            "bookingId": booking.id,
            "sessionId": session.id,
            "status": status,
        }

    if clean_action == "simulate_overlap_arrival":
        booking_1, _thread_1, session_1 = _upsert_demo_primary_booking_and_session(
            db,
            now_utc=now_utc,
            now_hobart=now_hobart,
            booking_status="arrived",
            session_status="active",
        )
        session_1.activated_at = session_1.activated_at or now_utc
        session_1.last_activity_at = now_utc
        session_1.client_last_seen_at = now_utc
        session_1.room_details_sent_at = now_utc
        existing_c1_msg = (
            db.query(ArrivalChatMessage)
            .filter(
                ArrivalChatMessage.session_id == session_1.id,
                ArrivalChatMessage.sender == "client",
            )
            .first()
        )
        if existing_c1_msg is None:
            db.add(
                ArrivalChatMessage(
                    id=str(uuid.uuid4()),
                    session_id=session_1.id,
                    sender="client",
                    text="Hi! I'm parked out front in the car [DEMO]",
                    created_at=now_utc,
                )
            )

        start_2 = (now_hobart + timedelta(minutes=30)).replace(second=0, microsecond=0)
        end_2 = start_2 + timedelta(minutes=30)

        thread_2 = db.query(Thread).filter(Thread.id == DEMO_THREAD_2_ID).first()
        if thread_2 is None:
            thread_2 = (
                db.query(Thread)
                .filter(
                    Thread.sms_account_key == "primary",
                    Thread.customer_phone == "demo:sandbox-liam",
                )
                .first()
            )
        if thread_2 is None:
            thread_2 = Thread(
                id=DEMO_THREAD_2_ID,
                customer_phone="demo:sandbox-liam",
                sms_account_key="primary",
                state="auto-reply",
                sla_due_at=now_utc + timedelta(hours=1),
                unread_count=0,
                auto_reply_enabled=True,
                created_at=now_utc,
                updated_at=now_utc,
            )
            db.add(thread_2)
        else:
            thread_2.state = "auto-reply"
            thread_2.sla_due_at = now_utc + timedelta(hours=1)
            thread_2.updated_at = now_utc

        booking_2 = db.query(CalendarEvent).filter(CalendarEvent.id == DEMO_BOOKING_2_ID).first()
        if booking_2 is None:
            booking_2 = CalendarEvent(
                id=DEMO_BOOKING_2_ID,
                summary="[DEMO] Liam — 30 min",
                customer_phone="demo:sandbox-liam",
                sms_account_key="primary",
                thread_id=thread_2.id,
                start_time=start_2,
                end_time=end_2,
                status="arrived",
                amount=200,
                show_duration=True,
                notes="[DEMO] Simulated overlapping booking",
                created_at=now_utc,
            )
            db.add(booking_2)
        else:
            booking_2.summary = "[DEMO] Liam — 30 min"
            booking_2.customer_phone = "demo:sandbox-liam"
            booking_2.sms_account_key = "primary"
            booking_2.thread_id = thread_2.id
            booking_2.start_time = start_2
            booking_2.end_time = end_2
            booking_2.status = "arrived"
            booking_2.amount = 200
            booking_2.show_duration = True
            booking_2.notes = "[DEMO] Simulated overlapping booking"

        session_2 = db.query(ArrivalSession).filter(ArrivalSession.id == DEMO_SESSION_2_ID).first()
        if session_2 is None:
            session_2 = ArrivalSession(
                id=DEMO_SESSION_2_ID,
                booking_id=DEMO_BOOKING_2_ID,
                thread_id=thread_2.id,
                sms_account_key="primary",
                invite_token_hash=DEMO_INVITE_2_HASH,
                status="active",
                activated_at=now_utc,
                last_activity_at=now_utc,
                client_last_seen_at=now_utc,
                deferred_loud_alert_at=now_utc + timedelta(minutes=45),
                deferred_wait_msg_due_at=None,
                deferred_ai_reply_due_at=None,
                expires_at=now_utc + timedelta(hours=12),
                created_at=now_utc,
            )
            db.add(session_2)
        else:
            session_2.booking_id = DEMO_BOOKING_2_ID
            session_2.thread_id = thread_2.id
            session_2.sms_account_key = "primary"
            session_2.status = "active"
            session_2.activated_at = now_utc
            session_2.last_activity_at = now_utc
            session_2.client_last_seen_at = now_utc
            session_2.deferred_loud_alert_at = now_utc + timedelta(minutes=45)
            session_2.deferred_wait_msg_due_at = None
            session_2.deferred_ai_reply_due_at = None
            session_2.expires_at = now_utc + timedelta(hours=12)

        db.flush()
        db.query(ArrivalChatMessage).filter(ArrivalChatMessage.session_id == session_2.id).delete(
            synchronize_session=False
        )
        db.add(
            ArrivalChatMessage(
                id=str(uuid.uuid4()),
                session_id=session_2.id,
                sender="client",
                text="Hey, I'm parked out front in the car! [DEMO]",
                created_at=now_utc,
            )
        )
        db.add(
            ArrivalChatMessage(
                id=str(uuid.uuid4()),
                session_id=session_2.id,
                sender="provider",
                text="Thanks for letting me know you're here! I'm just hopping out of the shower and will be ready in about 10 minutes. Hang tight in your car and I'll message you as soon as I'm ready for you. [DEMO]",
                created_at=now_utc + timedelta(seconds=1),
            )
        )
        db.commit()

        _publish_calendar_refresh(booking_2.id)
        status = get_demo_sandbox_status(db)
        return {
            "ok": True,
            "action": clean_action,
            "summary": "Marked [DEMO] Sam in-room and checked in [DEMO] Liam as Waiting (In Room Deferred).",
            "bookingIds": [booking_1.id, booking_2.id],
            "sessionIds": [session_1.id, session_2.id],
            "status": status,
        }

    if clean_action == "simulate_question":
        thread_q = db.query(Thread).filter(Thread.id == DEMO_THREAD_Q_ID).first()
        if thread_q is None:
            thread_q = (
                db.query(Thread)
                .filter(
                    Thread.sms_account_key == "primary",
                    Thread.customer_phone == "demo:sandbox-question",
                )
                .first()
            )
        if thread_q is None:
            thread_q = Thread(
                id=DEMO_THREAD_Q_ID,
                customer_phone="demo:sandbox-question",
                sms_account_key="primary",
                state="needs-review",
                sla_due_at=now_utc + timedelta(hours=1),
                unread_count=1,
                auto_reply_enabled=True,
                created_at=now_utc,
                updated_at=now_utc,
            )
            db.add(thread_q)
        else:
            thread_q.state = "needs-review"
            thread_q.sla_due_at = now_utc + timedelta(hours=1)
            thread_q.unread_count = 1
            thread_q.updated_at = now_utc

        db.flush()

        msg_q = db.query(Message).filter(Message.id == DEMO_MSG_Q_ID).first()
        question_text = "Do you have free undercover parking out the back? [DEMO]"
        if msg_q is None:
            msg_q = Message(
                id=DEMO_MSG_Q_ID,
                thread_id=thread_q.id,
                role="customer",
                text=question_text,
                at=now_utc,
            )
            db.add(msg_q)
        else:
            msg_q.thread_id = thread_q.id
            msg_q.role = "customer"
            msg_q.text = question_text
            msg_q.at = now_utc

        evt_meta = json.dumps({
            "status": "pending",
            "customer_message_id": DEMO_MSG_Q_ID,
            "reason": "[DEMO] Client is asking if there is free undercover parking out the back.",
            "demoSandbox": True,
        })
        evt_q = db.query(ThreadEvent).filter(ThreadEvent.id == DEMO_EVT_Q_ID).first()
        if evt_q is None:
            evt_q = ThreadEvent(
                id=DEMO_EVT_Q_ID,
                thread_id=thread_q.id,
                type="information-request",
                meta=evt_meta,
                at=now_utc,
            )
            db.add(evt_q)
        else:
            evt_q.thread_id = thread_q.id
            evt_q.type = "information-request"
            evt_q.meta = evt_meta
            evt_q.at = now_utc

        db.commit()

        publish_user_event(
            event_type="appointment_assistant_alert",
            alert_id=f"info-req:{evt_q.id}",
            payload={
                "category": "information_request",
                "title": "[DEMO] Question Needs Your Answer",
                "message": question_text,
                "requestEventId": evt_q.id,
                "severity": "warning",
                "actionRequired": True,
                "behavior": "burst",
                "burstCount": 2,
                "forceMaxAlarmVolume": False,
                "deepLinkPath": "/assistant",
                "demoSandbox": True,
            },
            bypass_quiet_rules=True,
        )
        status = get_demo_sandbox_status(db)
        return {
            "ok": True,
            "action": clean_action,
            "summary": "Added [DEMO] parking question to Questions tab and fired 2 gentle beeps.",
            "requestEventId": evt_q.id,
            "status": status,
        }

    if clean_action == "simulate_end_of_booking":
        booking, _thread, session = _upsert_demo_primary_booking_and_session(
            db,
            now_utc=now_utc,
            now_hobart=now_hobart,
            booking_status="arrived",
            session_status="active",
        )
        session.activated_at = session.activated_at or now_utc
        session.booking_end_alarm_active = True
        session.booking_end_alarm_at = now_utc
        session.booking_end_alarm_acked_at = None
        session.booking_end_alarm_count = 1
        session.last_activity_at = now_utc
        db.commit()

        end_str = booking.end_time.strftime("%I:%M %p").lstrip("0") if booking.end_time else ""
        detail_line = f"Ends at {end_str} (5m warning)" if end_str else "5 minutes remaining in booking."
        publish_user_event(
            event_type="booking_end_warning",
            alert_id=f"booking_end:{session.id}",
            payload={
                "category": "booking_end_warning",
                "behavior": "continuous_until_ack",
                "burstCount": 0,
                "maxDurationMs": 1800,
                "forceMaxAlarmVolume": True,
                "title": "[DEMO] Booking Ending Soon (5m)",
                "bodyLines": [
                    "[DEMO] Sam · 1 hr",
                    detail_line,
                ],
                "ackEndpoint": f"/api/arrival/admin/sessions/{session.id}/ack-end-warning",
                "deepLinkPath": f"/arrivals?session={session.id}",
                "sessionId": session.id,
                "bookingId": booking.id,
                "dedupeKey": f"booking-end-warning:{session.id}:demo",
                "demoSandbox": True,
            },
            bypass_quiet_rules=True,
        )
        status = get_demo_sandbox_status(db)
        return {
            "ok": True,
            "action": clean_action,
            "summary": "Fired 5-minute End of Booking warning for [DEMO] Sam.",
            "bookingId": booking.id,
            "sessionId": session.id,
            "status": status,
        }

    # reset_demo
    demo_session_ids = [
        row[0]
        for row in db.query(ArrivalSession.id)
        .filter(ArrivalSession.id.like(f"{DEMO_ID_PREFIX}%"))
        .all()
    ]
    demo_thread_ids = [
        row[0]
        for row in db.query(Thread.id)
        .filter(
            or_(
                Thread.id.like(f"{DEMO_ID_PREFIX}%"),
                Thread.customer_phone.like(f"{DEMO_PHONE_PREFIX}%"),
            )
        )
        .all()
    ]

    if demo_session_ids:
        db.query(ArrivalChatMessage).filter(
            ArrivalChatMessage.session_id.in_(demo_session_ids)
        ).delete(synchronize_session=False)
        db.query(ArrivalSession).filter(
            ArrivalSession.id.in_(demo_session_ids)
        ).delete(synchronize_session=False)

    db.query(AppointmentWorkflowCase).filter(
        AppointmentWorkflowCase.booking_id.like(f"{DEMO_ID_PREFIX}%")
    ).delete(synchronize_session=False)

    db.query(CalendarEvent).filter(
        or_(
            CalendarEvent.id.like(f"{DEMO_ID_PREFIX}%"),
            CalendarEvent.customer_phone.like(f"{DEMO_PHONE_PREFIX}%"),
        )
    ).delete(synchronize_session=False)

    if demo_thread_ids:
        db.query(ThreadEvent).filter(
            ThreadEvent.thread_id.in_(demo_thread_ids)
        ).delete(synchronize_session=False)
        db.query(Message).filter(
            Message.thread_id.in_(demo_thread_ids)
        ).delete(synchronize_session=False)
        db.query(Thread).filter(
            Thread.id.in_(demo_thread_ids)
        ).delete(synchronize_session=False)

    db.query(UserAppEvent).filter(
        or_(
            UserAppEvent.alert_id.like(f"%{DEMO_ID_PREFIX}%"),
            UserAppEvent.payload_json.like('%"demoSandbox":true%'),
            UserAppEvent.payload_json.like('%"demoSandbox": true%'),
        )
    ).delete(synchronize_session=False)

    db.commit()

    silence_payload = {
        "category": "system",
        "behavior": "silence",
        "burstCount": 0,
        "forceMaxAlarmVolume": False,
        "title": "Demo Sandbox Cleared",
        "bodyLines": [],
        "ackEndpoint": None,
        "deepLinkPath": "/bookings",
        "demoSandbox": True,
    }
    for demo_alert_id in (
        f"arrival:{DEMO_SESSION_1_ID}",
        f"arrival:{DEMO_SESSION_2_ID}",
        f"booking_end:{DEMO_SESSION_1_ID}",
        "*",
    ):
        publish_user_event(
            event_type="alert_silenced",
            alert_id=demo_alert_id,
            payload=dict(silence_payload),
            bypass_quiet_rules=True,
        )
    _publish_calendar_refresh()
    status = get_demo_sandbox_status(db)
    return {
        "ok": True,
        "action": clean_action,
        "summary": "Cleared all [DEMO] bookings, arrivals, and pending questions.",
        "status": status,
    }


__all__ = [
    "DEMO_ID_PREFIX",
    "DEMO_PHONE_PREFIX",
    "DEMO_BOOKING_1_ID",
    "DEMO_THREAD_1_ID",
    "DEMO_SESSION_1_ID",
    "DEMO_BOOKING_2_ID",
    "DEMO_THREAD_2_ID",
    "DEMO_SESSION_2_ID",
    "DEMO_THREAD_Q_ID",
    "DEMO_MSG_Q_ID",
    "DEMO_EVT_Q_ID",
    "VALID_DEMO_SANDBOX_ACTIONS",
    "get_demo_sandbox_status",
    "run_demo_sandbox_action",
]
