import json
from datetime import datetime, timedelta
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient

import main
from main import (
    ArrivalChatMessage,
    ArrivalSession,
    CalendarEvent,
    EmployeeAppEvent,
    Message,
    SessionLocal,
    Thread,
    ThreadEvent,
    app,
)

TEST_PHONE = "+61400000091"
OTHER_PHONE = "+61400000092"


@pytest.fixture
def clients(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "AUTH_USERNAME", "admin")
    monkeypatch.setattr(main, "AUTH_PASSWORD", "test-admin-secret-pw")
    monkeypatch.setattr(main, "EMPLOYEE_APP_CONFIG_PATH", str(tmp_path / "employee_app_config.json"))
    from backend.services import employee_service
    monkeypatch.setattr(employee_service, "EMPLOYEE_APP_CONFIG_PATH", str(tmp_path / "employee_app_config.json"))

    admin_client = TestClient(app)
    res = admin_client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "test-admin-secret-pw"},
    )
    assert res.status_code == 200

    cfg_res = admin_client.post(
        "/api/settings/employee-app",
        json={
            "employeeEnabled": True,
            "employeeUsername": "staff",
            "employeePassword": "staff-password-999",
        },
    )
    assert cfg_res.status_code == 200

    employee_client = TestClient(app)
    emp_res = employee_client.post(
        "/api/auth/login",
        json={"username": "staff", "password": "staff-password-999"},
    )
    assert emp_res.status_code == 200

    public_client = TestClient(app)
    return admin_client, employee_client, public_client


def _mock_sms(monkeypatch):
    from backend.core import clients as core_clients

    monkeypatch.setattr(
        core_clients.mobilemessage_service,
        "send_sms",
        lambda *a, **kw: {"status": "sent", "message_id": "msg-test-1"},
    )
    monkeypatch.setattr(
        core_clients.mobilemessage_service,
        "send_mms",
        lambda *a, **kw: {"status": "sent", "message_id": "msg-test-mms-1"},
    )
    monkeypatch.setattr(
        core_clients.mobilemessage_service,
        "delivery_error",
        lambda *a, **kw: None,
    )


def _cleanup(*booking_ids: str):
    db = SessionLocal()
    try:
        session_ids = [
            row.id for row in db.query(ArrivalSession).filter(ArrivalSession.booking_id.in_(booking_ids)).all()
        ] if booking_ids else []
        if session_ids:
            alert_ids = [f"booking_end:{sid}" for sid in session_ids] + [f"arrival:{sid}" for sid in session_ids]
            db.query(EmployeeAppEvent).filter(EmployeeAppEvent.alert_id.in_(alert_ids)).delete(
                synchronize_session=False
            )
            db.query(ArrivalChatMessage).filter(ArrivalChatMessage.session_id.in_(session_ids)).delete(
                synchronize_session=False
            )
            db.query(ArrivalSession).filter(ArrivalSession.id.in_(session_ids)).delete(synchronize_session=False)
        if booking_ids:
            db.query(CalendarEvent).filter(CalendarEvent.id.in_(booking_ids)).delete(synchronize_session=False)

        thread_ids = [
            row.id for row in db.query(Thread).filter(Thread.customer_phone.in_([TEST_PHONE, OTHER_PHONE])).all()
        ]
        if thread_ids:
            db.query(Message).filter(Message.thread_id.in_(thread_ids)).delete(synchronize_session=False)
            db.query(ThreadEvent).filter(ThreadEvent.thread_id.in_(thread_ids)).delete(synchronize_session=False)
            db.query(Thread).filter(Thread.id.in_(thread_ids)).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _create_checked_in_session(
    admin_client: TestClient,
    public_client: TestClient,
    booking_id: str,
    *,
    duration_minutes: int = 60,
    show_duration: bool | None = True,
    summary: str = "Alex 0400 000 091 - GFE 60 (Tori)",
    minutes_from_now: int = 20,
    activate: bool = True,
) -> tuple[str, str]:
    start = datetime.utcnow() + timedelta(minutes=minutes_from_now)
    end = start + timedelta(minutes=duration_minutes)
    invite_res = admin_client.post(
        f"/api/arrival/admin/bookings/{booking_id}/invite",
        json={
            "summary": summary,
            "customerPhone": TEST_PHONE,
            "smsAccountKey": "primary",
            "startTime": start.isoformat() + "Z",
            "endTime": end.isoformat() + "Z",
        },
    )
    assert invite_res.status_code == 200
    invite_body = invite_res.json()
    session_id = invite_body["session"]["id"]
    invite_token = urlparse(invite_body["link"]).path.rsplit("/", 1)[1]

    if show_duration is not None:
        db = SessionLocal()
        try:
            ev = db.query(CalendarEvent).filter(CalendarEvent.id == booking_id).first()
            assert ev is not None
            ev.show_duration = show_duration
            db.commit()
        finally:
            db.close()

    if activate:
        checkin_res = public_client.post("/api/arrival/activate", json={"inviteToken": invite_token})
        assert checkin_res.status_code == 200
    return session_id, invite_token


