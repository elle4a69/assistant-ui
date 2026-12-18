"""Regression tests for:
1. Part A: Deterministic SQLite post-commit new_booking notification (zero self-deadlock).
2. Part B: Isolated test user `frank` (`frank`/`frank`) auth, cookie refresh, logout, telemetry isolation.
3. Part B: Per-user RachelMemory isolation, deduplication, server-side action interception, and Assistant thread scope.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import types
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

import backend.main as main_mod
from backend.core.database import Base
from backend.models.domain import (
    AppointmentAssistantMessage,
    ArrivalSession,
    RachelMemory,
    UserAppDiagnosticEvent,
    UserAppEvent,
)
from backend.routes import ui_agent as ui_agent_mod
from backend.services import auth_service, booking_service, user_service
from backend.services.appointment_workflow_service import (
    get_assistant_thread_state,
    post_assistant_message,
)
from backend.services.rachel_memory_service import (
    forget_rachel_memory,
    load_rachel_memories,
    save_rachel_memory,
)


def _setup_temp_env(tmp_path, monkeypatch):
    """Configure isolated file-backed SQLite DB and user_app_config.json for tests."""
    db_file = tmp_path / "test_assistant.db"
    cfg_file = tmp_path / "user_app_config.json"

    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False, "timeout": 1},
    )

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi_conn, _rec):
        cur = dbapi_conn.cursor()
        try:
            cur.execute("PRAGMA busy_timeout=500")
            cur.execute("PRAGMA journal_mode=WAL")
        finally:
            cur.close()

    Base.metadata.create_all(bind=engine)
    TestSession = sessionmaker(autocommit=False, autoflush=False, bind=engine)

    @contextmanager
    def _test_db_session():
        sess = TestSession()
        try:
            yield sess
        finally:
            sess.close()

    def _override_get_db():
        sess = TestSession()
        try:
            yield sess
        finally:
            sess.close()

    monkeypatch.setattr(main_mod, "engine", engine, raising=False)
    monkeypatch.setattr(main_mod, "SessionLocal", TestSession, raising=False)
    monkeypatch.setattr(main_mod, "USER_APP_CONFIG_PATH", str(cfg_file), raising=False)
    monkeypatch.setattr(main_mod, "AUTH_USERNAME", "admin", raising=False)
    monkeypatch.setattr(main_mod, "AUTH_PASSWORD", "admin-secret", raising=False)
    monkeypatch.setattr(main_mod, "TEST_USER_USERNAME", "frank", raising=False)
    monkeypatch.setattr(main_mod, "TEST_USER_PASSWORD", "frank", raising=False)
    monkeypatch.setattr(user_service, "db_session", _test_db_session)
    monkeypatch.setattr(ui_agent_mod, "db_session", _test_db_session)
    monkeypatch.setattr(user_service, "get_user_audio_suppression_reason", lambda *a, **kw: None)

    tori_hash = user_service.hash_user_password("tori-secret")
    cfg_data = user_service._default_user_config()
    cfg_data.update({
        "userEnabled": True,
        "userUsername": "tori",
        "userPasswordHash": tori_hash,
        "authEpoch": 1,
        "userAssistantAiEnabled": True,
    })
    cfg_file.write_text(json.dumps(cfg_data), encoding="utf-8")

    return engine, TestSession, _override_get_db, cfg_file


# ===========================================================================
# PART A: Deterministic File-Backed SQLite Post-Commit Notification Test
# ===========================================================================


def test_post_commit_new_booking_notification_no_sqlite_deadlock(tmp_path, monkeypatch):
    """Flushing an ArrivalSession on conn #1 and scheduling new_booking post-commit must never deadlock."""
    engine, TestSession, _, _ = _setup_temp_env(tmp_path, monkeypatch)

    try:
        db = TestSession()
        try:
            now = datetime.utcnow()
            arrival = ArrivalSession(
                id=str(uuid.uuid4()),
                booking_id="bk-deadlock-1",
                sms_account_key="primary",
                invite_token_hash=f"hash-{uuid.uuid4().hex}",
                status="invited",
                expires_at=now + timedelta(hours=4),
                created_at=now,
                last_activity_at=now,
            )
            db.add(arrival)
            # Acquires SQLite write lock on connection #1!
            db.flush()

            booking_service._schedule_post_commit_user_event(
                db,
                event_type="new_booking",
                alert_id="booking:bk-deadlock-1",
                payload={
                    "category": "new_booking",
                    "behavior": "burst",
                    "burstCount": 2,
                    "title": "New Booking Confirmed",
                    "bodyLines": ["Alex · 1 Hour", "Mon 18 May, 02:00 PM"],
                    "bookingId": "bk-deadlock-1",
                },
            )

            # Before commit: nothing written yet, no lock contention
            check_before = TestSession()
            try:
                assert check_before.query(UserAppEvent).count() == 0
            finally:
                check_before.close()

            # Commit releases connection #1 lock and immediately fires after_commit listener
            db.commit()
        finally:
            db.close()

        verify_db = TestSession()
        try:
            rows = (
                verify_db.query(UserAppEvent)
                .filter(UserAppEvent.event_type == "new_booking")
                .all()
            )
            assert len(rows) == 1
            assert rows[0].alert_id == "booking:bk-deadlock-1"
            payload = json.loads(rows[0].payload_json)
            assert payload["bookingId"] == "bk-deadlock-1"
        finally:
            verify_db.close()
    finally:
        engine.dispose()


