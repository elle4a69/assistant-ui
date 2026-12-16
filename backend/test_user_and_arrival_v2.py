"""Integration tests for Phase 2: Arrival Windows, Interval-Subtracted Reschedule/Cancel, SMS Tunnel & WebRTC."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from urllib.parse import urlparse
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.core.database as core_db
import backend.main as main
from backend.core.database import Base, get_db
from backend.services.user_service import CALL_RING_TIMEOUT_SECONDS
from backend.models.domain import (
    ArrivalCallSession,
    ArrivalChatMessage,
    ArrivalSession,
    CalendarEvent,
    UserAppEvent,
    Message,
    Thread,
    ThreadEvent,
)


@pytest.fixture
def phase2_env(monkeypatch, tmp_path):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    main.app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(core_db, "engine", engine)
    monkeypatch.setattr(core_db, "SessionLocal", TestingSession)
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main, "SessionLocal", TestingSession)
    monkeypatch.setattr(main.calendar_service, "db_session_factory", TestingSession)
    monkeypatch.setattr(main.calendar_service, "service", None)
    main.calendar_service._cache.clear()

    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "USER_APP_CONFIG_PATH", str(tmp_path / "user_app_config.json"))
    monkeypatch.setattr(main, "ARRIVAL_LINK_SECRET_PATH", str(tmp_path / "arrival_link_secret.key"))
    monkeypatch.setattr(main, "BOOKING_REMINDER_SENT_PATH", str(tmp_path / "booking_reminders_sent.json"))
    monkeypatch.setattr(main, "WORKING_HOURS_PATH", str(tmp_path / "working_hours.json"))
    monkeypatch.setattr(main, "AVAILABILITY_CONFIG_PATH", str(tmp_path / "availability_config.json"))
    monkeypatch.setattr(main, "AUTO_REPLY_GLOBAL_ENABLED", False)

    all_open_hours = [
        {"day": day, "enabled": True, "open": "00:00", "close": "23:59"}
        for day in main.DAY_NAMES
    ]
    (tmp_path / "working_hours.json").write_text(json.dumps(all_open_hours), encoding="utf-8")

    monkeypatch.setattr(main, "AUTH_USERNAME", "admin")
    monkeypatch.setattr(main, "AUTH_PASSWORD", "admin-pw-test")

    admin_client = TestClient(main.app)
    admin_client.post("/api/auth/login", json={"username": "admin", "password": "admin-pw-test"})
    admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "staff",
            "userPassword": "staff-pw-test",
            "arrivalWindowBeforeMinutes": 30,
            "arrivalWindowAfterMinutes": 30,
            "voiceCallEnabled": True,
            "allowCallBeforeCheckin": True,
        },
    )
    emp_client = TestClient(main.app)
    emp_client.post("/api/auth/login", json={"username": "staff", "password": "staff-pw-test"})
    public_client = TestClient(main.app)

    yield TestingSession, tmp_path, admin_client, emp_client, public_client
    main.app.dependency_overrides.clear()


def test_arrival_window_too_early_vs_open_and_idempotent_for_booking(phase2_env):
    TestingSession, tmp_path, admin_client, emp_client, public_client = phase2_env
    (tmp_path / "line_1_services.json").write_text(
        json.dumps([{"id": "srv-massage", "name": "Massage", "price": 195, "duration": 60}]),
        encoding="utf-8",
    )
    tz_hobart = ZoneInfo("Australia/Hobart")
    start_future = datetime.now(tz_hobart) + timedelta(hours=3)
    invite_res = admin_client.post(
        "/api/arrival/admin/bookings/bk-early-1/invite",
        json={
            "summary": "Taylor - Massage (Tori)",
            "customerPhone": "+61411222333",
            "smsAccountKey": "primary",
            "startTime": start_future.isoformat(),
            "endTime": (start_future + timedelta(hours=1)).isoformat(),
        },
    )
    assert invite_res.status_code == 200
    token = urlparse(invite_res.json()["link"]).path.rsplit("/", 1)[1]
    sess_id = invite_res.json()["session"]["id"]

    # Status returns 200 OK with windowState == "too_early" (3h ahead > 30m default), allowCallBeforeCheckin, and service-fallback amount
    st = public_client.post("/api/arrival/status", json={"inviteToken": token})
    assert st.status_code == 200
    st_json = st.json()
    assert st_json["windowState"] == "too_early"
    assert st_json["windowOpensAt"] is not None
    assert st_json["canCheckIn"] is False
    assert st_json["canModifyBooking"] is True
    assert st_json["allowCallBeforeCheckin"] is False
    assert st_json["booking"]["amount"] == 195
    assert "customerPhone" not in st_json["booking"]
    assert st_json["arrivalAddress"] == ""
    assert st_json["arrivalParkingInstructions"] == ""
    assert st_json["arrivalGoogleMapsUrl"] == ""
    assert "don't close this window" in st_json["arrivalWelcomeMessage"]

    # Attempting to check in outside the 30-minute window fails closed with 400
    act_too_early = public_client.post("/api/arrival/activate", json={"inviteToken": token})
    assert act_too_early.status_code == 400
    assert "30 minutes" in act_too_early.json()["detail"]

    # Invalid arrivalGoogleMapsUrl is rejected with 422
    bad_maps = admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "staff",
            "arrivalGoogleMapsUrl": "javascript:alert(1)",
        },
    )
    assert bad_maps.status_code == 422

    # Valid arrival settings populate status payload (including auto Maps URL & unredacted parking code)
    good_cfg = admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "staff",
            "arrivalAddress": "123 Collins St, Hobart TAS 7000",
            "arrivalParkingInstructions": "Gate code 0412345678, park in bay 4",
            "arrivalGoogleMapsUrl": "",
            "arrivalWelcomeMessage": "Welcome! Head to the lobby and I will buzz you in.",
        },
    )
    assert good_cfg.status_code == 200
    st_cfg = public_client.post("/api/arrival/status", json={"inviteToken": token}).json()
    assert st_cfg["arrivalAddress"] == "123 Collins St, Hobart TAS 7000"
    assert st_cfg["arrivalParkingInstructions"] == "Gate code 0412345678, park in bay 4"
    assert st_cfg["arrivalGoogleMapsUrl"] == (
        "https://www.google.com/maps/search/?api=1&query=123+Collins+St%2C+Hobart+TAS+7000"
    )
    assert st_cfg["arrivalWelcomeMessage"] == "Welcome! Head to the lobby and I will buzz you in."

    # Employee idempotent for-booking & admin/sessions return resolved amount while keeping PII stripped
    idem = emp_client.post("/api/arrival/admin/sessions/for-booking/bk-early-1")
    assert idem.status_code == 200
    assert idem.json()["created"] is False
    assert idem.json()["session"]["id"] == sess_id
    assert idem.json()["session"]["booking"]["amount"] == 195
    assert "threadId" not in idem.json()["session"]
    assert "customerPhone" not in idem.json()["session"]["booking"]

    # Persisted CalendarEvent.amount takes precedence on both /api/arrival/status and /api/arrival/admin/sessions
    with TestingSession() as db:
        ev = db.query(CalendarEvent).filter(CalendarEvent.id == "bk-early-1").one()
        ev.amount = 240
        db.commit()

    st_saved = public_client.post("/api/arrival/status", json={"inviteToken": token}).json()
    assert st_saved["booking"]["amount"] == 240
    assert st_saved["allowCallBeforeCheckin"] is False
    assert "customerPhone" not in st_saved["booking"]

    emp_list = emp_client.get("/api/arrival/admin/sessions").json()
    emp_item = next(x for x in emp_list if x["id"] == sess_id)
    assert emp_item["booking"]["amount"] == 240
    assert "customerPhone" not in emp_item["booking"]
    assert "threadId" not in emp_item

    # Create a booking inside the 30-minute check-in window (10 minutes from now)
    start_soon = datetime.now(tz_hobart) + timedelta(minutes=10)
    invite_open = admin_client.post(
        "/api/arrival/admin/bookings/bk-open-1/invite",
        json={
            "summary": "Taylor - Massage (Tori)",
            "customerPhone": "+61411222333",
            "smsAccountKey": "primary",
            "startTime": start_soon.isoformat(),
            "endTime": (start_soon + timedelta(hours=1)).isoformat(),
        },
    )
    assert invite_open.status_code == 200
    open_token = urlparse(invite_open.json()["link"]).path.rsplit("/", 1)[1]

    st_open = public_client.post("/api/arrival/status", json={"inviteToken": open_token})
    assert st_open.status_code == 200
    assert st_open.json()["windowState"] == "open"
    assert st_open.json()["canCheckIn"] is True

    # Check-in inside the window succeeds without posting an automatic provider welcome message
    act_now = public_client.post("/api/arrival/activate", json={"inviteToken": open_token})
    assert act_now.status_code == 200
    act_json = act_now.json()
    assert act_json["alreadyActivated"] is False
    msgs = act_json["session"]["messages"]
    provider_msgs = [m for m in msgs if m["sender"] == "provider"]
    system_msgs = [m for m in msgs if m["sender"] == "system"]
    assert len(system_msgs) == 1
    assert system_msgs[0]["text"] == "Customer has arrived."
    assert len(provider_msgs) == 0

    # Idempotent re-activation also does not insert any automatic provider message
    act_again = public_client.post("/api/arrival/activate", json={"inviteToken": open_token})
    assert act_again.status_code == 200
    assert act_again.json()["alreadyActivated"] is True
    assert len([m for m in act_again.json()["session"]["messages"] if m["sender"] == "provider"]) == 0


def test_reschedule_exact_interval_subtraction_fail_closed_google_and_reminder_reset(phase2_env, monkeypatch):
    TestingSession, tmp_path, admin_client, _, public_client = phase2_env
    tz_hobart = ZoneInfo("Australia/Hobart")
    tomorrow = (datetime.now(tz_hobart) + timedelta(days=1)).replace(hour=13, minute=0, second=0, microsecond=0)

    # Booking B1: [13:00, 14:00], adjacent Booking B2: [14:00, 15:00]
    invite_res = admin_client.post(
        "/api/arrival/admin/bookings/bk-resched-1/invite",
        json={
            "summary": "Chris - 60m Session (Tori)",
            "customerPhone": "+61422333444",
            "smsAccountKey": "primary",
            "startTime": tomorrow.isoformat(),
            "endTime": (tomorrow + timedelta(hours=1)).isoformat(),
        },
    )
    assert invite_res.status_code == 200
    token = urlparse(invite_res.json()["link"]).path.rsplit("/", 1)[1]

    with TestingSession() as db:
        db.add(CalendarEvent(
            id="bk-adjacent-2",
            summary="Other Client - 60m (Tori)",
            customer_phone="+61455666777",
            sms_account_key="primary",
            start_time=(tomorrow + timedelta(hours=1)).replace(tzinfo=None),
            end_time=(tomorrow + timedelta(hours=2)).replace(tzinfo=None),
            status="scheduled",
        ))
        db.commit()

    # Mark bk-resched-1 as already having received a reminder
    (tmp_path / "booking_reminders_sent.json").write_text(json.dumps(["bk-resched-1", "keep-other"]), encoding="utf-8")

    # Simulate Google freebusy merging [13:00, 14:00] + [14:00, 15:00] into ONE anonymous [13:00, 15:00] block!
    merged_busy = [{"start": tomorrow, "end": tomorrow + timedelta(hours=2)}]
    monkeypatch.setattr(
        main.calendar_service,
        "get_busy_slots_for_account",
        lambda start, end, acct, require_authoritative=False: list(merged_busy),
    )

    # 1. [13:30, 14:30] overlaps B2 [14:00, 15:00] -> MUST fail with 409!
    overlap_res = public_client.post(
        "/api/arrival/reschedule",
        json={"inviteToken": token, "startTime": (tomorrow + timedelta(minutes=30)).isoformat()},
    )
    assert overlap_res.status_code == 409

    # 2. Simulate Google Calendar patch failure -> MUST fail closed with 502 without mutating SQLite!
    fake_gcal = Mock()
    fake_gcal.events.return_value.patch.return_value.execute.side_effect = RuntimeError("Google 503 outage")
    monkeypatch.setattr(main.calendar_service, "service", fake_gcal)

    gcal_fail_res = public_client.post(
        "/api/arrival/reschedule",
        json={"inviteToken": token, "startTime": (tomorrow - timedelta(minutes=30)).isoformat()},
    )
    assert gcal_fail_res.status_code == 502
    with TestingSession() as db:
        unchanged = db.query(CalendarEvent).filter(CalendarEvent.id == "bk-resched-1").one()
        assert unchanged.start_time == tomorrow.replace(tzinfo=None)

    # 3. Restore working Google Calendar patch -> [12:30, 13:30] succeeds via exact interval subtraction!
    fake_gcal.events.return_value.patch.return_value.execute.side_effect = None
    fake_gcal.events.return_value.patch.return_value.execute.return_value = {"id": "bk-resched-1"}

    ok_res = public_client.post(
        "/api/arrival/reschedule",
        json={"inviteToken": token, "startTime": (tomorrow - timedelta(minutes=30)).isoformat()},
    )
    assert ok_res.status_code == 200
    assert ok_res.json()["status"] == "rescheduled"

    # Reminder marker for bk-resched-1 was cleared while keep-other remains
    remaining_reminders = json.loads((tmp_path / "booking_reminders_sent.json").read_text(encoding="utf-8"))
    assert "bk-resched-1" not in remaining_reminders
    assert "keep-other" in remaining_reminders

    # 4. Cancel booking -> marks cancelled, excludes from SQLite get_busy_slots, and /status returns 200 closed
    monkeypatch.setattr(main.calendar_service, "service", None)
    cancel_res = public_client.post("/api/arrival/cancel", json={"inviteToken": token})
    assert cancel_res.status_code == 200
    assert cancel_res.json()["windowState"] == "closed"

    status_after_cancel = public_client.post("/api/arrival/status", json={"inviteToken": token})
    assert status_after_cancel.status_code == 200
    assert status_after_cancel.json()["windowState"] == "closed"


def test_two_way_chat_fail_closed_sms_and_inbound_webhook_tunnel(phase2_env, monkeypatch):
    TestingSession, _, admin_client, emp_client, public_client = phase2_env
    tz_hobart = ZoneInfo("Australia/Hobart")
    start_soon = datetime.now(tz_hobart) + timedelta(minutes=15)

    invite_res = admin_client.post(
        "/api/arrival/admin/bookings/bk-tunnel-1/invite",
        json={
            "summary": "Morgan - Facial (Tori)",
            "customerPhone": "+61433444555",
            "smsAccountKey": "primary",
            "startTime": start_soon.isoformat(),
            "endTime": (start_soon + timedelta(hours=1)).isoformat(),
        },
    )
    token = urlparse(invite_res.json()["link"]).path.rsplit("/", 1)[1]
    sess_id = invite_res.json()["session"]["id"]

    # Activate check-in before sending arrival chat messages
    assert public_client.post("/api/arrival/activate", json={"inviteToken": token}).status_code == 200

    # Post-check-in customer chat works inside arrival window and emits burst SSE alert
    pre_msg = public_client.post(
        f"/api/arrival/client/{sess_id}/messages",
        headers={"Authorization": f"Arrival {token}"},
        json={"text": "Parking downstairs now"},
    )
    assert pre_msg.status_code == 200

    # Provider reply fails closed with phone-scrubbed 502 if SMS gateway rejects, committing ZERO ArrivalChatMessage!
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_sms",
        lambda *_a, **_kw: {"status": "error", "provider": "android_gateway", "code": 502, "detail": "Unreachable +61433444555"},
    )
    fail_reply = emp_client.post(
        f"/api/arrival/admin/sessions/{sess_id}/messages",
        json={"text": "Come up to level 2"},
    )
    assert fail_reply.status_code == 502
    assert "+61433444555" not in fail_reply.json()["detail"]
    assert "[redacted-phone]" in fail_reply.json()["detail"]

    with TestingSession() as db:
        provider_texts = [
            row.text
            for row in db.query(ArrivalChatMessage).filter(
                ArrivalChatMessage.session_id == sess_id,
                ArrivalChatMessage.sender == "provider",
            ).all()
        ]
        assert "Come up to level 2" not in provider_texts

    # When SMS gateway succeeds, provider reply commits and mirrors
    sent_sms = []
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_sms",
        lambda phone, text, **kw: sent_sms.append((phone, text)) or {"status": "success", "provider": "android_gateway"},
    )
    ok_reply = emp_client.post(
        f"/api/arrival/admin/sessions/{sess_id}/messages",
        json={"text": "Come up to level 2"},
    )
    assert ok_reply.status_code == 200
    assert len(sent_sms) == 1
    assert sent_sms[0] == ("+61433444555", "Come up to level 2")

    # Inbound SMS via android-sms-gateway (/webhook/inbound with phoneNumber & messageId) triggers arrival!
    monkeypatch.setattr(
        main.mobilemessage_service,
        "load_config",
        lambda: {"androidGatewayEnabled": True, "androidGatewayWebhookSecret": "hook-sec-1"},
    )
    assert public_client.post(
        "/webhook/inbound",
        json={"event": "sms:received", "payload": {"phoneNumber": "0433444555", "message": "I'm here"}},
    ).status_code == 401

    wh_ok = public_client.post(
        "/webhook/inbound",
        headers={"X-Webhook-Secret": "hook-sec-1"},
        json={
            "event": "sms:received",
            "payload": {
                "phoneNumber": "0433 444 555",
                "message": "I'm here",
                "messageId": "agw-msg-101",
                "receivedAt": datetime.now(ZoneInfo("UTC")).isoformat(),
            },
        },
    )
    assert wh_ok.status_code == 200

    sess_after = emp_client.get(f"/api/arrival/admin/sessions/{sess_id}").json()
    assert sess_after["status"] == "active"

    # Employee acknowledges directly without threadId
    ack_res = emp_client.post(f"/api/arrival/admin/sessions/{sess_id}/acknowledge")
    assert ack_res.status_code == 200
    assert ack_res.json()["status"] == "acknowledged"


def test_webrtc_signaling_glare_idor_wake_sms_and_timeout(phase2_env, monkeypatch):
    TestingSession, _, admin_client, emp_client, public_client = phase2_env
    tz_hobart = ZoneInfo("Australia/Hobart")
    start_soon = datetime.now(tz_hobart) + timedelta(minutes=10)

    r1 = admin_client.post(
        "/api/arrival/admin/bookings/bk-call-1/invite",
        json={
            "summary": "Jamie - Consult (Tori)",
            "customerPhone": "+61444555666",
            "smsAccountKey": "primary",
            "startTime": start_soon.isoformat(),
            "endTime": (start_soon + timedelta(hours=1)).isoformat(),
        },
    ).json()
    tok1 = urlparse(r1["link"]).path.rsplit("/", 1)[1]
    sid1 = r1["session"]["id"]

    r2 = admin_client.post(
        "/api/arrival/admin/bookings/bk-call-2/invite",
        json={
            "summary": "Casey - Consult (Tori)",
            "customerPhone": "+61477888999",
            "smsAccountKey": "primary",
            "startTime": start_soon.isoformat(),
            "endTime": (start_soon + timedelta(hours=1)).isoformat(),
        },
    ).json()
    sid2 = r2["session"]["id"]

    # Activate sid1 so voice calling is enabled, then clear client_last_seen_at to simulate offline client
    assert public_client.post("/api/arrival/activate", json={"inviteToken": tok1}).status_code == 200
    with TestingSession() as db:
        s1_row = db.query(ArrivalSession).filter(ArrivalSession.id == sid1).one()
        s1_row.client_last_seen_at = None
        db.commit()

    # 1. Client offline (client_last_seen_at is None): provider call fails closed 502 if wake SMS fails!
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_sms",
        lambda *_a, **_kw: {"status": "error", "provider": "android_gateway", "detail": "Gateway down +61444555666"},
    )
    wake_fail = emp_client.post(
        f"/api/arrival/admin/sessions/{sid1}/call/offer",
        json={"sdp": "v=0\r\no=provider 1 1 IN IP4 127.0.0.1\r\n", "type": "offer"},
    )
    assert wake_fail.status_code == 502
    assert "+61444555666" not in wake_fail.json()["detail"]
    with TestingSession() as db:
        assert db.query(ArrivalCallSession).filter(ArrivalCallSession.arrival_session_id == sid1).count() == 0

    # 2. Wake SMS succeeds -> provider call created with smsWakeSent == True
    wake_sent = []
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_sms",
        lambda phone, text, **kw: wake_sent.append((phone, text)) or {"status": "success", "provider": "android_gateway"},
    )
    offer_res = emp_client.post(
        f"/api/arrival/admin/sessions/{sid1}/call/offer",
        json={"sdp": "v=0\r\no=provider 1 1 IN IP4 127.0.0.1\r\n", "type": "offer"},
    )
    assert offer_res.status_code == 200
    call_id = offer_res.json()["call"]["id"]
    assert offer_res.json()["call"]["smsWakeSent"] is True
    assert len(wake_sent) == 1
    assert f"/c/{tok1}" in wake_sent[0][1]

    # 3. Provider-only calling: client call offer returns 403; provider glare while ringing returns 409!
    client_offer_res = public_client.post(
        f"/api/arrival/client/{sid1}/call/offer",
        headers={"Authorization": f"Arrival {tok1}"},
        json={"sdp": "v=0\r\no=client 1 1 IN IP4 127.0.0.1\r\n", "type": "offer"},
    )
    assert client_offer_res.status_code == 403

    glare_res = emp_client.post(
        f"/api/arrival/admin/sessions/{sid1}/call/offer",
        json={"sdp": "v=0\r\no=provider 2 2 IN IP4 127.0.0.1\r\n", "type": "offer"},
    )
    assert glare_res.status_code == 409

    # 4. Cross-session IDOR guard: accessing sid1's call_id under sid2 returns 404!
    idor_res = emp_client.post(
        f"/api/arrival/admin/sessions/{sid2}/call/{call_id}/hangup",
    )
    assert idor_res.status_code == 404

    # 5. Batched ICE candidates + Client answers + Hangup
    ice_res = public_client.post(
        f"/api/arrival/client/{sid1}/call/{call_id}/ice",
        headers={"Authorization": f"Arrival {tok1}"},
        json={"candidates": [{"candidate": "candidate:1 1 UDP 2122252543 192.0.2.1 5000 typ host", "sdpMid": "0"}]},
    )
    assert ice_res.status_code == 200
    assert len(ice_res.json()["call"]["clientCandidates"]) == 1

    ans_res = public_client.post(
        f"/api/arrival/client/{sid1}/call/{call_id}/answer",
        headers={"Authorization": f"Arrival {tok1}"},
        json={"sdp": "v=0\r\no=client 2 2 IN IP4 127.0.0.1\r\n", "type": "answer"},
    )
    assert ans_res.status_code == 200
    assert ans_res.json()["call"]["status"] == "connected"

    end_res = emp_client.post(f"/api/arrival/admin/sessions/{sid1}/call/{call_id}/hangup")
    assert end_res.status_code == 200
    assert end_res.json()["call"]["status"] == "ended"

    # 6. Client is now online (client_last_seen_at updated <15s ago) -> SMS alert is STILL sent when provider calls, and 60s ring timeout expires to "missed"
    with TestingSession() as db:
        s1_row = db.query(ArrivalSession).filter(ArrivalSession.id == sid1).one()
        s1_row.client_last_seen_at = datetime.utcnow()
        db.commit()

    offer_res_2 = emp_client.post(
        f"/api/arrival/admin/sessions/{sid1}/call/offer",
        json={"sdp": "v=0\r\no=provider 3 3 IN IP4 127.0.0.1\r\n", "type": "offer"},
    )
    assert offer_res_2.status_code == 200
    assert offer_res_2.json()["call"]["smsWakeSent"] is True
    assert len(wake_sent) == 2
    assert f"/c/{tok1}" in wake_sent[1][1]
    p_call_id = offer_res_2.json()["call"]["id"]

    with TestingSession() as db:
        row = db.query(ArrivalCallSession).filter(ArrivalCallSession.id == p_call_id).one()
        row.created_at = datetime.utcnow() - timedelta(seconds=CALL_RING_TIMEOUT_SECONDS + 1)
        db.commit()

    poll_after_timeout = emp_client.get(f"/api/arrival/admin/sessions/{sid1}/call")
    assert poll_after_timeout.status_code == 200
    assert poll_after_timeout.json()["call"]["status"] == "missed"


def test_call_gating_strictly_requires_checkin_and_blocks_pre_checkin_offer(phase2_env):
    _, _, admin_client, emp_client, public_client = phase2_env
    tz_hobart = ZoneInfo("Australia/Hobart")
    start_soon = datetime.now(tz_hobart) + timedelta(minutes=10)

    invite_res = admin_client.post(
        "/api/arrival/admin/bookings/bk-call-gate-1/invite",
        json={
            "summary": "Alex - Consult (Tori)",
            "customerPhone": "+61411000999",
            "smsAccountKey": "primary",
            "startTime": start_soon.isoformat(),
            "endTime": (start_soon + timedelta(hours=1)).isoformat(),
        },
    )
    assert invite_res.status_code == 200
    tok = urlparse(invite_res.json()["link"]).path.rsplit("/", 1)[1]
    sid = invite_res.json()["session"]["id"]

    # Inside arrival window, but not checked in yet -> canVoiceCall MUST be False
    st_before = public_client.post("/api/arrival/status", json={"inviteToken": tok})
    assert st_before.status_code == 200
    assert st_before.json()["windowState"] == "open"
    assert st_before.json()["canCheckIn"] is True
    assert st_before.json()["canVoiceCall"] is False

    # Client call offer is always rejected with 403; provider call offer before check-in is rejected with 409
    pre_client_offer = public_client.post(
        f"/api/arrival/client/{sid}/call/offer",
        headers={"Authorization": f"Arrival {tok}"},
        json={"sdp": "v=0\r\no=client 1 1 IN IP4 127.0.0.1\r\n", "type": "offer"},
    )
    assert pre_client_offer.status_code == 403

    pre_provider_offer = emp_client.post(
        f"/api/arrival/admin/sessions/{sid}/call/offer",
        json={"sdp": "v=0\r\no=provider 1 1 IN IP4 127.0.0.1\r\n", "type": "offer"},
    )
    assert pre_provider_offer.status_code == 409

    # After check-in -> canVoiceCall becomes True
    act_res = public_client.post("/api/arrival/activate", json={"inviteToken": tok})
    assert act_res.status_code == 200
    assert act_res.json()["session"]["canVoiceCall"] is True
    st_after = public_client.post("/api/arrival/status", json={"inviteToken": tok})
    assert st_after.status_code == 200
    assert st_after.json()["canVoiceCall"] is True


def test_one_time_reschedule_limit_sms_and_provider_notification(phase2_env, monkeypatch):
    TestingSession, _, admin_client, _, public_client = phase2_env
    tz_hobart = ZoneInfo("Australia/Hobart")
    tomorrow = (datetime.now(tz_hobart) + timedelta(days=1)).replace(hour=14, minute=0, second=0, microsecond=0)

    with TestingSession() as db:
        thread = Thread(
            id="thread-resched-1",
            customer_phone="+61488777666",
            sms_account_key="primary",
            sla_due_at=datetime.utcnow() + timedelta(hours=24),
        )
        db.add(thread)
        db.commit()

    invite_res = admin_client.post(
        "/api/arrival/admin/bookings/bk-limit-1/invite",
        json={
            "summary": "Sam - Remedial Massage (Tori)",
            "customerPhone": "+61488777666",
            "smsAccountKey": "primary",
            "threadId": "thread-resched-1",
            "startTime": tomorrow.isoformat(),
            "endTime": (tomorrow + timedelta(hours=1)).isoformat(),
        },
    )
    assert invite_res.status_code == 200
    tok = urlparse(invite_res.json()["link"]).path.rsplit("/", 1)[1]

    # Initial status shows rescheduleCount == 0, alreadyRescheduled == False
    st_init = public_client.post("/api/arrival/status", json={"inviteToken": tok}).json()
    assert st_init["rescheduleCount"] == 0
    assert st_init["alreadyRescheduled"] is False
    assert st_init["booking"]["rescheduleCount"] == 0
    assert st_init["booking"]["alreadyRescheduled"] is False

    monkeypatch.setattr(
        main.calendar_service,
        "get_busy_slots_for_account",
        lambda start, end, acct, require_authoritative=False: [],
    )

    sent_sms = []
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_sms",
        lambda phone, text, **kw: sent_sms.append((phone, text, kw)) or {"status": "success", "provider": "android_gateway"},
    )

    # First reschedule succeeds, sends SMS, persists Message + ThreadEvent, and emits booking_rescheduled
    new_time_1 = tomorrow + timedelta(hours=2)
    res1 = public_client.post(
        "/api/arrival/reschedule",
        json={"inviteToken": tok, "startTime": new_time_1.isoformat()},
    )
    assert res1.status_code == 200
    body1 = res1.json()
    assert body1["status"] == "rescheduled"
    assert body1["smsSent"] is True
    assert body1["smsError"] is None
    assert body1["rescheduleCount"] == 1
    assert body1["alreadyRescheduled"] is True
    assert body1["booking"]["rescheduleCount"] == 1
    assert body1["booking"]["alreadyRescheduled"] is True

    assert len(sent_sms) == 1
    assert sent_sms[0][0] == "+61488777666"
    assert f"/a/{tok}" in sent_sms[0][1]
    assert sent_sms[0][2]["idempotency_key"].startswith("arrival-reschedule:")

    with TestingSession() as db:
        msg = db.query(Message).filter(Message.thread_id == "thread-resched-1").one()
        assert msg.role == "agent"
        ev = db.query(ThreadEvent).filter(
            ThreadEvent.thread_id == "thread-resched-1",
            ThreadEvent.type == "booking-rescheduled",
        ).one()
        assert ev is not None
        emp_ev = (
            db.query(UserAppEvent)
            .filter(UserAppEvent.event_type == "booking_rescheduled")
            .order_by(UserAppEvent.id.desc())
            .first()
        )
        assert emp_ev is not None
        emp_payload = json.loads(emp_ev.payload_json)
        assert emp_payload["category"] == "booking_rescheduled"
        assert emp_payload["behavior"] == "burst"
        assert emp_payload["bookingId"] == "bk-limit-1"

    # Second reschedule blocked with 409 on both /slots and /reschedule
    slots_2 = public_client.post("/api/arrival/slots", json={"inviteToken": tok})
    assert slots_2.status_code == 409
    assert "already changed this booking once" in slots_2.json()["detail"]

    res2 = public_client.post(
        "/api/arrival/reschedule",
        json={"inviteToken": tok, "startTime": (tomorrow + timedelta(hours=3)).isoformat()},
    )
    assert res2.status_code == 409
    assert "already changed this booking once" in res2.json()["detail"]


def test_reschedule_sms_failure_does_not_rollback_db(phase2_env, monkeypatch):
    TestingSession, _, admin_client, _, public_client = phase2_env
    tz_hobart = ZoneInfo("Australia/Hobart")
    tomorrow = (datetime.now(tz_hobart) + timedelta(days=1)).replace(hour=15, minute=0, second=0, microsecond=0)

    with TestingSession() as db:
        db.add(Thread(
            id="thread-resched-fail",
            customer_phone="+61499111222",
            sms_account_key="primary",
            sla_due_at=datetime.utcnow() + timedelta(hours=24),
        ))
        db.commit()

    invite_res = admin_client.post(
        "/api/arrival/admin/bookings/bk-smsfail-1/invite",
        json={
            "summary": "Pat - Facial (Tori)",
            "customerPhone": "+61499111222",
            "smsAccountKey": "primary",
            "threadId": "thread-resched-fail",
            "startTime": tomorrow.isoformat(),
            "endTime": (tomorrow + timedelta(hours=1)).isoformat(),
        },
    )
    tok = urlparse(invite_res.json()["link"]).path.rsplit("/", 1)[1]

    monkeypatch.setattr(
        main.calendar_service,
        "get_busy_slots_for_account",
        lambda start, end, acct, require_authoritative=False: [],
    )
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_sms",
        lambda *_a, **_kw: {"status": "error", "provider": "android_gateway", "detail": "Gateway down +61499111222"},
    )

    new_time = tomorrow + timedelta(hours=1)
    res = public_client.post(
        "/api/arrival/reschedule",
        json={"inviteToken": tok, "startTime": new_time.isoformat()},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "rescheduled"
    assert body["smsSent"] is False
    assert body["smsError"] is not None
    assert "+61499111222" not in body["smsError"]
    assert body["rescheduleCount"] == 1

    with TestingSession() as db:
        booking = db.query(CalendarEvent).filter(CalendarEvent.id == "bk-smsfail-1").one()
        assert booking.start_time == new_time.replace(tzinfo=None)
        assert booking.reschedule_count == 1
        msg = db.query(Message).filter(Message.thread_id == "thread-resched-fail").one()
        assert msg.role == "draft"
        ev = db.query(ThreadEvent).filter(
            ThreadEvent.thread_id == "thread-resched-fail",
            ThreadEvent.type == "sms-delivery-failed",
        ).one()
        assert ev is not None


def test_permanent_post_checkin_and_arrival_chat_toggle(phase2_env):
    _, _, admin_client, emp_client, public_client = phase2_env
    tz_hobart = ZoneInfo("Australia/Hobart")
    start_soon = datetime.now(tz_hobart) + timedelta(minutes=10)

    emp_cfg = emp_client.get("/api/user/app-config").json()
    assert emp_cfg["arrivalChatEnabled"] is True
    assert emp_cfg["requireCheckinForChatAndCall"] is True
    assert emp_cfg["allowCallBeforeCheckin"] is False

    inv1 = admin_client.post(
        "/api/arrival/admin/bookings/bk-override-1/invite",
        json={
            "summary": "Jordan - Massage (Tori)",
            "customerPhone": "+61412000111",
            "smsAccountKey": "primary",
            "startTime": start_soon.isoformat(),
            "endTime": (start_soon + timedelta(hours=1)).isoformat(),
        },
    ).json()
    tok1 = urlparse(inv1["link"]).path.rsplit("/", 1)[1]
    sid1 = inv1["session"]["id"]

    # Pre-check-in (invited): both canMessage and canVoiceCall are False
    st_locked = public_client.post("/api/arrival/status", json={"inviteToken": tok1}).json()
    assert st_locked["windowState"] == "open"
    assert st_locked["canMessage"] is False
    assert st_locked["canVoiceCall"] is False

    msg_blocked = public_client.post(
        f"/api/arrival/client/{sid1}/messages",
        headers={"Authorization": f"Arrival {tok1}"},
        json={"text": "Are you ready?"},
    )
    assert msg_blocked.status_code == 409
    assert "check-in" in msg_blocked.json()["detail"].lower()

    # Even if legacy override flags are sent as False/True, post-check-in remains permanently enforced
    admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "staff",
            "arrivalWindowBeforeMinutes": 30,
            "arrivalWindowAfterMinutes": 30,
            "voiceCallEnabled": True,
            "allowCallBeforeCheckin": True,
            "requireCheckinForChatAndCall": False,
            "arrivalChatEnabled": True,
        },
    )
    st_still_locked = public_client.post("/api/arrival/status", json={"inviteToken": tok1}).json()
    assert st_still_locked["canMessage"] is False
    assert st_still_locked["canVoiceCall"] is False

    # Post-check-in (active) with arrivalChatEnabled=True -> chat & voice unlock
    act1 = public_client.post("/api/arrival/activate", json={"inviteToken": tok1})
    assert act1.status_code == 200
    assert act1.json()["session"]["canMessage"] is True
    assert act1.json()["session"]["canVoiceCall"] is True
    assert public_client.post(
        f"/api/arrival/client/{sid1}/messages",
        headers={"Authorization": f"Arrival {tok1}"},
        json={"text": "Checked in now"},
    ).status_code == 200

    # Disable arrivalChatEnabled -> active session chat is disabled with 409
    upd_off = admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "staff",
            "arrivalWindowBeforeMinutes": 30,
            "arrivalWindowAfterMinutes": 30,
            "voiceCallEnabled": True,
            "arrivalChatEnabled": False,
        },
    )
    assert upd_off.status_code == 200
    assert upd_off.json()["arrivalChatEnabled"] is False

    st_chat_off = public_client.post("/api/arrival/status", json={"inviteToken": tok1}).json()
    assert st_chat_off["arrivalChatEnabled"] is False
    assert st_chat_off["canMessage"] is False
    assert st_chat_off["canVoiceCall"] is True

    msg_off = public_client.post(
        f"/api/arrival/client/{sid1}/messages",
        headers={"Authorization": f"Arrival {tok1}"},
        json={"text": "Hello?"},
    )
    assert msg_off.status_code == 409
    assert "disabled" in msg_off.json()["detail"].lower()


def test_list_arrival_sessions_batched_loading_and_expiry(phase2_env, monkeypatch):
    TestingSession, _, admin_client, _, _ = phase2_env
    now = datetime.utcnow()
    tz_hobart = ZoneInfo("Australia/Hobart")
    start_soon = (datetime.now(tz_hobart) + timedelta(minutes=20)).replace(tzinfo=None)
    end_soon = start_soon + timedelta(hours=1)

    line_calls = []

    def fake_load_line_services(account_key="primary"):
        line_calls.append(account_key)
        return [{"name": "Custom Service", "price": 420}]

    monkeypatch.setattr(main, "load_line_services", fake_load_line_services)

    with TestingSession() as db:
        db.add(CalendarEvent(
            id="bk-batch-1",
            summary="Alex - Custom Service (Tori)",
            customer_phone="+61411111111",
            sms_account_key="primary",
            start_time=start_soon,
            end_time=end_soon,
            status="scheduled",
        ))
        db.add(CalendarEvent(
            id="bk-batch-2",
            summary="Sam - Custom Service (Tori)",
            customer_phone="+61422222222",
            sms_account_key="primary",
            start_time=start_soon + timedelta(hours=2),
            end_time=end_soon + timedelta(hours=2),
            status="scheduled",
        ))
        db.add(ArrivalSession(
            id="sess-batch-1",
            booking_id="bk-batch-1",
            sms_account_key="primary",
            invite_token_hash="hash-1",
            status="active",
            expires_at=now + timedelta(hours=1),
            activated_at=now - timedelta(minutes=5),
            last_activity_at=now,
        ))
        db.add(ArrivalSession(
            id="sess-batch-2",
            booking_id="bk-batch-2",
            sms_account_key="primary",
            invite_token_hash="hash-2",
            status="invited",
            expires_at=now + timedelta(hours=1),
            last_activity_at=now - timedelta(minutes=1),
        ))
        db.add(ArrivalSession(
            id="sess-batch-missing",
            booking_id="bk-missing",
            sms_account_key="primary",
            invite_token_hash="hash-3",
            status="invited",
            expires_at=now + timedelta(hours=1),
            last_activity_at=now - timedelta(minutes=2),
        ))
        db.add(ArrivalSession(
            id="sess-batch-expired",
            booking_id="bk-batch-2",
            sms_account_key="primary",
            invite_token_hash="hash-4",
            status="invited",
            expires_at=now - timedelta(minutes=5),
            last_activity_at=now - timedelta(minutes=3),
        ))
        db.add(ArrivalCallSession(
            id="call-older",
            arrival_session_id="sess-batch-1",
            caller="client",
            offer_sdp="v=0\r\n",
            status="connected",
            created_at=now - timedelta(seconds=20),
        ))
        db.add(ArrivalCallSession(
            id="call-newer",
            arrival_session_id="sess-batch-1",
            caller="client",
            offer_sdp="v=0\r\n",
            status="ringing",
            created_at=now - timedelta(seconds=5),
        ))
        db.commit()

    res = admin_client.get("/api/arrival/admin/sessions")
    assert res.status_code == 200
    by_id = {item["id"]: item for item in res.json()}

    assert by_id["sess-batch-1"]["activeCall"]["id"] == "call-newer"
    assert by_id["sess-batch-1"]["booking"]["amount"] == 420
    assert by_id["sess-batch-2"]["activeCall"] is None
    assert by_id["sess-batch-2"]["booking"]["amount"] == 420
    assert by_id["sess-batch-missing"]["activeCall"] is None
    assert by_id["sess-batch-missing"]["booking"]["summary"] == "Appointment"
    assert by_id["sess-batch-expired"]["status"] == "expired"
    assert line_calls == ["primary"]


def test_list_bookings_events_reuses_include_past_cache():
    from datetime import timezone
    from backend.core.clients import GoogleCalendarService

    svc = GoogleCalendarService(db_session_factory=lambda: None)
    now_utc = datetime.now(timezone.utc)
    tz_hobart = ZoneInfo("Australia/Hobart")
    tomorrow_date = (datetime.now(tz_hobart) + timedelta(days=2)).date().isoformat()

    sample_items = [
        {
            "id": "ev-past",
            "end": {"dateTime": (now_utc - timedelta(hours=2)).isoformat().replace("+00:00", "Z")},
        },
        {
            "id": "ev-future-dt",
            "end": {"dateTime": (now_utc + timedelta(hours=2)).isoformat().replace("+00:00", "Z")},
        },
        {
            "id": "ev-future-allday",
            "end": {"date": tomorrow_date},
        },
        {
            "id": "ev-unparseable",
            "end": {"dateTime": "not-a-timestamp"},
        },
    ]

    api_calls = []

    def fake_execute(fn):
        api_calls.append(1)
        return {"items": list(sample_items)}

    svc.service = Mock()
    svc._execute_calendar_call = fake_execute

    all_events = svc.list_bookings_events(include_past=True, calendar_id="cal-test")
    assert len(all_events) == 4
    assert len(api_calls) == 1

    future_events = svc.list_bookings_events(include_past=False, calendar_id="cal-test")
    assert len(api_calls) == 1
    assert [e["id"] for e in future_events] == ["ev-future-dt", "ev-future-allday", "ev-unparseable"]


def test_parking_image_upload_public_serving_rbac_and_arrival_status(phase2_env):
    TestingSession, tmp_path, admin_client, emp_client, public_client = phase2_env

    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    jpeg_bytes = b"\xff\xd8\xff\xe0" + b"\x00\x10JFIF\x00\x01" + b"\x00" * 32
    webp_bytes = b"RIFF\x24\x00\x00\x00WEBP" + b"\x00" * 24

    # RBAC: unauthenticated -> 401, employee -> 403 on settings endpoints
    assert public_client.get("/api/settings/parking-image").status_code == 401
    assert (
        public_client.post(
            "/api/settings/parking-image",
            files={"file": ("parking.png", png_bytes, "image/png")},
        ).status_code
        == 401
    )
    assert public_client.delete("/api/settings/parking-image").status_code == 401

    assert emp_client.get("/api/settings/parking-image").status_code == 403
    assert (
        emp_client.post(
            "/api/settings/parking-image",
            files={"file": ("parking.png", png_bytes, "image/png")},
        ).status_code
        == 403
    )
    assert emp_client.delete("/api/settings/parking-image").status_code == 403

    # Absent state: settings returns empty URL, public GET/HEAD returns 404, delete is idempotent 200
    init_res = admin_client.get("/api/settings/parking-image")
    assert init_res.status_code == 200
    assert init_res.json() == {"parkingImageUrl": "", "hasParkingImage": False}

    assert public_client.get("/api/public/parking-image").status_code == 404
    assert public_client.head("/api/public/parking-image").status_code == 404
    assert emp_client.get("/api/public/parking-image").status_code == 404

    del_absent = admin_client.delete("/api/settings/parking-image")
    assert del_absent.status_code == 200
    assert del_absent.json() == {"status": "ok", "parkingImageUrl": "", "hasParkingImage": False}

    # Create a booking and arrival invite to verify /api/arrival/status integration
    tz_hobart = ZoneInfo("Australia/Hobart")
    start_dt = datetime.now(tz_hobart) + timedelta(minutes=15)
    end_dt = start_dt + timedelta(hours=1)
    invite_res = admin_client.post(
        "/api/arrival/admin/bookings/bk-parking/invite",
        json={
            "summary": "Jordan - Massage (Tori)",
            "customerPhone": "+61433000111",
            "smsAccountKey": "primary",
            "startTime": start_dt.isoformat(),
            "endTime": end_dt.isoformat(),
        },
    )
    assert invite_res.status_code == 200
    invite_token = urlparse(invite_res.json()["link"]).path.rsplit("/", 1)[-1]

    status_absent = public_client.post("/api/arrival/status", json={"inviteToken": invite_token})
    assert status_absent.status_code == 200
    assert status_absent.json()["parkingImageUrl"] == ""

    # Validation: 415 for non-image/GIF, 413 for > 5 MB
    assert (
        admin_client.post(
            "/api/settings/parking-image",
            files={"file": ("fake.jpg", b"not-an-image", "image/jpeg")},
        ).status_code
        == 415
    )
    assert (
        admin_client.post(
            "/api/settings/parking-image",
            files={"file": ("anim.gif", b"GIF89a" + b"\x00" * 20, "image/gif")},
        ).status_code
        == 415
    )
    oversized = b"\x89PNG\r\n\x1a\n" + b"\x00" * (5 * 1024 * 1024)
    assert (
        admin_client.post(
            "/api/settings/parking-image",
            files={"file": ("huge.png", oversized, "image/png")},
        ).status_code
        == 413
    )

    # Upload PNG with misleading filename -> stored as parking_image.png
    up_png = admin_client.post(
        "/api/settings/parking-image",
        files={"file": ("misleading.txt", png_bytes, "text/plain")},
    )
    assert up_png.status_code == 200
    png_body = up_png.json()
    assert png_body["status"] == "ok"
    assert png_body["hasParkingImage"] is True
    assert png_body["parkingImageUrl"].startswith("/api/public/parking-image?v=")

    png_path = tmp_path / "static" / "parking_image.png"
    meta_path = tmp_path / "parking_image.json"
    assert png_path.is_file()
    assert png_path.read_bytes() == png_bytes
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["filename"] == "parking_image.png"
    assert meta["mediaType"] == "image/png"
    assert meta["updatedAt"]

    # Public GET/HEAD & Employee GET return 200 with Cache-Control: no-store
    pub_get = public_client.get("/api/public/parking-image")
    assert pub_get.status_code == 200
    assert pub_get.content == png_bytes
    assert pub_get.headers["content-type"].startswith("image/png")
    assert "no-store" in pub_get.headers.get("cache-control", "")

    pub_head = public_client.head("/api/public/parking-image")
    assert pub_head.status_code == 200
    assert "no-store" in pub_head.headers.get("cache-control", "")

    emp_get = emp_client.get("/api/public/parking-image")
    assert emp_get.status_code == 200
    assert emp_get.content == png_bytes

    # GET /api/settings/parking-image and POST /api/arrival/status reflect the uploaded URL
    assert admin_client.get("/api/settings/parking-image").json() == {
        "parkingImageUrl": png_body["parkingImageUrl"],
        "hasParkingImage": True,
    }
    status_present = public_client.post("/api/arrival/status", json={"inviteToken": invite_token})
    assert status_present.status_code == 200
    assert status_present.json()["parkingImageUrl"] == png_body["parkingImageUrl"]

    # Upload JPEG -> unlinks stale PNG and stores parking_image.jpg
    up_jpg = admin_client.post(
        "/api/settings/parking-image",
        files={"file": ("lot.jpg", jpeg_bytes, "image/jpeg")},
    )
    assert up_jpg.status_code == 200
    assert not png_path.exists()
    jpg_path = tmp_path / "static" / "parking_image.jpg"
    assert jpg_path.is_file()
    assert jpg_path.read_bytes() == jpeg_bytes

    # Upload WebP -> unlinks stale JPEG and stores parking_image.webp
    up_webp = admin_client.post(
        "/api/settings/parking-image",
        files={"file": ("lot.webp", webp_bytes, "image/webp")},
    )
    assert up_webp.status_code == 200
    assert not jpg_path.exists()
    webp_path = tmp_path / "static" / "parking_image.webp"
    assert webp_path.is_file()
    assert webp_path.read_bytes() == webp_bytes

    # Delete removes image + metadata, restores 404 on public and "" on arrival status
    del_res = admin_client.delete("/api/settings/parking-image")
    assert del_res.status_code == 200
    assert del_res.json() == {"status": "ok", "parkingImageUrl": "", "hasParkingImage": False}
    assert not webp_path.exists()
    assert not meta_path.exists()
    assert public_client.get("/api/public/parking-image").status_code == 404
    assert public_client.post("/api/arrival/status", json={"inviteToken": invite_token}).json()["parkingImageUrl"] == ""


def test_quick_reply_image_upload_delete_rbac_and_public_serving(phase2_env):
    TestingSession, tmp_path, admin_client, emp_client, public_client = phase2_env

    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    jpeg_bytes = b"\xff\xd8\xff\xe0" + b"\x00\x10JFIF\x00\x01" + b"\x00" * 32

    # Unauthenticated blocked (401)
    assert (
        public_client.post(
            "/api/arrival/admin/quick-replies/0/image",
            files={"file": ("slot0.png", png_bytes, "image/png")},
        ).status_code
        == 401
    )
    assert public_client.delete("/api/arrival/admin/quick-replies/0/image").status_code == 401

    # Absent public GET/HEAD -> 404
    assert public_client.get("/api/public/arrival-quick-reply-image/0").status_code == 404
    assert public_client.head("/api/public/arrival-quick-reply-image/0").status_code == 404

    # Slot out of range -> 422 (admin) / 403 (employee RBAC regex only allows 0-5)
    assert (
        admin_client.post(
            "/api/arrival/admin/quick-replies/6/image",
            files={"file": ("slot6.png", png_bytes, "image/png")},
        ).status_code
        == 422
    )
    assert (
        emp_client.post(
            "/api/arrival/admin/quick-replies/6/image",
            files={"file": ("slot6.png", png_bytes, "image/png")},
        ).status_code
        == 403
    )

    # Validation: unsupported type (415) and oversized > 5 MB (413)
    assert (
        emp_client.post(
            "/api/arrival/admin/quick-replies/0/image",
            files={"file": ("bad.txt", b"not-an-image", "text/plain")},
        ).status_code
        == 415
    )
    assert (
        emp_client.post(
            "/api/arrival/admin/quick-replies/0/image",
            files={"file": ("big.png", b"\x89PNG\r\n\x1a\n" + b"0" * (5 * 1024 * 1024 + 1), "image/png")},
        ).status_code
        == 413
    )

    # Employee allowed to upload image for slot 2
    up_res = emp_client.post(
        "/api/arrival/admin/quick-replies/2/image",
        files={"file": ("door.png", png_bytes, "image/png")},
    )
    assert up_res.status_code == 200
    up_body = up_res.json()
    assert up_body["status"] == "ok"
    assert up_body["slot"] == 2
    assert up_body["imageUrl"].startswith("/api/public/arrival-quick-reply-image/2?v=")
    assert up_body["arrivalQuickReplies"][2]["imageUrl"] == up_body["imageUrl"]
    assert "imageUrl" not in up_body["arrivalQuickReplies"][0]

    # GET /api/employee/app-config reflects hydrated imageUrl only for slot 2
    cfg_res = emp_client.get("/api/user/app-config")
    assert cfg_res.status_code == 200
    replies = cfg_res.json()["arrivalQuickReplies"]
    assert replies[2]["imageUrl"] == up_body["imageUrl"]
    assert "imageUrl" not in replies[0]

    # config_updated SSE event emitted
    with TestingSession() as db:
        ev = (
            db.query(UserAppEvent)
            .filter(UserAppEvent.event_type == "config_updated")
            .order_by(UserAppEvent.id.desc())
            .first()
        )
        assert ev is not None

    # Public GET/HEAD and employee GET return 200 with Cache-Control: no-store
    pub_get = public_client.get("/api/public/arrival-quick-reply-image/2")
    assert pub_get.status_code == 200
    assert pub_get.content == png_bytes
    assert "no-store" in pub_get.headers.get("cache-control", "")

    pub_head = public_client.head("/api/public/arrival-quick-reply-image/2")
    assert pub_head.status_code == 200
    assert "no-store" in pub_head.headers.get("cache-control", "")

    assert emp_client.get("/api/public/arrival-quick-reply-image/2").status_code == 200

    # Replace with JPEG -> removes stale PNG
    rep_res = admin_client.post(
        "/api/arrival/admin/quick-replies/2/image",
        files={"file": ("door.jpg", jpeg_bytes, "image/jpeg")},
    )
    assert rep_res.status_code == 200
    assert not (tmp_path / "static" / "quick_reply_2.png").exists()
    assert (tmp_path / "static" / "quick_reply_2.jpg").read_bytes() == jpeg_bytes

    # Employee allowed to delete (idempotent 200)
    del_res = emp_client.delete("/api/arrival/admin/quick-replies/2/image")
    assert del_res.status_code == 200
    del_body = del_res.json()
    assert del_body["status"] == "ok"
    assert del_body["slot"] == 2
    assert del_body["imageUrl"] == ""
    assert "imageUrl" not in del_body["arrivalQuickReplies"][2]
    assert public_client.get("/api/public/arrival-quick-reply-image/2").status_code == 404

    del_again = emp_client.delete("/api/arrival/admin/quick-replies/2/image")
    assert del_again.status_code == 200


def test_arrival_chat_quick_reply_mms_fail_closed_and_snapshot(phase2_env, monkeypatch):
    TestingSession, tmp_path, admin_client, emp_client, public_client = phase2_env

    png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    tz_hobart = ZoneInfo("Australia/Hobart")
    start_dt = datetime.now(tz_hobart) + timedelta(minutes=15)
    end_dt = start_dt + timedelta(hours=1)

    invite_res = admin_client.post(
        "/api/arrival/admin/bookings/bk-mms/invite",
        json={
            "summary": "Alex - Massage (Tori)",
            "customerPhone": "+61433888999",
            "smsAccountKey": "primary",
            "startTime": start_dt.isoformat(),
            "endTime": end_dt.isoformat(),
        },
    )
    assert invite_res.status_code == 200
    token = urlparse(invite_res.json()["link"]).path.rsplit("/", 1)[1]
    sess_id = invite_res.json()["session"]["id"]

    assert public_client.post("/api/arrival/activate", json={"inviteToken": token}).status_code == 200

    # Upload image for quick-reply slot 1
    up_res = emp_client.post(
        "/api/arrival/admin/quick-replies/1/image",
        files={"file": ("entry.png", png_bytes, "image/png")},
    )
    assert up_res.status_code == 200

    # 1. Fail-closed: send_mms returns error -> 502, NO DB message, NO orphan snapshot
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_mms",
        lambda *_a, **_kw: {"status": "error", "provider": "android_gateway", "code": 502, "detail": "MMS failed +61433888999"},
    )
    fail_res = emp_client.post(
        f"/api/arrival/admin/sessions/{sess_id}/messages",
        json={"text": "Use side gate", "quickReplySlot": 1},
    )
    assert fail_res.status_code == 502
    assert "+61433888999" not in fail_res.json()["detail"]

    with TestingSession() as db:
        provider_texts = [
            row.text
            for row in db.query(ArrivalChatMessage)
            .filter(ArrivalChatMessage.session_id == sess_id, ArrivalChatMessage.sender == "provider")
            .all()
        ]
        assert "Use side gate" not in provider_texts
    chat_dir = tmp_path / "static" / "arrival_chat"
    assert not chat_dir.exists() or list(chat_dir.iterdir()) == []

    # 2. Success: send_mms succeeds -> persists snapshot, sets imageUrl, serves publicly even after slot deletion
    sent_mms = []
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_mms",
        lambda phone, text, attachments, **kw: sent_mms.append((phone, text, attachments)) or {"status": "success", "provider": "android_gateway"},
    )
    ok_res = emp_client.post(
        f"/api/arrival/admin/sessions/{sess_id}/messages",
        json={"text": "Use side gate", "quickReplySlot": 1},
    )
    assert ok_res.status_code == 200
    msg_body = ok_res.json()["message"]
    msg_id = msg_body["id"]
    expected_url = f"/api/public/arrival-chat-image/{msg_id}"
    assert msg_body["imageUrl"] == expected_url
    assert len(sent_mms) == 1
    assert sent_mms[0][0] == "+61433888999"
    assert sent_mms[0][1] == "Use side gate"
    assert sent_mms[0][2][0]["contentType"] == "image/png"
    assert sent_mms[0][2][0]["name"] == "quick_reply_1.png"

    # Delete quick-reply slot 1 image; immutable chat snapshot must remain intact
    assert emp_client.delete("/api/arrival/admin/quick-replies/1/image").status_code == 200

    pub_chat_img = public_client.get(expected_url)
    assert pub_chat_img.status_code == 200
    assert pub_chat_img.content == png_bytes
    assert "no-store" in pub_chat_img.headers.get("cache-control", "")
    assert public_client.head(expected_url).status_code == 200
    assert emp_client.get(expected_url).status_code == 200
    assert public_client.get("/api/public/arrival-chat-image/00000000-0000-0000-0000-000000000000").status_code == 404

    # 3. Slot without image falls back to send_sms and empty imageUrl
    sent_sms = []
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_sms",
        lambda phone, text, **kw: sent_sms.append((phone, text)) or {"status": "success", "provider": "android_gateway"},
    )
    plain_res = emp_client.post(
        f"/api/arrival/admin/sessions/{sess_id}/messages",
        json={"text": "Almost ready", "quickReplySlot": 0},
    )
    assert plain_res.status_code == 200
    assert plain_res.json()["message"]["imageUrl"] == ""
    assert len(sent_sms) == 1


