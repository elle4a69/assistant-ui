from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import threading
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

import main


client = TestClient(main.app)
TEST_IDS = {"alert-feed-past", "alert-feed-current", "booking-amount-update"}


def _cleanup() -> None:
    db = main.SessionLocal()
    try:
        db.query(main.CalendarEvent).filter(main.CalendarEvent.id.in_(TEST_IDS)).delete(
            synchronize_session=False,
        )
        db.commit()
    finally:
        db.close()


def test_default_booking_feed_excludes_history_but_history_view_can_request_it(monkeypatch):
    _cleanup()
    monkeypatch.setattr(main, "AUTH_PASSWORD", "")
    monkeypatch.setattr(main.calendar_service, "service", None)
    now = datetime.now(ZoneInfo("Australia/Hobart")).replace(tzinfo=None)
    db = main.SessionLocal()
    try:
        db.add_all([
            main.CalendarEvent(
                id="alert-feed-past",
                summary="Past booking",
                start_time=now - timedelta(days=16, minutes=30),
                end_time=now - timedelta(days=16),
                status="scheduled",
                notes="",
            ),
            main.CalendarEvent(
                id="alert-feed-current",
                summary="Current booking",
                start_time=now + timedelta(minutes=30),
                end_time=now + timedelta(hours=1),
                status="scheduled",
                notes="",
            ),
        ])
        db.commit()

        default_response = client.get("/api/calendar/bookings")
        assert default_response.status_code == 200
        default_ids = {booking["id"] for booking in default_response.json()}
        assert "alert-feed-current" in default_ids
        assert "alert-feed-past" not in default_ids

        history_response = client.get("/api/calendar/bookings?includePast=true")
        assert history_response.status_code == 200
        history_ids = {booking["id"] for booking in history_response.json()}
        assert {"alert-feed-past", "alert-feed-current"} <= history_ids
    finally:
        db.close()
        _cleanup()


def test_booking_amount_can_be_corrected_without_changing_other_fields(monkeypatch):
    _cleanup()
    monkeypatch.setattr(main, "AUTH_PASSWORD", "")
    monkeypatch.setattr(main.calendar_service, "service", None)
    start = datetime.now(ZoneInfo("Australia/Hobart")).replace(tzinfo=None)
    db = main.SessionLocal()
    try:
        db.add(main.CalendarEvent(
            id="booking-amount-update",
            summary="Customer - Full Service",
            start_time=start,
            end_time=start + timedelta(minutes=30),
            status="completed",
            notes="Existing notes",
        ))
        db.commit()

        response = client.put(
            "/api/calendar/bookings/booking-amount-update",
            json={"amount": 250},
        )
        assert response.status_code == 200
        assert response.json()["amount"] == 250

        booking = db.query(main.CalendarEvent).filter_by(id="booking-amount-update").one()
        db.refresh(booking)
        assert booking.amount == 250
        assert booking.summary == "Customer - Full Service"
        assert booking.status == "completed"
        assert booking.notes == "Existing notes"

        invalid = client.put(
            "/api/calendar/bookings/booking-amount-update",
            json={"amount": -1},
        )
        assert invalid.status_code == 422
    finally:
        db.close()
        _cleanup()


def test_list_bookings_events_ttl_single_flight_fail_closed_and_invalidation(monkeypatch):
    cal = main.calendar_service
    cal.invalidate_bookings_cache()

    calls = []
    entered_first = threading.Event()
    release_first = threading.Event()
    should_fail = {"flag": False}

    class _Exec:
        def __init__(self, fn):
            self._fn = fn

        def execute(self):
            return self._fn()

    class _Events:
        def list(self, **kwargs):
            def _run():
                calls.append(("list", kwargs))
                if len(calls) == 1:
                    entered_first.set()
                    release_first.wait(timeout=2.0)
                if should_fail["flag"]:
                    raise RuntimeError("Google 503 outage")
                return {
                    "items": [
                        {
                            "id": "gcal-1",
                            "summary": "Client - Massage",
                            "start": {"dateTime": "2026-12-10T10:00:00+11:00"},
                            "end": {"dateTime": "2026-12-10T11:00:00+11:00"},
                        }
                    ]
                }
            return _Exec(_run)

        def insert(self, **kwargs):
            return _Exec(lambda: {"id": "gcal-created"})

        def patch(self, **kwargs):
            return _Exec(lambda: {"id": kwargs.get("eventId")})

        def delete(self, **kwargs):
            return _Exec(lambda: {})

    class _FakeService:
        def events(self):
            return _Events()

    monkeypatch.setattr(cal, "service", _FakeService())

    # 1. Single-flight deduplication across concurrent threads + TTL cache hit
    with ThreadPoolExecutor(max_workers=5) as pool:
        first_future = pool.submit(cal.list_bookings_events, False)
        assert entered_first.wait(timeout=2.0)
        other_futures = [pool.submit(cal.list_bookings_events, False) for _ in range(4)]
        release_first.set()
        results = [first_future.result(timeout=2.0)] + [f.result(timeout=2.0) for f in other_futures]

    assert len(calls) == 1
    assert all(len(r) == 1 and r[0]["id"] == "gcal-1" for r in results)

    # Subsequent call within 15s TTL hits cache without calling Google again
    cached_res = cal.list_bookings_events(include_past=False)
    assert len(calls) == 1
    assert cached_res[0]["id"] == "gcal-1"

    # 2. include_past=True uses bounded 90d..+365d window and maxResults=250
    cal.list_bookings_events(include_past=True)
    assert len(calls) == 2
    past_kwargs = calls[1][1]
    assert past_kwargs["maxResults"] == 250
    assert "timeMin" in past_kwargs and "timeMax" in past_kwargs

    # 3. Invalidation on patch_booking_event, delete_booking_event, and create_booking
    cal.patch_booking_event("gcal-1", {"summary": "Updated"})
    cal.list_bookings_events(include_past=False)
    assert len(calls) == 3

    cal.delete_booking_event("gcal-1")
    cal.list_bookings_events(include_past=False)
    assert len(calls) == 4

    start_dt = datetime.now(ZoneInfo("Australia/Hobart")) + timedelta(days=2)
    created_id = cal.create_booking(
        summary="New - Massage (Tori)",
        start=start_dt,
        end=start_dt + timedelta(hours=1),
        customer_phone="+61412345678",
        sms_account_key="primary",
    )
    assert created_id == "gcal-created"
    try:
        cal.list_bookings_events(include_past=False)
        assert len(calls) == 5

        # 4. Failures are NOT cached (fail-closed)
        cal.invalidate_bookings_cache()
        should_fail["flag"] = True
        try:
            cal.list_bookings_events(include_past=False)
            assert False, "Expected RuntimeError"
        except RuntimeError as exc:
            assert "503" in str(exc)
        assert len(calls) == 6

        should_fail["flag"] = False
        recovered = cal.list_bookings_events(include_past=False)
        assert len(calls) == 7
        assert recovered[0]["id"] == "gcal-1"
    finally:
        cal.invalidate_bookings_cache()
        db = main.SessionLocal()
        try:
            db.query(main.CalendarEvent).filter(main.CalendarEvent.id == "gcal-created").delete(
                synchronize_session=False,
            )
            db.commit()
        finally:
            db.close()
