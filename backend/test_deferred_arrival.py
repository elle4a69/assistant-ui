import json
import uuid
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
    UserAppEvent,
    app,
)
from backend.services import arrival_service, user_service

CLIENT_A_PHONE = "+61400000101"
CLIENT_B_PHONE = "+61400000102"


@pytest.fixture
def clients(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "AUTH_USERNAME", "admin")
    monkeypatch.setattr(main, "AUTH_PASSWORD", "test-admin-secret-pw")
    cfg_path = str(tmp_path / "user_app_config.json")
    monkeypatch.setattr(main, "USER_APP_CONFIG_PATH", cfg_path)
    monkeypatch.setattr(user_service, "USER_APP_CONFIG_PATH", cfg_path)

    admin_client = TestClient(app)
    res = admin_client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "test-admin-secret-pw"},
    )
    assert res.status_code == 200

    cfg_res = admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "staff",
            "userPassword": "staff-password-999",
            "arrivalWelcomeMessage": "Generic welcome message that must be suppressed when busy.",
        },
    )
    assert cfg_res.status_code == 200

    public_client = TestClient(app)
    return admin_client, public_client


def _mock_sms(monkeypatch):
    from backend.core import clients as core_clients

    sent_sms: list[dict] = []

    def fake_send_sms(to, message, *, idempotency_key=None, account_key="primary", **kwargs):
        sent_sms.append({
            "to": to,
            "message": message,
            "idempotency_key": idempotency_key,
            "account_key": account_key,
        })
        return {"status": "sent", "message_id": f"msg-{len(sent_sms)}"}

    monkeypatch.setattr(core_clients.mobilemessage_service, "send_sms", fake_send_sms)
    monkeypatch.setattr(arrival_service.mobilemessage_service, "send_sms", fake_send_sms)
    monkeypatch.setattr(
        core_clients.mobilemessage_service,
        "delivery_error",
        lambda *a, **kw: None,
    )
    monkeypatch.setattr(
        arrival_service.mobilemessage_service,
        "delivery_error",
        lambda *a, **kw: None,
    )
    return sent_sms


def _cleanup(*booking_ids: str):
    db = SessionLocal()
    try:
        session_ids = [
            row.id
            for row in db.query(ArrivalSession).filter(ArrivalSession.booking_id.in_(booking_ids)).all()
        ] if booking_ids else []
        if session_ids:
            alert_ids = (
                [f"arrival:{sid}" for sid in session_ids]
                + [f"arrival_deferred:{sid}" for sid in session_ids]
                + [f"booking_end:{sid}" for sid in session_ids]
            )
            db.query(UserAppEvent).filter(UserAppEvent.alert_id.in_(alert_ids)).delete(
                synchronize_session=False
            )
            db.query(ArrivalChatMessage).filter(ArrivalChatMessage.session_id.in_(session_ids)).delete(
                synchronize_session=False
            )
            db.query(ArrivalSession).filter(ArrivalSession.id.in_(session_ids)).delete(
                synchronize_session=False
            )
        if booking_ids:
            db.query(CalendarEvent).filter(CalendarEvent.id.in_(booking_ids)).delete(
                synchronize_session=False
            )

        thread_ids = [
            row.id
            for row in db.query(Thread).filter(Thread.customer_phone.in_([CLIENT_A_PHONE, CLIENT_B_PHONE])).all()
        ]
        if thread_ids:
            db.query(Message).filter(Message.thread_id.in_(thread_ids)).delete(synchronize_session=False)
            db.query(ThreadEvent).filter(ThreadEvent.thread_id.in_(thread_ids)).delete(synchronize_session=False)
            db.query(Thread).filter(Thread.id.in_(thread_ids)).delete(synchronize_session=False)
        db.commit()
    finally:
        db.close()


def _create_booking_and_invite(
    admin_client: TestClient,
    booking_id: str,
    *,
    phone: str,
    summary: str,
    duration_minutes: int = 60,
    start_offset_minutes: int = 5,
):
    start_utc = datetime.utcnow() + timedelta(minutes=start_offset_minutes)
    end_utc = start_utc + timedelta(minutes=duration_minutes)

    inv_res = admin_client.post(
        f"/api/arrival/admin/bookings/{booking_id}/invite",
        json={
            "smsAccountKey": "primary",
            "summary": summary,
            "customerPhone": phone,
            "startTime": start_utc.isoformat() + "Z",
            "endTime": end_utc.isoformat() + "Z",
        },
    )
    assert inv_res.status_code == 200, inv_res.text
    inv_data = inv_res.json()
    token = urlparse(inv_data["link"]).path.rstrip("/").split("/")[-1]
    return inv_data["session"]["id"], token


