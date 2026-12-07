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
from backend.models.domain import (
    ArrivalCallSession,
    ArrivalChatMessage,
    ArrivalSession,
    CalendarEvent,
    EmployeeAppEvent,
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
    monkeypatch.setattr(main, "EMPLOYEE_APP_CONFIG_PATH", str(tmp_path / "employee_app_config.json"))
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
        "/api/settings/employee-app",
        json={
            "employeeEnabled": True,
            "employeeUsername": "staff",
            "employeePassword": "staff-pw-test",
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

    # Status returns 200 OK with immediate windowState == "open", allowCallBeforeCheckin, and service-fallback amount
    st = public_client.post("/api/arrival/status", json={"inviteToken": token})
    assert st.status_code == 200
    st_json = st.json()
    assert st_json["windowState"] == "open"
    assert st_json["windowOpensAt"] is not None
    assert st_json["canCheckIn"] is True
    assert st_json["canModifyBooking"] is True
    assert st_json["allowCallBeforeCheckin"] is False
    assert st_json["booking"]["amount"] == 195
    assert "customerPhone" not in st_json["booking"]
    assert st_json["arrivalAddress"] == ""
    assert st_json["arrivalParkingInstructions"] == ""
    assert st_json["arrivalGoogleMapsUrl"] == ""
    assert "don't close this window" in st_json["arrivalWelcomeMessage"]

    # Invalid arrivalGoogleMapsUrl is rejected with 422
    bad_maps = admin_client.post(
        "/api/settings/employee-app",
        json={
            "employeeEnabled": True,
            "employeeUsername": "staff",
            "arrivalGoogleMapsUrl": "javascript:alert(1)",
        },
    )
    assert bad_maps.status_code == 422

    # Valid arrival settings populate status payload (including auto Maps URL & unredacted parking code)
    good_cfg = admin_client.post(
        "/api/settings/employee-app",
        json={
            "employeeEnabled": True,
            "employeeUsername": "staff",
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

    # Immediate check-in succeeds and inserts welcome message once
    act_now = public_client.post("/api/arrival/activate", json={"inviteToken": token})
    assert act_now.status_code == 200
    act_json = act_now.json()
    assert act_json["alreadyActivated"] is False
    msgs = act_json["session"]["messages"]
    provider_msgs = [m for m in msgs if m["sender"] == "provider"]
    system_msgs = [m for m in msgs if m["sender"] == "system"]
    assert len(system_msgs) == 1
    assert system_msgs[0]["text"] == "Customer has arrived."
    assert len(provider_msgs) == 1
    assert provider_msgs[0]["text"] == "Welcome! Head to the lobby and I will buzz you in."

    # Idempotent re-activation does not duplicate welcome message
    act_again = public_client.post("/api/arrival/activate", json={"inviteToken": token})
    assert act_again.status_code == 200
    assert act_again.json()["alreadyActivated"] is True
    assert len([m for m in act_again.json()["session"]["messages"] if m["sender"] == "provider"]) == 1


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
    assert f"/a/{tok1}" in wake_sent[0][1]

    # 3. Glare guard: conflicting offer while ringing returns 409!
    glare_res = public_client.post(
        f"/api/arrival/client/{sid1}/call/offer",
        headers={"Authorization": f"Arrival {tok1}"},
        json={"sdp": "v=0\r\no=client 1 1 IN IP4 127.0.0.1\r\n", "type": "offer"},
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

    # 6. Client is now online (client_last_seen_at updated <15s ago) -> Client initiates call and 45s ring timeout expires to "missed"
    c_offer = public_client.post(
        f"/api/arrival/client/{sid1}/call/offer",
        headers={"Authorization": f"Arrival {tok1}"},
        json={"sdp": "v=0\r\no=client 3 3 IN IP4 127.0.0.1\r\n", "type": "offer"},
    )
    assert c_offer.status_code == 200
    c_call_id = c_offer.json()["call"]["id"]

    with TestingSession() as db:
        row = db.query(ArrivalCallSession).filter(ArrivalCallSession.id == c_call_id).one()
        row.created_at = datetime.utcnow() - timedelta(seconds=46)
        db.commit()

    poll_after_timeout = emp_client.get(f"/api/arrival/admin/sessions/{sid1}/call")
    assert poll_after_timeout.status_code == 200
    assert poll_after_timeout.json()["call"]["status"] == "missed"


def test_call_gating_strictly_requires_checkin_and_blocks_pre_checkin_offer(phase2_env):
    _, _, admin_client, _, public_client = phase2_env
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

    # Client call offer before check-in is rejected with 409
    pre_offer = public_client.post(
        f"/api/arrival/client/{sid}/call/offer",
        headers={"Authorization": f"Arrival {tok}"},
        json={"sdp": "v=0\r\no=client 1 1 IN IP4 127.0.0.1\r\n", "type": "offer"},
    )
    assert pre_offer.status_code == 409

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
            db.query(EmployeeAppEvent)
            .filter(EmployeeAppEvent.event_type == "booking_rescheduled")
            .order_by(EmployeeAppEvent.id.desc())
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

    emp_cfg = emp_client.get("/api/employee/app-config").json()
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
        "/api/settings/employee-app",
        json={
            "employeeEnabled": True,
            "employeeUsername": "staff",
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
        "/api/settings/employee-app",
        json={
            "employeeEnabled": True,
            "employeeUsername": "staff",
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
