"""Tests for per-service bufferMinutes (post-service turnaround buffer)."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.main as main_mod
from backend.booking_tools import LegacyCalendarDiscoveryProvider
from backend.core.clients import GoogleCalendarService
from backend.core.database import Base
from backend.models.domain import ArrivalSession, CalendarEvent, Thread
from backend.routes import arrival as arrival_routes
from backend.routes import booking as booking_routes
from backend.schemas.domain import ServiceItem
from backend.services import booking_service
from backend.services.arrival_service import _hash_arrival_token

TZ = ZoneInfo("Australia/Hobart")


def _make_in_memory_db():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine, autocommit=False, autoflush=False)


def _get_auth_client() -> TestClient:
    client = TestClient(main_mod.app)
    expires_at = int(datetime.now(timezone.utc).timestamp()) + 3600
    client.cookies.set(
        main_mod.AUTH_COOKIE_NAME,
        main_mod._admin_session_token(expires_at),
    )
    return client


def _working_hours_monday_9_to_5():
    return [
        {"day": day, "enabled": day == "Monday", "open": "09:00", "close": "17:00"}
        for day in (
            "Monday",
            "Tuesday",
            "Wednesday",
            "Thursday",
            "Friday",
            "Saturday",
            "Sunday",
        )
    ]


def test_service_item_buffer_minutes_schema_and_settings_roundtrip(tmp_path, monkeypatch):
    item = ServiceItem(
        id="svc-buf",
        name="Buffered Massage",
        description="60m with turnaround",
        price=150,
        duration=60,
        bufferMinutes=15,
    )
    assert item.bufferMinutes == 15
    assert ServiceItem(
        id="svc-default",
        name="Default",
        description="",
        price=100,
        duration=30,
    ).bufferMinutes == 0

    with pytest.raises(Exception):
        ServiceItem(
            id="svc-bad",
            name="Too Long",
            description="",
            price=100,
            duration=30,
            bufferMinutes=241,
        )

    monkeypatch.setattr(main_mod, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr("backend.routes.misc.DATA_DIR", str(tmp_path))
    monkeypatch.setattr("backend.core.config.DATA_DIR", str(tmp_path))

    client = _get_auth_client()
    payload = {
        "services": [
            {
                "id": "svc-buf",
                "name": "Buffered Massage",
                "description": "60m with turnaround",
                "price": 150,
                "duration": 60,
                "bufferMinutes": 15,
            }
        ]
    }
    resp = client.post("/api/services", json=payload)
    assert resp.status_code == 200

    get_resp = client.get("/api/services")
    assert get_resp.status_code == 200
    services = get_resp.json()
    assert len(services) == 1
    assert services[0]["bufferMinutes"] == 15


def _patch_booking_env(monkeypatch, svc, now_dt):
    for mod in (main_mod, booking_service, booking_routes, arrival_routes):
        if hasattr(mod, "current_business_time"):
            monkeypatch.setattr(mod, "current_business_time", lambda: now_dt)
        if hasattr(mod, "load_working_hours"):
            monkeypatch.setattr(mod, "load_working_hours", _working_hours_monday_9_to_5)
        if hasattr(mod, "load_availability_config"):
            monkeypatch.setattr(mod, "load_availability_config", lambda: {"maxDaysAhead": 1})
        if hasattr(mod, "calendar_service"):
            monkeypatch.setattr(mod, "calendar_service", svc)


def test_existing_booking_buffer_blocks_next_slot_in_sqlite_and_google_merge(monkeypatch):
    SessionFactory = _make_in_memory_db()
    db = SessionFactory()
    try:
        # Next Monday 10:00 - 11:00 with 15m buffer (blocks until 11:15)
        target_monday = datetime(2030, 1, 7, 10, 0, tzinfo=TZ)
        event = CalendarEvent(
            id="ev-existing-1",
            summary="Alice - Buffered",
            customer_phone="+61412345678",
            sms_account_key="primary",
            start_time=target_monday.replace(tzinfo=None),
            end_time=(target_monday + timedelta(hours=1)).replace(tzinfo=None),
            status="scheduled",
            buffer_minutes=15,
        )
        db.add(event)
        db.commit()

        # 1) SQLite fallback mode (no Google service)
        svc = GoogleCalendarService(SessionFactory, CalendarEvent)
        svc.service = None
        monkeypatch.setattr(svc, "_get_service", lambda: None)

        busy_sqlite = svc.get_busy_slots(
            datetime(2030, 1, 7, 9, 0, tzinfo=TZ),
            datetime(2030, 1, 7, 17, 0, tzinfo=TZ),
        )
        assert len(busy_sqlite) == 1
        assert busy_sqlite[0]["start"] == datetime(2030, 1, 7, 10, 0, tzinfo=TZ)
        assert busy_sqlite[0]["end"] == datetime(2030, 1, 7, 11, 15, tzinfo=TZ)

        # Boundary query starting at 11:00 (inside the 15m buffer of 10:00-11:00)
        busy_boundary = svc.get_busy_slots(
            datetime(2030, 1, 7, 11, 0, tzinfo=TZ),
            datetime(2030, 1, 7, 12, 0, tzinfo=TZ),
        )
        assert len(busy_boundary) == 1
        assert busy_boundary[0]["end"] == datetime(2030, 1, 7, 11, 15, tzinfo=TZ)

        # 2) Google Calendar authoritative mode (google_success = True)
        svc_google = GoogleCalendarService(SessionFactory, CalendarEvent)
        svc_google._cache.clear()
        monkeypatch.setattr(svc_google, "_get_service", lambda: object())
        monkeypatch.setattr(
            svc_google,
            "_execute_calendar_call",
            lambda _fn: {
                "calendars": {
                    "primary": {
                        "busy": [
                            {
                                "start": datetime(2030, 1, 7, 10, 0, tzinfo=TZ).isoformat(),
                                "end": datetime(2030, 1, 7, 11, 0, tzinfo=TZ).isoformat(),
                            }
                        ]
                    }
                }
            },
        )
        busy_google = svc_google.get_busy_slots_authoritative(
            datetime(2030, 1, 7, 11, 0, tzinfo=TZ),
            datetime(2030, 1, 7, 12, 0, tzinfo=TZ),
        )
        assert any(b["end"] == datetime(2030, 1, 7, 11, 15, tzinfo=TZ) for b in busy_google)

        # Verify booking_availability_error blocks 11:00 and allows 11:15
        _patch_booking_env(monkeypatch, svc_google, datetime(2030, 1, 7, 8, 0, tzinfo=TZ))
        monkeypatch.setattr("backend.core.clients.resolve_provider_context", lambda _k: None)

        err_1100 = booking_service.booking_availability_error(
            datetime(2030, 1, 7, 11, 0, tzinfo=TZ), 60, "primary"
        )
        assert err_1100 == "That time overlaps another booking."

        err_1115 = booking_service.booking_availability_error(
            datetime(2030, 1, 7, 11, 15, tzinfo=TZ), 60, "primary"
        )
        assert err_1115 is None

        # Verify get_free_slots_endpoint blocks 11:00 and allows 11:15
        class _FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2030, 1, 7, 8, 0, tzinfo=tz or TZ)

        monkeypatch.setattr(booking_routes, "datetime", _FrozenDateTime)
        monkeypatch.setattr(booking_routes, "load_availability_config", lambda: {"maxDaysAhead": 1})
        monkeypatch.setattr(booking_routes, "load_working_hours", _working_hours_monday_9_to_5)
        monkeypatch.setattr(booking_routes, "calendar_service", svc_google)

        free_slots = booking_routes.get_free_slots_endpoint(duration=60, buffer_minutes=0, db=db)
        starts = {datetime.fromisoformat(s["startTime"].replace("Z", "+00:00")).astimezone(TZ) for s in free_slots}
        assert datetime(2030, 1, 7, 11, 0, tzinfo=TZ) not in starts
        assert datetime(2030, 1, 7, 11, 15, tzinfo=TZ) in starts
    finally:
        db.close()


def test_candidate_buffer_minutes_before_existing_booking_and_before_closing(monkeypatch):
    SessionFactory = _make_in_memory_db()
    db = SessionFactory()
    try:
        # Existing booking 12:00 - 13:00 (no buffer)
        event = CalendarEvent(
            id="ev-noon",
            summary="Bob - Standard",
            customer_phone="+61412345679",
            sms_account_key="primary",
            start_time=datetime(2030, 1, 7, 12, 0),
            end_time=datetime(2030, 1, 7, 13, 0),
            status="scheduled",
            buffer_minutes=0,
        )
        db.add(event)
        db.commit()

        svc = GoogleCalendarService(SessionFactory, CalendarEvent)
        svc.service = None
        monkeypatch.setattr(svc, "_get_service", lambda: None)
        monkeypatch.setattr("backend.core.clients.resolve_provider_context", lambda _k: None)
        _patch_booking_env(monkeypatch, svc, datetime(2030, 1, 7, 8, 0, tzinfo=TZ))

        # Candidate 60m + 15m buffer:
        # 10:45-11:45 (+15m = 12:00) -> allowed
        assert (
            booking_service.booking_availability_error(
                datetime(2030, 1, 7, 10, 45, tzinfo=TZ),
                60,
                "primary",
                buffer_minutes=15,
            )
            is None
        )
        # 11:00-12:00 (+15m = 12:15) -> blocked by 12:00 booking
        assert (
            booking_service.booking_availability_error(
                datetime(2030, 1, 7, 11, 0, tzinfo=TZ),
                60,
                "primary",
                buffer_minutes=15,
            )
            == "That time overlaps another booking."
        )
        # 16:00-17:00 (+15m = 17:15) -> last slot before 17:00 closing is still allowed!
        assert (
            booking_service.booking_availability_error(
                datetime(2030, 1, 7, 16, 0, tzinfo=TZ),
                60,
                "primary",
                buffer_minutes=15,
            )
            is None
        )

        # Check get_free_slots_endpoint with bufferMinutes=15
        class _FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2030, 1, 7, 8, 0, tzinfo=tz or TZ)

        monkeypatch.setattr(booking_routes, "datetime", _FrozenDateTime)
        monkeypatch.setattr(booking_routes, "load_availability_config", lambda: {"maxDaysAhead": 1})
        monkeypatch.setattr(booking_routes, "load_working_hours", _working_hours_monday_9_to_5)
        monkeypatch.setattr(booking_routes, "calendar_service", svc)

        free_slots = booking_routes.get_free_slots_endpoint(duration=60, buffer_minutes=15, db=db)
        starts = {datetime.fromisoformat(s["startTime"].replace("Z", "+00:00")).astimezone(TZ) for s in free_slots}
        assert datetime(2030, 1, 7, 10, 45, tzinfo=TZ) in starts
        assert datetime(2030, 1, 7, 11, 0, tzinfo=TZ) not in starts
        assert datetime(2030, 1, 7, 16, 0, tzinfo=TZ) in starts

        # Check LegacyCalendarDiscoveryProvider.search_availability with bufferMinutes=15
        provider = LegacyCalendarDiscoveryProvider(
            services_loader=lambda: [
                {"id": "svc-1", "name": "Buffered", "duration": 60, "bufferMinutes": 15, "isActive": True}
            ],
            working_hours_loader=_working_hours_monday_9_to_5,
            busy_slots_loader=svc.get_busy_slots,
            timezone_name="Australia/Hobart",
        )
        tool_slots = provider.search_availability(
            "svc-1",
            datetime(2030, 1, 7, 9, 0, tzinfo=TZ),
            datetime(2030, 1, 7, 17, 0, tzinfo=TZ),
            limit=50,
        )
        tool_starts = {s["start_time"] for s in tool_slots}
        assert datetime(2030, 1, 7, 10, 45, tzinfo=TZ).isoformat() in tool_starts
        assert datetime(2030, 1, 7, 11, 0, tzinfo=TZ).isoformat() not in tool_starts
        assert datetime(2030, 1, 7, 16, 0, tzinfo=TZ).isoformat() in tool_starts
    finally:
        db.close()


def test_reschedule_preserves_old_buffer(monkeypatch):
    SessionFactory = _make_in_memory_db()
    db = SessionFactory()
    try:
        # Booking A: 10:00 - 11:00 with buffer_minutes=15 (effective end 11:15)
        # Booking B: 14:00 - 15:00 with buffer_minutes=0
        booking_a = CalendarEvent(
            id="ev-resched-a",
            summary="Carol - Buffered (Tori)",
            customer_phone="+61412345680",
            sms_account_key="primary",
            start_time=datetime(2030, 1, 7, 10, 0),
            end_time=datetime(2030, 1, 7, 11, 0),
            status="scheduled",
            buffer_minutes=15,
            reschedule_count=0,
        )
        booking_b = CalendarEvent(
            id="ev-other-b",
            summary="Dave - Standard (Tori)",
            customer_phone="+61412345681",
            sms_account_key="primary",
            start_time=datetime(2030, 1, 7, 14, 0),
            end_time=datetime(2030, 1, 7, 15, 0),
            status="scheduled",
            buffer_minutes=0,
            reschedule_count=0,
        )
        raw_token = "tok-resched-buffer"
        session = ArrivalSession(
            id="arr-sess-1",
            booking_id="ev-resched-a",
            sms_account_key="primary",
            invite_token_hash=_hash_arrival_token(raw_token),
            status="invited",
            expires_at=datetime(2030, 1, 8, 10, 0),
        )
        db.add_all([booking_a, booking_b, session])
        db.commit()

        svc = GoogleCalendarService(SessionFactory, CalendarEvent)
        svc.service = None
        monkeypatch.setattr(svc, "_get_service", lambda: None)
        monkeypatch.setattr("backend.core.clients.resolve_provider_context", lambda _k: None)

        class _FrozenDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                if tz is not None:
                    return datetime(2030, 1, 7, 8, 0, tzinfo=tz)
                return datetime(2030, 1, 7, 8, 0)

            @classmethod
            def utcnow(cls):
                return datetime(2030, 1, 6, 21, 0)

        monkeypatch.setattr(arrival_routes, "datetime", _FrozenDateTime)
        _patch_booking_env(monkeypatch, svc, datetime(2030, 1, 7, 8, 0, tzinfo=TZ))
        monkeypatch.setattr(
            arrival_routes,
            "compute_arrival_window_info",
            lambda *_args, **_kwargs: {
                "windowState": "open",
                "windowOpensAt": None,
                "windowClosesAt": None,
                "beforeMinutes": 30,
                "afterMinutes": 30,
                "canCheckIn": True,
                "canModifyBooking": True,
                "canMessage": False,
                "canVoiceCall": False,
                "arrivalChatEnabled": True,
            },
        )

        res = arrival_routes.get_arrival_reschedule_slots(
            arrival_routes.ArrivalTokenInput(inviteToken=raw_token),
            db=db,
        )
        starts = {s["startTime"] for s in res["slots"]}
        # Old interval 10:00-11:15 was subtracted, so 10:15 (overlapping old buffer) is free!
        assert datetime(2030, 1, 7, 10, 15, tzinfo=TZ).isoformat() in starts
        # 13:00-14:00 would need buffer until 14:15, which overlaps Booking B at 14:00 -> blocked!
        assert datetime(2030, 1, 7, 13, 0, tzinfo=TZ).isoformat() not in starts
        # 12:45-13:45 (+15m = 14:00) -> allowed!
        assert datetime(2030, 1, 7, 12, 45, tzinfo=TZ).isoformat() in starts

        # Trying to reschedule to 13:00 should fail with 409 due to old_buffer=15 overlapping 14:00
        with pytest.raises(Exception) as exc_info:
            arrival_routes.reschedule_arrival_booking(
                arrival_routes.ArrivalRescheduleInput(
                    inviteToken=raw_token,
                    startTime=datetime(2030, 1, 7, 13, 0, tzinfo=TZ).isoformat(),
                ),
                request=SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), base_url="http://testserver/"),
                background_tasks=SimpleNamespace(add_task=lambda *_a, **_kw: None),
                db=db,
            )
        assert getattr(exc_info.value, "status_code", None) == 409

        # Rescheduling to 10:15 (overlaps old 10:00-11:15 buffer) should succeed
        monkeypatch.setattr(
            arrival_routes,
            "send_arrival_push_notifications",
            lambda *_a, **_kw: None,
        )
        monkeypatch.setattr(
            arrival_routes,
            "send_arrival_clear_notifications",
            lambda *_a, **_kw: None,
        )
        ok_res = arrival_routes.reschedule_arrival_booking(
            arrival_routes.ArrivalRescheduleInput(
                inviteToken=raw_token,
                startTime=datetime(2030, 1, 7, 10, 15, tzinfo=TZ).isoformat(),
            ),
            request=SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), base_url="http://testserver/"),
            background_tasks=SimpleNamespace(add_task=lambda *_a, **_kw: None),
            db=db,
        )
        assert ok_res["status"] == "rescheduled"
        db.refresh(booking_a)
        assert booking_a.buffer_minutes == 15
        assert booking_a.start_time == datetime(2030, 1, 7, 10, 15)
    finally:
        db.close()


def test_manual_and_conversational_bookings_persist_buffer_minutes(tmp_path, monkeypatch):
    SessionFactory = _make_in_memory_db()
    db = SessionFactory()
    try:
        monkeypatch.setattr(main_mod, "DATA_DIR", str(tmp_path))
        monkeypatch.setattr(main_mod, "PROMPTS_DIR", str(tmp_path / "prompts"))
        monkeypatch.setattr(booking_routes, "PROMPTS_DIR", str(tmp_path / "prompts"))
        monkeypatch.setattr(booking_service, "PROMPTS_DIR", str(tmp_path / "prompts"))
        monkeypatch.setattr(
            booking_routes,
            "load_line_services",
            lambda _k: [
                {
                    "id": "svc-buf",
                    "name": "Buffered Service",
                    "duration": 60,
                    "price": 180,
                    "bufferMinutes": 20,
                    "isActive": True,
                }
            ],
        )
        monkeypatch.setattr(booking_routes, "load_service_addons", lambda: [])
        monkeypatch.setattr(
            booking_routes.mobilemessage_service,
            "send_sms",
            lambda *_a, **_kw: {"status": "success"},
        )

        svc = GoogleCalendarService(SessionFactory, CalendarEvent)
        svc.service = None
        monkeypatch.setattr(svc, "_get_service", lambda: None)
        monkeypatch.setattr("backend.core.clients.resolve_provider_context", lambda _k: None)

        def _local_create_booking(**kwargs):
            ev = CalendarEvent(
                id="manual-buf-id",
                summary=kwargs["summary"],
                customer_phone=kwargs.get("customer_phone"),
                sms_account_key=kwargs.get("sms_account_key", "primary"),
                start_time=kwargs["start"].replace(tzinfo=None),
                end_time=kwargs["end"].replace(tzinfo=None),
                status="scheduled",
            )
            db.add(ev)
            db.commit()
            return ev.id

        monkeypatch.setattr(svc, "create_booking", _local_create_booking)
        _patch_booking_env(monkeypatch, svc, datetime(2030, 1, 7, 8, 0, tzinfo=TZ))

        manual_res = booking_routes.create_manual_booking(
            booking_routes.ManualBookingInput(
                name="Eve",
                phone="0412345678",
                serviceId="svc-buf",
                providerKey="tori",
                startTime=datetime(2030, 1, 7, 10, 0, tzinfo=TZ).isoformat(),
            ),
            db=db,
        )
        assert manual_res["status"] == "success"
        ev = db.query(CalendarEvent).filter(CalendarEvent.id == "manual-buf-id").first()
        assert ev is not None
        assert ev.buffer_minutes == 20
        assert ev.amount == 180
    finally:
        db.close()


def test_bookings_get_and_put_return_buffer_minutes(monkeypatch):
    SessionFactory = _make_in_memory_db()
    db = SessionFactory()
    try:
        # 1) SQLite-only booking with buffer_minutes=15
        db.add(
            CalendarEvent(
                id="sqlite-only-buf",
                summary="Alice - Buffered Massage",
                customer_phone="+61412345678",
                sms_account_key="primary",
                start_time=datetime(2030, 1, 7, 10, 0),
                end_time=datetime(2030, 1, 7, 11, 0),
                status="scheduled",
                buffer_minutes=15,
                amount=150,
            )
        )
        # 2) Google Calendar + SQLite merged booking with buffer_minutes=25
        db.add(
            CalendarEvent(
                id="gcal-merged-buf",
                summary="Bob - Deep Tissue",
                customer_phone="+61412345679",
                sms_account_key="primary",
                start_time=datetime(2030, 1, 7, 12, 0),
                end_time=datetime(2030, 1, 7, 13, 0),
                status="scheduled",
                buffer_minutes=25,
                amount=200,
            )
        )
        db.commit()

        svc = GoogleCalendarService(SessionFactory, CalendarEvent)
        monkeypatch.setattr(svc, "_get_service", lambda: object())
        monkeypatch.setattr(
            svc,
            "list_bookings_events",
            lambda include_past=False: [
                {
                    "id": "gcal-merged-buf",
                    "summary": "Bob - Deep Tissue",
                    "description": "Customer phone: +61412345679",
                    "start": {"dateTime": datetime(2030, 1, 7, 12, 0, tzinfo=TZ).isoformat()},
                    "end": {"dateTime": datetime(2030, 1, 7, 13, 0, tzinfo=TZ).isoformat()},
                },
                {
                    "id": "gcal-only-nobuf",
                    "summary": "Charlie - Quick Consult",
                    "description": "Customer phone: +61412345680",
                    "start": {"dateTime": datetime(2030, 1, 7, 14, 0, tzinfo=TZ).isoformat()},
                    "end": {"dateTime": datetime(2030, 1, 7, 14, 30, tzinfo=TZ).isoformat()},
                },
            ],
        )
        monkeypatch.setattr(svc, "invalidate_bookings_cache", lambda: None)
        monkeypatch.setattr(svc, "patch_booking_event", lambda *_a, **_kw: None)
        monkeypatch.setattr(booking_routes, "publish_employee_event", lambda **_kw: None)
        monkeypatch.setattr(booking_routes, "_queue_booking_notification", lambda *_a, **_kw: None)
        _patch_booking_env(monkeypatch, svc, datetime(2030, 1, 7, 8, 0, tzinfo=TZ))

        # Admin role
        admin_req = SimpleNamespace(state=SimpleNamespace(auth_role="admin"))
        admin_rows = booking_routes.get_bookings(request=admin_req, db=db, include_past=True)
        by_id_admin = {row["id"]: row for row in admin_rows}
        assert by_id_admin["sqlite-only-buf"]["bufferMinutes"] == 15
        assert by_id_admin["gcal-merged-buf"]["bufferMinutes"] == 25
        assert by_id_admin["gcal-only-nobuf"]["bufferMinutes"] == 0
        assert by_id_admin["sqlite-only-buf"]["customerPhone"] == "+61412345678"

        # Employee role (PII stripped, bufferMinutes preserved)
        emp_req = SimpleNamespace(state=SimpleNamespace(auth_role="employee"))
        emp_rows = booking_routes.get_bookings(request=emp_req, db=db, include_past=True)
        by_id_emp = {row["id"]: row for row in emp_rows}
        assert by_id_emp["sqlite-only-buf"]["bufferMinutes"] == 15
        assert by_id_emp["gcal-merged-buf"]["bufferMinutes"] == 25
        assert by_id_emp["gcal-only-nobuf"]["bufferMinutes"] == 0
        assert by_id_emp["sqlite-only-buf"]["customerPhone"] is None

        # PUT /api/calendar/bookings/{booking_id}
        updated = booking_routes.update_booking_endpoint(
            booking_id="sqlite-only-buf",
            payload=booking_routes.UpdateBookingInput(notes="Updated note"),
            db=db,
            background_tasks=SimpleNamespace(add_task=lambda *_a, **_kw: None),
        )
        assert updated["id"] == "sqlite-only-buf"
        assert updated["bufferMinutes"] == 15
        assert updated["notes"] == "Updated note"
    finally:
        db.close()
