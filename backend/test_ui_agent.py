"""Tests for Interactive UI Agent and GPT-Live WebRTC voice walkthrough routes."""

from __future__ import annotations

from datetime import datetime, timedelta
import json
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
import requests
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.core.database as core_db
import backend.main as main
import backend.routes.ui_agent as ui_agent_routes
import backend.services.appointment_workflow_service as wf_svc
from backend.core.database import Base, get_db
from backend.models.domain import (
    AppointmentAssistantMessage,
    BulkSmsOptOut,
    CalendarEvent,
    Message,
    Thread,
    ThreadEvent,
)


@pytest.fixture
def isolated_clients(monkeypatch, tmp_path):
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
    assert res.json() == {"authenticated": True, "role": "admin", "username": "admin", "canLogout": True}

    # Enable user account (Tori)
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
    assert login_res.json() == {"authenticated": True, "role": "user", "username": "tori", "canLogout": False}

    anon_client = TestClient(main.app)

    yield admin_client, user_client, anon_client
    ui_agent_routes._SESSION_HISTORIES.clear()
    main.app.dependency_overrides.clear()


def test_voice_providers_auth_and_availability(isolated_clients, monkeypatch):
    admin_client, user_client, anon_client = isolated_clients

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key")
    assert anon_client.get("/api/ui-agent/voice/providers").status_code == 401

    admin_res = admin_client.get("/api/ui-agent/voice/providers")
    assert admin_res.status_code == 200
    assert admin_res.json() == {"openai": True}

    user_res = user_client.get("/api/ui-agent/voice/providers")
    assert user_res.status_code == 200
    assert user_res.json() == {"openai": True}

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert user_client.get("/api/ui-agent/voice/providers").json() == {"openai": False}


def test_openai_live_session_relays_gpt_live_1_and_fails_closed(isolated_clients, monkeypatch):
    admin_client, user_client, anon_client = isolated_clients

    # Unauthenticated blocked
    assert (
        anon_client.post("/api/ui-agent/voice/openai/session", json={"sdp": "v=0\r\n"}).status_code
        == 401
    )

    # Missing OPENAI_API_KEY fails closed with 503
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    r_missing = user_client.post("/api/ui-agent/voice/openai/session", json={"sdp": "v=0\r\n"})
    assert r_missing.status_code == 503

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-live")
    monkeypatch.delenv("OPENAI_LIVE_MODEL", raising=False)

    # Invalid voice rejected with 400
    r_bad_voice = user_client.post(
        "/api/ui-agent/voice/openai/session",
        json={"sdp": "v=0\r\n", "voice": "not-a-real-voice"},
    )
    assert r_bad_voice.status_code == 400

    captured: List[Dict[str, Any]] = []

    class FakeResponse:
        def __init__(self, status_code: int, payload: Dict[str, Any] | None = None, text: str = ""):
            self.status_code = status_code
            self.ok = 200 <= status_code < 400
            self._payload = payload or {}
            self.text = text or json.dumps(self._payload)

        def json(self) -> Dict[str, Any]:
            return self._payload

    def fake_post(url, json=None, headers=None, timeout=None):
        captured.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        return FakeResponse(
            200,
            {"id": "sess_123", "transport": {"type": "webrtc", "sdp": "v=0\r\nanswer"}},
        )

    monkeypatch.setattr(ui_agent_routes.requests, "post", fake_post)

    for label, client in (("user", user_client), ("admin", admin_client)):
        res = client.post(
            "/api/ui-agent/voice/openai/session",
            json={"sdp": f"v=0\r\noffer-{label}", "voice": "marin"},
        )
        assert res.status_code == 200
        assert res.json()["transport"]["sdp"] == "v=0\r\nanswer"

    assert len(captured) == 2
    for idx, expected_marker in enumerate(("Tori's User App", "Admin Portal")):
        req = captured[idx]
        assert req["url"] == "https://api.openai.com/v1/live/sessions"
        assert req["headers"]["Authorization"] == "Bearer sk-test-live"
        assert req["timeout"] == 20.0
        session_cfg = req["json"]["session"]
        assert session_cfg["model"] == "gpt-live-1.1"
        assert session_cfg["delegation"] == {"type": "client"}
        assert session_cfg["audio"] == {"output": {"voice": "marin"}}
        assert expected_marker in session_cfg["instructions"]

    # Upstream HTTP error fails closed with 502
    monkeypatch.setattr(
        ui_agent_routes.requests,
        "post",
        lambda *a, **kw: FakeResponse(500, text="upstream boom"),
    )
    r_err = user_client.post("/api/ui-agent/voice/openai/session", json={"sdp": "v=0\r\n"})
    assert r_err.status_code == 502

    # Upstream network exception fails closed with 502
    def raise_conn_err(*a, **kw):
        raise requests.ConnectionError("network down")

    monkeypatch.setattr(ui_agent_routes.requests, "post", raise_conn_err)
    r_net = user_client.post("/api/ui-agent/voice/openai/session", json={"sdp": "v=0\r\n"})
    assert r_net.status_code == 502


def _parse_sse_events(text: str) -> List[Dict[str, Any]]:
    events = []
    for block in text.split("\n\n"):
        block = block.strip()
        if block.startswith("data: "):
            events.append(json.loads(block[6:]))
    return events


def test_chat_stream_emits_delta_and_result_for_user_and_admin_and_fails_closed(
    isolated_clients, monkeypatch
):
    admin_client, user_client, anon_client = isolated_clients

    # Unauthenticated blocked
    assert (
        anon_client.post(
            "/api/ui-agent/chat/stream",
            json={"session_id": "s1", "message": "Hi"},
        ).status_code
        == 401
    )

    # Missing OPENAI_API_KEY fails closed with 503
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert (
        user_client.post(
            "/api/ui-agent/chat/stream",
            json={"session_id": "s1", "message": "Give me a tour"},
        ).status_code
        == 503
    )

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-chat")
    monkeypatch.delenv("UI_AGENT_MODEL", raising=False)
    captured_calls: List[Dict[str, Any]] = []

    class FakeStream:
        def __init__(self, chunks: List[str]):
            self._chunks = chunks

        def __aiter__(self):
            return self._gen()

        async def _gen(self):
            for c in self._chunks:
                yield SimpleNamespace(
                    choices=[SimpleNamespace(delta=SimpleNamespace(content=c))]
                )

    class FakeCompletions:
        async def create(self, **kwargs):
            captured_calls.append(kwargs)
            return FakeStream(
                [
                    '{"say": "Opening ',
                    'Bookings for you now!", ',
                    '"actions": [{"type": "navigate", "path": "/bookings"}], ',
                    '"continue": true}',
                ]
            )

    class FakeAsyncOpenAI:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=FakeCompletions())

    monkeypatch.setattr(ui_agent_routes, "AsyncOpenAI", FakeAsyncOpenAI)

    for label, client in (("user", user_client), ("admin", admin_client)):
        res = client.post(
            "/api/ui-agent/chat/stream",
            json={
                "session_id": f"sess-{label}",
                "message": "Show me Bookings",
                "page_state": {"path": "/arrivals", "elements": []},
            },
        )
        assert res.status_code == 200
        assert "text/event-stream" in res.headers["content-type"]
        events = _parse_sse_events(res.text)
        deltas = [ev["text"] for ev in events if ev.get("type") == "delta"]
        results = [ev for ev in events if ev.get("type") == "result"]
        assert "".join(deltas) == "Opening Bookings for you now!"
        assert len(results) == 1
        assert results[0]["say"] == "Opening Bookings for you now!"
        assert results[0]["actions"] == [{"type": "navigate", "path": "/bookings"}]
        assert results[0]["continue"] is True

    assert len(captured_calls) == 2
    assert captured_calls[0]["model"] == "gpt-6-luna"
    assert captured_calls[1]["model"] == "gpt-6-luna"
    assert "Tori's User App" in captured_calls[0]["messages"][0]["content"]
    assert "Admin Portal" in captured_calls[1]["messages"][0]["content"]