def test_im_ready_arms_booking_end_alarm_respecting_show_duration(clients, monkeypatch):
    _mock_sms(monkeypatch)
    admin_client, _, public_client = clients
    b_on = "end-alarm-arm-on"
    b_off = "end-alarm-arm-off"
    b_short = "end-alarm-arm-short"
    _cleanup(b_on, b_off, b_short)
    try:
        # 1) show_duration=True, 60-minute booking -> armed at ~ +55 min
        sid_on, _ = _create_checked_in_session(
            admin_client, public_client, b_on, duration_minutes=60, show_duration=True
        )
        # Non-ready quick reply (slot 0) must NOT arm booking_end_alarm_at
        r0 = admin_client.post(
            f"/api/arrival/admin/sessions/{sid_on}/messages",
            json={"text": "Running 5 mins late", "quickReplySlot": 0},
        )
        assert r0.status_code == 200
        db = SessionLocal()
        try:
            s = db.query(ArrivalSession).filter(ArrivalSession.id == sid_on).first()
            assert s.booking_end_alarm_at is None
        finally:
            db.close()

        before = datetime.utcnow()
        r3 = admin_client.post(
            f"/api/arrival/admin/sessions/{sid_on}/messages",
            json={"text": "I'm ready, come on up", "quickReplySlot": 3},
        )
        after = datetime.utcnow()
        assert r3.status_code == 200

        db = SessionLocal()
        try:
            s = db.query(ArrivalSession).filter(ArrivalSession.id == sid_on).first()
            assert s.booking_end_alarm_at is not None
            assert before + timedelta(minutes=55) <= s.booking_end_alarm_at <= after + timedelta(minutes=55)
            first_alarm_at = s.booking_end_alarm_at
        finally:
            db.close()

        # Sending quickReplySlot == 3 again must NOT overwrite existing booking_end_alarm_at
        r3_again = admin_client.post(
            f"/api/arrival/admin/sessions/{sid_on}/messages",
            json={"text": "I'm ready again", "quickReplySlot": 3},
        )
        assert r3_again.status_code == 200
        db = SessionLocal()
        try:
            s = db.query(ArrivalSession).filter(ArrivalSession.id == sid_on).first()
            assert s.booking_end_alarm_at == first_alarm_at
        finally:
            db.close()

        # 2) show_duration=False -> does NOT arm
        sid_off, _ = _create_checked_in_session(
            admin_client, public_client, b_off, duration_minutes=60, show_duration=False
        )
        r_off = admin_client.post(
            f"/api/arrival/admin/sessions/{sid_off}/messages",
            json={"text": "I'm ready", "quickReplySlot": 3},
        )
        assert r_off.status_code == 200
        db = SessionLocal()
        try:
            s = db.query(ArrivalSession).filter(ArrivalSession.id == sid_off).first()
            assert s.booking_end_alarm_at is None
        finally:
            db.close()

        # 3) Short 5-minute booking -> clamps to max(1, duration_mins - 5) == 1 minute
        sid_short, _ = _create_checked_in_session(
            admin_client, public_client, b_short, duration_minutes=5, show_duration=True
        )
        before_s = datetime.utcnow()
        r_short = admin_client.post(
            f"/api/arrival/admin/sessions/{sid_short}/messages",
            json={"text": "I'm ready", "quickReplySlot": 3},
        )
        after_s = datetime.utcnow()
        assert r_short.status_code == 200
        db = SessionLocal()
        try:
            s = db.query(ArrivalSession).filter(ArrivalSession.id == sid_short).first()
            assert s.booking_end_alarm_at is not None
            assert before_s + timedelta(minutes=1) <= s.booking_end_alarm_at <= after_s + timedelta(minutes=1)
        finally:
            db.close()
    finally:
        _cleanup(b_on, b_off, b_short)


