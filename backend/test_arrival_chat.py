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


def test_inbound_sms_mirrors_only_active_non_expired_sessions():
    from backend.services.arrival_service import handle_inbound_sms_arrival_tunnel

    booking_id = "arrival-mirror-gate-test"
    _cleanup(booking_id)
    now_utc = datetime.utcnow()
    now_hobart = main.to_hobart_naive(datetime.now(main.ZoneInfo("Australia/Hobart")))
    db = SessionLocal()
    try:
        thread = Thread(
            id="arrival-mirror-thread",
            customer_phone=TEST_PHONE,
            sms_account_key="primary",
            state="auto-reply",
            priority="medium",
            sla_due_at=now_utc + timedelta(hours=3),
            unread_count=1,
            created_at=now_utc,
            updated_at=now_utc,
        )
        booking = CalendarEvent(
            id=booking_id,
            summary="Mirror Gate Test",
            customer_phone=TEST_PHONE,
            sms_account_key="primary",
            thread_id=thread.id,
            start_time=now_hobart + timedelta(minutes=5),
            end_time=now_hobart + timedelta(hours=1, minutes=5),
            status="scheduled",
            notes="",
        )
        sess = ArrivalSession(
            id="arrival-mirror-session",
            booking_id=booking_id,
            thread_id=thread.id,
            sms_account_key="primary",
            invite_token_hash=main._hash_arrival_token("MirrorToken123456"),
            status="invited",
            expires_at=now_utc + timedelta(hours=3),
            created_at=now_utc,
            last_activity_at=now_utc,
        )
        db.add(thread)
        db.flush()
        db.add_all([booking, sess])
        db.commit()

        # 1. Invited session: non-clear-phrase SMS must NOT mirror into ArrivalChatMessage
        res_invited = handle_inbound_sms_arrival_tunnel(db, thread, "msg-inv-1", "On my way", now_utc)
        db.commit()
        assert res_invited["mirrored_session_id"] is None
        assert db.query(ArrivalChatMessage).filter(ArrivalChatMessage.session_id == sess.id).count() == 0

        # 2. Active non-expired session: non-clear-phrase SMS DOES mirror
        sess.status = "active"
        sess.activated_at = now_utc
        db.commit()
        res_active = handle_inbound_sms_arrival_tunnel(db, thread, "msg-act-1", "Parked near the side door", now_utc)
        db.commit()
        assert res_active["mirrored_session_id"] == sess.id
        client_msgs = db.query(ArrivalChatMessage).filter(
            ArrivalChatMessage.session_id == sess.id,
            ArrivalChatMessage.sender == "client",
        ).all()
        assert len(client_msgs) == 1
        assert client_msgs[0].text == "Parked near the side door"

        # 3. Closed session: non-clear-phrase SMS must NOT mirror
        sess.status = "closed"
        sess.closed_at = now_utc
        db.commit()
        res_closed = handle_inbound_sms_arrival_tunnel(db, thread, "msg-cls-1", "Still here", now_utc)
        db.commit()
        assert res_closed["mirrored_session_id"] is None
        assert db.query(ArrivalChatMessage).filter(
            ArrivalChatMessage.session_id == sess.id,
            ArrivalChatMessage.sender == "client",
        ).count() == 1
    finally:
        db.close()
        _cleanup(booking_id)