def _put_client_a_in_room(
    admin_client: TestClient,
    public_client: TestClient,
    booking_a_id: str,
    *,
    duration_minutes: int = 60,
    elapsed_minutes: int = 20,
    mark_expired: bool = True,
):
    session_a_id, token_a = _create_booking_and_invite(
        admin_client,
        booking_a_id,
        phone=CLIENT_A_PHONE,
        summary="Alice 0400 000 101 - GFE 60 (Tori)",
        duration_minutes=duration_minutes,
        start_offset_minutes=5,
    )
    act_res = public_client.post("/api/arrival/activate", json={"inviteToken": token_a})
    assert act_res.status_code == 200, act_res.text

    room_res = admin_client.post(
        f"/api/arrival/admin/sessions/{session_a_id}/messages",
        json={"text": "Room 402, come on up!", "quickReplySlot": 3},
    )
    assert room_res.status_code == 200, room_res.text

    now = datetime.utcnow()
    room_sent_at = now - timedelta(minutes=elapsed_minutes)
    expected_room_end = room_sent_at + timedelta(minutes=duration_minutes)

    db = SessionLocal()
    try:
        sess_a = db.query(ArrivalSession).filter(ArrivalSession.id == session_a_id).one()
        sess_a.room_details_sent_at = room_sent_at
        sess_a.voice_guard_until = expected_room_end
        if mark_expired:
            # Simulate quickReplySlot==3 15-minute chat cap having already expired at minute 20 of a 60m booking
            sess_a.expires_at = room_sent_at + timedelta(minutes=15)
            sess_a.status = "expired"
        db.commit()
    finally:
        db.close()

    return session_a_id, expected_room_end


