"""Tests for the Programmable Demo Sandbox, safety guards, and Rachel tool hook."""

from __future__ import annotations

from datetime import datetime, timedelta
import json
from types import SimpleNamespace
from typing import Any, List

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, or_
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.core.database as core_db
import backend.main as main
import backend.routes.ui_agent as ui_agent_routes
import backend.services.appointment_workflow_service as wf_svc
import backend.services.arrival_service as arrival_svc
import backend.services.booking_service as booking_svc
import backend.services.user_service as user_svc
from backend.core.database import Base, get_db
from backend.models.domain import (
    AppointmentWorkflowCase,
    ArrivalChatMessage,
    ArrivalSession,
    CalendarEvent,
    Message,
    Thread,
    ThreadEvent,
    UiAgentToolRun,
    UserAppEvent,
)
from backend.services.arrival_service import session_ids_with_client_messages
from backend.services.demo_sandbox_service import (
    DEMO_BOOKING_1_ID,
    DEMO_BOOKING_2_ID,
    DEMO_EVT_Q_ID,
    DEMO_ID_PREFIX,
    DEMO_PHONE_PREFIX,
    DEMO_SESSION_1_ID,
    DEMO_SESSION_2_ID,
)


@pytest.fixture
def sandbox_env(monkeypatch, tmp_path):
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
    monkeypatch.setattr(main, "USER_APP_CONFIG_PATH", str(tmp_path / "user_app_config.json"))
    monkeypatch.setattr(main, "AUTH_USERNAME", "admin")
    monkeypatch.setattr(main, "AUTH_PASSWORD", "super-secret-admin")
    ui_agent_routes._SESSION_HISTORIES.clear()

    admin_client = TestClient(main.app)
    res = admin_client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "super-secret-admin"},
    )
    assert res.status_code == 200

    save_res = admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "tori",
            "userPassword": "tori-password-123",
        },
    )
    assert save_res.status_code == 200

    user_client = TestClient(main.app)
    login_res = user_client.post(
        "/api/auth/login",
        json={"username": "tori", "password": "tori-password-123"},
    )
    assert login_res.status_code == 200

    anon_client = TestClient(main.app)

    yield admin_client, user_client, anon_client, TestingSession, tmp_path
    ui_agent_routes._SESSION_HISTORIES.clear()
    main.app.dependency_overrides.clear()


def test_demo_sandbox_auth_and_validation(sandbox_env):
    admin_client, user_client, anon_client, _Session, _tmp = sandbox_env

    # Unauthenticated blocked
    assert anon_client.get("/api/demo-sandbox/status").status_code == 401
    assert anon_client.post("/api/demo-sandbox/run", json={"action": "simulate_booking"}).status_code == 401

    # Both admin and user allowed
    r_admin = admin_client.get("/api/demo-sandbox/status")
    assert r_admin.status_code == 200
    assert r_admin.json()["activeDemo"] is False

    r_user = user_client.get("/api/demo-sandbox/status")
    assert r_user.status_code == 200
    assert r_user.json()["activeDemo"] is False

    # Unknown action returns 400
    bad = user_client.post("/api/demo-sandbox/run", json={"action": "drop_everything"})
    assert bad.status_code == 400