def test_checkin_caps_expires_at_to_one_hour_for_web_and_sms():
    from backend.services.arrival_service import handle_inbound_sms_arrival_tunnel

    booking_id = "arrival-1h-cap-sms-test"
    _cleanup(booking_id)
    now_utc = datetime.utcnow()
    now_hobart = main.to_hobart_naive(datetime.now(main.ZoneInfo("Australia/Hobart")))
    db = SessionLocal()
    try:
        thread = Thread(
            id="arrival-1h-cap-thread",
            customer_phone=TEST_PHONE,
            sms_account_key="primary",
            state="auto-reply",
            priority="medium",
            sla_due_at=now_utc + timedelta(hours=6),
            unread_count=1,
            created_at=now_utc,
            updated_at=now_utc,
        )
        booking = CalendarEvent(
            id=booking_id,
            summary="1h Cap SMS Test",
            customer_phone=TEST_PHONE,
            sms_account_key="primary",
            thread_id=thread.id,
            start_time=now_hobart,
            end_time=now_hobart + timedelta(hours=2),
            status="scheduled",
            notes="",
        )
        sess = ArrivalSession(
            id="arrival-1h-cap-session",
            booking_id=booking_id,
            thread_id=thread.id,
            sms_account_key="primary",
            invite_token_hash=main._hash_arrival_token("OneHourCapToken1"),
            status="invited",
            expires_at=now_utc + timedelta(hours=8),
            created_at=now_utc,
            last_activity_at=now_utc,
        )
        db.add(thread)
        db.flush()
        db.add_all([booking, sess])
        db.commit()

        res = handle_inbound_sms_arrival_tunnel(db, thread, "msg-1h-1", "I'm here", now_utc)
        db.commit()
        assert res["customer_arrived"] is True
        db.refresh(sess)
        assert sess.status == "active"
        assert sess.activated_at == now_utc
        assert sess.expires_at <= now_utc + timedelta(hours=1)
    finally:
        db.close()
        _cleanup(booking_id)


def test_checkin_and_room_details_slot_3_clamps_expiry_without_extending(admin_and_public_clients, monkeypatch):
    admin_client, public_client = admin_and_public_clients
    booking_id = "arrival-room-ready-clamp-test"
    _cleanup(booking_id)
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_sms",
        lambda *_a, **_kw: {"status": "success", "provider": "android_gateway"},
    )
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_mms",
        lambda *_a, **_kw: {"status": "success", "provider": "android_gateway"},
    )
    try:
        invite_res = admin_client.post(
            f"/api/arrival/admin/bookings/{booking_id}/invite",
            json=_booking_payload(),
        )
        assert invite_res.status_code == 200
        invite = urlparse(invite_res.json()["link"]).path.rsplit("/", 1)[1]

        act_res = public_client.post("/api/arrival/activate", json={"inviteToken": invite})
        assert act_res.status_code == 200
        sess_data = act_res.json()["session"]
        sess_id = sess_data["id"]

        db = SessionLocal()
        try:
            sess = db.query(ArrivalSession).filter(ArrivalSession.id == sess_id).one()
            assert sess.activated_at is not None
            assert sess.expires_at <= sess.activated_at + timedelta(hours=1)
            assert sess.room_details_sent_at is None
        finally:
            db.close()

        # First tap of quickReplySlot == 3 ("I'm ready") sets room_details_sent_at and clamps expires_at <= now + 15m
        r1 = admin_client.post(
            f"/api/arrival/admin/sessions/{sess_id}/messages",
            json={"text": "Room 4 is ready!", "quickReplySlot": 3},
        )
        assert r1.status_code == 200

        detail = admin_client.get(f"/api/arrival/admin/sessions/{sess_id}").json()
        assert detail["roomDetailsSentAt"] is not None

        db = SessionLocal()
        try:
            sess = db.query(ArrivalSession).filter(ArrivalSession.id == sess_id).one()
            assert sess.room_details_sent_at is not None
            assert sess.expires_at <= sess.room_details_sent_at + timedelta(minutes=15)
            # Simulate 5 minutes passing; a second tap must NOT overwrite room_details_sent_at or extend expires_at
            earlier_sent = sess.room_details_sent_at - timedelta(minutes=5)
            earlier_exp = sess.expires_at - timedelta(minutes=5)
            sess.room_details_sent_at = earlier_sent
            sess.expires_at = earlier_exp
            db.commit()
        finally:
            db.close()

        r2 = admin_client.post(
            f"/api/arrival/admin/sessions/{sess_id}/messages",
            json={"text": "Room 4 is ready!", "quickReplySlot": 3},
        )
        assert r2.status_code == 200

        db = SessionLocal()
        try:
            sess = db.query(ArrivalSession).filter(ArrivalSession.id == sess_id).one()
            assert sess.room_details_sent_at == earlier_sent
            assert sess.expires_at == earlier_exp
        finally:
            db.close()
    finally:
        _cleanup(booking_id)