def test_web_checkin_defers_while_client_a_in_room_even_when_expired(clients, monkeypatch):
    admin_client, public_client = clients
    sent_sms = _mock_sms(monkeypatch)
    ntfy_calls: list[dict] = []
    monkeypatch.setattr(
        main,
        "send_notification",
        lambda **kw: ntfy_calls.append(kw),
        raising=False,
    )

    booking_a_id = "test-deferred-web-a"
    booking_b_id = "test-deferred-web-b"
    _cleanup(booking_a_id, booking_b_id)
    try:
        _, expected_room_end = _put_client_a_in_room(
            admin_client,
            public_client,
            booking_a_id,
            duration_minutes=60,
            elapsed_minutes=20,
            mark_expired=True,
        )
        sent_sms.clear()
        ntfy_calls.clear()

        session_b_id, token_b = _create_booking_and_invite(
            admin_client,
            booking_b_id,
            phone=CLIENT_B_PHONE,
            summary="Bob 0400 000 102 - GFE 60 (Tori)",
            duration_minutes=60,
            start_offset_minutes=10,
        )

        act_b = public_client.post("/api/arrival/activate", json={"inviteToken": token_b})
        assert act_b.status_code == 200, act_b.text
        body = act_b.json()
        assert body["alreadyActivated"] is False
        assert body["session"]["deferredLoudAlertAt"] == expected_room_end.isoformat() + "Z"

        db = SessionLocal()
        try:
            sess_b = db.query(ArrivalSession).filter(ArrivalSession.id == session_b_id).one()
            assert sess_b.deferred_loud_alert_at == expected_room_end
            assert sess_b.next_alert_at is None
            assert sess_b.alert_count == 1
            assert sess_b.expires_at >= expected_room_end + timedelta(minutes=30)
            assert sess_b.deferred_wait_msg_due_at is not None
            delay_secs = (sess_b.deferred_wait_msg_due_at - sess_b.activated_at).total_seconds()
            assert 59.0 <= delay_secs <= 91.0
            assert sess_b.deferred_ai_reply_due_at is None

            # No immediate busy-wait chat message or SMS on activation
            chat_msgs = (
                db.query(ArrivalChatMessage)
                .filter(ArrivalChatMessage.session_id == session_b_id, ArrivalChatMessage.sender == "provider")
                .all()
            )
            assert len(chat_msgs) == 0

            busy_sms = [m for m in sent_sms if m["idempotency_key"] == f"arrival-busy-wait:{session_b_id}"]
            assert len(busy_sms) == 0

            # Quiet burst SSE emitted, NOT loud continuous alarm
            deferred_events = (
                db.query(UserAppEvent)
                .filter(UserAppEvent.alert_id == f"arrival_deferred:{session_b_id}")
                .all()
            )
            assert len(deferred_events) == 1
            ev_payload = json.loads(deferred_events[0].payload_json)
            assert ev_payload["category"] == "customer_arrival_deferred"
            assert ev_payload["behavior"] == "burst"
            assert ev_payload["burstCount"] == 1
            assert ev_payload["forceMaxAlarmVolume"] is False
            assert ev_payload["title"] == "Next Client Arrived (Waiting)"
            assert "40" in " ".join(ev_payload["bodyLines"])

            loud_events = (
                db.query(UserAppEvent)
                .filter(UserAppEvent.alert_id == f"arrival:{session_b_id}")
                .all()
            )
            assert len(loud_events) == 0

            # ntfy priority lowered to 3
            deferred_ntfy = [n for n in ntfy_calls if n.get("notification_type") == "customer_arrival_deferred"]
            assert len(deferred_ntfy) == 1
            assert deferred_ntfy[0]["priority"] == 3
        finally:
            db.close()

        # Worker tick before 60-90s due time must NOT dispatch wait SMS or prematurely promote loud alarm
        dispatched = arrival_service.process_due_arrival_alerts()
        assert dispatched == 0

        # Once deferred_wait_msg_due_at is due, worker dispatches the busy-wait message + SMS
        db = SessionLocal()
        try:
            sess_b = db.query(ArrivalSession).filter(ArrivalSession.id == session_b_id).one()
            sess_b.deferred_wait_msg_due_at = datetime.utcnow() - timedelta(seconds=2)
            db.commit()
        finally:
            db.close()

        dispatched = arrival_service.process_due_arrival_alerts()
        assert dispatched == 1

        db = SessionLocal()
        try:
            sess_b = db.query(ArrivalSession).filter(ArrivalSession.id == session_b_id).one()
            assert sess_b.deferred_loud_alert_at == expected_room_end
            assert sess_b.deferred_wait_msg_due_at is None
            assert sess_b.next_alert_at is None

            chat_msgs = (
                db.query(ArrivalChatMessage)
                .filter(ArrivalChatMessage.session_id == session_b_id, ArrivalChatMessage.sender == "provider")
                .all()
            )
            assert len(chat_msgs) == 1
            assert "40 minutes" in chat_msgs[0].text
            assert "Generic welcome message" not in chat_msgs[0].text

            busy_sms = [m for m in sent_sms if m["idempotency_key"] == f"arrival-busy-wait:{session_b_id}"]
            assert len(busy_sms) == 1
            assert busy_sms[0]["to"] == CLIENT_B_PHONE
            assert "40 minutes" in busy_sms[0]["message"]

            thread_msgs = (
                db.query(Message)
                .filter(
                    Message.thread_id == sess_b.thread_id,
                    Message.provider_message_id == f"arrival-busy-wait:{session_b_id}",
                )
                .all()
            )
            assert len(thread_msgs) == 1
            assert thread_msgs[0].role == "agent"

            loud_events = (
                db.query(UserAppEvent)
                .filter(UserAppEvent.alert_id == f"arrival:{session_b_id}")
                .all()
            )
            assert len(loud_events) == 0
        finally:
            db.close()

        # SSE reconnect snapshot must not include deferred session as loud alarm
        snapshot = user_service.build_user_active_snapshot()
        loud_alert_ids = [item.get("alertId") for item in snapshot.get("activeArrivals", [])]
        assert f"arrival:{session_b_id}" not in loud_alert_ids
    finally:
        _cleanup(booking_a_id, booking_b_id)