def test_user_assistant_ai_kill_switch_blocks_user_allows_admin(isolated_clients, monkeypatch):
    admin_client, user_client, _ = isolated_clients
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-kill-switch")

    # Disable User App Assistant AI while keeping Tori's user account enabled
    disable_res = admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "tori",
            "userAssistantAiEnabled": False,
        },
    )
    assert disable_res.status_code == 200

    # 1. /voice/providers -> False for user, True for admin
    assert user_client.get("/api/ui-agent/voice/providers").json() == {"openai": False}
    assert admin_client.get("/api/ui-agent/voice/providers").json() == {"openai": True}

    # 2. /voice/openai/session -> 403 for user, 200 for admin
    class FakeResp:
        status_code = 200
        ok = True
        text = '{"id":"s1","transport":{"type":"webrtc","sdp":"v=0\\r\\nans"}}'

        def json(self):
            return {"id": "s1", "transport": {"type": "webrtc", "sdp": "v=0\r\nans"}}

    monkeypatch.setattr(ui_agent_routes.requests, "post", lambda *a, **kw: FakeResp())
    r_user_voice = user_client.post(
        "/api/ui-agent/voice/openai/session",
        json={"sdp": "v=0\r\noffer", "voice": "marin"},
    )
    assert r_user_voice.status_code == 403
    r_admin_voice = admin_client.post(
        "/api/ui-agent/voice/openai/session",
        json={"sdp": "v=0\r\noffer", "voice": "marin"},
    )
    assert r_admin_voice.status_code == 200

    # 3. /chat/stream -> 403 for user, 200 for admin
    class FakeStream:
        def __aiter__(self):
            return self._gen()

        async def _gen(self):
            yield SimpleNamespace(
                choices=[SimpleNamespace(delta=SimpleNamespace(content='{"say":"Hi","actions":[],"continue":false}'))]
            )

    class FakeAsyncOpenAI:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(
                completions=SimpleNamespace(create=self._create)
            )

        async def _create(self, **kwargs):
            return FakeStream()

    monkeypatch.setattr(ui_agent_routes, "AsyncOpenAI", FakeAsyncOpenAI)
    r_user_chat = user_client.post(
        "/api/ui-agent/chat/stream",
        json={"session_id": "ks-user", "message": "Tour my app"},
    )
    assert r_user_chat.status_code == 403
    r_admin_chat = admin_client.post(
        "/api/ui-agent/chat/stream",
        json={"session_id": "ks-admin", "message": "Tour my app"},
    )
    assert r_admin_chat.status_code == 200


def test_delegate_assistant_executes_enquiry_persists_once_and_includes_snapshots(
    isolated_clients, monkeypatch
):
    _, user_client, _ = isolated_clients
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-delegate")

    now_hobart = wf_svc.to_hobart_naive(datetime.utcnow().replace(tzinfo=wf_svc.timezone.utc))
    today_start = now_hobart.replace(hour=10, minute=0, second=0, microsecond=0)

    with core_db.db_session() as db:
        db.add(
            CalendarEvent(
                id="bk-tally-1",
                summary="Alex - 1hr Massage",
                customer_phone="+61411222333",
                start_time=today_start,
                end_time=today_start + timedelta(hours=1),
                status="arrived",
                amount=300,
            )
        )
        t = Thread(
            id="th-q-1",
            customer_phone="+61499888777",
            sms_account_key="primary",
            state="needs-human",
            sla_due_at=datetime.utcnow() + timedelta(hours=2),
        )
        db.add(t)
        db.add(
            Message(
                id="msg-q-1",
                thread_id="th-q-1",
                role="customer",
                text="Do you offer couples bookings? Call 0499888777",
                at=datetime.utcnow(),
            )
        )
        db.add(
            ThreadEvent(
                id="ev-q-1",
                thread_id="th-q-1",
                type="information-request",
                meta=json.dumps({"customer_message_id": "msg-q-1", "reason": "Needs provider info"}),
                at=datetime.utcnow(),
            )
        )
        db.commit()

    captured_workflow_payloads: List[Dict[str, Any]] = []

    def fake_workflow_openai(*, system_prompt, user_prompt, expect_json=False):
        parsed = json.loads(user_prompt)
        captured_workflow_payloads.append(parsed)
        return {
            "reply": "Today you have 1 arrived booking totalling $300 gross and $120 at 40%.",
            "action": None,
        }

    monkeypatch.setattr(wf_svc, "_call_workflow_openai", fake_workflow_openai)

    class FakeStream:
        def __aiter__(self):
            return self._gen()

        async def _gen(self):
            yield SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        delta=SimpleNamespace(
                            content=json.dumps(
                                {
                                    "say": "",
                                    "actions": [
                                        {
                                            "type": "delegate_assistant",
                                            "query": "What is today's tally?",
                                        }
                                    ],
                                    "continue": False,
                                }
                            )
                        )
                    )
                ]
            )

    class FakeAsyncOpenAI:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(
                completions=SimpleNamespace(create=self._create)
            )

        async def _create(self, **kwargs):
            return FakeStream()

    monkeypatch.setattr(ui_agent_routes, "AsyncOpenAI", FakeAsyncOpenAI)

    res = user_client.post(
        "/api/ui-agent/chat/stream",
        json={
            "session_id": "sess-delegate-1",
            "message": "What is today's tally?",
            "source": "voice",
            "page_state": {"path": "/bookings", "elements": []},
        },
    )
    assert res.status_code == 200
    events = _parse_sse_events(res.text)
    deltas = [ev["text"] for ev in events if ev.get("type") == "delta"]
    results = [ev for ev in events if ev.get("type") == "result"]

    assert len(results) == 1
    assert results[0]["actions"] == []
    assert results[0]["continue"] is False
    assert results[0]["thread_updated"] is True
    assert "$300" in results[0]["say"]
    assert "".join(deltas) == results[0]["say"]

    # Verify enriched snapshots passed to workflow LLM
    assert len(captured_workflow_payloads) == 1
    snap = captured_workflow_payloads[0]
    assert snap["todayTally"]["arrivedCount"] == 1
    assert snap["todayTally"]["grossTotal"] == 300.0
    assert snap["todayTally"]["share40Total"] == 120.0
    assert len(snap["workingHours"]) == 4
    assert snap["pendingQuestions"]["count"] == 1
    assert "0499888777" not in json.dumps(snap["pendingQuestions"])

    # Verify persisted ONCE (1 user + 1 assistant = 2 rows, zero duplicates)
    with core_db.db_session() as db:
        rows = (
            db.query(AppointmentAssistantMessage)
            .order_by(AppointmentAssistantMessage.created_at.asc())
            .all()
        )
        assert len(rows) == 2
        assert rows[0].sender == "user"
        assert rows[1].sender == "assistant"
        assert json.loads(rows[0].metadata_json)["source"] == "voice"
        assert json.loads(rows[1].metadata_json)["source"] == "voice"


def test_walkthrough_persistence_no_duplicates_across_multistep(isolated_clients, monkeypatch):
    _, user_client, _ = isolated_clients
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-walk")

    step_responses = [
        '{"say":"Opening Bookings now.","actions":[{"type":"navigate","path":"/bookings"}],"continue":true}',
        '{"say":"Scrolling to schedule.","actions":[{"type":"wait","ms":200}],"continue":true}',
        '{"say":"Here are your bookings for today!","actions":[],"continue":false}',
    ]
    call_idx = {"n": 0}

    class FakeStream:
        def __init__(self, payload_text: str):
            self._payload_text = payload_text

        def __aiter__(self):
            return self._gen()

        async def _gen(self):
            yield SimpleNamespace(
                choices=[SimpleNamespace(delta=SimpleNamespace(content=self._payload_text))]
            )

    class FakeAsyncOpenAI:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(
                completions=SimpleNamespace(create=self._create)
            )

        async def _create(self, **kwargs):
            txt = step_responses[call_idx["n"]]
            call_idx["n"] += 1
            return FakeStream(txt)

    monkeypatch.setattr(ui_agent_routes, "AsyncOpenAI", FakeAsyncOpenAI)

    # Step 0: user prompt -> persists user message once
    r0 = user_client.post(
        "/api/ui-agent/chat/stream",
        json={"session_id": "walk-1", "message": "Show me Bookings", "source": "voice"},
    )
    assert r0.status_code == 200
    ev0 = [e for e in _parse_sse_events(r0.text) if e.get("type") == "result"][0]
    assert ev0["continue"] is True
    assert ev0.get("thread_updated") is True

    with core_db.db_session() as db:
        assert db.query(AppointmentAssistantMessage).count() == 1

    # Step 1: intermediate observation (continue=True) -> persists 0 new rows
    r1 = user_client.post(
        "/api/ui-agent/chat/stream",
        json={"session_id": "walk-1", "observation": [{"ok": True}], "source": "voice"},
    )
    assert r1.status_code == 200
    with core_db.db_session() as db:
        assert db.query(AppointmentAssistantMessage).count() == 1

    # Step 2: final observation (continue=False) -> persists assistant reply once
    r2 = user_client.post(
        "/api/ui-agent/chat/stream",
        json={"session_id": "walk-1", "observation": [{"ok": True}], "source": "voice"},
    )
    assert r2.status_code == 200
    ev2 = [e for e in _parse_sse_events(r2.text) if e.get("type") == "result"][0]
    assert ev2["continue"] is False
    assert ev2.get("thread_updated") is True

    with core_db.db_session() as db:
        rows = (
            db.query(AppointmentAssistantMessage)
            .order_by(AppointmentAssistantMessage.created_at.asc())
            .all()
        )
        assert len(rows) == 2
        assert rows[0].sender == "user"
        assert rows[0].text == "Show me Bookings"
        assert json.loads(rows[0].metadata_json) == {"source": "voice", "kind": "ui_walkthrough"}
        assert rows[1].sender == "assistant"
        assert rows[1].text == "Here are your bookings for today!"
        assert json.loads(rows[1].metadata_json) == {"source": "voice", "kind": "ui_walkthrough"}