def test_expire_arrival_sessions_if_due_prevents_zombie_session_recreation():
    from backend.services.arrival_service import (
        expire_arrival_sessions_if_due,
        handle_inbound_sms_arrival_tunnel,
    )

    booking_id = "arrival-zombie-prevent-test"
    _cleanup(booking_id)
    now_utc = datetime.utcnow()
    now_hobart = main.to_hobart_naive(datetime.now(main.ZoneInfo("Australia/Hobart")))
    db = SessionLocal()
    try:
        thread = Thread(
            id="arrival-zombie-thread",
            customer_phone=TEST_PHONE,
            sms_account_key="primary",
            state="auto-reply",
            priority="medium",
            sla_due_at=now_utc + timedelta(hours=3),
            unread_count=1,
            created_at=now_utc,
            updated_at=now_utc,
        )
        booking = CalendarEvent(
            id=booking_id,
            summary="Zombie Prevent Test",
            customer_phone=TEST_PHONE,
            sms_account_key="primary",
            thread_id=thread.id,
            start_time=now_hobart,
            end_time=now_hobart + timedelta(hours=1),
            status="scheduled",
            notes="",
        )
        sess = ArrivalSession(
            id="arrival-zombie-session",
            booking_id=booking_id,
            thread_id=thread.id,
            sms_account_key="primary",
            invite_token_hash=main._hash_arrival_token("ZombieToken12345"),
            status="active",
            activated_at=now_utc - timedelta(minutes=20),
            expires_at=now_utc - timedelta(seconds=5),
            next_alert_at=now_utc + timedelta(seconds=30),
            created_at=now_utc - timedelta(minutes=25),
            last_activity_at=now_utc - timedelta(minutes=20),
        )
        db.add(thread)
        db.flush()
        db.add_all([booking, sess])
        db.commit()

        expired_ids = expire_arrival_sessions_if_due(db, now_utc)
        assert sess.id in expired_ids
        db.refresh(sess)
        assert sess.status == "expired"
        assert sess.next_alert_at is None

        # Subsequent inbound SMS (both clear phrase and non-clear phrase) must NOT re-create or re-activate
        res_clear = handle_inbound_sms_arrival_tunnel(db, thread, "msg-zmb-1", "I'm here", now_utc)
        res_text = handle_inbound_sms_arrival_tunnel(db, thread, "msg-zmb-2", "Hello?", now_utc)
        db.commit()
        assert res_clear["activated_session_id"] is None
        assert res_clear["mirrored_session_id"] is None
        assert res_text["mirrored_session_id"] is None
        assert db.query(ArrivalSession).filter(ArrivalSession.booking_id == booking_id).count() == 1
        assert db.query(ArrivalSession).filter(ArrivalSession.booking_id == booking_id).one().status == "expired"
    finally:
        db.close()
        _cleanup(booking_id)