def test_demo_sandbox_all_six_actions_and_reset(sandbox_env):
    admin_client, user_client, _anon, TestingSession, _tmp = sandbox_env

    # 1. simulate_booking
    r1 = user_client.post("/api/demo-sandbox/run", json={"action": "simulate_booking"})
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1["ok"] is True
    assert body1["bookingId"] == DEMO_BOOKING_1_ID
    assert body1["sessionId"] == DEMO_SESSION_1_ID
    assert body1["status"]["activeDemo"] is True
    assert body1["status"]["counts"]["bookings"] == 1
    assert body1["status"]["counts"]["arrivalSessions"] == 1

    # 2. simulate_arrival -> creates client ArrivalChatMessage so session_ids_with_client_messages includes it & amount == 300
    r2 = user_client.post("/api/demo-sandbox/run", json={"action": "simulate_arrival"})
    assert r2.status_code == 200
    db = TestingSession()
    try:
        booking1 = db.query(CalendarEvent).filter(CalendarEvent.id == DEMO_BOOKING_1_ID).first()
        session1 = db.query(ArrivalSession).filter(ArrivalSession.id == DEMO_SESSION_1_ID).first()
        assert booking1 is not None
        assert booking1.status == "arrived"
        assert booking1.amount == 300
        assert session1 is not None
        assert session1.status == "active"
        assert session1.activated_at is not None
        client_msg_ids = session_ids_with_client_messages(db, [session1.id])
        assert session1.id in client_msg_ids
    finally:
        db.close()

    # 3. simulate_overlap_arrival
    r3 = admin_client.post("/api/demo-sandbox/run", json={"action": "simulate_overlap_arrival"})
    assert r3.status_code == 200
    db = TestingSession()
    try:
        s1 = db.query(ArrivalSession).filter(ArrivalSession.id == DEMO_SESSION_1_ID).first()
        s2 = db.query(ArrivalSession).filter(ArrivalSession.id == DEMO_SESSION_2_ID).first()
        b2 = db.query(CalendarEvent).filter(CalendarEvent.id == DEMO_BOOKING_2_ID).first()
        assert s1 is not None and s1.room_details_sent_at is not None
        assert s2 is not None and s2.status == "active"
        assert s2.deferred_loud_alert_at is not None
        assert s2.deferred_wait_msg_due_at is None
        assert s2.deferred_ai_reply_due_at is None
        assert b2 is not None and b2.amount == 200
        s2_msgs = db.query(ArrivalChatMessage).filter(ArrivalChatMessage.session_id == s2.id).all()
        senders = {m.sender for m in s2_msgs}
        assert senders == {"client", "provider"}
    finally:
        db.close()

    # 4. simulate_question
    r4 = user_client.post("/api/demo-sandbox/run", json={"action": "simulate_question"})
    assert r4.status_code == 200
    assert r4.json()["requestEventId"] == DEMO_EVT_Q_ID
    assert r4.json()["status"]["counts"]["pendingQuestions"] == 1

    # 5. simulate_end_of_booking
    r5 = admin_client.post("/api/demo-sandbox/run", json={"action": "simulate_end_of_booking"})
    assert r5.status_code == 200
    db = TestingSession()
    try:
        s1 = db.query(ArrivalSession).filter(ArrivalSession.id == DEMO_SESSION_1_ID).first()
        assert s1 is not None
        assert s1.booking_end_alarm_active is True
        assert s1.booking_end_alarm_at is not None
        assert s1.booking_end_alarm_count == 1
    finally:
        db.close()

    # 6. reset_demo -> leaves 0 demo-sandbox-* / demo:* rows behind
    r6 = user_client.post("/api/demo-sandbox/run", json={"action": "reset_demo"})
    assert r6.status_code == 200
    assert r6.json()["status"]["activeDemo"] is False
    assert r6.json()["status"]["counts"] == {
        "bookings": 0,
        "arrivalSessions": 0,
        "pendingQuestions": 0,
    }
    db = TestingSession()
    try:
        assert db.query(CalendarEvent).filter(
            or_(
                CalendarEvent.id.like(f"{DEMO_ID_PREFIX}%"),
                CalendarEvent.customer_phone.like(f"{DEMO_PHONE_PREFIX}%"),
            )
        ).count() == 0
        assert db.query(ArrivalSession).filter(ArrivalSession.id.like(f"{DEMO_ID_PREFIX}%")).count() == 0
        assert db.query(Thread).filter(
            or_(
                Thread.id.like(f"{DEMO_ID_PREFIX}%"),
                Thread.customer_phone.like(f"{DEMO_PHONE_PREFIX}%"),
            )
        ).count() == 0
        assert db.query(AppointmentWorkflowCase).filter(
            AppointmentWorkflowCase.booking_id.like(f"{DEMO_ID_PREFIX}%")
        ).count() == 0
    finally:
        db.close()