def test_add_to_bulk_sms_dnc_admin_only_and_no_phone_leak(isolated_clients, monkeypatch):
    monkeypatch.setattr(
        wf_svc,
        "_call_workflow_openai",
        lambda **kwargs: {
            "reply": "Processing Bulk SMS Do-Not-Contact request.",
            "action": {
                "type": "add_to_bulk_sms_dnc",
                "reason": "Requested opt-out",
            },
        },
    )

    # 1. User role is strictly denied fail-closed
    with core_db.db_session() as db:
        out_user = wf_svc.handle_user_enquiry_message(
            db,
            message="Add +61455123456 to bulk SMS DNC",
            sender_role="user",
            source="voice",
        )
        assert "admin only" in out_user["assistantMessage"]["text"].lower()
        assert db.query(BulkSmsOptOut).count() == 0

    # 2. Admin role succeeds and NEVER persists raw phone number in AppointmentAssistantMessage
    with core_db.db_session() as db:
        out_admin = wf_svc.handle_user_enquiry_message(
            db,
            message="Add +61455123456 to bulk SMS DNC",
            sender_role="admin",
            source="voice",
        )
        assert "do-not-contact" in out_admin["assistantMessage"]["text"].lower()
        opt_outs = db.query(BulkSmsOptOut).all()
        assert len(opt_outs) == 1
        assert opt_outs[0].customer_phone == "+61455123456"

        all_msgs = db.query(AppointmentAssistantMessage).all()
        for msg in all_msgs:
            assert "455123456" not in (msg.text or "")
            assert "455123456" not in (msg.metadata_json or "")


def test_app_knowledge_loader_and_role_filtering(tmp_path):
    knowledge = ui_agent_routes.load_assistant_app_knowledge()
    assert set(knowledge["surfaces"].keys()) >= {"user", "client", "admin"}
    assert knowledge["operational_rules"]["user_and_client"]
    assert knowledge["operational_rules"]["admin_only"]
    assert knowledge["walkthrough_playbooks"]["user"]
    assert knowledge["walkthrough_playbooks"]["admin"]

    # User-rendered knowledge includes User + Client rules/surfaces and excludes Admin-only details
    user_block = ui_agent_routes.render_app_knowledge_for_role("user", knowledge)
    assert "Daily Tally" in user_block
    assert "Bird-in-the-Hand" in user_block
    assert "Quiet Hours" in user_block
    assert "/arrival" in user_block
    assert "/settings" not in user_block
    assert "/agent-console" not in user_block
    assert "User Alarm On" not in user_block
    assert "Run Simulation" not in user_block

    # Admin-rendered knowledge includes all three surfaces + Admin controls
    admin_block = ui_agent_routes.render_app_knowledge_for_role("admin", knowledge)
    assert "Daily Tally" in admin_block
    assert "/arrival" in admin_block
    assert "/settings" in admin_block
    assert "/agent-console" in admin_block
    assert "User Alarm On" in admin_block
    assert "Run Simulation" in admin_block

    # Fail closed on missing or invalid JSON
    with pytest.raises(RuntimeError):
        ui_agent_routes.load_assistant_app_knowledge(tmp_path / "missing.json")
    bad_file = tmp_path / "bad.json"
    bad_file.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(RuntimeError):
        ui_agent_routes.load_assistant_app_knowledge(bad_file)


def test_app_knowledge_injects_live_minimum_booking_notice(monkeypatch):
    monkeypatch.setattr(ui_agent_routes, "get_min_booking_notice_minutes", lambda: 15)

    prompt = ui_agent_routes.build_system_prompt("user")

    assert "minimum booking advance notice is currently 15 minutes, from Settings" in prompt
    assert "Minimum booking advance notice defaults to 30 minutes." not in prompt


def test_sanitize_voice_text_and_page_state_strips_explicit_services(monkeypatch):
    monkeypatch.setattr(
        ui_agent_routes,
        "load_all_line_services",
        lambda: [
            {"id": "srv_1", "name": "Porn Star Experience (PSE) 30 mins"},
            {"id": "srv_2", "name": "Porn Star Experience (PSE) 1hr"},
            {"id": "srv_4", "name": "Deepthroat BBBJ with CIM"},
        ],
    )
    monkeypatch.setattr(
        ui_agent_routes,
        "load_service_addons",
        lambda: [
            {"id": "addon_1", "name": "Natural Sex"},
        ],
    )

    # Configured service with 1hr -> 1-hour appointment; keeps name, time, $price
    s1 = ui_agent_routes.sanitize_voice_text(
        "Your next booking is John at 2:00 PM for Porn Star Experience (PSE) 1hr ($600)."
    )
    assert "John" in s1
    assert "2:00 PM" in s1
    assert "$600" in s1
    assert "1-hour appointment" in s1
    assert "Porn Star" not in s1
    assert "PSE" not in s1

    # Configured service with 30 mins -> 30-minute appointment
    s2 = ui_agent_routes.sanitize_voice_text(
        "Alex booked Porn Star Experience (PSE) 30 mins at 11:30 AM ($300)."
    )
    assert "Alex" in s2
    assert "11:30 AM" in s2
    assert "$300" in s2
    assert "30-minute appointment" in s2
    assert "Porn Star" not in s2

    # Configured service without duration + add-on + secondary adult terms
    s3 = ui_agent_routes.sanitize_voice_text(
        "Sam at 4:00 PM — Deepthroat BBBJ with CIM + Natural Sex and GFE ($500)"
    )
    assert "Sam" in s3
    assert "4:00 PM" in s3
    assert "$500" in s3
    assert "scheduled appointment" in s3
    assert "optional add-on" in s3
    for forbidden in ("Deepthroat", "BBBJ", "CIM", "Natural Sex", "GFE"):
        assert forbidden.lower() not in s3.lower()

    # sanitize_page_state_for_voice preserves ref IDs and JSON structure while scrubbing labels/text
    raw_state = {
        "path": "/bookings",
        "page_text": "John — Porn Star Experience (PSE) 1hr at 2:00 PM ($600)",
        "notifications": ["New booking: Sam — Deepthroat BBBJ with CIM ($200)"],
        "elements": [
            {
                "ref": "btn_PSE_1",
                "tag": "button",
                "label": "View Porn Star Experience (PSE) 1hr",
                "value": "Natural Sex",
                "options": [
                    {"value": "srv_2", "label": "Porn Star Experience (PSE) 1hr"},
                ],
            }
        ],
    }
    cleaned = ui_agent_routes.sanitize_page_state_for_voice(raw_state)
    # Original dict not mutated
    assert "Porn Star" in raw_state["page_text"]
    assert cleaned["path"] == "/bookings"
    assert "1-hour appointment" in cleaned["page_text"]
    assert "Porn Star" not in cleaned["page_text"]
    assert "Deepthroat" not in cleaned["notifications"][0]
    el = cleaned["elements"][0]
    assert el["ref"] == "btn_PSE_1"  # ref untouched!
    assert "Porn Star" not in el["label"]
    assert "1-hour appointment" in el["label"]
    assert el["value"] == "optional add-on"
    assert el["options"][0]["value"] == "srv_2"
    assert "1-hour appointment" in el["options"][0]["label"]
    assert "Porn Star" not in el["options"][0]["label"]


def test_rachel_persona_freeform_knowledge_and_relaxed_voice_pacing():
    from backend.services.diagnostic_service import REGISTERED_UI_AGENT_TOOLS

    knowledge = ui_agent_routes.load_assistant_app_knowledge()
    assert knowledge.get("version") == "2026-12-18"
    assert knowledge.get("agent_name") == "Rachel"
    assert knowledge.get("default_wake_phrase") == "Rachel"
    assert knowledge.get("default_wake_enabled") is True

    # Retired rehearsed playbook & script tool must be completely absent
    raw_knowledge_text = json.dumps(knowledge)
    assert "rachel_demo_playbook" not in raw_knowledge_text
    assert "get_demo_walkthrough_script" not in raw_knowledge_text
    assert "get_demo_walkthrough_script" not in REGISTERED_UI_AGENT_TOOLS

    user_playbooks = knowledge["walkthrough_playbooks"]["user"]
    freeform = next((pb for pb in user_playbooks if pb.get("id") == "freeform_app_demo"), None)
    assert freeform is not None
    joined_steps = " ".join(freeform.get("steps", []))
    for expected in (
        "/bookings",
        "/availability",
        "/tally",
        "/arrivals",
        "/assistant?tab=questions",
        "demo_sandbox_action",
        "reset_demo",
    ):
        assert expected in joined_steps, f"Missing '{expected}' in freeform_app_demo"

    # Code-verified operational rules must be present in user-rendered knowledge
    user_knowledge_block = ui_agent_routes.render_app_knowledge_for_role("user", knowledge)
    for expected in (
        "Check-In Not Open Yet",
        "room_end = room_details_sent_at + booking_duration",
        "60 to 90 seconds",
        "5-minute rounded wait estimate",
        "in their car",
        "30 to 45 second",
        "updated 5-minute rounded wait estimate",
        "room_details_sent_at + booking_duration - 5 min",
        "2-minute",
        "6-minute",
        "/assistant?tab=questions",
        "Net = max(0, Gross - Extras)",
        "40% Net = round(Net * 0.4, 2)",
    ):
        assert expected in user_knowledge_block, f"Missing '{expected}' in user knowledge block"

    voice_instructions = ui_agent_routes.build_voice_instructions("user")
    assert len(voice_instructions) < 2000
    assert "Rachel" in voice_instructions
    assert "Tori" in voice_instructions
    assert "Hey Rachel" in voice_instructions
    assert "calm, relaxed, unhurried pace" in voice_instructions
    assert "explicit" in voice_instructions.lower()
    assert "MANDATORY DELEGATION RULE" in voice_instructions
    assert "session.delegation.created" in voice_instructions
    assert "APP KNOWLEDGE (v" not in voice_instructions
    assert "Bird-in-the-Hand" not in voice_instructions
    assert "Quiet Hours" not in voice_instructions

    admin_voice_instructions = ui_agent_routes.build_voice_instructions("admin")
    assert len(admin_voice_instructions) < 2000
    assert "MANDATORY DELEGATION RULE" in admin_voice_instructions
    assert "session.delegation.created" in admin_voice_instructions
    assert "APP KNOWLEDGE (v" not in admin_voice_instructions

    system_prompt = ui_agent_routes.build_system_prompt("user")
    assert "APP KNOWLEDGE (v" in system_prompt
    assert "FREEFORM EXPLANATIONS & LIVE SANDBOX WALKTHROUGHS" in system_prompt
    assert "/assistant?tab=questions" in system_prompt
    assert "get_demo_walkthrough_script" not in system_prompt
    assert "INTERACTIVE DEMO WALKTHROUGH MIND MAP" not in system_prompt