def test_acknowledge_sends_sit_tight_sms_sets_2m_followup_and_is_fail_closed_and_idempotent(
    admin_and_public_clients, monkeypatch
):
    admin_client, public_client = admin_and_public_clients
    booking_id = "arrival-ack-sit-tight-test"
    _cleanup(booking_id)
    try:
        invite_res = admin_client.post(
            f"/api/arrival/admin/bookings/{booking_id}/invite",
            json=_booking_payload(),
        )
        assert invite_res.status_code == 200
        invite = urlparse(invite_res.json()["link"]).path.rsplit("/", 1)[1]

        act_res = public_client.post("/api/arrival/activate", json={"inviteToken": invite})
        assert act_res.status_code == 200
        sess_id = act_res.json()["session"]["id"]

        # 1. Fail-closed on SMS delivery error: no acknowledged_at, no followup_alert_at, no chat msg
        monkeypatch.setattr(
            main.mobilemessage_service,
            "send_sms",
            lambda *_a, **_kw: {"status": "error", "error": "gateway offline"},
        )
        fail_ack = admin_client.post(f"/api/arrival/admin/sessions/{sess_id}/acknowledge")
        assert fail_ack.status_code == 502

        db = SessionLocal()
        try:
            sess = db.query(ArrivalSession).filter(ArrivalSession.id == sess_id).one()
            assert sess.acknowledged_at is None
            assert sess.followup_alert_at is None
            assert sess.followup_reason is None
            assert sess.followup_alert_active is False
            ack_msgs = (
                db.query(ArrivalChatMessage)
                .filter(
                    ArrivalChatMessage.session_id == sess_id,
                    ArrivalChatMessage.text == "Sit tight be with you shortly",
                )
                .count()
            )
            assert ack_msgs == 0
        finally:
            db.close()

        # 2. Successful acknowledge sends SMS + chat message + thread Message + sets 2m followup
        sms_calls = []

        def _ok_sms(to_phone, body, **kwargs):
            sms_calls.append({"to": to_phone, "body": body, "kwargs": kwargs})
            return {"status": "success", "provider": "android_gateway"}

        monkeypatch.setattr(main.mobilemessage_service, "send_sms", _ok_sms)
        ack_res = admin_client.post(f"/api/arrival/admin/sessions/{sess_id}/acknowledge")
        assert ack_res.status_code == 200
        assert ack_res.json()["status"] == "acknowledged"
        assert len(sms_calls) == 1
        assert sms_calls[0]["body"] == "Sit tight be with you shortly"
        assert sms_calls[0]["kwargs"].get("idempotency_key") == f"arrival-ack:{sess_id}"

        db = SessionLocal()
        try:
            sess = db.query(ArrivalSession).filter(ArrivalSession.id == sess_id).one()
            assert sess.acknowledged_at is not None
            assert sess.next_alert_at is None
            assert sess.followup_reason == "no_reply_after_ack"
            assert sess.followup_alert_active is False
            assert sess.followup_alert_at is not None
            delta_sec = (sess.followup_alert_at - sess.acknowledged_at).total_seconds()
            assert 119 <= delta_sec <= 121
            first_followup_at = sess.followup_alert_at

            provider_msgs = (
                db.query(ArrivalChatMessage)
                .filter(
                    ArrivalChatMessage.session_id == sess_id,
                    ArrivalChatMessage.sender == "provider",
                    ArrivalChatMessage.text == "Sit tight be with you shortly",
                )
                .all()
            )
            assert len(provider_msgs) == 1

            mirrored = (
                db.query(Message)
                .filter(
                    Message.thread_id == sess.thread_id,
                    Message.provider_message_id == f"arrival-ack:{sess_id}",
                )
                .all()
            )
            assert len(mirrored) == 1
            assert mirrored[0].role == "agent"
            assert mirrored[0].text == "Sit tight be with you shortly"
        finally:
            db.close()

        detail = admin_client.get(f"/api/arrival/admin/sessions/{sess_id}").json()
        assert detail["followupReason"] == "no_reply_after_ack"
        assert detail["followupAlertActive"] is False
        assert detail["followupAlertAt"] is not None

        # 3. Repeat acknowledge is idempotent: no duplicate SMS and does not reset followup_alert_at
        ack_res_2 = admin_client.post(f"/api/arrival/admin/sessions/{sess_id}/acknowledge")
        assert ack_res_2.status_code == 200
        assert len(sms_calls) == 1

        # 4. If followup_alert_active is True, repeat acknowledge must NOT silence or clear
        clear_calls = []
        monkeypatch.setattr(
            "backend.routes.arrival.send_arrival_clear_notifications",
            lambda sid: clear_calls.append(sid),
        )
        db = SessionLocal()
        try:
            sess = db.query(ArrivalSession).filter(ArrivalSession.id == sess_id).one()
            assert sess.followup_alert_at == first_followup_at
            sess.followup_alert_active = True
            db.commit()
        finally:
            db.close()

        ack_res_3 = admin_client.post(f"/api/arrival/admin/sessions/{sess_id}/acknowledge")
        assert ack_res_3.status_code == 200
        assert len(sms_calls) == 1
        assert clear_calls == []
    finally:
        _cleanup(booking_id)