def test_resolve_booking_show_duration_falls_back_to_line_services(monkeypatch):
    from backend.services import arrival_service, settings_service

    def _fake_services(account_key="primary"):
        return [
            {"name": "Quickie", "showDuration": False},
            {"name": "GFE 60", "showDuration": True},
        ]

    monkeypatch.setattr(settings_service, "load_line_services", _fake_services)
    if hasattr(main, "load_line_services"):
        monkeypatch.setattr(main, "load_line_services", _fake_services)
    ev_explicit = CalendarEvent(
        id="ev-explicit",
        summary="Alex - Quickie (Tori)",
        start_time=datetime.utcnow(),
        end_time=datetime.utcnow() + timedelta(minutes=30),
        show_duration=True,
    )
    assert arrival_service._resolve_booking_show_duration(ev_explicit) is True

    ev_fallback_false = CalendarEvent(
        id="ev-fb-false",
        summary="Alex - Quickie (Tori)",
        start_time=datetime.utcnow(),
        end_time=datetime.utcnow() + timedelta(minutes=30),
        show_duration=None,
    )
    assert arrival_service._resolve_booking_show_duration(ev_fallback_false) is False

    ev_unknown = CalendarEvent(
        id="ev-unknown",
        summary="Alex - Custom Service (Tori)",
        start_time=datetime.utcnow(),
        end_time=datetime.utcnow() + timedelta(minutes=30),
        show_duration=None,
    )
    assert arrival_service._resolve_booking_show_duration(ev_unknown) is True