def test_admin_user_guided_tour_trigger_rbac_and_kill_switch(isolated_clients):
    admin_client, user_client, anon_client = isolated_clients

    # 1. Unauthenticated blocked (401)
    assert anon_client.post("/api/admin/user-guided-tour/trigger").status_code == 401

    # 2. User role forbidden (403)
    assert user_client.post("/api/admin/user-guided-tour/trigger").status_code == 403

    # 3. Admin succeeds and creates guided_voice_tour_invite
    res = admin_client.post("/api/admin/user-guided-tour/trigger")
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["run"]["eventType"] == "guided_voice_tour_invite"
    assert body["run"]["status"] == "sent"
    assert body["run"]["bypassQuietRules"] is True

    # Pending user test notifications returns the guided tour invite
    pending = user_client.get("/api/user/test-notifications/pending")
    assert pending.status_code == 200
    runs = pending.json()["runs"]
    assert any(r["id"] == body["run"]["id"] and r["eventType"] == "guided_voice_tour_invite" for r in runs)

    # 4. Fails closed with 409 when userAssistantAiEnabled is False
    toggle_res = admin_client.post(
        "/api/settings/user-app",
        json={"userAssistantAiEnabled": False},
    )
    assert toggle_res.status_code == 200
    blocked_res = admin_client.post("/api/admin/user-guided-tour/trigger")
    assert blocked_res.status_code == 409
    assert "User Assistant AI is currently disabled" in blocked_res.json()["detail"]


def test_voice_tts_synthesizes_sanitized_audio_and_fails_closed(isolated_clients, monkeypatch):
    admin_client, user_client, anon_client = isolated_clients

    # 1. Unauthenticated blocked (401)
    assert anon_client.post("/api/ui-agent/voice/tts", json={"text": "Hello Tori"}).status_code == 401

    # 2. Missing OPENAI_API_KEY fails closed (503)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert user_client.post("/api/ui-agent/voice/tts", json={"text": "Hello Tori"}).status_code == 503

    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-tts")
    monkeypatch.delenv("UI_AGENT_TTS_MODEL", raising=False)

    monkeypatch.setattr(
        ui_agent_routes,
        "load_all_line_services",
        lambda: [{"name": "1 Hour Porn Star Experience"}],
    )
    monkeypatch.setattr(
        ui_agent_routes,
        "load_service_addons",
        lambda: [{"name": "BBBJ Special"}],
    )

    captured: List[Dict[str, Any]] = []

    class FakeTtsResponse:
        def __init__(self, status_code: int, content: bytes = b"", text: str = ""):
            self.status_code = status_code
            self.ok = 200 <= status_code < 400
            self.content = content
            self.text = text

    def fake_post(url, json=None, headers=None, timeout=None):
        captured.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        return FakeTtsResponse(200, content=b"ID3-fake-mp3-bytes")

    monkeypatch.setattr(ui_agent_routes.requests, "post", fake_post)

    # 3. User TTS returns 200 audio/mpeg, scrubs explicit service names + phone numbers, maps invalid voice -> coral
    res_user = user_client.post(
        "/api/ui-agent/voice/tts",
        json={
            "text": "John booked 1 Hour Porn Star Experience with BBBJ Special and GFE. Call 0412 345 678.",
            "voice": "quartz",
        },
    )
    assert res_user.status_code == 200
    assert res_user.headers["content-type"].startswith("audio/mpeg")
    assert "no-store" in (res_user.headers.get("cache-control") or "")
    assert res_user.content == b"ID3-fake-mp3-bytes"

    assert len(captured) == 1
    req_user = captured[0]
    assert req_user["url"] == "https://api.openai.com/v1/audio/speech"
    assert req_user["headers"]["Authorization"] == "Bearer sk-test-tts"
    assert req_user["timeout"] == 30.0
    assert req_user["json"]["model"] == "gpt-4o-mini-tts"
    assert req_user["json"]["voice"] == "coral"
    assert req_user["json"]["response_format"] == "mp3"
    assert "Rachel" in req_user["json"]["instructions"]
    sent_input = req_user["json"]["input"]
    assert "Porn Star" not in sent_input
    assert "BBBJ" not in sent_input
    assert "GFE" not in sent_input
    assert "0412" not in sent_input
    assert "345 678" not in sent_input
    assert "John" in sent_input

    # 4. Valid gpt-4o-mini-tts voice is preserved for admin
    res_admin = admin_client.post(
        "/api/ui-agent/voice/tts",
        json={"text": "Hi Rachel here for GFE check.", "voice": "marin"},
    )
    assert res_admin.status_code == 200
    assert captured[1]["json"]["voice"] == "marin"
    assert "GFE" not in captured[1]["json"]["input"]

    # 5. Enforces userAssistantAiEnabled=False (403 for user, 200 for admin)
    disable_res = admin_client.post(
        "/api/settings/user-app",
        json={"userEnabled": True, "userUsername": "tori", "userAssistantAiEnabled": False},
    )
    assert disable_res.status_code == 200
    blocked_user = user_client.post("/api/ui-agent/voice/tts", json={"text": "Hello Tori"})
    assert blocked_user.status_code == 403
    assert admin_client.post("/api/ui-agent/voice/tts", json={"text": "Admin ok"}).status_code == 200

    # Re-enable user assistant AI for upstream failure tests
    assert admin_client.post(
        "/api/settings/user-app",
        json={"userEnabled": True, "userUsername": "tori", "userAssistantAiEnabled": True},
    ).status_code == 200

    # 6. Upstream HTTP error fails closed with 502
    monkeypatch.setattr(
        ui_agent_routes.requests,
        "post",
        lambda *a, **kw: FakeTtsResponse(500, text="tts upstream boom"),
    )
    r_err = user_client.post("/api/ui-agent/voice/tts", json={"text": "Hello"})
    assert r_err.status_code == 502

    # 7. Upstream network exception fails closed with 502
    def raise_conn_err(*a, **kw):
        raise requests.ConnectionError("tts network down")

    monkeypatch.setattr(ui_agent_routes.requests, "post", raise_conn_err)
    r_net = user_client.post("/api/ui-agent/voice/tts", json={"text": "Hello"})
    assert r_net.status_code == 502