def test_demo_question_respond_zero_sms_zero_knowledge_write(sandbox_env, monkeypatch):
    _admin, user_client, _anon, TestingSession, tmp_path = sandbox_env

    sms_calls: List[Any] = []
    knowledge_calls: List[Any] = []

    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_sms",
        lambda *args, **kwargs: sms_calls.append((args, kwargs)),
    )
    monkeypatch.setattr(
        main,
        "save_learned_information",
        lambda *args, **kwargs: knowledge_calls.append((args, kwargs)),
    )

    # Create [DEMO] Question
    r_q = user_client.post("/api/demo-sandbox/run", json={"action": "simulate_question"})
    assert r_q.status_code == 200
    req_event_id = r_q.json()["requestEventId"]

    # Answer via assistant endpoint
    resp = user_client.post(
        f"/api/appointment-assistant/information-requests/{req_event_id}/respond",
        json={"answer": "Yes, free undercover parking is right behind the building."},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "demo_resolved"
    assert data["knowledgeSaved"] is False
    assert data["replySent"] is False
    assert data["demoSandbox"] is True

    # Zero real SMS, zero learned_information writes
    assert sms_calls == []
    assert knowledge_calls == []
    assert not (tmp_path / "learned_information.jsonl").exists()

    # Verify thread resolved back to auto-reply and no pending demo questions remain
    status_resp = user_client.get("/api/demo-sandbox/status")
    assert status_resp.status_code == 200
    assert status_resp.json()["counts"]["pendingQuestions"] == 0

    db = TestingSession()
    try:
        thread = db.query(Thread).filter(Thread.customer_phone == "demo:sandbox-question").first()
        assert thread is not None
        assert thread.state == "auto-reply"
        sys_msgs = db.query(Message).filter(Message.thread_id == thread.id, Message.role == "system").all()
        assert any("[DEMO Reply]" in m.text for m in sys_msgs)
    finally:
        db.close()


def test_demo_arrival_reply_local_only_zero_sms(sandbox_env, monkeypatch):
    _admin, user_client, _anon, TestingSession, _tmp = sandbox_env

    sms_calls: List[Any] = []
    mms_calls: List[Any] = []
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_sms",
        lambda *args, **kwargs: sms_calls.append((args, kwargs)),
    )
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_mms",
        lambda *args, **kwargs: mms_calls.append((args, kwargs)),
    )

    r_arr = user_client.post("/api/demo-sandbox/run", json={"action": "simulate_arrival"})
    assert r_arr.status_code == 200
    session_id = r_arr.json()["sessionId"]

    # Reply with quickReplySlot=3 (Room Details) to verify local persistence + voice guard + zero SMS
    reply = user_client.post(
        f"/api/arrival/admin/sessions/{session_id}/messages",
        json={"text": "Come on up to Room 4! [DEMO]", "quickReplySlot": 3},
    )
    assert reply.status_code == 200
    assert sms_calls == []
    assert mms_calls == []

    db = TestingSession()
    try:
        session = db.query(ArrivalSession).filter(ArrivalSession.id == session_id).first()
        assert session is not None
        assert session.room_details_sent_at is not None
        assert session.voice_guard_until is not None
        provider_msgs = (
            db.query(ArrivalChatMessage)
            .filter(ArrivalChatMessage.session_id == session_id, ArrivalChatMessage.sender == "provider")
            .all()
        )
        assert any("Come on up to Room 4! [DEMO]" in m.text for m in provider_msgs)
    finally:
        db.close()