def test_worker_promotes_deferred_arrival_when_due_with_waiting_minutes(clients, monkeypatch):
    admin_client, public_client = clients
    _mock_sms(monkeypatch)
    ntfy_calls: list[dict] = []
    monkeypatch.setattr(
        main,
        "send_notification",
        lambda **kw: ntfy_calls.append(kw),
        raising=False,
    )

    booking_a_id = "test-deferred-promote-a"
    booking_b_id = "test-deferred-promote-b"
    _cleanup(booking_a_id, booking_b_id)
    try:
        _put_client_a_in_room(
            admin_client,
            public_client,
            booking_a_id,
            duration_minutes=60,
            elapsed_minutes=45,
            mark_expired=True,
        )
        session_b_id, token_b = _create_booking_and_invite(
            admin_client,
            booking_b_id,
            phone=CLIENT_B_PHONE,
            summary="Charlie - GFE 60 (Tori)",
            duration_minutes=60,
            start_offset_minutes=5,
        )
        act_b = public_client.post("/api/arrival/activate", json={"inviteToken": token_b})
        assert act_b.status_code == 200
        ntfy_calls.clear()

        # Simulate 12 minutes having elapsed and room_end now in the past
        now = datetime.utcnow()
        db = SessionLocal()
        try:
            sess_b = db.query(ArrivalSession).filter(ArrivalSession.id == session_b_id).one()
            sess_b.activated_at = now - timedelta(minutes=12)
            sess_b.deferred_loud_alert_at = now - timedelta(seconds=5)
            db.commit()
        finally:
            db.close()

        dispatched = arrival_service.process_due_arrival_alerts()
        assert dispatched == 1

        db = SessionLocal()
        try:
            sess_b = db.query(ArrivalSession).filter(ArrivalSession.id == session_b_id).one()
            assert sess_b.deferred_loud_alert_at is None
            assert sess_b.next_alert_at is not None
            assert sess_b.alert_count == 2

            loud_events = (
                db.query(UserAppEvent)
                .filter(UserAppEvent.alert_id == f"arrival:{session_b_id}")
                .all()
            )
            assert len(loud_events) == 1
            ev_payload = json.loads(loud_events[0].payload_json)
            assert ev_payload["category"] == "customer_arrival"
            assert ev_payload["behavior"] == "continuous_until_ack"
            assert ev_payload["forceMaxAlarmVolume"] is True
            assert "Charlie is here — waiting 12 min" in ev_payload["title"]
            assert any("Charlie is here — waiting 12 min" in line for line in ev_payload["bodyLines"])

            loud_ntfy = [n for n in ntfy_calls if n.get("notification_type") == "customer_arrival"]
            assert len(loud_ntfy) == 1
            assert loud_ntfy[0]["priority"] == 5
            assert "Charlie is here — waiting 12 min" in loud_ntfy[0]["title"]
        finally:
            db.close()
    finally:
        _cleanup(booking_a_id, booking_b_id)


def test_early_close_of_expired_client_a_clears_voice_guard_and_promotes_client_b(clients, monkeypatch):
    admin_client, public_client = clients
    _mock_sms(monkeypatch)

    booking_a_id = "test-deferred-close-a"
    booking_b_id = "test-deferred-close-b"
    _cleanup(booking_a_id, booking_b_id)
    try:
        session_a_id, _ = _put_client_a_in_room(
            admin_client,
            public_client,
            booking_a_id,
            duration_minutes=60,
            elapsed_minutes=20,
            mark_expired=True,
        )
        session_b_id, token_b = _create_booking_and_invite(
            admin_client,
            booking_b_id,
            phone=CLIENT_B_PHONE,
            summary="Dana 0400 000 102 - GFE 60 (Tori)",
            duration_minutes=60,
            start_offset_minutes=5,
        )
        act_b = public_client.post("/api/arrival/activate", json={"inviteToken": token_b})
        assert act_b.status_code == 200

        # Close Client A early (even though Client A's chat session is already "expired")
        close_res = admin_client.post(f"/api/arrival/admin/sessions/{session_a_id}/close")
        assert close_res.status_code == 200, close_res.text
        assert close_res.json()["status"] == "closed"

        db = SessionLocal()
        try:
            sess_a = db.query(ArrivalSession).filter(ArrivalSession.id == session_a_id).one()
            assert sess_a.status == "closed"
            assert sess_a.closed_at is not None
            assert sess_a.voice_guard_until is None

            sess_b = db.query(ArrivalSession).filter(ArrivalSession.id == session_b_id).one()
            assert sess_b.deferred_loud_alert_at is None
            assert sess_b.next_alert_at is not None
            assert sess_b.alert_count == 2

            loud_events = (
                db.query(UserAppEvent)
                .filter(UserAppEvent.alert_id == f"arrival:{session_b_id}")
                .all()
            )
            assert len(loud_events) == 1
            ev_payload = json.loads(loud_events[0].payload_json)
            assert ev_payload["behavior"] == "continuous_until_ack"
            assert ev_payload["forceMaxAlarmVolume"] is True
        finally:
            db.close()
    finally:
        _cleanup(booking_a_id, booking_b_id)