def test_worker_triggers_and_snapshot_includes_closed_or_expired_sessions_until_acked(clients, monkeypatch):
    _mock_sms(monkeypatch)
    admin_client, employee_client, public_client = clients
    from backend.services.arrival_service import process_due_arrival_alerts
    from backend.services.employee_service import build_employee_active_snapshot

    booking_id = "end-alarm-worker-test"
    _cleanup(booking_id)
    try:
        sid, _ = _create_checked_in_session(
            admin_client, public_client, booking_id, duration_minutes=60, show_duration=True
        )
        r3 = admin_client.post(
            f"/api/arrival/admin/sessions/{sid}/messages",
            json={"text": "I'm ready", "quickReplySlot": 3},
        )
        assert r3.status_code == 200

        # Close the session; booking_end_alarm_at must survive close and expiration
        close_res = admin_client.post(f"/api/arrival/admin/sessions/{sid}/close")
        assert close_res.status_code == 200

        db = SessionLocal()
        try:
            s = db.query(ArrivalSession).filter(ArrivalSession.id == sid).first()
            assert s.status == "closed"
            assert s.booking_end_alarm_at is not None
            # Fast-forward alarm to due
            s.booking_end_alarm_at = datetime.utcnow() - timedelta(seconds=5)
            db.commit()
        finally:
            db.close()

        dispatched = process_due_arrival_alerts()
        assert dispatched >= 1

        db = SessionLocal()
        try:
            s = db.query(ArrivalSession).filter(ArrivalSession.id == sid).first()
            assert s.booking_end_alarm_active is True
            assert s.booking_end_alarm_count == 1
            assert s.booking_end_alarm_at > datetime.utcnow() + timedelta(seconds=60)

            ev = (
                db.query(EmployeeAppEvent)
                .filter(
                    EmployeeAppEvent.alert_id == f"booking_end:{sid}",
                    EmployeeAppEvent.event_type == "booking_end_warning",
                )
                .order_by(EmployeeAppEvent.id.desc())
                .first()
            )
            assert ev is not None
            payload = json.loads(ev.payload_json)
            assert payload["category"] == "booking_end_warning"
            assert payload["behavior"] == "continuous_until_ack"
            assert payload["maxDurationMs"] == 30000
            assert payload["forceMaxAlarmVolume"] is True
            assert payload["title"] == "Booking Ending Soon (5m)"
            assert payload["ackEndpoint"] == f"/api/arrival/admin/sessions/{sid}/ack-end-warning"
            assert payload["dedupeKey"] == f"booking-end-warning:{sid}:1"

            sys_msg = (
                db.query(ArrivalChatMessage)
                .filter(
                    ArrivalChatMessage.session_id == sid,
                    ArrivalChatMessage.sender == "system",
                    ArrivalChatMessage.text == "Booking 5-minute warning alarm triggered.",
                )
                .first()
            )
            assert sys_msg is not None
        finally:
            db.close()

        # Snapshot must include the active booking_end_warning even though session is closed
        snap = build_employee_active_snapshot()
        end_warnings = [item for item in snap["activeArrivals"] if item.get("alertId") == f"booking_end:{sid}"]
        assert len(end_warnings) == 1
        assert end_warnings[0]["eventType"] == "booking_end_warning"
        assert end_warnings[0]["category"] == "booking_end_warning"

        # Unauthenticated ack must be rejected
        unauth_ack = public_client.post(f"/api/arrival/admin/sessions/{sid}/ack-end-warning")
        assert unauth_ack.status_code == 401

        # Employee auth can ack the end warning
        ack_res = employee_client.post(f"/api/arrival/admin/sessions/{sid}/ack-end-warning")
        assert ack_res.status_code == 200
        ack_body = ack_res.json()
        assert ack_body["bookingEndAlarmActive"] is False
        assert ack_body["bookingEndAlarmAt"] is None
        assert ack_body["bookingEndAlarmAckedAt"] is not None

        # Snapshot no longer contains it, and silence event was emitted
        snap_after = build_employee_active_snapshot()
        assert not [item for item in snap_after["activeArrivals"] if item.get("alertId") == f"booking_end:{sid}"]

        db = SessionLocal()
        try:
            silence_ev = (
                db.query(EmployeeAppEvent)
                .filter(
                    EmployeeAppEvent.alert_id == f"booking_end:{sid}",
                    EmployeeAppEvent.event_type == "alert_silenced",
                )
                .order_by(EmployeeAppEvent.id.desc())
                .first()
            )
            assert silence_ev is not None
            ack_msgs = (
                db.query(ArrivalChatMessage)
                .filter(
                    ArrivalChatMessage.session_id == sid,
                    ArrivalChatMessage.text == "Booking end warning acknowledged.",
                )
                .all()
            )
            assert len(ack_msgs) == 1
        finally:
            db.close()

        # Idempotent second ack does not duplicate system message
        ack_res_2 = admin_client.post(f"/api/arrival/admin/sessions/{sid}/ack-end-warning")
        assert ack_res_2.status_code == 200
        db = SessionLocal()
        try:
            ack_msgs = (
                db.query(ArrivalChatMessage)
                .filter(
                    ArrivalChatMessage.session_id == sid,
                    ArrivalChatMessage.text == "Booking end warning acknowledged.",
                )
                .all()
            )
            assert len(ack_msgs) == 1
        finally:
            db.close()
    finally:
        _cleanup(booking_id)


