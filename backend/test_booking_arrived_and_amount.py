"""Tests for booking `arrived` flag in GET /api/calendar/bookings and `amount` editing in PUT."""

from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import main
from routes import arrival as arrival_routes
from routes import booking as booking_routes

ArrivalChatMessage = main.ArrivalChatMessage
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


def test_get_bookings_sets_arrived_flag_requires_activated_session_and_client_message(monkeypatch):
    db = _make_db()
    monkeypatch.setattr(booking_routes.calendar_service, "_get_service", lambda: None)

    now = datetime.utcnow()
    start = now + timedelta(hours=1)
    end = start + timedelta(hours=1)

    b_arrived_text = CalendarEvent(
        id="booking-arrived-text",
        customer_phone="+61400000001",
        summary="Davo - 1 hr PSE (Tori)",
        start_time=start,
        end_time=end,
        status="scheduled",
        amount=600,
    )
    b_arrived_image = CalendarEvent(
        id="booking-arrived-image",
        customer_phone="+61400000002",
        summary="Liam - 1 hr GFE (Tori)",
        start_time=start + timedelta(hours=1),
        end_time=end + timedelta(hours=1),
        status="scheduled",
        amount=500,
    )
    b_system_only = CalendarEvent(
        id="booking-system-only",
        customer_phone="+61400000003",
        summary="Noah - 30 min GFE (Tori)",
        start_time=start + timedelta(hours=2),
        end_time=end + timedelta(hours=2),
        status="scheduled",
        amount=350,
    )
    b_provider_only = CalendarEvent(
        id="booking-provider-only",
        customer_phone="+61400000004",
        summary="Ben - 45 min GFE (Tori)",
        start_time=start + timedelta(hours=3),
        end_time=end + timedelta(hours=3),
        status="scheduled",
        amount=450,
    )
    b_blank_client = CalendarEvent(
        id="booking-blank-client",
        customer_phone="+61400000005",
        summary="Jack - 30 min GFE (Tori)",
        start_time=start + timedelta(hours=4),
        end_time=end + timedelta(hours=4),
        status="scheduled",
        amount=350,
    )
    b_invited = CalendarEvent(
        id="booking-invited",
        customer_phone="+61400000006",
        summary="Sam - 30 min GFE (Tori)",
        start_time=start + timedelta(hours=5),
        end_time=end + timedelta(hours=5),
        status="scheduled",
        amount=350,
    )
    b_no_session = CalendarEvent(
        id="booking-none",
        customer_phone="+61400000007",
        summary="Alex - 45 min GFE (Tori)",
        start_time=start + timedelta(hours=6),
        end_time=end + timedelta(hours=6),
        status="scheduled",
        amount=450,
    )
    db.add_all([
        b_arrived_text,
        b_arrived_image,
        b_system_only,
        b_provider_only,
        b_blank_client,
        b_invited,
        b_no_session,
    ])

    s_arrived_text = ArrivalSession(
        id="sess-arrived-text",
        booking_id="booking-arrived-text",
        invite_token_hash="hash-arrived-text",
        status="active",
        expires_at=now + timedelta(hours=4),
        activated_at=now,
    )
    s_arrived_image = ArrivalSession(
        id="sess-arrived-image",
        booking_id="booking-arrived-image",
        invite_token_hash="hash-arrived-image",
        status="closed",
        expires_at=now + timedelta(hours=4),
        activated_at=now,
    )
    s_system_only = ArrivalSession(
        id="sess-system-only",
        booking_id="booking-system-only",
        invite_token_hash="hash-system-only",
        status="closed",
        expires_at=now + timedelta(hours=4),
        activated_at=now,
    )
    s_provider_only = ArrivalSession(
        id="sess-provider-only",
        booking_id="booking-provider-only",
        invite_token_hash="hash-provider-only",
        status="closed",
        expires_at=now + timedelta(hours=4),
        activated_at=now,
    )
    s_blank_client = ArrivalSession(
        id="sess-blank-client",
        booking_id="booking-blank-client",
        invite_token_hash="hash-blank-client",
        status="active",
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
    db.add_all([
        s_arrived_text,
        s_arrived_image,
        s_system_only,
        s_provider_only,
        s_blank_client,
        s_invited,
    ])

    db.add_all([
        ArrivalChatMessage(
            id="msg-sys-1",
            session_id="sess-arrived-text",
            sender="system",
            text="Customer has arrived.",
        ),
        ArrivalChatMessage(
            id="msg-client-text",
            session_id="sess-arrived-text",
            sender="client",
            text="I am out front now",
        ),
        ArrivalChatMessage(
            id="msg-client-img",
            session_id="sess-arrived-image",
            sender="client",
            text="",
            image_url="/api/arrival/chat-image/img-1",
        ),
        ArrivalChatMessage(
            id="msg-sys-only",
            session_id="sess-system-only",
            sender="system",
            text="Customer has arrived.",
        ),
        ArrivalChatMessage(
            id="msg-sys-prov",
            session_id="sess-provider-only",
            sender="system",
            text="Customer has arrived.",
        ),
        ArrivalChatMessage(
            id="msg-provider-only",
            session_id="sess-provider-only",
            sender="provider",
            text="Are you downstairs?",
        ),
        ArrivalChatMessage(
            id="msg-client-blank",
            session_id="sess-blank-client",
            sender="client",
            text="   ",
            image_url="",
        ),
    ])
    db.commit()

    admin_rows = booking_routes.get_bookings(
        request=_fake_request("admin"),
        db=db,
        include_past=True,
    )
    by_id = {row["id"]: row for row in admin_rows}
    expected_arrived_at = now.isoformat() + "Z"
    assert by_id["booking-arrived-text"]["arrived"] is True
    assert by_id["booking-arrived-text"]["arrivedAt"] == expected_arrived_at
    assert by_id["booking-arrived-image"]["arrived"] is True
    assert by_id["booking-arrived-image"]["arrivedAt"] == expected_arrived_at
    assert by_id["booking-system-only"]["arrived"] is False
    assert by_id["booking-system-only"]["arrivedAt"] is None
    assert by_id["booking-provider-only"]["arrived"] is False
    assert by_id["booking-provider-only"]["arrivedAt"] is None
    assert by_id["booking-blank-client"]["arrived"] is False
    assert by_id["booking-blank-client"]["arrivedAt"] is None
    assert by_id["booking-invited"]["arrived"] is False
    assert by_id["booking-invited"]["arrivedAt"] is None
    assert by_id["booking-none"]["arrived"] is False
    assert by_id["booking-none"]["arrivedAt"] is None

    user_rows = booking_routes.get_bookings(
        request=_fake_request("user"),
        db=db,
        include_past=True,
    )
    user_by_id = {row["id"]: row for row in user_rows}
    assert user_by_id["booking-arrived-text"]["arrived"] is True
    assert user_by_id["booking-arrived-text"]["arrivedAt"] == expected_arrived_at
    assert user_by_id["booking-arrived-image"]["arrived"] is True
    assert user_by_id["booking-arrived-image"]["arrivedAt"] == expected_arrived_at
    assert user_by_id["booking-system-only"]["arrived"] is False
    assert user_by_id["booking-system-only"]["arrivedAt"] is None
    assert user_by_id["booking-provider-only"]["arrived"] is False
    assert user_by_id["booking-provider-only"]["arrivedAt"] is None
    assert user_by_id["booking-blank-client"]["arrived"] is False
    assert user_by_id["booking-blank-client"]["arrivedAt"] is None
    assert user_by_id["booking-invited"]["arrived"] is False
    assert user_by_id["booking-invited"]["arrivedAt"] is None
    assert user_by_id["booking-none"]["arrived"] is False
    assert user_by_id["booking-none"]["arrivedAt"] is None

    # Verify arrival admin list & detail payloads expose confirmedArrived accurately
    list_rows = arrival_routes.list_arrival_sessions(request=_fake_request("admin"), db=db)
    list_by_id = {row["id"]: row for row in list_rows}
    assert list_by_id["sess-arrived-text"]["confirmedArrived"] is True
    assert list_by_id["sess-arrived-image"]["confirmedArrived"] is True
    assert list_by_id["sess-system-only"]["confirmedArrived"] is False
    assert list_by_id["sess-provider-only"]["confirmedArrived"] is False
    assert list_by_id["sess-blank-client"]["confirmedArrived"] is False
    assert list_by_id["sess-invited"]["confirmedArrived"] is False

    detail_arrived = arrival_routes.get_admin_arrival_session(
        session_id="sess-arrived-text",
        request=_fake_request("admin"),
        db=db,
    )
    assert detail_arrived["confirmedArrived"] is True

    detail_system_only = arrival_routes.get_admin_arrival_session(
        session_id="sess-system-only",
        request=_fake_request("admin"),
        db=db,
    )
    assert detail_system_only["confirmedArrived"] is False

    detail_provider_only = arrival_routes.get_admin_arrival_session(
        session_id="sess-provider-only",
        request=_fake_request("admin"),
        db=db,
    )
    assert detail_provider_only["confirmedArrived"] is False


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


def test_admin_booking_status_changes_validation_and_arrived_overrides(monkeypatch):
    db = _make_db()
    monkeypatch.setattr(booking_routes.calendar_service, "_get_service", lambda: None)
    monkeypatch.setattr(booking_routes.calendar_service, "invalidate_bookings_cache", lambda: None)
    monkeypatch.setattr(booking_routes, "publish_user_event", lambda **kwargs: None)
    monkeypatch.setattr(booking_routes, "_queue_booking_notification", lambda *args, **kwargs: None)

    now = datetime.utcnow()
    b_no_session = CalendarEvent(
        id="booking-status-no-session",
        customer_phone="+61400000021",
        summary="Chris - 1 hr GFE (Tori)",
        start_time=now + timedelta(hours=1),
        end_time=now + timedelta(hours=2),
        status="scheduled",
        amount=500,
    )
    b_with_session = CalendarEvent(
        id="booking-status-with-session",
        customer_phone="+61400000022",
        summary="Matt - 1 hr PSE (Tori)",
        start_time=now + timedelta(hours=3),
        end_time=now + timedelta(hours=4),
        status="scheduled",
        amount=600,
    )
    db.add_all([b_no_session, b_with_session])
    db.add(
        ArrivalSession(
            id="sess-override-1",
            booking_id=b_with_session.id,
            invite_token_hash="hash-override-1",
            status="active",
            expires_at=now + timedelta(hours=6),
            activated_at=now,
        )
    )
    db.add(
        ArrivalChatMessage(
            id="msg-override-client",
            session_id="sess-override-1",
            sender="client",
            text="I have arrived outside",
        )
    )
    db.commit()

    # 1. All 5 admin statuses are accepted by PUT
    for valid_status in ("arrived", "not_arrived", "no_show", "cancelled", "scheduled"):
        res = booking_routes.update_booking_endpoint(
            booking_id=b_no_session.id,
            payload=UpdateBookingInput.model_validate({"status": valid_status}),
            db=db,
        )
        assert res["status"] == valid_status

    # 2. Invalid status fails closed with ValidationError (422 at FastAPI boundary) and 422 in route guard
    with pytest.raises(ValidationError):
        UpdateBookingInput.model_validate({"status": "unknown_status"})

    with pytest.raises(HTTPException) as exc_info:
        booking_routes.update_booking_endpoint(
            booking_id=b_no_session.id,
            payload=SimpleNamespace(
                summary=None,
                customerPhone=None,
                startTime=None,
                endTime=None,
                status="unknown_status",
                notes=None,
                amount=None,
                model_fields_set={"status"},
            ),
            db=db,
        )
    assert exc_info.value.status_code == 422

    # 3. Setting status="arrived" makes GET return arrived=True even with no ArrivalSession
    put_arrived = booking_routes.update_booking_endpoint(
        booking_id=b_no_session.id,
        payload=UpdateBookingInput.model_validate({"status": "arrived"}),
        db=db,
    )
    assert put_arrived["status"] == "arrived"
    assert put_arrived["arrived"] is True
    assert put_arrived["arrivedAt"] is None

    # 4. Setting status="not_arrived" makes GET return arrived=False even when activated ArrivalSession + client msg exists
    put_not_arrived = booking_routes.update_booking_endpoint(
        booking_id=b_with_session.id,
        payload=UpdateBookingInput.model_validate({"status": "not_arrived"}),
        db=db,
    )
    assert put_not_arrived["status"] == "not_arrived"
    assert put_not_arrived["arrived"] is False
    assert put_not_arrived["arrivedAt"] == now.isoformat() + "Z"

    rows = booking_routes.get_bookings(request=_fake_request("admin"), db=db, include_past=True)
    by_id = {row["id"]: row for row in rows}
    assert by_id[b_no_session.id]["status"] == "arrived"
    assert by_id[b_no_session.id]["arrived"] is True
    assert by_id[b_no_session.id]["arrivedAt"] is None
    assert by_id[b_with_session.id]["status"] == "not_arrived"
    assert by_id[b_with_session.id]["arrived"] is False
    assert by_id[b_with_session.id]["arrivedAt"] == now.isoformat() + "Z"

    # 5. Restoring status="scheduled" on b_with_session restores automatic ArrivalSession arrival detection
    put_scheduled = booking_routes.update_booking_endpoint(
        booking_id=b_with_session.id,
        payload=UpdateBookingInput.model_validate({"status": "scheduled"}),
        db=db,
    )
    assert put_scheduled["arrived"] is True
    rows_after = booking_routes.get_bookings(request=_fake_request("admin"), db=db, include_past=True)
    by_id_after = {row["id"]: row for row in rows_after}
    assert by_id_after[b_with_session.id]["arrived"] is True