def test_sms_checkin_defers_while_client_a_in_room(clients, monkeypatch):
    admin_client, public_client = clients
    sent_sms = _mock_sms(monkeypatch)

    booking_a_id = "test-deferred-sms-a"
    booking_b_id = "test-deferred-sms-b"
    _cleanup(booking_a_id, booking_b_id)
    try:
        _, expected_room_end = _put_client_a_in_room(
            admin_client,
            public_client,
            booking_a_id,
            duration_minutes=60,
            elapsed_minutes=25,
            mark_expired=True,
        )
        sent_sms.clear()

        session_b_id, _ = _create_booking_and_invite(
            admin_client,
            booking_b_id,
            phone=CLIENT_B_PHONE,
            summary="Evan 0400 000 102 - GFE 60 (Tori)",
            duration_minutes=60,
            start_offset_minutes=5,
        )

        # Client B sends "I'm here" via SMS webhook
        from backend.core import clients as core_clients
        monkeypatch.setattr(
            core_clients.mobilemessage_service,
            "matched_account_key_for_inbound_number",
            lambda _num: "primary",
        )
        webhook_res = admin_client.post(
            "/webhooks/sms",
            json={
                "from": CLIENT_B_PHONE,
                "to": "+61400000001",
                "body": "I'm here",
                "message_id": f"sms-deferred-checkin-{uuid.uuid4().hex[:8]}",
            },
        )
        assert webhook_res.status_code == 200, webhook_res.text

        db = SessionLocal()
        try:
            sess_b = db.query(ArrivalSession).filter(ArrivalSession.id == session_b_id).one()
            assert sess_b.status == "active"
            assert sess_b.deferred_loud_alert_at == expected_room_end
            assert sess_b.next_alert_at is None
            assert sess_b.deferred_wait_msg_due_at is not None
            delay_secs = (sess_b.deferred_wait_msg_due_at - sess_b.activated_at).total_seconds()
            assert 59.0 <= delay_secs <= 91.0
            assert sess_b.deferred_ai_reply_due_at is None

            # No immediate busy-wait message or SMS on initial SMS check-in
            provider_msgs = (
                db.query(ArrivalChatMessage)
                .filter(ArrivalChatMessage.session_id == session_b_id, ArrivalChatMessage.sender == "provider")
                .all()
            )
            assert len(provider_msgs) == 0
            busy_sms = [m for m in sent_sms if m["idempotency_key"] == f"arrival-busy-wait:{session_b_id}"]
            assert len(busy_sms) == 0

            # Advance due timestamp so worker dispatches delayed busy-wait message
            sess_b.deferred_wait_msg_due_at = datetime.utcnow() - timedelta(seconds=2)
            db.commit()
        finally:
            db.close()

        dispatched = arrival_service.process_due_arrival_alerts()
        assert dispatched == 1

        db = SessionLocal()
        try:
            sess_b = db.query(ArrivalSession).filter(ArrivalSession.id == session_b_id).one()
            assert sess_b.deferred_wait_msg_due_at is None

            provider_msgs = (
                db.query(ArrivalChatMessage)
                .filter(ArrivalChatMessage.session_id == session_b_id, ArrivalChatMessage.sender == "provider")
                .all()
            )
            assert len(provider_msgs) == 1
            assert "35 minutes" in provider_msgs[0].text

            busy_sms = [m for m in sent_sms if m["idempotency_key"] == f"arrival-busy-wait:{session_b_id}"]
            assert len(busy_sms) == 1
            assert busy_sms[0]["to"] == CLIENT_B_PHONE
            assert "35 minutes" in busy_sms[0]["message"]

            deferred_events = (
                db.query(UserAppEvent)
                .filter(UserAppEvent.alert_id == f"arrival_deferred:{session_b_id}")
                .all()
            )
            assert len(deferred_events) == 1
            ev_payload = json.loads(deferred_events[0].payload_json)
            assert ev_payload["behavior"] == "burst"
            assert ev_payload["forceMaxAlarmVolume"] is False

            # Follow-up SMS "I'm here" while deferred must NOT set next_alert_at
            thread_b = db.query(Thread).filter(Thread.id == sess_b.thread_id).one()
            sess_b.acknowledged_at = datetime.utcnow()
            db.commit()
            arrival_service.handle_inbound_sms_arrival_tunnel(
                db,
                thread_b,
                "sms-deferred-checkin-2",
                "I'm here",
                datetime.utcnow(),
            )
            db.commit()
            db.refresh(sess_b)
            assert sess_b.next_alert_at is None
        finally:
            db.close()
    finally:
        _cleanup(booking_a_id, booking_b_id)


def _mock_openai(monkeypatch, reply_text: str | None = None, *, error: Exception | None = None):
    calls: list[dict] = []

    class FakeResponse:
        def __init__(self, text: str):
            self.output_text = text

    class FakeResponses:
        def create(self, **kwargs):
            calls.append(kwargs)
            if error is not None:
                raise error
            return FakeResponse(reply_text if reply_text is not None else "")

    class FakeClient:
        def __init__(self):
            self.responses = FakeResponses()

    fake = FakeClient()
    monkeypatch.setattr(arrival_service, "openai_client", fake)
    monkeypatch.setattr(main, "openai_client", fake, raising=False)
    return calls


