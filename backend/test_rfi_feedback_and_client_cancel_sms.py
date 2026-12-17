"""Tests for AI correction feedback HTTP flow, Tori forwarded RFI flow, and client cancel/reschedule SMS mirroring."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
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
    ArrivalSession,
    CalendarEvent,
    Message,
    Thread,
    ThreadEvent,
)
from backend.services.arrival_service import _hash_arrival_token


@pytest.fixture
def isolated_env(monkeypatch, tmp_path):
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
    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "KNOWLEDGE_DIR", str(tmp_path))
    monkeypatch.setattr(main, "USER_APP_CONFIG_PATH", str(tmp_path / "user_app_config.json"))
    monkeypatch.setattr(main, "AVAILABILITY_CONFIG_PATH", str(tmp_path / "availability_config.json"))
    monkeypatch.setattr(main, "WORKING_HOURS_PATH", str(tmp_path / "working_hours.json"))
    monkeypatch.setattr(main.calendar_service, "service", None)
    monkeypatch.setattr(main, "AUTH_USERNAME", "admin")
    monkeypatch.setattr(main, "AUTH_PASSWORD", "super-secret-admin")

    yield TestingSession, tmp_path
    main.app.dependency_overrides.clear()


def _login_admin(client: TestClient) -> None:
    res = client.post("/api/auth/login", json={"username": "admin", "password": "super-secret-admin"})
    assert res.status_code == 200
    assert res.json()["role"] == "admin"


def _login_user(admin_client: TestClient) -> TestClient:
    save_res = admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "tori",
            "userPassword": "tori-secret-password",
        },
    )
    assert save_res.status_code == 200
    user_client = TestClient(main.app)
    login_res = user_client.post(
        "/api/auth/login",
        json={"username": "tori", "password": "tori-secret-password"},
    )
    assert login_res.status_code == 200
    assert login_res.json()["role"] == "user"
    return user_client


def test_http_message_correction_persists_to_learned_information_even_with_time_or_price(
    isolated_env, monkeypatch
):
    TestingSession, tmp_path = isolated_env
    db = TestingSession()
    now = datetime.utcnow()
    thread = Thread(
        id="thread-corr-1",
        customer_phone="+61412345678",
        sms_account_key="primary",
        state="auto-reply",
        priority="medium",
        sla_due_at=now + timedelta(hours=1),
        unread_count=0,
        created_at=now,
        updated_at=now,
    )
    customer_msg = Message(
        id="cust-corr-1",
        thread_id=thread.id,
        role="customer",
        text="Are you free at 3pm and how much is 1 hour?",
        at=now - timedelta(minutes=2),
    )
    ai_msg = Message(
        id="ai-corr-1",
        thread_id=thread.id,
        role="system",
        text="Check my bio page for details.",
        at=now - timedelta(minutes=1),
    )
    ai_msg_id = ai_msg.id
    db.add_all([thread, customer_msg, ai_msg])
    db.commit()
    db.close()

    client = TestClient(main.app)
    _login_admin(client)

    res = client.post(
        f"/api/messages/{ai_msg_id}/corrections",
        json={
            "correction": "Never send them to the bio page for 1 hour pricing ($350) or 3pm availability—state it directly.",
            "suggested_reply": "I'm free at 3pm today and 1 hour is $350. Would you like to book?",
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "queued"
    assert body["reviewStatus"] != "not_saved"
    assert body["learningId"]
    assert body["draftMessageId"]

    learned_file = tmp_path / main.LEARNED_INFORMATION_FILENAME
    assert learned_file.exists()
    entries = [json.loads(line) for line in learned_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    matching = [e for e in entries if e["id"] == body["learningId"]]
    assert len(matching) == 1
    assert matching[0]["source_type"] == "ai_response_correction"
    assert matching[0]["source_message_id"] == ai_msg_id
    saved_text = (matching[0].get("owner_guidance") or matching[0].get("text") or "").lower()
    assert "bio page" in saved_text


def test_user_can_list_scrubbed_information_requests_and_respond(isolated_env, monkeypatch):
    TestingSession, tmp_path = isolated_env
    db = TestingSession()
    now = datetime.utcnow()
    tz_hobart = ZoneInfo("Australia/Hobart")
    start_local = (datetime.now(tz_hobart) + timedelta(hours=3)).replace(tzinfo=None)

    thread = Thread(
        id="thread-rfi-user-1",
        customer_phone="+61499888777",
        sms_account_key="primary",
        state="needs-review",
        priority="medium",
        sla_due_at=now + timedelta(hours=1),
        unread_count=1,
        created_at=now,
        updated_at=now,
    )
    booking = CalendarEvent(
        id="booking-rfi-user-1",
        thread_id=thread.id,
        customer_phone=thread.customer_phone,
        sms_account_key="primary",
        summary="Alex Smith - 1hr Session",
        start_time=start_local,
        end_time=start_local + timedelta(hours=1),
        status="scheduled",
    )
    cust_msg = Message(
        id="cust-rfi-user-1",
        thread_id=thread.id,
        role="customer",
        text="Hey, call me on 0499 888 777—do you offer Greek?",
        provider_message_id="prov-rfi-1",
        at=now,
    )
    req_event = ThreadEvent(
        id="req-event-user-1",
        thread_id=thread.id,
        type="information-request",
        meta=json.dumps({
            "reason": "Client +61499888777 asked about an unlisted extra.",
            "status": "pending",
            "customer_message_id": cust_msg.id,
        }),
        at=now,
    )
    req_event_id = req_event.id
    db.add_all([thread, booking, cust_msg, req_event])
    db.commit()
    db.close()

    admin_client = TestClient(main.app)
    _login_admin(admin_client)
    user_client = _login_user(admin_client)

    list_res = user_client.get("/api/appointment-assistant/information-requests")
    assert list_res.status_code == 200, list_res.text
    list_body = list_res.json()
    assert len(list_body["items"]) == 1
    item = list_body["items"][0]
    assert item["requestEventId"] == req_event_id
    assert item["clientName"] == "Alex"
    assert "threadId" not in item
    assert "customerPhone" not in item
    assert "0499 888 777" not in item["question"]
    assert "+61499888777" not in item["reason"]
    assert "[redacted-phone]" in item["question"]

    monkeypatch.setattr(main, "classify_knowledge_entries", lambda entries: {
        entries[0]["id"]: {
            "scope": "primary",
            "category": "service_specific",
            "retrieval_enabled": True,
            "classification_status": "classified",
            "classification_version": 1,
        },
    })
    monkeypatch.setattr(main, "generate_information_request_content", lambda *_args: {
        "customer_reply": "No, I don't offer that extra, sorry!",
        "knowledge_summary": "That extra is not offered.",
    })
    sent_sms = []
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_sms",
        lambda phone, text, idempotency_key, account_key="primary": sent_sms.append((phone, text, account_key)) or {},
    )
    monkeypatch.setattr(main.mobilemessage_service, "delivery_error", lambda _r: None)

    resp = user_client.post(
        f"/api/appointment-assistant/information-requests/{req_event_id}/respond",
        json={"answer": "No, I don't offer that extra."},
    )
    assert resp.status_code == 200, resp.text
    resp_body = resp.json()
    assert resp_body["status"] == "success"
    assert resp_body["knowledgeSaved"] is True
    assert resp_body["replySent"] is True
    assert "threadId" not in resp_body
    assert "customerPhone" not in resp_body
    assert sent_sms == [("+61499888777", "No, I don't offer that extra, sorry!", "primary")]

    # Should now be resolved and no longer in pending list
    after_res = user_client.get("/api/appointment-assistant/information-requests")
    assert after_res.status_code == 200
    assert after_res.json()["items"] == []

    learned_file = tmp_path / main.LEARNED_INFORMATION_FILENAME
    assert learned_file.exists()


def test_admin_can_delete_forwarded_information_request_and_clears_needs_review(isolated_env):
    TestingSession, _ = isolated_env
    db = TestingSession()
    now = datetime.utcnow()

    thread = Thread(
        id="thread-rfi-del-admin-1",
        customer_phone="+61488777666",
        sms_account_key="primary",
        state="needs-review",
        priority="medium",
        sla_due_at=now + timedelta(hours=1),
        unread_count=1,
        created_at=now,
        updated_at=now,
    )
    cust_msg = Message(
        id="cust-rfi-del-admin-1",
        thread_id=thread.id,
        role="customer",
        text="Do you have parking on site?",
        at=now,
    )
    req_event = ThreadEvent(
        id="req-event-del-admin-1",
        thread_id=thread.id,
        type="information-request",
        meta=json.dumps({
            "reason": "Needs parking details.",
            "status": "pending",
            "customer_message_id": cust_msg.id,
        }),
        at=now,
    )
    thread_id = thread.id
    req_event_id = req_event.id
    db.add_all([thread, cust_msg, req_event])
    db.commit()
    db.close()

    admin_client = TestClient(main.app)
    _login_admin(admin_client)

    before = admin_client.get("/api/appointment-assistant/information-requests")
    assert before.status_code == 200
    assert [item["requestEventId"] for item in before.json()["items"]] == [req_event_id]

    del_res = admin_client.delete(f"/api/appointment-assistant/information-requests/{req_event_id}")
    assert del_res.status_code == 200, del_res.text
    assert del_res.json() == {"ok": True, "requestEventId": req_event_id}

    after = admin_client.get("/api/appointment-assistant/information-requests")
    assert after.status_code == 200
    assert after.json()["items"] == []

    check_db = TestingSession()
    updated_thread = check_db.query(Thread).filter(Thread.id == thread_id).first()
    assert updated_thread is not None
    assert updated_thread.state == "auto-reply"
    check_db.close()


def test_user_cannot_delete_forwarded_information_request(isolated_env):
    TestingSession, _ = isolated_env
    db = TestingSession()
    now = datetime.utcnow()

    thread = Thread(
        id="thread-rfi-del-user-1",
        customer_phone="+61477666555",
        sms_account_key="primary",
        state="needs-review",
        priority="medium",
        sla_due_at=now + timedelta(hours=1),
        unread_count=1,
        created_at=now,
        updated_at=now,
    )
    cust_msg = Message(
        id="cust-rfi-del-user-1",
        thread_id=thread.id,
        role="customer",
        text="Can I pay with card?",
        at=now,
    )
    req_event = ThreadEvent(
        id="req-event-del-user-1",
        thread_id=thread.id,
        type="information-request",
        meta=json.dumps({
            "reason": "Needs payment info.",
            "status": "pending",
            "customer_message_id": cust_msg.id,
        }),
        at=now,
    )
    thread_id = thread.id
    req_event_id = req_event.id
    db.add_all([thread, cust_msg, req_event])
    db.commit()
    db.close()

    admin_client = TestClient(main.app)
    _login_admin(admin_client)
    user_client = _login_user(admin_client)

    del_res = user_client.delete(f"/api/appointment-assistant/information-requests/{req_event_id}")
    assert del_res.status_code == 403, del_res.text

    still_there = user_client.get("/api/appointment-assistant/information-requests")
    assert still_there.status_code == 200
    assert [item["requestEventId"] for item in still_there.json()["items"]] == [req_event_id]

    check_db = TestingSession()
    unchanged_thread = check_db.query(Thread).filter(Thread.id == thread_id).first()
    assert unchanged_thread is not None
    assert unchanged_thread.state == "needs-review"
    check_db.close()


def test_arrival_cancel_sends_confirmation_sms_and_mirrors_into_thread_when_thread_id_is_null(
    isolated_env, monkeypatch
):
    TestingSession, _ = isolated_env
    db = TestingSession()
    now = datetime.utcnow()
    tz_hobart = ZoneInfo("Australia/Hobart")
    start_local = (datetime.now(tz_hobart) + timedelta(hours=4)).replace(minute=0, second=0, microsecond=0, tzinfo=None)
    invite_token = "CancelTok12345"

    thread = Thread(
        id="thread-cancel-1",
        customer_phone="+61411222333",
        sms_account_key="primary",
        state="auto-reply",
        priority="medium",
        sla_due_at=now + timedelta(hours=1),
        unread_count=0,
        created_at=now,
        updated_at=now,
    )
    booking = CalendarEvent(
        id="booking-cancel-1",
        thread_id=None,
        customer_phone="+61411222333",
        sms_account_key="primary",
        summary="Jamie - 1hr Session",
        start_time=start_local,
        end_time=start_local + timedelta(hours=1),
        status="scheduled",
    )
    session = ArrivalSession(
        id="session-cancel-1",
        booking_id=booking.id,
        thread_id=None,  # Deliberately null to exercise find_thread_by_phone fallback
        sms_account_key="primary",
        invite_token_hash=_hash_arrival_token(invite_token),
        status="invited",
        expires_at=now + timedelta(hours=12),
        created_at=now,
        last_activity_at=now,
    )
    thread_id = thread.id
    session_id = session.id
    db.add_all([thread, booking, session])
    db.commit()
    db.close()

    sent_sms = []
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_sms",
        lambda phone, text, idempotency_key, account_key="primary": sent_sms.append((phone, text, idempotency_key, account_key)) or {"results": [{"status": "success"}]},
    )
    monkeypatch.setattr(main.mobilemessage_service, "delivery_error", lambda _r: None)

    client = TestClient(main.app)
    res = client.post("/api/arrival/cancel", json={"inviteToken": invite_token})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "cancelled"
    assert body["smsSent"] is True
    assert len(sent_sms) == 1
    assert sent_sms[0][0] == "+61411222333"
    assert "Hi Jamie" in sent_sms[0][1]
    assert "cancelled as requested" in sent_sms[0][1]
    assert sent_sms[0][2] == f"arrival-cancel:{session_id}"

    check_db = TestingSession()
    mirrored = check_db.query(Message).filter(Message.thread_id == thread_id, Message.role == "agent").all()
    assert len(mirrored) == 1
    assert "cancelled as requested" in mirrored[0].text
    cancel_events = check_db.query(ThreadEvent).filter(ThreadEvent.thread_id == thread_id, ThreadEvent.type == "booking-cancelled").all()
    assert len(cancel_events) == 1
    check_db.close()


def test_arrival_reschedule_mirrors_sms_into_thread_when_thread_id_is_null(
    isolated_env, monkeypatch
):
    TestingSession, _ = isolated_env
    db = TestingSession()
    now = datetime.utcnow()
    tz_hobart = ZoneInfo("Australia/Hobart")
    start_local = (datetime.now(tz_hobart) + timedelta(hours=4)).replace(minute=0, second=0, microsecond=0, tzinfo=None)
    new_start_aware = (datetime.now(tz_hobart) + timedelta(hours=6)).replace(minute=0, second=0, microsecond=0)
    invite_token = "ReschedTok1234"

    thread = Thread(
        id="thread-resched-1",
        customer_phone="+61422333444",
        sms_account_key="primary",
        state="auto-reply",
        priority="medium",
        sla_due_at=now + timedelta(hours=1),
        unread_count=0,
        created_at=now,
        updated_at=now,
    )
    booking = CalendarEvent(
        id="booking-resched-1",
        thread_id=None,
        customer_phone="+61422333444",
        sms_account_key="primary",
        summary="Sam - 1hr Session",
        start_time=start_local,
        end_time=start_local + timedelta(hours=1),
        status="scheduled",
        reschedule_count=0,
    )
    session = ArrivalSession(
        id="session-resched-1",
        booking_id=booking.id,
        thread_id=None,  # Deliberately null to exercise find_thread_by_phone fallback
        sms_account_key="primary",
        invite_token_hash=_hash_arrival_token(invite_token),
        status="invited",
        expires_at=now + timedelta(hours=12),
        created_at=now,
        last_activity_at=now,
    )
    thread_id = thread.id
    db.add_all([thread, booking, session])
    db.commit()
    db.close()

    monkeypatch.setattr(main, "booking_availability_error", lambda *_args, **_kwargs: None)
    sent_sms = []
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_sms",
        lambda phone, text, idempotency_key, account_key="primary": sent_sms.append((phone, text, idempotency_key, account_key)) or {"results": [{"status": "success"}]},
    )
    monkeypatch.setattr(main.mobilemessage_service, "delivery_error", lambda _r: None)

    client = TestClient(main.app)
    res = client.post(
        "/api/arrival/reschedule",
        json={
            "inviteToken": invite_token,
            "startTime": new_start_aware.isoformat(),
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "rescheduled"
    assert body["smsSent"] is True
    assert len(sent_sms) == 1
    assert sent_sms[0][0] == "+61422333444"
    assert "rescheduled to" in sent_sms[0][1]

    check_db = TestingSession()
    mirrored = check_db.query(Message).filter(Message.thread_id == thread_id, Message.role == "agent").all()
    assert len(mirrored) == 1
    assert "rescheduled to" in mirrored[0].text
    resched_events = check_db.query(ThreadEvent).filter(ThreadEvent.thread_id == thread_id, ThreadEvent.type == "booking-rescheduled").all()
    assert len(resched_events) == 1
    check_db.close()


@pytest.mark.parametrize("thread_state", ["auto-reply", "resolved"])
def test_respond_to_rfi_when_thread_moved_out_of_needs_review_saves_knowledge_and_skips_sms(
    isolated_env, monkeypatch, thread_state
):
    TestingSession, tmp_path = isolated_env
    db = TestingSession()
    now = datetime.utcnow()

    thread = Thread(
        id=f"thread-rfi-stale-{thread_state}",
        customer_phone="+61488111222",
        sms_account_key="primary",
        state=thread_state,
        priority="medium",
        sla_due_at=now + timedelta(hours=1),
        unread_count=0,
        created_at=now,
        updated_at=now,
    )
    cust_msg = Message(
        id=f"cust-rfi-stale-{thread_state}",
        thread_id=thread.id,
        role="customer",
        text="Do you have street parking nearby?",
        provider_message_id=f"prov-stale-{thread_state}",
        at=now,
    )
    req_event = ThreadEvent(
        id=f"req-rfi-stale-{thread_state}",
        thread_id=thread.id,
        type="information-request",
        meta=json.dumps({
            "reason": "Client asked about street parking.",
            "status": "pending",
            "customer_message_id": cust_msg.id,
        }),
        at=now,
    )
    thread_id = thread.id
    req_event_id = req_event.id
    db.add_all([thread, cust_msg, req_event])
    db.commit()
    db.close()

    monkeypatch.setattr(main, "classify_knowledge_entries", lambda entries: {
        entries[0]["id"]: {
            "scope": "primary",
            "category": "location_access",
            "retrieval_enabled": True,
            "classification_status": "classified",
            "classification_version": 1,
        },
    })
    sent_sms = []
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_sms",
        lambda phone, text, idempotency_key, account_key="primary": sent_sms.append((phone, text, account_key)) or {},
    )
    monkeypatch.setattr(main.mobilemessage_service, "delivery_error", lambda _r: None)

    admin_client = TestClient(main.app)
    _login_admin(admin_client)
    user_client = _login_user(admin_client)

    # Pending RFI is visible before answering
    before_list = user_client.get("/api/appointment-assistant/information-requests")
    assert before_list.status_code == 200
    assert [item["requestEventId"] for item in before_list.json()["items"]] == [req_event_id]

    resp = user_client.post(
        f"/api/appointment-assistant/information-requests/{req_event_id}/respond",
        json={"answer": "Yes, free 2-hour street parking right out front."},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "saved_only"
    assert body["knowledgeSaved"] is True
    assert body["replySent"] is False
    assert body["message"] == "Saved to learned knowledge for next time (skipped sending SMS because the conversation already moved on)."

    # Zero SMS sent
    assert sent_sms == []

    # Saved to learned_information.jsonl
    learned_path = tmp_path / main.LEARNED_INFORMATION_FILENAME
    assert learned_path.exists()
    entries = [json.loads(line) for line in learned_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert any(
        e.get("id") == req_event_id
        and "free 2-hour street parking" in ((e.get("owner_guidance") or e.get("text") or "").lower())
        for e in entries
    )

    # Disappeared from pending list and marked resolved with saved_only_stale
    after_list = user_client.get("/api/appointment-assistant/information-requests")
    assert after_list.status_code == 200
    assert after_list.json()["items"] == []

    check_db = TestingSession()
    updated_event = check_db.query(ThreadEvent).filter(ThreadEvent.id == req_event_id).one()
    updated_meta = json.loads(updated_event.meta or "{}")
    assert updated_meta["status"] == "resolved"
    assert updated_meta["resolution"] == "saved_only_stale"
    updated_thread = check_db.query(Thread).filter(Thread.id == thread_id).one()
    assert updated_thread.state == thread_state
    check_db.close()
