"""Tests for booking `arrived` flag in GET /api/calendar/bookings and `amount` editing in PUT."""

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import main
from routes import booking as booking_routes

ArrivalSession = main.ArrivalSession
Base = main.Base
CalendarEvent = main.CalendarEvent
UpdateBookingInput = main.UpdateBookingInput


def _make_db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine)()


def _fake_request(role: str = "admin"):
    return SimpleNamespace(state=SimpleNamespace(auth_role=role))


def test_get_bookings_sets_arrived_flag_from_activated_arrival_sessions(monkeypatch):
    db = _make_db()
    monkeypatch.setattr(booking_routes.calendar_service, "_get_service", lambda: None)

    now = datetime.utcnow()
    start = now + timedelta(hours=1)
    end = start + timedelta(hours=1)

    b_arrived = CalendarEvent(
        id="booking-arrived",
        customer_phone="+61400000001",
        summary="Davo - 1 hr PSE (Tori)",
        start_time=start,
        end_time=end,
        status="scheduled",
        amount=600,
    )
    b_invited = CalendarEvent(
        id="booking-invited",
        customer_phone="+61400000002",
        summary="Sam - 30 min GFE (Tori)",
        start_time=start + timedelta(hours=2),
        end_time=end + timedelta(hours=2),
        status="scheduled",
        amount=350,
    )
    b_no_session = CalendarEvent(
        id="booking-none",
        customer_phone="+61400000003",
        summary="Alex - 45 min GFE (Tori)",
        start_time=start + timedelta(hours=4),
        end_time=end + timedelta(hours=4),
        status="scheduled",
        amount=450,
    )
    db.add_all([b_arrived, b_invited, b_no_session])

    s_activated = ArrivalSession(
        id="sess-activated",
        booking_id="booking-arrived",
        invite_token_hash="hash-activated",
        status="arrived",
        expires_at=now + timedelta(hours=4),
        activated_at=now,
    )
    s_invited = ArrivalSession(
        id="sess-invited",
        booking_id="booking-invited",
        invite_token_hash="hash-invited",
        status="invited",
        expires_at=now + timedelta(hours=4),
        activated_at=None,
    )
    db.add_all([s_activated, s_invited])
    db.commit()

    admin_rows = booking_routes.get_bookings(
        request=_fake_request("admin"),
        db=db,
        include_past=True,
    )
    by_id = {row["id"]: row for row in admin_rows}
    assert by_id["booking-arrived"]["arrived"] is True
    assert by_id["booking-invited"]["arrived"] is False
    assert by_id["booking-none"]["arrived"] is False

    user_rows = booking_routes.get_bookings(
        request=_fake_request("user"),
        db=db,
        include_past=True,
    )
    user_by_id = {row["id"]: row for row in user_rows}
    assert user_by_id["booking-arrived"]["arrived"] is True
    assert user_by_id["booking-invited"]["arrived"] is False
    assert user_by_id["booking-none"]["arrived"] is False


def test_update_booking_persists_amount_edit_zero_and_clear(monkeypatch):
    db = _make_db()
    monkeypatch.setattr(booking_routes.calendar_service, "_get_service", lambda: None)
    monkeypatch.setattr(booking_routes.calendar_service, "invalidate_bookings_cache", lambda: None)
    monkeypatch.setattr(booking_routes, "publish_user_event", lambda **kwargs: None)
    monkeypatch.setattr(booking_routes, "_queue_booking_notification", lambda *args, **kwargs: None)

    now = datetime.utcnow()
    booking = CalendarEvent(
        id="booking-edit-amt",
        customer_phone="+61400000010",
        summary="Davo - 1 hr Custom Session (Tori)",
        start_time=now + timedelta(hours=1),
        end_time=now + timedelta(hours=2),
        status="scheduled",
        amount=600,
    )
    db.add(booking)
    db.commit()

    # 1. Update amount from $600 to $550
    updated = booking_routes.update_booking_endpoint(
        booking_id=booking.id,
        payload=UpdateBookingInput.model_validate({"amount": 550}),
        db=db,
    )
    assert updated["amount"] == 550
    rows = booking_routes.get_bookings(request=_fake_request("admin"), db=db, include_past=True)
    assert rows[0]["amount"] == 550

    # 2. Status-only update without `amount` key preserves existing $550
    updated_status = booking_routes.update_booking_endpoint(
        booking_id=booking.id,
        payload=UpdateBookingInput.model_validate({"status": "completed"}),
        db=db,
    )
    assert updated_status["amount"] == 550
    assert updated_status["status"] == "completed"

    # 3. Updating amount to $0 persists 0 (not treated as missing)
    updated_zero = booking_routes.update_booking_endpoint(
        booking_id=booking.id,
        payload=UpdateBookingInput.model_validate({"amount": 0}),
        db=db,
    )
    assert updated_zero["amount"] == 0
    rows_zero = booking_routes.get_bookings(request=_fake_request("admin"), db=db, include_past=True)
    assert rows_zero[0]["amount"] == 0

    # 4. Explicit null clears saved amount
    updated_none = booking_routes.update_booking_endpoint(
        booking_id=booking.id,
        payload=UpdateBookingInput.model_validate({"amount": None}),
        db=db,
    )
    assert updated_none["amount"] is None

    # 5. Negative amount fails closed with 422
    with pytest.raises(HTTPException) as exc_info:
        booking_routes.update_booking_endpoint(
            booking_id=booking.id,
            payload=UpdateBookingInput.model_validate({"amount": -50}),
            db=db,
        )
    assert exc_info.value.status_code == 422