def test_debounced_waiting_ai_reply_web_and_sms_first_person_tori(clients, monkeypatch):
    admin_client, public_client = clients
    sent_sms = _mock_sms(monkeypatch)
    ai_calls = _mock_openai(
        monkeypatch,
        "I'm just wrapping up and will be free in about 35 minutes — feel free to grab a coffee nearby!",
    )

    booking_a_id = "test-deferred-ai-a"
    booking_b_id = "test-deferred-ai-b"
    _cleanup(booking_a_id, booking_b_id)
    try:
        _put_client_a_in_room(
            admin_client,
            public_client,
            booking_a_id,
            duration_minutes=60,
            elapsed_minutes=25,
            mark_expired=True,
        )
        sent_sms.clear()

        session_b_id, token_b = _create_booking_and_invite(
            admin_client,
            booking_b_id,
            phone=CLIENT_B_PHONE,
            summary="Frank 0400 000 102 - GFE 60 (Tori)",
            duration_minutes=60,
            start_offset_minutes=5,
        )
        act_b = public_client.post("/api/arrival/activate", json={"inviteToken": token_b})
        assert act_b.status_code == 200, act_b.text
        client_token = act_b.json()["clientToken"]

        # Client B sends a web arrival chat message while waiting
        before_msg = datetime.utcnow()
        msg_res = public_client.post(
            f"/api/arrival/client/{session_b_id}/messages",
            headers={"Authorization": f"Arrival {client_token}"},
            json={"text": "No rush! Is there a coffee shop nearby?"},
        )
        assert msg_res.status_code == 200, msg_res.text

        db = SessionLocal()
        try:
            sess_b = db.query(ArrivalSession).filter(ArrivalSession.id == session_b_id).one()
            assert sess_b.deferred_ai_reply_due_at is not None
            debounce_secs = (sess_b.deferred_ai_reply_due_at - before_msg).total_seconds()
            assert 28.0 <= debounce_secs <= 48.0
        finally:
            db.close()

        # Worker tick before debounce expires does not call OpenAI
        assert arrival_service.process_due_arrival_alerts() == 0
        assert len(ai_calls) == 0

        # Make AI reply due and run worker
        db = SessionLocal()
        try:
            sess_b = db.query(ArrivalSession).filter(ArrivalSession.id == session_b_id).one()
            sess_b.deferred_ai_reply_due_at = datetime.utcnow() - timedelta(seconds=2)
            db.commit()
        finally:
            db.close()

        dispatched = arrival_service.process_due_arrival_alerts()
        assert dispatched == 1
        assert len(ai_calls) == 1
        sys_prompt = ai_calls[0]["input"][0]["content"]
        assert "You are Tori" in sys_prompt
        assert "first person" in sys_prompt.lower()
        assert "NEVER refer to Tori in third person" in sys_prompt

        db = SessionLocal()
        try:
            sess_b = db.query(ArrivalSession).filter(ArrivalSession.id == session_b_id).one()
            assert sess_b.deferred_ai_reply_due_at is None
            assert sess_b.deferred_wait_msg_due_at is None

            provider_msgs = (
                db.query(ArrivalChatMessage)
                .filter(ArrivalChatMessage.session_id == session_b_id, ArrivalChatMessage.sender == "provider")
                .all()
            )
            assert len(provider_msgs) == 1
            assert "I'm just wrapping up" in provider_msgs[0].text

            ai_sms = [m for m in sent_sms if str(m["idempotency_key"]).startswith(f"arrival-ai-wait:{session_b_id}:")]
            assert len(ai_sms) == 1
            assert ai_sms[0]["to"] == CLIENT_B_PHONE
            assert "I'm just wrapping up" in ai_sms[0]["message"]

            thread_msgs = (
                db.query(Message)
                .filter(
                    Message.thread_id == sess_b.thread_id,
                    Message.role == "agent",
                    Message.provider_message_id.like(f"arrival-ai-wait:{session_b_id}:%"),
                )
                .all()
            )
            assert len(thread_msgs) == 1

            # Follow-up inbound SMS while still waiting schedules another debounced AI reply
            thread_b = db.query(Thread).filter(Thread.id == sess_b.thread_id).one()
            sms_now = datetime.utcnow()
            arrival_service.handle_inbound_sms_arrival_tunnel(
                db,
                thread_b,
                "sms-followup-wait-1",
                "Sounds good, grabbing a latte!",
                sms_now,
                is_simulation=False,
            )
            db.commit()
            db.refresh(sess_b)
            assert sess_b.deferred_ai_reply_due_at is not None
            sms_debounce = (sess_b.deferred_ai_reply_due_at - sms_now).total_seconds()
            assert 29.0 <= sms_debounce <= 46.0
        finally:
            db.close()
    finally:
        _cleanup(booking_a_id, booking_b_id)