def test_demo_background_workers_skip_demo_rows(sandbox_env, monkeypatch):
    _admin, user_client, _anon, TestingSession, _tmp = sandbox_env

    sms_calls: List[Any] = []
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_sms",
        lambda *args, **kwargs: sms_calls.append((args, kwargs)),
    )

    # Create demo booking & arrival session
    assert user_client.post("/api/demo-sandbox/run", json={"action": "simulate_booking"}).status_code == 200

    # 1. send_deferred_arrival_wait_sms skips demo: phone
    arrival_svc.send_deferred_arrival_wait_sms(DEMO_SESSION_1_ID, "Wait message should not send")
    assert sms_calls == []

    # 2. process_due_booking_reminders skips demo-sandbox-* / demo:* booking
    monkeypatch.setattr(
        booking_svc,
        "load_booking_reminder_config",
        lambda: {"enabled": True, "minutesBefore": 60, "template": "Reminder for {name}"},
    )
    booking_svc.process_due_booking_reminders()
    assert sms_calls == []

    # 3. process_appointment_workflow_tick skips demo-sandbox-* / demo:* booking
    db = TestingSession()
    try:
        booking = db.query(CalendarEvent).filter(CalendarEvent.id == DEMO_BOOKING_1_ID).first()
        assert booking is not None
        # Put booking 10 mins in the past so workflow tick would normally inspect it
        booking.start_time = booking.start_time - timedelta(minutes=25)
        db.commit()
        wf_svc.process_appointment_workflow_tick(db)
        assert db.query(AppointmentWorkflowCase).filter(
            AppointmentWorkflowCase.booking_id == DEMO_BOOKING_1_ID
        ).count() == 0
    finally:
        db.close()
    assert sms_calls == []


def test_rachel_chat_stream_intercepts_demo_sandbox_action(sandbox_env, monkeypatch):
    _admin, user_client, _anon, TestingSession, _tmp = sandbox_env

    monkeypatch.setattr(ui_agent_routes, "_get_openai_api_key", lambda: "sk-test-demo")

    fake_json = json.dumps({
        "say": "Sure! Simulating a client arrival now and opening Arrivals.",
        "actions": [
            {"type": "demo_sandbox_action", "action": "simulate_arrival"},
            {"type": "navigate", "path": "/arrivals"},
        ],
        "continue": False,
    })

    class _FakeStream:
        def __init__(self, text: str):
            self._chunks = [
                SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=text))])
            ]

        def __aiter__(self):
            return self

        async def __anext__(self):
            if not self._chunks:
                raise StopAsyncIteration
            return self._chunks.pop(0)

    class _FakeCompletions:
        async def create(self, *args, **kwargs):
            return _FakeStream(fake_json)

    class _FakeAsyncOpenAI:
        def __init__(self, *args, **kwargs):
            self.chat = SimpleNamespace(completions=_FakeCompletions())

    monkeypatch.setattr(ui_agent_routes, "AsyncOpenAI", _FakeAsyncOpenAI)

    resp = user_client.post(
        "/api/ui-agent/chat/stream",
        json={
            "session_id": "demo-rachel-session",
            "message": "Simulate a client arrival for me",
            "source": "assistant_page",
            "page_state": {"path": "/assistant"},
        },
    )
    assert resp.status_code == 200

    result_payload = None
    for line in resp.text.splitlines():
        if line.startswith("data: "):
            frame = json.loads(line[len("data: "):])
            if frame.get("type") == "result":
                result_payload = frame

    assert result_payload is not None
    # demo_sandbox_action stripped from SSE actions, navigate preserved, and 2000ms siren wait appended
    assert result_payload["actions"] == [
        {"type": "navigate", "path": "/arrivals"},
        {"type": "wait", "ms": 2000},
    ]
    assert result_payload.get("demo_sandbox_active") is True
    assert "next_demo_stage" not in result_payload

    # Verify demo arrival actually ran in DB and tool run was recorded
    db = TestingSession()
    try:
        session = db.query(ArrivalSession).filter(ArrivalSession.id == DEMO_SESSION_1_ID).first()
        assert session is not None
        assert session.status == "active"
        tool_run = (
            db.query(UiAgentToolRun)
            .filter(UiAgentToolRun.tool_name == "demo_sandbox_action")
            .order_by(UiAgentToolRun.created_at.desc())
            .first()
        )
        assert tool_run is not None
        assert tool_run.status == "ok"
    finally:
        db.close()