def test_followup_alert_worker_fires_after_2m_emits_require_message_and_repeats_60s(
    admin_and_public_clients, monkeypatch
):
    from backend.models.domain import EmployeeAppEvent
    from backend.services.arrival_service import process_due_arrival_alerts
    from backend.services.employee_service import build_employee_active_snapshot

    admin_client, public_client = admin_and_public_clients
    booking_id = "arrival-followup-worker-test"
    _cleanup(booking_id)
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_sms",
        lambda *_a, **_kw: {"status": "success", "provider": "android_gateway"},
    )
    try:
        invite_res = admin_client.post(
            f"/api/arrival/admin/bookings/{booking_id}/invite",
            json=_booking_payload(),
        )
        assert invite_res.status_code == 200
        invite = urlparse(invite_res.json()["link"]).path.rsplit("/", 1)[1]

        act_res = public_client.post("/api/arrival/activate", json={"inviteToken": invite})
        assert act_res.status_code == 200
        sess_id = act_res.json()["session"]["id"]

        ack_res = admin_client.post(f"/api/arrival/admin/sessions/{sess_id}/acknowledge")
        assert ack_res.status_code == 200

        # Simulate 2 minutes elapsing so followup_alert_at is due
        db = SessionLocal()
        try:
            sess = db.query(ArrivalSession).filter(ArrivalSession.id == sess_id).one()
            sess.followup_alert_at = datetime.utcnow() - timedelta(seconds=1)
            db.commit()
        finally:
            db.close()

        dispatched = process_due_arrival_alerts()
        assert dispatched >= 1

        db = SessionLocal()
        try:
            sess = db.query(ArrivalSession).filter(ArrivalSession.id == sess_id).one()
            assert sess.followup_alert_active is True
            assert sess.last_alert_at is not None
            assert sess.followup_alert_at is not None
            repeat_delta = (sess.followup_alert_at - sess.last_alert_at).total_seconds()
            assert 59 <= repeat_delta <= 61
            first_count = sess.alert_count

            ev = (
                db.query(EmployeeAppEvent)
                .filter(
                    EmployeeAppEvent.alert_id == f"arrival:{sess_id}",
                    EmployeeAppEvent.event_type == "customer_arrival",
                )
                .order_by(EmployeeAppEvent.id.desc())
                .first()
            )
            assert ev is not None
            ev_payload = json.loads(ev.payload_json)
            assert ev_payload["title"] == "You must message the client"
            assert ev_payload["ackEndpoint"] is None
            assert ev_payload["alertMode"] == "require_message"
            assert ev_payload["allowAck"] is False
        finally:
            db.close()

        snap = build_employee_active_snapshot()
        matching = [item for item in snap["activeArrivals"] if item["sessionId"] == sess_id]
        assert len(matching) == 1
        assert matching[0]["title"] == "You must message the client"
        assert matching[0]["ackEndpoint"] is None
        assert matching[0]["alertMode"] == "require_message"
        assert matching[0]["allowAck"] is False

        # Simulate another 60s elapsing -> worker repeats
        db = SessionLocal()
        try:
            sess = db.query(ArrivalSession).filter(ArrivalSession.id == sess_id).one()
            sess.followup_alert_at = datetime.utcnow() - timedelta(seconds=1)
            db.commit()
        finally:
            db.close()

        dispatched_2 = process_due_arrival_alerts()
        assert dispatched_2 >= 1
        db = SessionLocal()
        try:
            sess = db.query(ArrivalSession).filter(ArrivalSession.id == sess_id).one()
            assert sess.alert_count == first_count + 1
            assert sess.followup_alert_active is True
        finally:
            db.close()
    finally:
        _cleanup(booking_id)