# ===========================================================================
# PART B1: Isolated Test User `frank` Auth, Cookie Refresh, Logout & Telemetry
# ===========================================================================


def test_frank_test_user_auth_cookie_logout_and_telemetry_isolation(tmp_path, monkeypatch):
    engine, TestSession, override_get_db, _ = _setup_temp_env(tmp_path, monkeypatch)
    from backend.core.database import get_db

    main_mod.app.dependency_overrides[get_db] = override_get_db
    try:
        client = TestClient(main_mod.app)

        # 1. Login as frank/frank -> role="user", username="frank", canLogout=True
        resp = client.post("/api/auth/login", json={"username": "frank", "password": "frank"})
        assert resp.status_code == 200
        body = resp.json()
        assert body == {
            "authenticated": True,
            "role": "user",
            "username": "frank",
            "canLogout": True,
        }
        frank_cookie = client.cookies.get(main_mod.AUTH_COOKIE_NAME)
        assert frank_cookie
        assert auth_service._valid_test_user_session(frank_cookie) is True
        assert auth_service._valid_user_session(frank_cookie) is False

        # 2. Verify Tori's login history was NOT polluted by frank
        cfg_after_login = user_service.load_user_app_config()
        assert cfg_after_login["lastUserLoginAt"] is None
        assert cfg_after_login["userLoginHistory"] == []

        # 3. GET /api/auth/status refreshes cookie and keeps frank identity
        status_resp = client.get("/api/auth/status")
        assert status_resp.status_code == 200
        assert status_resp.json() == {
            "authenticated": True,
            "role": "user",
            "username": "frank",
            "canLogout": True,
        }
        refreshed_cookie = client.cookies.get(main_mod.AUTH_COOKIE_NAME)
        assert auth_service._valid_test_user_session(refreshed_cookie) is True
        assert auth_service._valid_user_session(refreshed_cookie) is False

        # 4. Diagnostics endpoint skips recording for frank
        diag_resp = client.post(
            "/api/user/app-diagnostics",
            json={"eventType": "webview_error", "severity": "error", "reason": "test err"},
        )
        assert diag_resp.status_code == 200
        assert diag_resp.json() == {"recorded": False, "skipped": "test_user"}
        db = TestSession()
        try:
            assert db.query(UserAppDiagnosticEvent).count() == 0
        finally:
            db.close()

        # 5. frank CAN log out (200)
        logout_resp = client.post("/api/auth/logout")
        assert logout_resp.status_code == 200
        assert logout_resp.json()["authenticated"] is False

        # 6. Tori logs in -> canLogout=False and logout is still blocked with 403
        tori_client = TestClient(main_mod.app)
        tori_login = tori_client.post("/api/auth/login", json={"username": "tori", "password": "tori-secret"})
        assert tori_login.status_code == 200
        assert tori_login.json() == {
            "authenticated": True,
            "role": "user",
            "username": "tori",
            "canLogout": False,
        }
        tori_logout = tori_client.post("/api/auth/logout")
        assert tori_logout.status_code == 403
    finally:
        main_mod.app.dependency_overrides.pop(get_db, None)
        engine.dispose()