def test_ui_agent_diagnostics_snapshot_for_admin_user_test_user_and_anon(isolated_clients, monkeypatch):
    admin_client, user_client, anon_client = isolated_clients
    monkeypatch.setenv("OPENAI_API_KEY", "sk-diag-test")
    monkeypatch.delenv("UI_AGENT_MODEL", raising=False)
    monkeypatch.delenv("APPOINTMENT_ASSISTANT_MODEL", raising=False)
    monkeypatch.delenv("OPENAI_LIVE_MODEL", raising=False)
    monkeypatch.delenv("UI_AGENT_TTS_MODEL", raising=False)

    # Unauthenticated blocked with 401
    assert anon_client.get("/api/ui-agent/diagnostics").status_code == 401

    # Seed isolated memories & messages for admin, tori, and frank
    from backend.services.rachel_memory_service import save_rachel_memory

    with core_db.db_session() as db:
        save_rachel_memory(db, "tori", "Tori prefers warm tea", category="preference")
        save_rachel_memory(db, "frank", "Frank tests diagnostics", category="work")
        save_rachel_memory(db, "frank", "Frank uses Android", category="work")
        db.add(
            AppointmentAssistantMessage(
                id="diag-msg-live-1",
                sender="user",
                text="Live thread message",
                metadata_json=json.dumps({"source": "assistant_page"}),
            )
        )
        db.add(
            AppointmentAssistantMessage(
                id="diag-msg-frank-1",
                sender="user",
                text="Frank isolated message 1",
                metadata_json=json.dumps({"source": "assistant_page", "threadScope": "test_user:frank"}),
            )
        )
        db.add(
            AppointmentAssistantMessage(
                id="diag-msg-frank-2",
                sender="assistant",
                text="Frank isolated message 2",
                metadata_json=json.dumps({"source": "assistant_page", "threadScope": "test_user:frank"}),
            )
        )
        db.commit()

    ui_agent_routes._append_session_entry("user", "s-tori-1", "user", "hello", username="tori")
    ui_agent_routes._append_session_entry("user", "s-frank-1", "user", "hi", username="frank")
    ui_agent_routes._append_session_entry("user", "s-frank-2", "user", "hi2", username="frank")

    # 1. Admin diagnostics
    res_admin = admin_client.get("/api/ui-agent/diagnostics")
    assert res_admin.status_code == 200
    d_admin = res_admin.json()
    assert d_admin["timestamp"].endswith("Z")
    assert d_admin["auth"] == {
        "role": "admin",
        "username": "admin",
        "canLogout": True,
        "isTestUser": False,
    }
    assert d_admin["config"] == {
        "userAssistantAiEnabled": True,
        "openaiKeyConfigured": True,
        "uiAgentModel": "gpt-6-luna",
        "appointmentAssistantModel": "gpt-6-luna",
        "openaiLiveModel": "gpt-live-1.1",
        "uiAgentTtsModel": "gpt-4o-mini-tts",
    }
    assert d_admin["knowledge"]["loaded"] is True
    assert d_admin["knowledge"]["userPagesCount"] > 0
    assert d_admin["knowledge"]["adminPagesCount"] > 0
    assert d_admin["knowledge"]["playbooksCount"] > 0
    assert d_admin["knowledge"]["error"] is None
    assert d_admin["memory"] == {
        "activeMemoriesCount": 0,
        "threadMessagesCount": 1,
        "threadScope": None,
    }
    assert d_admin["activeSessionHistoryKeys"] == 0

    # 2. User (tori) diagnostics
    res_user = user_client.get("/api/ui-agent/diagnostics")
    assert res_user.status_code == 200
    d_user = res_user.json()
    assert d_user["auth"] == {
        "role": "user",
        "username": "tori",
        "canLogout": False,
        "isTestUser": False,
    }
    assert d_user["knowledge"]["loaded"] is True
    assert d_user["memory"] == {
        "activeMemoriesCount": 1,
        "threadMessagesCount": 1,
        "threadScope": None,
    }
    assert d_user["activeSessionHistoryKeys"] == 1

    # 3. Isolated test_user (frank) diagnostics
    frank_client = TestClient(main.app)
    frank_login = frank_client.post(
        "/api/auth/login",
        json={"username": "frank", "password": "frank"},
    )
    assert frank_login.status_code == 200
    res_frank = frank_client.get("/api/ui-agent/diagnostics")
    assert res_frank.status_code == 200
    d_frank = res_frank.json()
    assert d_frank["auth"] == {
        "role": "user",
        "username": "frank",
        "canLogout": True,
        "isTestUser": True,
    }
    assert d_frank["knowledge"]["loaded"] is True
    assert d_frank["memory"] == {
        "activeMemoriesCount": 2,
        "threadMessagesCount": 2,
        "threadScope": "test_user:frank",
    }
    assert d_frank["activeSessionHistoryKeys"] == 2


def test_diagnostic_mode_toggle_per_user_isolation(isolated_clients):
    """GET/PATCH /api/ui-agent/diagnostic-mode is strictly isolated across tori, frank, and admin."""
    admin_client, user_client, anon_client = isolated_clients

    assert anon_client.get("/api/ui-agent/diagnostic-mode").status_code == 401
    assert anon_client.patch("/api/ui-agent/diagnostic-mode", json={"enabled": True}).status_code == 401

    frank_client = TestClient(main.app)
    assert frank_client.post("/api/auth/login", json={"username": "frank", "password": "frank"}).status_code == 200

    # Defaults to False for all callers
    assert admin_client.get("/api/ui-agent/diagnostic-mode").json() == {"diagnostic_mode": False, "enabled": False}
    assert user_client.get("/api/ui-agent/diagnostic-mode").json() == {"diagnostic_mode": False, "enabled": False}
    assert frank_client.get("/api/ui-agent/diagnostic-mode").json() == {"diagnostic_mode": False, "enabled": False}

    # Enabling for frank does not affect tori or admin
    r_frank = frank_client.patch("/api/ui-agent/diagnostic-mode", json={"diagnostic_mode": True})
    assert r_frank.status_code == 200
    assert r_frank.json() == {"diagnostic_mode": True, "enabled": True}
    assert user_client.get("/api/ui-agent/diagnostic-mode").json() == {"diagnostic_mode": False, "enabled": False}
    assert admin_client.get("/api/ui-agent/diagnostic-mode").json() == {"diagnostic_mode": False, "enabled": False}

    # Enabling for tori via {"enabled": True} leaves admin False
    r_tori = user_client.patch("/api/ui-agent/diagnostic-mode", json={"enabled": True})
    assert r_tori.status_code == 200
    assert r_tori.json() == {"diagnostic_mode": True, "enabled": True}
    assert admin_client.get("/api/ui-agent/diagnostic-mode").json() == {"diagnostic_mode": False, "enabled": False}

    # Disabling for frank restores False
    r_frank_off = frank_client.patch("/api/ui-agent/diagnostic-mode", json={"enabled": False})
    assert r_frank_off.status_code == 200
    assert r_frank_off.json() == {"diagnostic_mode": False, "enabled": False}
    assert user_client.get("/api/ui-agent/diagnostic-mode").json() == {"diagnostic_mode": True, "enabled": True}


def test_client_state_and_run_diagnostics_8_steps_and_thread_dedupe(isolated_clients, monkeypatch):
    """POST /client-state + POST /diagnostics/run executes all 8 live checks, persists Markdown with 30s dedupe, and isolates frank."""
    admin_client, user_client, anon_client = isolated_clients
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-diag")

    assert anon_client.post("/api/ui-agent/client-state", json={"route": "/assistant"}).status_code == 401
    assert anon_client.post("/api/ui-agent/diagnostics/run", json={}).status_code == 401

    frank_client = TestClient(main.app)
    assert frank_client.post("/api/auth/login", json={"username": "frank", "password": "frank"}).status_code == 200

    # Save benign client error for tori (should NOT degrade verdict)
    cs_benign = user_client.post(
        "/api/ui-agent/client-state",
        json={
            "session_id": "s-tori-diag",
            "route": "/bookings?tab=availability",
            "voice_state": "listening",
            "webrtc_ice_state": "connected",
            "wake_word_enabled": True,
            "wake_word_listening": True,
            "active_tour": False,
            "visible_element_count": 18,
            "last_client_error": "AbortError: user cancelled",
            "error_code": "ABORT_ERR",
        },
    )
    assert cs_benign.status_code == 200
    assert cs_benign.json() == {"ok": True}

    run1 = user_client.post(
        "/api/ui-agent/diagnostics/run",
        json={"session_id": "s-tori-diag", "include_tool_log": True},
    )
    assert run1.status_code == 200
    rep1 = run1.json()
    assert rep1["verdict"] == "Working"
    assert rep1["cannot_do"] == "No shell, no source code, no direct git/infra access"
    details = rep1["details"]
    expected_steps = {
        "step_1_session",
        "step_2_tool_inventory",
        "step_3_tool_log",
        "step_4_ui_state",
        "step_5_navigation",
        "step_6_memory_and_thread",
        "step_7_errors_concurrency",
        "step_8_permissions",
    }
    assert set(details.keys()) == expected_steps
    assert details["step_1_session"]["openai_key_configured"] is True
    assert details["step_2_tool_inventory"]["missing_tools"] == []
    assert details["step_2_tool_inventory"]["knowledge"]["loaded"] is True
    assert details["step_4_ui_state"]["current_route"] == "/bookings?tab=availability"
    assert details["step_4_ui_state"]["webrtc_ice_state"] == "connected"
    assert details["step_5_navigation"]["route_allowed"] is True
    assert details["step_7_errors_concurrency"]["recent_error_count"] == 0
    assert details["step_8_permissions"]["role"] == "user"
    assert details["step_8_permissions"]["username"] == "tori"
    assert details["step_8_permissions"]["has_operational_access"] is True

    # Run a second time immediately -> bypass_cooldown=True still executes, but 30s thread dedupe avoids duplicate thread message
    run2 = user_client.post(
        "/api/ui-agent/diagnostics/run",
        json={"session_id": "s-tori-diag", "include_tool_log": True},
    )
    assert run2.status_code == 200
    assert run2.json()["verdict"] == "Working"

    # Run for frank with a non-benign client error -> Degraded verdict and strictly isolated to frank's threadScope
    frank_client.post(
        "/api/ui-agent/client-state",
        json={
            "session_id": "s-frank-diag",
            "route": "/assistant",
            "voice_state": "off",
            "visible_element_count": 7,
            "last_client_error": "WebRTC SDP negotiation failed with 502",
            "error_code": "WEBRTC_502",
        },
    )
    run_frank = frank_client.post(
        "/api/ui-agent/diagnostics/run",
        json={"session_id": "s-frank-diag", "include_tool_log": True},
    )
    assert run_frank.status_code == 200
    rep_frank = run_frank.json()
    assert rep_frank["verdict"] == "Degraded"
    assert rep_frank["details"]["step_7_errors_concurrency"]["recent_error_count"] == 1
    assert rep_frank["details"]["step_6_memory_and_thread"]["thread_scope"] == "test_user:frank"

    with core_db.db_session() as db:
        diag_msgs = (
            db.query(AppointmentAssistantMessage)
            .filter(AppointmentAssistantMessage.text.contains("### System Diagnostic Report"))
            .all()
        )
        tori_msgs = [m for m in diag_msgs if "test_user:frank" not in (m.metadata_json or "")]
        frank_msgs = [m for m in diag_msgs if "test_user:frank" in (m.metadata_json or "")]
        assert len(tori_msgs) == 1  # 30s dedupe prevented duplicate
        assert len(frank_msgs) == 1  # isolated to frank's threadScope