def test_human_takeover_admin_message_and_reply_thread_cancel_deferred_replies(clients, monkeypatch):
    admin_client, public_client = clients
    sent_sms = _mock_sms(monkeypatch)
    ai_calls = _mock_openai(monkeypatch, "Should never be sent after human takeover.")

    booking_a_id = "test-deferred-human-a"
    booking_b1_id = "test-deferred-human-b1"
    booking_b2_id = "test-deferred-human-b2"
    _cleanup(booking_a_id, booking_b1_id, booking_b2_id)
    try:
        _put_client_a_in_room(
            admin_client,
            public_client,
            booking_a_id,
            duration_minutes=60,
            elapsed_minutes=20,
            mark_expired=True,
        )

        # Case 1: Human replies via send_admin_arrival_message
        session_b1_id, token_b1 = _create_booking_and_invite(
            admin_client,
            booking_b1_id,
            phone=CLIENT_B_PHONE,
            summary="Grace 0400 000 102 - GFE 60 (Tori)",
            duration_minutes=60,
            start_offset_minutes=5,
        )
        act_b1 = public_client.post("/api/arrival/activate", json={"inviteToken": token_b1})
        assert act_b1.status_code == 200
        client_token_b1 = act_b1.json()["clientToken"]
        public_client.post(
            f"/api/arrival/client/{session_b1_id}/messages",
            headers={"Authorization": f"Arrival {client_token_b1}"},
            json={"text": "Hey I'm downstairs"},
        )

        admin_msg_res = admin_client.post(
            f"/api/arrival/admin/sessions/{session_b1_id}/messages",
            json={"text": "Hey! Give me 10 mins, almost ready for you."},
        )
        assert admin_msg_res.status_code == 200, admin_msg_res.text

        db = SessionLocal()
        try:
            sess_b1 = db.query(ArrivalSession).filter(ArrivalSession.id == session_b1_id).one()
            assert sess_b1.provider_manual_reply_at is not None
            assert sess_b1.deferred_wait_msg_due_at is None
            assert sess_b1.deferred_ai_reply_due_at is None
        finally:
            db.close()

        # Subsequent client message must NOT re-arm deferred_ai_reply_due_at
        public_client.post(
            f"/api/arrival/client/{session_b1_id}/messages",
            headers={"Authorization": f"Arrival {client_token_b1}"},
            json={"text": "Thanks!"},
        )
        db = SessionLocal()
        try:
            sess_b1 = db.query(ArrivalSession).filter(ArrivalSession.id == session_b1_id).one()
            assert sess_b1.deferred_ai_reply_due_at is None
        finally:
            db.close()

        # Close session B1 so we can cleanly test Case 2 on same phone
        admin_client.post(f"/api/arrival/admin/sessions/{session_b1_id}/close")

        # Case 2: Human replies via POST /api/threads/{thread_id}/reply
        session_b2_id, token_b2 = _create_booking_and_invite(
            admin_client,
            booking_b2_id,
            phone=CLIENT_B_PHONE,
            summary="Hannah 0400 000 102 - GFE 60 (Tori)",
            duration_minutes=60,
            start_offset_minutes=5,
        )
        act_b2 = public_client.post("/api/arrival/activate", json={"inviteToken": token_b2})
        assert act_b2.status_code == 200
        client_token_b2 = act_b2.json()["clientToken"]
        public_client.post(
            f"/api/arrival/client/{session_b2_id}/messages",
            headers={"Authorization": f"Arrival {client_token_b2}"},
            json={"text": "Waiting out front"},
        )

        db = SessionLocal()
        try:
            sess_b2 = db.query(ArrivalSession).filter(ArrivalSession.id == session_b2_id).one()
            assert sess_b2.deferred_wait_msg_due_at is not None
            assert sess_b2.deferred_ai_reply_due_at is not None
            thread_b2_id = sess_b2.thread_id
        finally:
            db.close()

        sent_sms.clear()
        reply_res = admin_client.post(
            f"/api/threads/{thread_b2_id}/reply",
            json={"text": "I'll be right down!", "agentId": "operator-1"},
        )
        assert reply_res.status_code == 200, reply_res.text

        db = SessionLocal()
        try:
            sess_b2 = db.query(ArrivalSession).filter(ArrivalSession.id == session_b2_id).one()
            assert sess_b2.provider_manual_reply_at is not None
            assert sess_b2.deferred_wait_msg_due_at is None
            assert sess_b2.deferred_ai_reply_due_at is None
        finally:
            db.close()

        assert arrival_service.process_due_arrival_alerts() == 0
        assert len(ai_calls) == 0
    finally:
        _cleanup(booking_a_id, booking_b1_id, booking_b2_id)


