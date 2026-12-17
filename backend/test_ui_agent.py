"""Tests for Interactive UI Agent and GPT-Live WebRTC voice walkthrough routes."""

from __future__ import annotations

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
from backend.core.database import Base, get_db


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
    assert res.json() == {"authenticated": True, "role": "admin"}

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
    assert login_res.json() == {"authenticated": True, "role": "user"}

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
        assert session_cfg["model"] == "gpt-live-1"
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
    assert "Tori's User App" in captured_calls[0]["messages"][0]["content"]
    assert "Admin Portal" in captured_calls[1]["messages"][0]["content"]