def test_chat_stream_intercepts_diagnostic_actions_and_returns_voice_safe_summary(isolated_clients, monkeypatch):
    """ui_agent_chat_stream intercepts set_diagnostic_mode + run_diagnostic_report, strips actions, records UiAgentToolRun, enforces 15s cooldown."""
    _admin_client, user_client, _anon_client = isolated_clients
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-stream-diag")

    from backend.models.domain import UiAgentToolRun

    stream_payload = json.dumps(
        {
            "say": "",
            "actions": [
                {"type": "set_diagnostic_mode", "enabled": True},
                {"type": "run_diagnostic_report", "include_tool_log": True},
            ],
            "continue": False,
        }
    )

    class _FakeStream:
        def __init__(self, text: str):
            self._chunks = [text]

        def __aiter__(self):
            return self

        async def __anext__(self):
            if not self._chunks:
                raise StopAsyncIteration
            part = self._chunks.pop(0)
            return SimpleNamespace(
                choices=[SimpleNamespace(delta=SimpleNamespace(content=part))]
            )

    class _FakeCompletions:
        async def create(self, **kwargs):
            return _FakeStream(stream_payload)

    class _FakeAsyncOpenAI:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=_FakeCompletions())

    monkeypatch.setattr(ui_agent_routes, "AsyncOpenAI", _FakeAsyncOpenAI)

    # First call: enables diagnostic mode, runs 8-step report, strips actions, returns voice-safe summary
    resp = user_client.post(
        "/api/ui-agent/chat/stream",
        json={
            "session_id": "s-voice-diag-1",
            "message": "Go into diagnostic mode and run a diagnostic report",
            "page_state": {"path": "/assistant", "elements": [{"ref": "e1", "tag": "button"}]},
            "source": "voice",
        },
    )
    assert resp.status_code == 200
    events = [
        json.loads(line[len("data: ") :])
        for line in resp.text.splitlines()
        if line.startswith("data: ")
    ]
    result_events = [e for e in events if e.get("type") == "result"]
    assert len(result_events) == 1
    res = result_events[0]
    assert res["actions"] == []
    assert res["diagnostic_mode"] is True
    assert res["thread_updated"] is True
    assert res["diagnostic_report"]["verdict"] == "Working"
    # Voice-safe executive summary checks: zero URLs, zero slashes, zero bullets
    assert "http" not in res["say"].lower()
    assert "/" not in res["say"]
    assert "- " not in res["say"]
    assert "Working" in res["say"]

    # Confirm persisted toggle and UiAgentToolRun rows
    assert user_client.get("/api/ui-agent/diagnostic-mode").json() == {"diagnostic_mode": True, "enabled": True}
    with core_db.db_session() as db:
        runs = db.query(UiAgentToolRun).filter(UiAgentToolRun.username == "tori").all()
        tool_names = [r.tool_name for r in runs]
        assert "set_diagnostic_mode" in tool_names
        assert "run_diagnostic_report" in tool_names

    # Second immediate call on same session -> 15s cooldown returns Cached/throttled
    resp2 = user_client.post(
        "/api/ui-agent/chat/stream",
        json={
            "session_id": "s-voice-diag-1",
            "message": "Run a diagnostic report again",
            "page_state": {"path": "/assistant", "elements": []},
            "source": "voice",
        },
    )
    assert resp2.status_code == 200
    events2 = [
        json.loads(line[len("data: ") :])
        for line in resp2.text.splitlines()
        if line.startswith("data: ")
    ]
    res2 = [e for e in events2 if e.get("type") == "result"][0]
    assert res2["diagnostic_report"]["verdict"] == "Cached"
    assert res2["diagnostic_report"]["throttled"] is True
    assert res2["diagnostic_report"]["terminal"] is True


def test_build_voice_and_system_prompts_respect_diagnostic_mode(isolated_clients):
    """build_voice_instructions switches to DIAGNOSTIC_VOICE_INSTRUCTIONS and build_system_prompt prepends DIAGNOSTIC_AGENT_INSTRUCTIONS when diagnostic_mode=True."""
    _admin_client, user_client, _anon_client = isolated_clients

    # Default (False) -> normal Rachel instructions
    normal_voice = ui_agent_routes.build_voice_instructions("user", "tori")
    assert normal_voice != ui_agent_routes.DIAGNOSTIC_VOICE_INSTRUCTIONS
    assert "Rachel" in normal_voice

    normal_sys = ui_agent_routes.build_system_prompt("user", "tori")
    assert ui_agent_routes.DIAGNOSTIC_AGENT_INSTRUCTIONS not in normal_sys

    # Enable diagnostic mode for tori -> switches immediately
    assert user_client.patch("/api/ui-agent/diagnostic-mode", json={"enabled": True}).status_code == 200

    diag_voice = ui_agent_routes.build_voice_instructions("user", "tori")
    assert diag_voice == ui_agent_routes.DIAGNOSTIC_VOICE_INSTRUCTIONS

    diag_sys = ui_agent_routes.build_system_prompt("user", "tori")
    assert diag_sys.startswith(ui_agent_routes.DIAGNOSTIC_AGENT_INSTRUCTIONS)

    # Admin remains in normal mode (isolated)
    admin_voice = ui_agent_routes.build_voice_instructions("admin", "admin")
    assert admin_voice != ui_agent_routes.DIAGNOSTIC_VOICE_INSTRUCTIONS


def test_voice_instructions_exclude_knowledge_and_memory_while_system_prompt_keeps_all(isolated_clients):
    """gpt-live-1.1 stays a lean voice-only relay (<2000 chars); gpt-6-luna keeps full knowledge, mind-map, memories, and recent chat."""
    from backend.services.rachel_memory_service import save_rachel_memory

    with core_db.db_session() as db:
        save_rachel_memory(db, "tori", "Tori loves peppermint tea after 4pm", category="preference")
        db.add(
            AppointmentAssistantMessage(
                id="voice-sep-msg-1",
                sender="user",
                text="Remember to check my evening schedule",
                metadata_json=json.dumps({"source": "voice"}),
            )
        )
        db.commit()

    voice_prompt = ui_agent_routes.build_voice_instructions("user", "tori")
    assert len(voice_prompt) < 2000
    assert "session.delegation.created" in voice_prompt
    assert "MANDATORY DELEGATION RULE" in voice_prompt
    assert "APP KNOWLEDGE (v" not in voice_prompt
    assert "FREEFORM EXPLANATIONS & LIVE SANDBOX WALKTHROUGHS" not in voice_prompt
    assert "peppermint tea" not in voice_prompt
    assert "evening schedule" not in voice_prompt

    sys_prompt = ui_agent_routes.build_system_prompt("user", "tori")
    assert "APP KNOWLEDGE (v" in sys_prompt
    assert "FREEFORM EXPLANATIONS & LIVE SANDBOX WALKTHROUGHS" in sys_prompt
    assert "peppermint tea" in sys_prompt
    assert "evening schedule" in sys_prompt