def test_loud_promotion_and_client_a_close_cancel_pending_ai_replies(clients, monkeypatch):
    admin_client, public_client = clients
    _mock_sms(monkeypatch)
    ai_calls = _mock_openai(monkeypatch, "Should never fire after promotion.")

    booking_a_id = "test-deferred-cancel-a"
    booking_b_id = "test-deferred-cancel-b"
    _cleanup(booking_a_id, booking_b_id)
    try:
        session_a_id, _ = _put_client_a_in_room(
            admin_client,
            public_client,
            booking_a_id,
            duration_minutes=60,
            elapsed_minutes=20,
            mark_expired=True,
        )
        session_b_id, token_b = _create_booking_and_invite(
            admin_client,
            booking_b_id,
            phone=CLIENT_B_PHONE,
            summary="Ian 0400 000 102 - GFE 60 (Tori)",
            duration_minutes=60,
            start_offset_minutes=5,
        )
        act_b = public_client.post("/api/arrival/activate", json={"inviteToken": token_b})
        assert act_b.status_code == 200
        client_token_b = act_b.json()["clientToken"]
        public_client.post(
            f"/api/arrival/client/{session_b_id}/messages",
            headers={"Authorization": f"Arrival {client_token_b}"},
            json={"text": "Still here!"},
        )

        # Close Client A -> promotes Client B and clears both deferred timestamps
        close_res = admin_client.post(f"/api/arrival/admin/sessions/{session_a_id}/close")
        assert close_res.status_code == 200

        db = SessionLocal()
        try:
            sess_b = db.query(ArrivalSession).filter(ArrivalSession.id == session_b_id).one()
            assert sess_b.deferred_loud_alert_at is None
            assert sess_b.deferred_wait_msg_due_at is None
            assert sess_b.deferred_ai_reply_due_at is None
        finally:
            db.close()

        assert len(ai_calls) == 0
    finally:
        _cleanup(booking_a_id, booking_b_id)


def test_deferred_waiting_ai_reply_fails_closed_on_openai_outage(clients, monkeypatch):
    admin_client, public_client = clients
    sent_sms = _mock_sms(monkeypatch)
    ai_calls = _mock_openai(monkeypatch, error=RuntimeError("OpenAI 503 outage"))

    booking_a_id = "test-deferred-failclosed-a"
    booking_b_id = "test-deferred-failclosed-b"
    _cleanup(booking_a_id, booking_b_id)
    try:
        _put_client_a_in_room(
            admin_client,
            public_client,
            booking_a_id,
            duration_minutes=60,
            elapsed_minutes=20,
            mark_expired=True,
        )
        sent_sms.clear()

        session_b_id, token_b = _create_booking_and_invite(
            admin_client,
            booking_b_id,
            phone=CLIENT_B_PHONE,
            summary="Jake 0400 000 102 - GFE 60 (Tori)",
            duration_minutes=60,
            start_offset_minutes=5,
        )
        act_b = public_client.post("/api/arrival/activate", json={"inviteToken": token_b})
        assert act_b.status_code == 200
        client_token_b = act_b.json()["clientToken"]
        public_client.post(
            f"/api/arrival/client/{session_b_id}/messages",
            headers={"Authorization": f"Arrival {client_token_b}"},
            json={"text": "How much longer?"},
        )

        db = SessionLocal()
        try:
            sess_b = db.query(ArrivalSession).filter(ArrivalSession.id == session_b_id).one()
            # Keep wait_msg in future so only AI reply runs
            sess_b.deferred_wait_msg_due_at = datetime.utcnow() + timedelta(seconds=120)
            sess_b.deferred_ai_reply_due_at = datetime.utcnow() - timedelta(seconds=2)
            db.commit()
        finally:
            db.close()

        dispatched = arrival_service.process_due_arrival_alerts()
        assert dispatched == 0
        assert len(ai_calls) == 1
        assert len(sent_sms) == 0

        db = SessionLocal()
        try:
            sess_b = db.query(ArrivalSession).filter(ArrivalSession.id == session_b_id).one()
            assert sess_b.deferred_ai_reply_due_at is None

            provider_msgs = (
                db.query(ArrivalChatMessage)
                .filter(ArrivalChatMessage.session_id == session_b_id, ArrivalChatMessage.sender == "provider")
                .all()
            )
            assert len(provider_msgs) == 0

            agent_msgs = (
                db.query(Message)
                .filter(Message.thread_id == sess_b.thread_id, Message.role == "agent")
                .all()
            )
            assert len(agent_msgs) == 0
        finally:
            db.close()
    finally:
        _cleanup(booking_a_id, booking_b_id)