def test_demo_siren_actions_cap_max_duration_to_1800ms(sandbox_env, monkeypatch):
    import backend.services.demo_sandbox_service as demo_svc

    _admin, user_client, _anon, _Session, _tmp = sandbox_env

    published: List[dict] = []
    orig_publish = demo_svc.publish_user_event

    def _capture_publish(*args, **kwargs):
        published.append({"args": args, "kwargs": kwargs})
        return orig_publish(*args, **kwargs)

    monkeypatch.setattr(demo_svc, "publish_user_event", _capture_publish)

    for action, expected_event in (
        ("simulate_booking", "new_booking"),
        ("simulate_arrival", "customer_arrival"),
        ("simulate_end_of_booking", "booking_end_warning"),
    ):
        published.clear()
        resp = user_client.post("/api/demo-sandbox/run", json={"action": action})
        assert resp.status_code == 200
        matching = [
            call["kwargs"]["payload"]
            for call in published
            if call["kwargs"].get("event_type") == expected_event
        ]
        assert len(matching) == 1, f"Expected 1 {expected_event} event for {action}"
        assert matching[0].get("maxDurationMs") == 1800


def test_demo_snapshot_worker_and_reset_prevent_stuck_demo_notifications(sandbox_env, monkeypatch):
    import backend.services.demo_sandbox_service as demo_svc

    _admin, user_client, _anon, TestingSession, _tmp = sandbox_env

    # Disable quiet hours / in-booking mute so snapshot would otherwise include any active arrival
    monkeypatch.setattr(user_svc, "get_user_audio_suppression_reason", lambda *args, **kwargs: None)

    assert user_client.post("/api/demo-sandbox/run", json={"action": "simulate_arrival"}).status_code == 200
    assert user_client.post("/api/demo-sandbox/run", json={"action": "simulate_overlap_arrival"}).status_code == 200
    assert user_client.post("/api/demo-sandbox/run", json={"action": "simulate_end_of_booking"}).status_code == 200

    # 1. build_user_active_snapshot excludes demo-sandbox-* arrival & booking-end rows
    snapshot = user_svc.build_user_active_snapshot()
    assert snapshot["activeArrivals"] == []

    # 2. Force all demo session timers past due and verify process_due_arrival_alerts skips them completely
    past = datetime.utcnow() - timedelta(minutes=5)
    db = TestingSession()
    try:
        s1 = db.query(ArrivalSession).filter(ArrivalSession.id == DEMO_SESSION_1_ID).first()
        s2 = db.query(ArrivalSession).filter(ArrivalSession.id == DEMO_SESSION_2_ID).first()
        assert s1 is not None and s2 is not None
        s1.next_alert_at = past
        s1.followup_alert_at = past
        s1.booking_end_alarm_at = past
        s1.booking_end_alarm_acked_at = None
        s2.deferred_loud_alert_at = past
        s2.next_alert_at = past
        db.commit()
    finally:
        db.close()

    push_calls: List[Any] = []
    sse_calls: List[Any] = []
    monkeypatch.setattr(
        arrival_svc,
        "send_arrival_push_notifications",
        lambda *args, **kwargs: push_calls.append((args, kwargs)),
    )
    monkeypatch.setattr(
        main,
        "send_arrival_push_notifications",
        lambda *args, **kwargs: push_calls.append((args, kwargs)),
    )
    monkeypatch.setattr(
        arrival_svc,
        "publish_user_event",
        lambda *args, **kwargs: sse_calls.append((args, kwargs)),
    )

    dispatched = arrival_svc.process_due_arrival_alerts()
    assert dispatched == 0
    assert push_calls == []
    assert sse_calls == []

    # Verify demo UserAppEvent rows exist before reset_demo
    db = TestingSession()
    try:
        pre_reset_demo_events = (
            db.query(UserAppEvent)
            .filter(
                UserAppEvent.event_type != "alert_silenced",
                or_(
                    UserAppEvent.alert_id.like(f"%{DEMO_ID_PREFIX}%"),
                    UserAppEvent.payload_json.like('%"demoSandbox":true%'),
                    UserAppEvent.payload_json.like('%"demoSandbox": true%'),
                ),
            )
            .count()
        )
        assert pre_reset_demo_events >= 2
    finally:
        db.close()

    # 3. reset_demo deletes demo UserAppEvent rows and emits targeted + wildcard alert_silenced
    silenced_alert_ids: List[Any] = []
    orig_publish = demo_svc.publish_user_event

    def _capture_silence(*args, **kwargs):
        if kwargs.get("event_type") == "alert_silenced":
            silenced_alert_ids.append(kwargs.get("alert_id"))
        return orig_publish(*args, **kwargs)

    monkeypatch.setattr(demo_svc, "publish_user_event", _capture_silence)

    reset_resp = user_client.post("/api/demo-sandbox/run", json={"action": "reset_demo"})
    assert reset_resp.status_code == 200
    assert set(silenced_alert_ids) == {
        f"arrival:{DEMO_SESSION_1_ID}",
        f"arrival:{DEMO_SESSION_2_ID}",
        f"booking_end:{DEMO_SESSION_1_ID}",
        "*",
    }

    db = TestingSession()
    try:
        remaining_demo_alerts = (
            db.query(UserAppEvent)
            .filter(
                UserAppEvent.event_type.notin_(["alert_silenced", "calendar_refresh"]),
                or_(
                    UserAppEvent.alert_id.like(f"%{DEMO_ID_PREFIX}%"),
                    UserAppEvent.payload_json.like('%"demoSandbox":true%'),
                    UserAppEvent.payload_json.like('%"demoSandbox": true%'),
                ),
            )
            .count()
        )
        assert remaining_demo_alerts == 0
    finally:
        db.close()


