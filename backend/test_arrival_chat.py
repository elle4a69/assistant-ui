import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from urllib.parse import urlparse

import pytest
from fastapi.testclient import TestClient

import main
from main import (
    ArrivalChatMessage,
    ArrivalSession,
    CalendarEvent,
    Message,
    SessionLocal,
    Thread,
    ThreadEvent,
    app,
)

TEST_PHONE = "+61400000001"
OTHER_PHONE = "+61400000002"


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
    assert login_res.json() == {"authenticated": True, "role": "admin"}
    public_client = TestClient(app)
    return admin_client, public_client


def _booking_payload(phone: str = TEST_PHONE, thread_id: str | None = None, minutes_from_now: int = 15):
    start = datetime.utcnow() + timedelta(minutes=minutes_from_now)
    return {
        "summary": "Alex 0400 000 001 - Arrival flow test (Tori)",
        "customerPhone": phone,
        "smsAccountKey": "primary",
        "threadId": thread_id,
        "startTime": start.isoformat() + "Z",
        "endTime": (start + timedelta(hours=1)).isoformat() + "Z",
    }


def _cleanup(*booking_ids: str):
    db = SessionLocal()
    try:
        session_ids = [
            row.id for row in db.query(ArrivalSession).filter(ArrivalSession.booking_id.in_(booking_ids))
        ] if booking_ids else []
        if session_ids:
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


def test_arrival_link_reopens_without_duplicate_check_in_and_omits_pii_on_public_routes(admin_and_public_clients):
    admin_client, public_client = admin_and_public_clients
    booking_id = "arrival-reusable-test"
    _cleanup(booking_id)
    try:
        invite_response = admin_client.post(
            f"/api/arrival/admin/bookings/{booking_id}/invite",
            json=_booking_payload(),
        )
        assert invite_response.status_code == 200
        invite_body = invite_response.json()
        short_link = invite_body["link"]
        invite = urlparse(short_link).path.rsplit("/", 1)[1]
        assert 16 <= len(invite) <= 17
        thread_id = invite_body["session"]["threadId"]
        assert invite_body["session"]["smsAccountKey"] == "primary"

        # Public status works WITHOUT admin cookie even when AUTH_PASSWORD is set
        status_before_arrival = public_client.post("/api/arrival/status", json={"inviteToken": invite})
        assert status_before_arrival.status_code == 200
        status_before_json = status_before_arrival.json()
        assert status_before_json["active"] is False
        assert status_before_json["windowState"] == "open"
        assert "customerPhone" not in status_before_json["booking"]
        assert "notes" not in status_before_json["booking"]
        assert "threadId" not in status_before_json["session"]

        assert admin_client.post(
            f"/api/threads/{thread_id}/arrivals/{invite_body['session']['id']}/acknowledge"
        ).status_code == 409

        for _ in range(2):
            redirect = public_client.get(urlparse(short_link).path, follow_redirects=False)
            assert redirect.status_code == 302
            assert redirect.headers["location"] == f"/arrival#invite={invite}"

        activation = public_client.post("/api/arrival/activate", json={"inviteToken": invite})
        assert activation.status_code == 200
        body = activation.json()
        session_id = body["session"]["id"]
        token = body["clientToken"]
        assert body["alreadyActivated"] is False
        assert body["session"]["status"] == "active"
        assert "threadId" not in body["session"]
        assert "customerPhone" not in body["session"]["booking"]
        assert body["session"]["alertCount"] == 1
        activated_at = body["session"]["activatedAt"]

        # Admin endpoint still returns threadId
        admin_session = admin_client.get(f"/api/arrival/admin/sessions/{session_id}").json()
        assert admin_session["threadId"] == thread_id

        second_activation = public_client.post("/api/arrival/activate", json={"inviteToken": invite})
        assert second_activation.status_code == 200
        assert second_activation.json()["alreadyActivated"] is True
        assert second_activation.json()["session"]["activatedAt"] == activated_at

        reopened_status = public_client.post("/api/arrival/status", json={"inviteToken": invite})
        assert reopened_status.status_code == 200
        assert reopened_status.json()["active"] is True
        assert reopened_status.json()["session"]["id"] == session_id
        assert "threadId" not in reopened_status.json()["session"]

        missing_token = public_client.get(f"/api/arrival/client/{session_id}")
        assert missing_token.status_code == 401
        client_sess_res = public_client.get(
            f"/api/arrival/client/{session_id}",
            headers={"Authorization": f"Arrival {token}"},
        )
        assert client_sess_res.status_code == 200
        assert "threadId" not in client_sess_res.json()
        assert "customerPhone" not in client_sess_res.json()["booking"]

        db = SessionLocal()
        try:
            arrival_events = db.query(ThreadEvent).filter(
                ThreadEvent.thread_id == thread_id,
                ThreadEvent.type == "customer-arrived",
            ).all()
            assert len(arrival_events) == 1
            assert json.loads(arrival_events[0].meta)["arrival_session_id"] == session_id
            assert db.query(ArrivalChatMessage).filter(
                ArrivalChatMessage.session_id == session_id,
                ArrivalChatMessage.sender == "system",
            ).count() == 1
        finally:
            db.close()

        thread_item = next(item for item in admin_client.get("/api/threads").json() if item["id"] == thread_id)
        assert thread_item["pendingArrivalSessionId"] == session_id
        assert thread_item["pendingArrivalEventId"] == body["session"]["arrivalEventId"]
        assert thread_item["lastArrivalSessionId"] == session_id

        acknowledge_path = f"/api/threads/{thread_id}/arrivals/{session_id}/acknowledge"
        with ThreadPoolExecutor(max_workers=2) as executor:
            statuses = list(executor.map(lambda _index: admin_client.post(acknowledge_path).status_code, range(2)))
        assert statuses == [200, 200]
        assert admin_client.post(acknowledge_path).status_code == 200
        assert public_client.get(urlparse(short_link).path, follow_redirects=False).status_code == 302
        reopened_after_ack = public_client.post("/api/arrival/status", json={"inviteToken": invite})
        assert reopened_after_ack.status_code == 200
        assert reopened_after_ack.json()["session"]["acknowledgedAt"] is not None
        thread_item = next(item for item in admin_client.get("/api/threads").json() if item["id"] == thread_id)
        assert thread_item["pendingArrivalSessionId"] is None
        assert thread_item["lastArrivalSessionId"] == session_id
        db = SessionLocal()
        try:
            assert db.query(ThreadEvent).filter(
                ThreadEvent.thread_id == thread_id,
                ThreadEvent.type == "customer-arrival-acknowledged",
            ).count() == 1
            booking = db.query(CalendarEvent).filter(CalendarEvent.id == booking_id).one()
            assert booking.sms_account_key == "primary"
            assert booking.thread_id == thread_id
        finally:
            db.close()
    finally:
        _cleanup(booking_id)