def test_send_message_quick_reply_slot_0_schedules_6m_followup_and_other_replies_clear(
    admin_and_public_clients, monkeypatch
):
    from backend.models.domain import EmployeeAppEvent

    admin_client, public_client = admin_and_public_clients
    booking_id = "arrival-slot0-6m-test"
    _cleanup(booking_id)
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_sms",
        lambda *_a, **_kw: {"status": "success", "provider": "android_gateway"},
    )
    try:
        invite_res = admin_client.post(
            f"/api/arrival/admin/bookings/{booking_id}/invite",
            json=_booking_payload(),
        )
        assert invite_res.status_code == 200
        invite = urlparse(invite_res.json()["link"]).path.rsplit("/", 1)[1]

        act_res = public_client.post("/api/arrival/activate", json={"inviteToken": invite})
        assert act_res.status_code == 200
        sess_id = act_res.json()["session"]["id"]

        assert admin_client.post(f"/api/arrival/admin/sessions/{sess_id}/acknowledge").status_code == 200

        db = SessionLocal()
        try:
            sess = db.query(ArrivalSession).filter(ArrivalSession.id == sess_id).one()
            sess.followup_alert_active = True
            db.commit()
        finally:
            db.close()

        # quickReplySlot == 0 ("5min") silences active alarm and sets followup_alert_at = now + 6m
        r_slot0 = admin_client.post(
            f"/api/arrival/admin/sessions/{sess_id}/messages",
            json={"text": "Be right out in 5 minutes", "quickReplySlot": 0},
        )
        assert r_slot0.status_code == 200

        db = SessionLocal()
        try:
            sess = db.query(ArrivalSession).filter(ArrivalSession.id == sess_id).one()
            assert sess.followup_alert_active is False
            assert sess.followup_reason == "five_min_followup"
            assert sess.followup_alert_at is not None
            delta_sec = (sess.followup_alert_at - sess.last_activity_at).total_seconds()
            assert 359 <= delta_sec <= 361

            silence_ev = (
                db.query(EmployeeAppEvent)
                .filter(
                    EmployeeAppEvent.alert_id == f"arrival:{sess_id}",
                    EmployeeAppEvent.event_type == "alert_silenced",
                )
                .order_by(EmployeeAppEvent.id.desc())
                .first()
            )
            assert silence_ev is not None

            # Re-activate followup alarm, then clear via manual message
            sess.followup_alert_active = True
            db.commit()
        finally:
            db.close()

        r_manual = admin_client.post(
            f"/api/arrival/admin/sessions/{sess_id}/messages",
            json={"text": "Come on up to room 1"},
        )
        assert r_manual.status_code == 200

        db = SessionLocal()
        try:
            sess = db.query(ArrivalSession).filter(ArrivalSession.id == sess_id).one()
            assert sess.followup_alert_active is False
            assert sess.followup_alert_at is None
            assert sess.followup_reason is None
        finally:
            db.close()
    finally:
        _cleanup(booking_id)


def test_direct_reply_to_unacknowledged_arrival_marks_acknowledged_without_sit_tight_sms(
    admin_and_public_clients, monkeypatch
):
    admin_client, public_client = admin_and_public_clients
    booking_id = "arrival-direct-reply-ack-test"
    _cleanup(booking_id)
    sms_calls = []

    def _ok_sms(to_phone, body, **kwargs):
        sms_calls.append({"to": to_phone, "body": body, "kwargs": kwargs})
        return {"status": "success", "provider": "android_gateway"}

    monkeypatch.setattr(main.mobilemessage_service, "send_sms", _ok_sms)
    try:
        invite_res = admin_client.post(
            f"/api/arrival/admin/bookings/{booking_id}/invite",
            json=_booking_payload(),
        )
        assert invite_res.status_code == 200
        invite = urlparse(invite_res.json()["link"]).path.rsplit("/", 1)[1]

        act_res = public_client.post("/api/arrival/activate", json={"inviteToken": invite})
        assert act_res.status_code == 200
        sess_id = act_res.json()["session"]["id"]

        r_msg = admin_client.post(
            f"/api/arrival/admin/sessions/{sess_id}/messages",
            json={"text": "Head straight to room 2"},
        )
        assert r_msg.status_code == 200
        assert len(sms_calls) == 1
        assert sms_calls[0]["body"] == "Head straight to room 2"

        db = SessionLocal()
        try:
            sess = db.query(ArrivalSession).filter(ArrivalSession.id == sess_id).one()
            assert sess.acknowledged_at is not None
            assert sess.next_alert_at is None
            assert sess.followup_alert_at is None
            assert sess.followup_alert_active is False
            ack_ev = (
                db.query(ThreadEvent)
                .filter(
                    ThreadEvent.thread_id == sess.thread_id,
                    ThreadEvent.type == "customer-arrival-acknowledged",
                )
                .all()
            )
            assert len(ack_ev) == 1
        finally:
            db.close()
    finally:
        _cleanup(booking_id)