def test_frank_sse_stream_does_not_affect_tori_presence(tmp_path, monkeypatch):
    """stream_user_events(track_presence=False) must keep get_user_connection_count() == 0 and write no online/offline events."""
    engine, _, _, _ = _setup_temp_env(tmp_path, monkeypatch)
    try:
        async def _run():
            gen = user_service.stream_user_events(
                request=None,
                last_event_id=0,
                stream_timeout_seconds=0.05,
                track_presence=False,
            )
            first_frame = await anext(gen)
            assert "event: snapshot" in first_frame
            assert user_service.get_user_connection_count() == 0
            async for _ in gen:
                pass
            assert user_service.get_user_connection_count() == 0

        asyncio.run(_run())
        cfg = user_service.load_user_app_config()
        assert cfg["userLoginHistory"] == []
    finally:
        engine.dispose()


# ===========================================================================
# PART B2: RachelMemory Isolation, Action Interception & Assistant Thread Scope
# ===========================================================================


def test_rachel_memory_strict_per_user_isolation_and_dedup(tmp_path, monkeypatch):
    engine, TestSession, _, _ = _setup_temp_env(tmp_path, monkeypatch)
    try:
        db = TestSession()
        try:
            m1 = save_rachel_memory(db, "Frank", "Prefers oat flat white coffee", category="preference")
            m1_dup = save_rachel_memory(db, "frank", "prefers oat flat white coffee", category="preference")
            assert m1 is not None and m1_dup is not None
            assert m1.id == m1_dup.id

            save_rachel_memory(db, "tori", "Loves chamomile tea and coffee in the morning", category="personal")
            save_rachel_memory(db, "admin", "Checks daily tally at 9pm", category="routine")
            # Phone redaction check
            phone_mem = save_rachel_memory(db, "frank", "Backup number is 0412 345 678", redact_phones=True)
            assert phone_mem is not None
            assert "0412" not in phone_mem.content
            assert "[redacted-phone]" in phone_mem.content

            frank_mems = load_rachel_memories(db, "frank")
            tori_mems = load_rachel_memories(db, "tori")
            admin_mems = load_rachel_memories(db, "admin")

            assert len(frank_mems) == 2
            assert all(m.username == "frank" for m in frank_mems)
            assert len(tori_mems) == 1
            assert "chamomile" in tori_mems[0].content
            assert len(admin_mems) == 1
            assert "9pm" in admin_mems[0].content

            # Forget frank's coffee memory -> must NOT touch tori's coffee memory
            forgotten = forget_rachel_memory(db, "frank", query="coffee")
            assert forgotten == 1
            assert len(load_rachel_memories(db, "frank")) == 1
            assert len(load_rachel_memories(db, "tori")) == 1
        finally:
            db.close()

        # Verify prompt injection isolation (memories belong in gpt-6-luna system prompt, not gpt-live-1 voice relay)
        frank_sys_prompt = ui_agent_mod.build_system_prompt("user", "frank", is_test_user=True)
        tori_sys_prompt = ui_agent_mod.build_system_prompt("user", "tori", is_test_user=False)
        assert "chamomile" not in frank_sys_prompt
        assert "9pm" not in frank_sys_prompt
        assert "chamomile" in tori_sys_prompt
        assert "Backup number" not in tori_sys_prompt

        frank_voice_prompt = ui_agent_mod.build_voice_instructions("user", "frank", is_test_user=True)
        tori_voice_prompt = ui_agent_mod.build_voice_instructions("user", "tori", is_test_user=False)
        assert "chamomile" not in frank_voice_prompt
        assert "chamomile" not in tori_voice_prompt
        assert "Backup number" not in frank_voice_prompt
    finally:
        engine.dispose()


