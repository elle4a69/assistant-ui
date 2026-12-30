"""Tests for orphaned arrival sessions and booking delete/cancel cleanup."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient

import main
from main import (
    AppointmentWorkflowCase,
    ArrivalChatMessage,
    ArrivalSession,
    CalendarEvent,
    SessionLocal,
    app,
)
from services.arrival_service import (
    close_arrival_sessions_for_booking,
    compute_arrival_window_info,
)

TEST_PHONE = "+61400000099"


@pytest.fixture
def admin_and_public_clients(monkeypatch):
    monkeypatch.setattr(main, "AUTH_USERNAME", "admin")
    monkeypatch.setattr(main, "AUTH_PASSWORD", "test-admin-secret-pw")
    admin_client = TestClient(app)
    login_res = admin_client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "test-admin-secret-pw"},
    )
    assert login_res.status_code == 200
    public_client = TestClient(app)
    return admin_client, public_client


def _cleanup(*booking_ids: str):
    db = SessionLocal()
    try:
        if booking_ids:
            session_ids = [
                row.id
                for row in db.query(ArrivalSession).filter(
                    ArrivalSession.booking_id.in_(booking_ids)
                )
            ]
            if session_ids:
                db.query(ArrivalChatMessage).filter(
                    ArrivalChatMessage.session_id.in_(session_ids)
                ).delete(synchronize_session=False)
                db.query(ArrivalSession).filter(
                    ArrivalSession.id.in_(session_ids)
                ).delete(synchronize_session=False)
            db.query(AppointmentWorkflowCase).filter(
                AppointmentWorkflowCase.booking_id.in_(booking_ids)
            ).delete(synchronize_session=False)
            db.query(CalendarEvent).filter(
                CalendarEvent.id.in_(booking_ids)
            ).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _make_booking_payload(phone: str = TEST_PHONE, minutes_from_now: int = 15):
    start = datetime.utcnow() + timedelta(minutes=minutes_from_now)
    return {
        "summary": "Orphan Fix Client 0400 000 099 - Haircut (Tori)",
        "customerPhone": phone,
        "smsAccountKey": "primary",
        "startTime": start.isoformat() + "Z",
        "endTime": (start + timedelta(hours=1)).isoformat() + "Z",
    }


def _create_case(db, booking_id: str, state: str = "monitoring") -> AppointmentWorkflowCase:
    now = datetime.utcnow()
    case = AppointmentWorkflowCase(
        id=str(uuid.uuid4()),
        booking_id=booking_id,
        sms_account_key="primary",
        state=state,
        monitored_start_time=now + timedelta(minutes=15),
        next_followup_at=now + timedelta(minutes=5),
        requires_user_attention=True,
    )
    db.add(case)
    db.commit()
    db.refresh(case)
    return case


def test_compute_arrival_window_info_fails_closed_when_booking_missing():
    now = datetime.utcnow()
    invited_session = ArrivalSession(
        id=str(uuid.uuid4()),
        booking_id="missing-booking-id",
        sms_account_key="primary",
        status="invited",
        invite_token_hash="dummy-hash",
        expires_at=now + timedelta(hours=6),
    )

    info = compute_arrival_window_info(None, invited_session, now_utc=now)

    assert info["windowState"] == "closed"
    assert info["canCheckIn"] is False
    assert info["canMessage"] is False
    assert info["canVoiceCall"] is False
    assert info["canModifyBooking"] is False


def test_close_arrival_sessions_for_booking_clears_fields_and_closes_cases():
    booking_id = f"orphan-helper-{uuid.uuid4().hex[:8]}"
    _cleanup(booking_id)
    now = datetime.utcnow()
    try:
        db = SessionLocal()
        try:
            invited = ArrivalSession(
                id=str(uuid.uuid4()),
                booking_id=booking_id,
                sms_account_key="primary",
                status="invited",
                invite_token_hash=f"tok-inv-{uuid.uuid4().hex}",
                expires_at=now + timedelta(hours=4),
                next_alert_at=now + timedelta(minutes=1),
                deferred_loud_alert_at=now + timedelta(minutes=2),
                deferred_wait_msg_due_at=now + timedelta(minutes=3),
                deferred_ai_reply_due_at=now + timedelta(minutes=4),
                followup_alert_at=now + timedelta(minutes=5),
                followup_reason="waiting",
                followup_alert_active=True,
                booking_end_alarm_at=now + timedelta(minutes=60),
                booking_end_alarm_active=True,
                voice_guard_until=now + timedelta(minutes=30),
            )
            active = ArrivalSession(
                id=str(uuid.uuid4()),
                booking_id=booking_id,
                sms_account_key="primary",
                status="active",
                invite_token_hash=f"tok-act-{uuid.uuid4().hex}",
                expires_at=now + timedelta(hours=4),
                next_alert_at=now + timedelta(minutes=1),
                deferred_loud_alert_at=now + timedelta(minutes=2),
                deferred_wait_msg_due_at=now + timedelta(minutes=3),
                deferred_ai_reply_due_at=now + timedelta(minutes=4),
                followup_alert_at=now + timedelta(minutes=5),
                followup_reason="overdue",
                followup_alert_active=True,
                booking_end_alarm_at=now + timedelta(minutes=60),
                booking_end_alarm_active=True,
                voice_guard_until=now + timedelta(minutes=30),
            )
            db.add_all([invited, active])
            db.commit()
            case = _create_case(db, booking_id, state="awaiting_client_reply")

            closed_ids = close_arrival_sessions_for_booking(db, booking_id, now_utc=now)
            db.commit()

            assert set(closed_ids) == {invited.id, active.id}
            for sess in (invited, active):
                db.refresh(sess)
                assert sess.status == "closed"
                assert sess.closed_at == now
                assert sess.last_activity_at == now
                assert sess.next_alert_at is None
                assert sess.deferred_loud_alert_at is None
                assert sess.deferred_wait_msg_due_at is None
                assert sess.deferred_ai_reply_due_at is None
                assert sess.followup_alert_at is None
                assert sess.followup_reason is None
                assert sess.followup_alert_active is False
                assert sess.booking_end_alarm_at is None
                assert sess.booking_end_alarm_active is False
                assert sess.voice_guard_until is None

            db.refresh(case)
            assert case.state == "resolved_cancelled"
            assert case.requires_user_attention is False
            assert case.next_followup_at is None
            assert case.closed_at is not None
        finally:
            db.close()
    finally:
        _cleanup(booking_id)


def test_delete_booking_closes_arrival_session_and_workflow_case(admin_and_public_clients):
    admin_client, public_client = admin_and_public_clients
    booking_id = f"orphan-del-{uuid.uuid4().hex[:8]}"
    _cleanup(booking_id)
    try:
        invite_res = admin_client.post(
            f"/api/arrival/admin/bookings/{booking_id}/invite",
            json=_make_booking_payload(),
        )
        assert invite_res.status_code == 200
        invite_data = invite_res.json()
        session_id = invite_data["session"]["id"]
        invite_token = urlparse(invite_data["link"]).path.rsplit("/", 1)[1]

        db = SessionLocal()
        try:
            case = _create_case(db, booking_id, state="monitoring")
            case_id = case.id
        finally:
            db.close()

        del_res = admin_client.delete(f"/api/calendar/bookings/{booking_id}")
        assert del_res.status_code == 200

        db = SessionLocal()
        try:
            sess = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
            assert sess is not None
            assert sess.status == "closed"
            assert sess.closed_at is not None
            assert sess.voice_guard_until is None

            case_after = (
                db.query(AppointmentWorkflowCase)
                .filter(AppointmentWorkflowCase.id == case_id)
                .first()
            )
            assert case_after is not None
            assert case_after.state == "resolved_cancelled"
            assert case_after.requires_user_attention is False
            assert case_after.next_followup_at is None
            assert case_after.closed_at is not None
        finally:
            db.close()

        # Verify the old invite link cannot be activated after booking deletion.
        status_res = public_client.post("/api/arrival/status", json={"inviteToken": invite_token})
        assert status_res.status_code == 200
        assert status_res.json()["windowState"] == "closed"

        activate_res = public_client.post("/api/arrival/activate", json={"inviteToken": invite_token})
        assert activate_res.status_code in (403, 404, 409, 410)
    finally:
        _cleanup(booking_id)


def test_put_booking_cancelled_closes_arrival_session_and_workflow_case(admin_and_public_clients):
    admin_client, _ = admin_and_public_clients
    booking_id = f"orphan-cancel-{uuid.uuid4().hex[:8]}"
    _cleanup(booking_id)
    try:
        invite_res = admin_client.post(
            f"/api/arrival/admin/bookings/{booking_id}/invite",
            json=_make_booking_payload(),
        )
        assert invite_res.status_code == 200
        session_id = invite_res.json()["session"]["id"]

        db = SessionLocal()
        try:
            case = _create_case(db, booking_id, state="negotiating")
            case_id = case.id
        finally:
            db.close()

        put_res = admin_client.put(
            f"/api/calendar/bookings/{booking_id}",
            json={"status": "cancelled"},
        )
        assert put_res.status_code == 200
        assert put_res.json()["status"] == "cancelled"

        db = SessionLocal()
        try:
            sess = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
            assert sess is not None
            assert sess.status == "closed"
            assert sess.closed_at is not None
            assert sess.voice_guard_until is None

            case_after = (
                db.query(AppointmentWorkflowCase)
                .filter(AppointmentWorkflowCase.id == case_id)
                .first()
            )
            assert case_after is not None
            assert case_after.state == "resolved_cancelled"
            assert case_after.requires_user_attention is False
            assert case_after.next_followup_at is None
            assert case_after.closed_at is not None
        finally:
            db.close()
    finally:
        _cleanup(booking_id)