def test_cancel_reschedule_and_supersede_clear_booking_end_alarm(clients, monkeypatch):
    _mock_sms(monkeypatch)
    admin_client, _, public_client = clients

    b_cancel = "end-alarm-cancel-test"
    b_resched = "end-alarm-resched-test"
    b_super = "end-alarm-super-test"
    _cleanup(b_cancel, b_resched, b_super)
    try:
        # 1) Cancel clears alarm and emits silence
        sid_c, tok_c = _create_checked_in_session(
            admin_client, public_client, b_cancel, minutes_from_now=180, activate=False
        )
        db = SessionLocal()
        try:
            s = db.query(ArrivalSession).filter(ArrivalSession.id == sid_c).first()
            s.booking_end_alarm_at = datetime.utcnow() + timedelta(minutes=10)
            s.booking_end_alarm_active = True
            db.commit()
        finally:
            db.close()

        cancel_res = public_client.post("/api/arrival/cancel", json={"inviteToken": tok_c})
        assert cancel_res.status_code == 200
        db = SessionLocal()
        try:
            s = db.query(ArrivalSession).filter(ArrivalSession.id == sid_c).first()
            assert s.booking_end_alarm_at is None
            assert s.booking_end_alarm_active is False
            silence_ev = (
                db.query(EmployeeAppEvent)
                .filter(
                    EmployeeAppEvent.alert_id == f"booking_end:{sid_c}",
                    EmployeeAppEvent.event_type == "alert_silenced",
                )
                .first()
            )
            assert silence_ev is not None
        finally:
            db.close()

        # 2) Reschedule clears alarm, resets acked_at & count, and emits silence
        sid_r, tok_r = _create_checked_in_session(
            admin_client, public_client, b_resched, minutes_from_now=180, activate=False
        )
        db = SessionLocal()
        try:
            s = db.query(ArrivalSession).filter(ArrivalSession.id == sid_r).first()
            s.booking_end_alarm_at = datetime.utcnow() + timedelta(minutes=10)
            s.booking_end_alarm_active = True
            s.booking_end_alarm_acked_at = datetime.utcnow()
            s.booking_end_alarm_count = 2
            db.commit()
        finally:
            db.close()

        new_start = (datetime.utcnow() + timedelta(days=1)).replace(hour=4, minute=0, second=0, microsecond=0)
        from backend.routes import arrival as arrival_routes
        monkeypatch.setattr(main, "booking_availability_error", lambda *a, **kw: None)
        monkeypatch.setattr(arrival_routes, "booking_availability_error", lambda *a, **kw: None)
        monkeypatch.setattr(arrival_routes.calendar_service, "service", None)
        if hasattr(main, "calendar_service"):
            monkeypatch.setattr(main.calendar_service, "service", None)
        resched_res = public_client.post(
            "/api/arrival/reschedule",
            json={"inviteToken": tok_r, "startTime": new_start.isoformat() + "Z"},
        )
        assert resched_res.status_code == 200
        db = SessionLocal()
        try:
            s = db.query(ArrivalSession).filter(ArrivalSession.id == sid_r).first()
            assert s.booking_end_alarm_at is None
            assert s.booking_end_alarm_active is False
            assert s.booking_end_alarm_acked_at is None
            assert s.booking_end_alarm_count == 0
            silence_ev = (
                db.query(EmployeeAppEvent)
                .filter(
                    EmployeeAppEvent.alert_id == f"booking_end:{sid_r}",
                    EmployeeAppEvent.event_type == "alert_silenced",
                )
                .first()
            )
            assert silence_ev is not None
        finally:
            db.close()

        # 3) Superseding invite clears old session's alarm and emits silence
        sid_s, _ = _create_checked_in_session(
            admin_client, public_client, b_super, minutes_from_now=20
        )
        db = SessionLocal()
        try:
            s = db.query(ArrivalSession).filter(ArrivalSession.id == sid_s).first()
            s.booking_end_alarm_at = datetime.utcnow() + timedelta(minutes=10)
            s.booking_end_alarm_active = True
            db.commit()
        finally:
            db.close()

        reinvite_res = admin_client.post(
            f"/api/arrival/admin/bookings/{b_super}/invite",
            json={
                "summary": "Alex 0400 000 091 - GFE 60 (Tori)",
                "customerPhone": TEST_PHONE,
                "smsAccountKey": "primary",
                "startTime": (datetime.utcnow() + timedelta(minutes=25)).isoformat() + "Z",
                "endTime": (datetime.utcnow() + timedelta(minutes=85)).isoformat() + "Z",
            },
        )
        assert reinvite_res.status_code == 200
        db = SessionLocal()
        try:
            old_s = db.query(ArrivalSession).filter(ArrivalSession.id == sid_s).first()
            assert old_s.booking_end_alarm_at is None
            assert old_s.booking_end_alarm_active is False
            silence_ev = (
                db.query(EmployeeAppEvent)
                .filter(
                    EmployeeAppEvent.alert_id == f"booking_end:{sid_s}",
                    EmployeeAppEvent.event_type == "alert_silenced",
                )
                .first()
            )
            assert silence_ev is not None
        finally:
            db.close()
    finally:
        _cleanup(b_cancel, b_resched, b_super)