def test_reissuing_invite_revokes_previous_link(admin_and_public_clients):
    admin_client, public_client = admin_and_public_clients
    booking_id = "arrival-reissue-test"
    _cleanup(booking_id)
    try:
        first = admin_client.post(
            f"/api/arrival/admin/bookings/{booking_id}/invite", json=_booking_payload()
        ).json()
        second = admin_client.post(
            f"/api/arrival/admin/bookings/{booking_id}/invite",
            json=_booking_payload(thread_id=first["session"]["threadId"]),
        ).json()
        first_token = urlparse(first["link"]).path.rsplit("/", 1)[1]
        second_token = urlparse(second["link"]).path.rsplit("/", 1)[1]

        assert public_client.post("/api/arrival/status", json={"inviteToken": first_token}).status_code == 410
        assert public_client.post("/api/arrival/activate", json={"inviteToken": first_token}).status_code == 410
        assert public_client.post("/api/arrival/activate", json={"inviteToken": second_token}).status_code == 200
    finally:
        _cleanup(booking_id)


def test_distinct_customer_threads_on_primary_line_never_cross_acknowledgement(admin_and_public_clients):
    admin_client, public_client = admin_and_public_clients
    booking_id = "arrival-thread-isolation-test"
    _cleanup(booking_id)
    db = SessionLocal()
    now = datetime.utcnow()
    try:
        t1 = Thread(
            id="arrival-thread-one", customer_phone=TEST_PHONE, sms_account_key="primary",
            state="resolved", priority="medium", sla_due_at=now + timedelta(hours=3),
            unread_count=0, created_at=now, updated_at=now,
        )
        t2 = Thread(
            id="arrival-thread-two", customer_phone=OTHER_PHONE, sms_account_key="primary",
            state="resolved", priority="medium", sla_due_at=now + timedelta(hours=3),
            unread_count=0, created_at=now, updated_at=now,
        )
        db.add_all([t1, t2])
        db.commit()
    finally:
        db.close()

    try:
        invite_response = admin_client.post(
            f"/api/arrival/admin/bookings/{booking_id}/invite",
            json=_booking_payload(OTHER_PHONE, "arrival-thread-two"),
        )
        assert invite_response.status_code == 200
        invite = urlparse(invite_response.json()["link"]).path.rsplit("/", 1)[1]
        activation = public_client.post("/api/arrival/activate", json={"inviteToken": invite}).json()
        session_id = activation["session"]["id"]
        assert "threadId" not in activation["session"]

        assert admin_client.post(
            f"/api/threads/arrival-thread-one/arrivals/{session_id}/acknowledge"
        ).status_code == 404

        db = SessionLocal()
        try:
            assert db.query(ThreadEvent).filter(
                ThreadEvent.thread_id == "arrival-thread-one",
                ThreadEvent.type == "customer-arrived",
            ).count() == 0
            assert db.query(ThreadEvent).filter(
                ThreadEvent.thread_id == "arrival-thread-two",
                ThreadEvent.type == "customer-arrived",
            ).count() == 1
            assert db.query(ArrivalSession).filter(ArrivalSession.id == session_id).one().acknowledged_at is None
        finally:
            db.close()

        assert admin_client.post(
            f"/api/threads/arrival-thread-two/arrivals/{session_id}/acknowledge"
        ).status_code == 200
    finally:
        _cleanup(booking_id)