def test_rachel_chat_stream_reset_demo_sets_demo_sandbox_active_false(sandbox_env, monkeypatch):
    _admin, user_client, _anon, _Session, _tmp = sandbox_env

    monkeypatch.setattr(ui_agent_routes, "_get_openai_api_key", lambda: "sk-test-demo-reset")

    fake_json = json.dumps({
        "say": "All cleaned up, Tori! Everything is back to normal.",
        "actions": [
            {"type": "demo_sandbox_action", "action": "reset_demo"},
            {"type": "navigate", "path": "/bookings"},
        ],
        "continue": False,
    })

    class _FakeStream:
        def __init__(self, text: str):
            self._chunks = [
                SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=text))])
            ]

        def __aiter__(self):
            return self

        async def __anext__(self):
            if not self._chunks:
                raise StopAsyncIteration
            return self._chunks.pop(0)

    class _FakeCompletions:
        async def create(self, *args, **kwargs):
            return _FakeStream(fake_json)

    class _FakeAsyncOpenAI:
        def __init__(self, *args, **kwargs):
            self.chat = SimpleNamespace(completions=_FakeCompletions())

    monkeypatch.setattr(ui_agent_routes, "AsyncOpenAI", _FakeAsyncOpenAI)

    resp = user_client.post(
        "/api/ui-agent/chat/stream",
        json={
            "session_id": "demo-reset-session",
            "message": "Reset the demo",
            "source": "voice",
            "page_state": {"path": "/assistant"},
        },
    )
    assert resp.status_code == 200

    result_payload = None
    for line in resp.text.splitlines():
        if line.startswith("data: "):
            frame = json.loads(line[len("data: "):])
            if frame.get("type") == "result":
                result_payload = frame

    assert result_payload is not None
    assert result_payload["actions"] == [{"type": "navigate", "path": "/bookings"}]
    assert result_payload.get("demo_sandbox_active") is False
    assert "next_demo_stage" not in result_payload