def test_booking_end_alarm_stops_after_grace_period(clients, monkeypatch):
    _mock_sms(monkeypatch)
    admin_client, _, public_client = clients
    from datetime import timezone
    from backend.services.arrival_service import (
        BOOKING_END_ALARM_GRACE_MINUTES,
        process_due_arrival_alerts,
        to_hobart_naive,
    )

    booking_id = "end-alarm-grace-cutoff"
    _cleanup(booking_id)
    try:
        sid, _ = _create_checked_in_session(
            admin_client, public_client, booking_id, duration_minutes=60, show_duration=True
        )
        r3 = admin_client.post(
            f"/api/arrival/admin/sessions/{sid}/messages",
            json={"text": "I'm ready", "quickReplySlot": 3},
        )
        assert r3.status_code == 200

        # Fire the first warning while booking has not passed grace period
        db = SessionLocal()
        try:
            s = db.query(ArrivalSession).filter(ArrivalSession.id == sid).first()
            s.booking_end_alarm_at = datetime.utcnow() - timedelta(seconds=5)
            db.commit()
        finally:
            db.close()

        assert process_due_arrival_alerts() >= 1

        # Move CalendarEvent.end_time (naive Hobart) past the 15m grace window and make alarm due again
        db = SessionLocal()
        try:
            ev = db.query(CalendarEvent).filter(CalendarEvent.id == booking_id).first()
            ev.end_time = to_hobart_naive(
                (datetime.utcnow() - timedelta(minutes=BOOKING_END_ALARM_GRACE_MINUTES + 1)).replace(
                    tzinfo=timezone.utc
                )
            )
            s = db.query(ArrivalSession).filter(ArrivalSession.id == sid).first()
            assert s.booking_end_alarm_count == 1
            assert s.booking_end_alarm_active is True
            s.booking_end_alarm_at = datetime.utcnow() - timedelta(seconds=5)
            db.commit()
            events_before = (
                db.query(EmployeeAppEvent)
                .filter(
                    EmployeeAppEvent.alert_id == f"booking_end:{sid}",
                    EmployeeAppEvent.event_type == "booking_end_warning",
                )
                .count()
            )
        finally:
            db.close()

        dispatched = process_due_arrival_alerts()
        assert dispatched == 0

        db = SessionLocal()
        try:
            s = db.query(ArrivalSession).filter(ArrivalSession.id == sid).first()
            assert s.booking_end_alarm_at is None
            assert s.booking_end_alarm_active is False
            assert s.booking_end_alarm_count == 1
            events_after = (
                db.query(EmployeeAppEvent)
                .filter(
                    EmployeeAppEvent.alert_id == f"booking_end:{sid}",
                    EmployeeAppEvent.event_type == "booking_end_warning",
                )
                .count()
            )
            assert events_after == events_before
        finally:
            db.close()
    finally:
        _cleanup(booking_id)


def test_booking_end_alarm_stops_at_max_count(clients, monkeypatch):
    _mock_sms(monkeypatch)
    admin_client, _, public_client = clients
    from backend.services.arrival_service import (
        MAX_BOOKING_END_ALARM_COUNT,
        process_due_arrival_alerts,
    )

    booking_id = "end-alarm-max-count-cutoff"
    _cleanup(booking_id)
    try:
        sid, _ = _create_checked_in_session(
            admin_client, public_client, booking_id, duration_minutes=60, show_duration=True
        )
        r3 = admin_client.post(
            f"/api/arrival/admin/sessions/{sid}/messages",
            json={"text": "I'm ready", "quickReplySlot": 3},
        )
        assert r3.status_code == 200

        # Simulate alarm already having fired MAX_BOOKING_END_ALARM_COUNT times while booking is still active
        db = SessionLocal()
        try:
            s = db.query(ArrivalSession).filter(ArrivalSession.id == sid).first()
            s.booking_end_alarm_count = MAX_BOOKING_END_ALARM_COUNT
            s.booking_end_alarm_active = True
            s.booking_end_alarm_at = datetime.utcnow() - timedelta(seconds=5)
            db.commit()
            events_before = (
                db.query(EmployeeAppEvent)
                .filter(
                    EmployeeAppEvent.alert_id == f"booking_end:{sid}",
                    EmployeeAppEvent.event_type == "booking_end_warning",
                )
                .count()
            )
        finally:
            db.close()

        dispatched = process_due_arrival_alerts()
        assert dispatched == 0

        db = SessionLocal()
        try:
            s = db.query(ArrivalSession).filter(ArrivalSession.id == sid).first()
            assert s.booking_end_alarm_at is None
            assert s.booking_end_alarm_active is False
            assert s.booking_end_alarm_count == MAX_BOOKING_END_ALARM_COUNT
            events_after = (
                db.query(EmployeeAppEvent)
                .filter(
                    EmployeeAppEvent.alert_id == f"booking_end:{sid}",
                    EmployeeAppEvent.event_type == "booking_end_warning",
                )
                .count()
            )
            assert events_after == events_before
        finally:
            db.close()
    finally:
        _cleanup(booking_id)