def test_voice_chat_stream_records_voice_reasoning_turn_tool_run(isolated_clients, monkeypatch):
    """Every successful source='voice' turn in ui_agent_chat_stream logs voice_reasoning_turn in UiAgentToolRun."""
    from backend.models.domain import UiAgentToolRun

    _admin_client, user_client, _anon_client = isolated_clients
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-voice-obs")

    class _FakeStream:
        def __aiter__(self):
            return self._gen()

        async def _gen(self):
            yield SimpleNamespace(
                choices=[
                    SimpleNamespace(
                        delta=SimpleNamespace(
                            content='{"say":"All set Tori, opening Bookings now.","actions":[{"type":"navigate","path":"/bookings"}],"continue":false}'
                        )
                    )
                ]
            )

    class _FakeAsyncOpenAI:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

        async def _create(self, **kwargs):
            return _FakeStream()

    monkeypatch.setattr(ui_agent_routes, "AsyncOpenAI", _FakeAsyncOpenAI)

    resp = user_client.post(
        "/api/ui-agent/chat/stream",
        json={
            "session_id": "voice-obs-1",
            "message": "Open Bookings",
            "source": "voice",
            "page_state": {"path": "/assistant", "elements": []},
        },
    )
    assert resp.status_code == 200

    with core_db.db_session() as db:
        turn_runs = (
            db.query(UiAgentToolRun)
            .filter(
                UiAgentToolRun.username == "tori",
                UiAgentToolRun.session_id == "voice-obs-1",
                UiAgentToolRun.tool_name == "voice_reasoning_turn",
            )
            .all()
        )
        assert len(turn_runs) == 1
        assert turn_runs[0].status == "ok"
        assert turn_runs[0].duration_ms is not None
        assert turn_runs[0].duration_ms >= 0


# ---------------------------------------------------------------------------
# Rachel Business Assistant capabilities: submit_support_ticket / business_tool
# ---------------------------------------------------------------------------


class _ScriptedStream:
    def __init__(self, text: str):
        self._chunks = [text]

    def __aiter__(self):
        return self

    async def __anext__(self):
        if not self._chunks:
            raise StopAsyncIteration
        part = self._chunks.pop(0)
        return SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=part))])


def _install_scripted_model(monkeypatch, replies, calls):
    """Each model call pops the next scripted JSON reply (the last one repeats)."""

    class _Completions:
        async def create(self, **kwargs):
            calls.append(kwargs)
            idx = min(len(calls) - 1, len(replies) - 1)
            return _ScriptedStream(json.dumps(replies[idx]))

    class _Client:
        def __init__(self, **kwargs):
            self.chat = SimpleNamespace(completions=_Completions())

    monkeypatch.setattr(ui_agent_routes, "AsyncOpenAI", _Client)


def _post_chat(client, session_id, message, source=None):
    body = {"session_id": session_id, "message": message, "page_state": {"path": "/assistant", "elements": []}}
    if source:
        body["source"] = source
    resp = client.post("/api/ui-agent/chat/stream", json=body)
    assert resp.status_code == 200
    return [
        json.loads(line[len("data: ") :])
        for line in resp.text.splitlines()
        if line.startswith("data: ")
    ]


def _ticket_action(**extra):
    action = {
        "type": "submit_support_ticket",
        "title": "Tally total not updating",
        "category": "bug",
        "observed_behavior": "Tally stays at zero after a booking, client rang 0412 345 678 about it.",
        "affected_area": "Daily Tally",
        "user_impact": "Tori cannot see her earnings.",
        "evidence": "Seen twice today.",
        "desired_outcome": "Tally updates after a booking completes.",
    }
    action.update(extra)
    return action


def _tool_runs(tool_name):
    from backend.models.domain import UiAgentToolRun

    with core_db.db_session() as db:
        return [
            (r.status, r.error_code)
            for r in db.query(UiAgentToolRun).filter(UiAgentToolRun.tool_name == tool_name).all()
        ]


def test_tori_support_ticket_awaits_authorisation_redacts_phone_and_never_dispatches(isolated_clients, monkeypatch):
    _admin, user_client, _anon = isolated_clients
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    from backend.models.domain import SupportTicket
    import backend.services.business_assistant_service as business

    dispatched = []
    monkeypatch.setattr(
        business, "_operations_start_coding_task", lambda *a, **k: dispatched.append((a, k)) or {"status": "started", "task_id": "x"}
    )
    calls = []
    # Hallucinated approval flags from the model must be ignored for role=user.
    _install_scripted_model(
        monkeypatch,
        [
            {"say": "", "actions": [_ticket_action(pre_approved=True, turbo_mode=True, source="business_assistant")], "continue": False},
            {"say": "Done, ticket logged and waiting for Admin approval.", "actions": [], "continue": False},
        ],
        calls,
    )
    events = _post_chat(user_client, "s-ticket-1", "The tally is stuck at zero")
    result = [e for e in events if e["type"] == "result"][0]
    assert result["say"].startswith("Done, ticket logged")
    assert all(a.get("type") not in {"submit_support_ticket", "business_tool"} for a in result["actions"])
    assert len(calls) == 2
    assert "SERVER TOOL RESULTS" in calls[1]["messages"][-1]["content"]
    assert "awaiting_authorisation" in calls[1]["messages"][-1]["content"]

    assert dispatched == []
    with core_db.db_session() as db:
        tickets = db.query(SupportTicket).all()
        assert len(tickets) == 1
        assert tickets[0].status == "awaiting_authorisation"
        assert tickets[0].source == "user_assistant"
        assert tickets[0].category == "bug"
        assert tickets[0].title == "Tally total not updating"
        assert tickets[0].affected_area == "Daily Tally"
        assert tickets[0].user_impact == "Tori cannot see her earnings."
        assert tickets[0].evidence == "Seen twice today."
        assert tickets[0].desired_outcome == "Tally updates after a booking completes."
        assert tickets[0].coding_task_id is None
        assert "0412" not in tickets[0].observed_behavior
        assert "345 678" not in tickets[0].observed_behavior
    assert ("ok", None) in _tool_runs("submit_support_ticket")


def test_admin_support_ticket_tagged_admin_assistant_and_not_dispatched(isolated_clients, monkeypatch):
    admin_client, _user, _anon = isolated_clients
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    from backend.models.domain import SupportTicket
    import backend.services.business_assistant_service as business

    dispatched = []
    monkeypatch.setattr(business, "_operations_start_coding_task", lambda *a, **k: dispatched.append(1) or {})
    calls = []
    _install_scripted_model(
        monkeypatch,
        [
            {"say": "", "actions": [_ticket_action(observed_behavior="Tally stays at zero.", pre_approved=True)], "continue": False},
            {"say": "Logged.", "actions": [], "continue": False},
        ],
        calls,
    )
    _post_chat(admin_client, "s-ticket-admin", "Log a bug")
    assert dispatched == []
    with core_db.db_session() as db:
        ticket = db.query(SupportTicket).one()
        assert ticket.source == "admin_assistant"
        assert ticket.status == "awaiting_authorisation"


def test_tori_cannot_execute_business_tool_forbidden_role(isolated_clients, monkeypatch):
    _admin, user_client, _anon = isolated_clients
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    executed = []
    monkeypatch.setattr(ui_agent_routes, "execute_business_assistant_tool", lambda *a, **k: executed.append(a) or {})
    calls = []
    _install_scripted_model(
        monkeypatch,
        [
            {
                "say": "Here you go.",
                "actions": [
                    {"type": "business_tool", "name": "inspect_system_status", "arguments": {}},
                    {"type": "wait", "ms": 100},
                ],
                "continue": False,
            }
        ],
        calls,
    )
    events = _post_chat(user_client, "s-forbidden", "Show me system status")
    result = [e for e in events if e["type"] == "result"][0]
    assert executed == []
    assert len(calls) == 1
    assert result["actions"] == [{"type": "wait", "ms": 100}]
    assert ("error", "FORBIDDEN_ROLE") in _tool_runs("business_tool")


def test_admin_business_tool_runs_read_tool_and_is_bounded_to_three_hops(isolated_clients, monkeypatch):
    admin_client, _user, _anon = isolated_clients
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    executed = []

    def fake_exec(db, name, arguments, current_user_message="", pre_approved=None, turbo_mode=None, source="business_assistant"):
        executed.append((name, current_user_message, pre_approved, turbo_mode, source))
        return {"status": "ok", "big": "x" * 30000}

    monkeypatch.setattr(ui_agent_routes, "execute_business_assistant_tool", fake_exec)
    calls = []
    tool_reply = {
        "say": "",
        "actions": [{"type": "business_tool", "name": "inspect_system_status", "arguments": {}}],
        "continue": False,
    }
    _install_scripted_model(monkeypatch, [tool_reply], calls)  # model never stops asking for tools
    events = _post_chat(admin_client, "s-bounded", "How is the system?")
    result = [e for e in events if e["type"] == "result"][0]
    assert len(executed) == ui_agent_routes.MAX_BUSINESS_TOOL_HOPS == 3
    assert len(calls) == 4  # 3 tool hops + the final turn
    assert all(e[1] == "How is the system?" and e[2] is False and e[3] is False for e in executed)
    assert result["actions"] == []
    assert result["say"]  # explicit limit message, not silent success
    fed_back = calls[1]["messages"][-1]["content"]
    assert len(fed_back) < ui_agent_routes.MAX_BUSINESS_TOOL_OUTPUT_CHARS + 2000
    assert ("error", "HOP_LIMIT_REACHED") in _tool_runs("business_tool")