def test_assistant_thread_isolation_frank_vs_tori_admin(tmp_path, monkeypatch):
    """frank's Assistant thread is isolated; Tori and Admin share the live Assistant thread."""
    engine, TestSession, override_get_db, _ = _setup_temp_env(tmp_path, monkeypatch)
    from backend.core.database import get_db

    main_mod.app.dependency_overrides[get_db] = override_get_db
    try:
        db = TestSession()
        try:
            post_assistant_message(db, sender="user", text_body="Tori live message", metadata={"source": "assistant_page"})
            post_assistant_message(db, sender="admin", text_body="Admin live message", metadata={"source": "assistant_page"})
            post_assistant_message(
                db,
                sender="user",
                text_body="Frank private test message",
                metadata={"source": "assistant_page", "threadScope": "test_user:frank"},
            )
            db.commit()
        finally:
            db.close()

        frank_client = TestClient(main_mod.app)
        assert frank_client.post("/api/auth/login", json={"username": "frank", "password": "frank"}).status_code == 200
        frank_msgs = [m["text"] for m in frank_client.get("/api/appointment-assistant/messages").json()["messages"]]
        assert frank_msgs == ["Frank private test message"]

        tori_client = TestClient(main_mod.app)
        assert tori_client.post("/api/auth/login", json={"username": "tori", "password": "tori-secret"}).status_code == 200
        tori_msgs = [m["text"] for m in tori_client.get("/api/appointment-assistant/messages").json()["messages"]]
        assert "Tori live message" in tori_msgs
        assert "Admin live message" in tori_msgs
        assert "Frank private test message" not in tori_msgs

        admin_client = TestClient(main_mod.app)
        assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "admin-secret"}).status_code == 200
        admin_msgs = [m["text"] for m in admin_client.get("/api/appointment-assistant/messages").json()["messages"]]
        assert "Tori live message" in admin_msgs
        assert "Admin live message" in admin_msgs
        assert "Frank private test message" not in admin_msgs
    finally:
        main_mod.app.dependency_overrides.pop(get_db, None)
        engine.dispose()


def test_ui_agent_chat_stream_intercepts_memory_actions_server_side(tmp_path, monkeypatch):
    """save_memory and forget_memory must execute server-side and be stripped from SSE result actions."""
    engine, TestSession, override_get_db, _ = _setup_temp_env(tmp_path, monkeypatch)
    from backend.core.database import get_db

    main_mod.app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-key")

    class _FakeStream:
        def __init__(self, content: str):
            self._chunks = [content]

        def __aiter__(self):
            return self

        async def __anext__(self):
            if not self._chunks:
                raise StopAsyncIteration
            piece = self._chunks.pop(0)
            return types.SimpleNamespace(
                choices=[types.SimpleNamespace(delta=types.SimpleNamespace(content=piece))]
            )

    planned_payload = json.dumps({
        "say": "Got it, I'll remember you love hiking in Tasmania!",
        "actions": [
            {"type": "save_memory", "category": "personal", "content": "Loves hiking in Tasmania"},
        ],
        "continue": False,
    })

    class _FakeAsyncOpenAI:
        def __init__(self, *args, **kwargs):
            self.chat = types.SimpleNamespace(
                completions=types.SimpleNamespace(
                    create=self._create,
                )
            )

        async def _create(self, **kwargs):
            return _FakeStream(planned_payload)

    monkeypatch.setattr(ui_agent_mod, "AsyncOpenAI", _FakeAsyncOpenAI)

    try:
        frank_client = TestClient(main_mod.app)
        assert frank_client.post("/api/auth/login", json={"username": "frank", "password": "frank"}).status_code == 200

        resp = frank_client.post(
            "/api/ui-agent/chat/stream",
            json={
                "session_id": "mem-sess-1",
                "message": "Remember that I love hiking in Tasmania",
                "source": "voice",
                "page_state": {"path": "/assistant"},
            },
        )
        assert resp.status_code == 200
        result_events = []
        for line in resp.text.splitlines():
            if line.startswith("data: "):
                evt = json.loads(line[6:])
                if evt.get("type") == "result":
                    result_events.append(evt)
        assert len(result_events) == 1
        # save_memory MUST be stripped before reaching frontend DOM executor
        assert result_events[0]["actions"] == []

        # Memory MUST be persisted in DB strictly for frank
        db = TestSession()
        try:
            frank_mems = load_rachel_memories(db, "frank")
            assert len(frank_mems) == 1
            assert frank_mems[0].content == "Loves hiking in Tasmania"
            assert load_rachel_memories(db, "tori") == []
            # Walkthrough messages must be tagged with test_user:frank
            msgs = db.query(AppointmentAssistantMessage).all()
            assert len(msgs) == 2
            for m in msgs:
                meta = json.loads(m.metadata_json or "{}")
                assert meta.get("threadScope") == "test_user:frank"
        finally:
            db.close()
    finally:
        main_mod.app.dependency_overrides.pop(get_db, None)
        engine.dispose()