def test_reopened_legacy_active_link_is_safely_bound_and_preserves_original_token_after_wake_mint(admin_and_public_clients):
    admin_client, public_client = admin_and_public_clients
    booking_id = "arrival-legacy-active-test"
    invite = "LegacyArrival1234"
    _cleanup(booking_id)
    now_utc = datetime.utcnow()
    now_hobart = main.to_hobart_naive(datetime.now(main.ZoneInfo("Australia/Hobart")))
    db = SessionLocal()
    try:
        db.add(Thread(
            id="arrival-legacy-thread", customer_phone=TEST_PHONE, sms_account_key="primary",
            state="resolved", priority="medium", sla_due_at=now_utc + timedelta(hours=3),
            unread_count=0, created_at=now_utc, updated_at=now_utc,
        ))
        db.add(CalendarEvent(
            id=booking_id, summary="Legacy arrival", customer_phone=TEST_PHONE,
            start_time=now_hobart, end_time=now_hobart + timedelta(hours=1), status="scheduled", notes="",
        ))
        db.add(ArrivalSession(
            id="arrival-legacy-session", booking_id=booking_id,
            invite_token_hash=main._hash_arrival_token(invite), status="active",
            expires_at=now_utc + timedelta(hours=2), activated_at=now_utc - timedelta(minutes=2),
            created_at=now_utc - timedelta(minutes=5), last_activity_at=now_utc - timedelta(minutes=2),
        ))
        db.commit()
    finally:
        db.close()

    try:
        response = public_client.post("/api/arrival/status", json={"inviteToken": invite})
        assert response.status_code == 200
        body = response.json()
        assert body["active"] is True
        assert "threadId" not in body["session"]
        assert "customerPhone" not in body["booking"]
        assert body["session"]["arrivalEventId"]
        assert body["session"]["nextAlertAt"]

        admin_detail = admin_client.get("/api/arrival/admin/sessions/arrival-legacy-session").json()
        assert admin_detail["threadId"] == "arrival-legacy-thread"
        assert admin_detail["smsAccountKey"] == "primary"

        # Minting a link_nonce for a wake-up SMS preserves the legacy invite hash in client_token_hash
        db = SessionLocal()
        try:
            sess = db.query(ArrivalSession).filter(ArrivalSession.id == "arrival-legacy-session").one()
            minted_token = main.ensure_arrival_invite_token(db, sess)
            db.commit()
            assert 16 <= len(minted_token) <= 17
        finally:
            db.close()

        # Both original legacy link AND newly minted wake link remain valid!
        assert public_client.post("/api/arrival/status", json={"inviteToken": invite}).status_code == 200
        assert public_client.post("/api/arrival/status", json={"inviteToken": minted_token}).status_code == 200
    finally:
        _cleanup(booking_id)