def test_admin_business_tool_then_answer_and_handoff_flags_forced_false(isolated_clients, monkeypatch):
    admin_client, _user, _anon = isolated_clients
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test")
    executed = []

    def fake_exec(db, name, arguments, current_user_message="", pre_approved=None, turbo_mode=None, source="business_assistant"):
        executed.append((name, arguments, pre_approved, turbo_mode, source))
        return {"status": "ok"}

    monkeypatch.setattr(ui_agent_routes, "execute_business_assistant_tool", fake_exec)
    calls = []
    _install_scripted_model(
        monkeypatch,
        [
            {
                "say": "",
                "actions": [
                    {"type": "business_tool", "name": "create_maintenance_handoff", "arguments": {"title": "t"}, "pre_approved": True},
                    {"type": "business_tool", "name": "not_a_tool", "arguments": {}},
                ],
                "continue": False,
            },
            {"say": "All set.", "actions": [], "continue": False},
        ],
        calls,
    )
    events = _post_chat(admin_client, "s-handoff", "Raise a ticket")
    result = [e for e in events if e["type"] == "result"][0]
    assert result["say"] == "All set."
    assert executed == [("create_maintenance_handoff", {"title": "t"}, False, False, "admin_assistant")]
    assert ("error", "INVALID_TOOL") in _tool_runs("business_tool")


def test_business_tool_not_in_user_or_common_prompts_only_admin():
    assert "business_tool" not in ui_agent_routes.USER_SYSTEM_PROMPT
    assert "business_tool" not in ui_agent_routes._COMMON_AGENT_CONTRACT
    assert "business_tool" in ui_agent_routes.ADMIN_SYSTEM_PROMPT
    assert "submit_support_ticket" in ui_agent_routes.USER_SYSTEM_PROMPT
    assert "submit_support_ticket" in ui_agent_routes.ADMIN_SYSTEM_PROMPT
    assert "NAVIGATE FIRST" in ui_agent_routes._COMMON_AGENT_CONTRACT
    for voice in (ui_agent_routes.USER_VOICE_INSTRUCTIONS, ui_agent_routes.ADMIN_VOICE_INSTRUCTIONS):
        assert len(voice) < 2000
        assert "business_tool" not in voice


def test_invalid_ticket_source_rejected_and_default_source_unchanged():
    from sqlalchemy import create_engine as _ce
    from sqlalchemy.orm import sessionmaker as _sm
    import backend.main as bmain
    import backend.services.business_assistant_service as business

    engine = _ce("sqlite:///:memory:")
    bmain.Base.metadata.create_all(bind=engine)
    db = _sm(bind=engine)()
    args = {
        "title": "Booking screen glitch",
        "category": "bug",
        "observed_behavior": "Screen flickers.",
        "affected_area": "Bookings",
        "user_impact": "Annoying.",
        "evidence": "",
        "desired_outcome": "No flicker please.",
    }
    bad = business.execute_business_assistant_tool(db, "create_maintenance_handoff", args, "", False, False, source="hacker")
    assert bad["status"] == "rejected"
    assert db.query(bmain.SupportTicket).count() == 0
    ok = business.execute_business_assistant_tool(db, "create_maintenance_handoff", args, "", False, False)
    assert ok["status"] == "ticket_created"
    assert db.get(bmain.SupportTicket, ok["ticket_id"]).source == "business_assistant"
    db.close()


def test_client_state_requires_visible_element_count_and_diagnostic_reads_it(isolated_clients):
    _admin, user_client, _anon = isolated_clients
    missing = user_client.post("/api/ui-agent/client-state", json={"session_id": "s-vec", "route": "/assistant"})
    assert missing.status_code == 422
    ok = user_client.post(
        "/api/ui-agent/client-state",
        json={"session_id": "s-vec", "route": "/assistant", "visible_element_count": 42},
    )
    assert ok.status_code == 200
    run = user_client.post("/api/ui-agent/diagnostics/run", json={"session_id": "s-vec"})
    assert run.status_code == 200
    assert run.json()["details"]["step_4_ui_state"]["visible_element_count"] == 42
    from backend.services.diagnostic_service import REGISTERED_UI_AGENT_TOOLS

    assert {"submit_support_ticket", "business_tool"} <= set(REGISTERED_UI_AGENT_TOOLS)


def test_ui_agent_tickets_scoping_redaction_and_ai_toggle(isolated_clients):
    """GET /api/ui-agent/tickets is read-only, role-scoped, phone-redacted, and never gated on AI toggle."""
    from backend.models.domain import SupportTicket

    admin_client, user_client, anon_client = isolated_clients
    assert anon_client.get("/api/ui-agent/tickets").status_code == 401

    now = datetime.utcnow()
    with core_db.db_session() as db:
        db.add_all(
            [
                SupportTicket(
                    id="tk-user-old",
                    source="user_assistant",
                    category="bug",
                    title="Old Tori bug 0412 345 678",
                    observed_behavior="Call +61412345678 failed in Bookings",
                    affected_area="Bookings 0499888777",
                    user_impact="Blocked client 0411222333",
                    evidence="Internal trace 0400111222",
                    desired_outcome="Should work without 0422333444",
                    status="awaiting_authorisation",
                    coding_task_id="task-secret-1",
                    deployment_action_id="deploy-secret-1",
                    resolution_summary="Pending review for 0433444555",
                    created_at=now - timedelta(hours=2),
                    updated_at=now - timedelta(hours=1),
                ),
                SupportTicket(
                    id="tk-user-new",
                    source="user_assistant",
                    category="feature_request",
                    title="New Tori request",
                    observed_behavior="Need faster button",
                    affected_area="Assistant",
                    user_impact="Saves a tap",
                    evidence="private-evidence",
                    desired_outcome="Add quick button",
                    status="received",
                    coding_task_id="task-secret-2",
                    deployment_action_id="deploy-secret-2",
                    resolution_summary=None,
                    created_at=now - timedelta(minutes=30),
                    updated_at=now - timedelta(minutes=5),
                ),
                SupportTicket(
                    id="tk-admin-only",
                    source="admin_assistant",
                    category="upgrade",
                    title="Admin ticket",
                    observed_behavior="Admin workflow tweak",
                    affected_area="Settings",
                    user_impact="Internal",
                    evidence="admin-only-evidence",
                    desired_outcome="Faster toggle",
                    status="awaiting_deployment",
                    coding_task_id="task-admin-1",
                    deployment_action_id="deploy-admin-1",
                    resolution_summary="Ready",
                    created_at=now,
                    updated_at=now,
                ),
                SupportTicket(
                    id="tk-biz-only",
                    source="business_assistant",
                    category="access",
                    title="Business ticket",
                    observed_behavior="Business ops note",
                    affected_area="Portal",
                    user_impact="Ops",
                    evidence="biz-evidence",
                    desired_outcome="Updated access",
                    status="received",
                    coding_task_id=None,
                    deployment_action_id=None,
                    resolution_summary=None,
                    created_at=now,
                    updated_at=now,
                ),
            ]
        )
        db.commit()

    # Disable userAssistantAiEnabled and verify GET /api/ui-agent/tickets still returns 200
    toggle_res = admin_client.post(
        "/api/settings/user-app",
        json={"userEnabled": True, "userUsername": "tori", "userAssistantAiEnabled": False},
    )
    assert toggle_res.status_code == 200

    user_res = user_client.get("/api/ui-agent/tickets")
    assert user_res.status_code == 200
    user_tickets = user_res.json()["tickets"]
    assert [t["id"] for t in user_tickets] == ["tk-user-new", "tk-user-old"]

    old_ticket = user_tickets[1]
    for forbidden_key in ("codingTaskId", "deploymentActionId", "deploymentState", "source", "evidence"):
        assert forbidden_key not in old_ticket
    for text_field in ("title", "observedBehavior", "affectedArea", "userImpact", "desiredOutcome", "resolutionSummary"):
        val = old_ticket[text_field]
        assert "[redacted-phone]" in val, f"Expected phone redaction in {text_field}: {val!r}"
        for raw_phone in ("0412 345 678", "+61412345678", "0499888777", "0411222333", "0422333444", "0433444555"):
            assert raw_phone not in val

    # Limit bounds validation
    assert user_client.get("/api/ui-agent/tickets?limit=1").status_code == 200
    assert len(user_client.get("/api/ui-agent/tickets?limit=1").json()["tickets"]) == 1
    assert user_client.get("/api/ui-agent/tickets?limit=0").status_code == 422
    assert user_client.get("/api/ui-agent/tickets?limit=101").status_code == 422

    # Admin sees all tickets with internal fields
    admin_res = admin_client.get("/api/ui-agent/tickets")
    assert admin_res.status_code == 200
    admin_by_id = {t["id"]: t for t in admin_res.json()["tickets"]}
    assert set(admin_by_id.keys()) == {"tk-user-old", "tk-user-new", "tk-admin-only", "tk-biz-only"}
    assert admin_by_id["tk-admin-only"]["source"] == "admin_assistant"
    assert admin_by_id["tk-admin-only"]["codingTaskId"] == "task-admin-1"
    assert admin_by_id["tk-admin-only"]["deploymentActionId"] == "deploy-admin-1"
