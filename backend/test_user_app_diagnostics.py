"""Tests for User App diagnostic crash/exit reporting, Admin diagnostics viewer API, and SSE blip de-noising."""

from __future__ import annotations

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
from backend.models.domain import UserAppDiagnosticEvent
from backend.services.user_service import (
    load_user_app_config,
    record_user_logout,
    record_user_session_event,
)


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
    monkeypatch.setattr(main, "USER_APP_CONFIG_PATH", str(tmp_path / "user_app_config.json"))
    monkeypatch.setattr(main, "AUTH_USERNAME", "admin")
    monkeypatch.setattr(main, "AUTH_PASSWORD", "super-secret-admin")

    yield TestingSession, tmp_path
    main.app.dependency_overrides.clear()


def _setup_admin_and_user_clients():
    admin_client = TestClient(main.app)
    assert admin_client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "super-secret-admin"},
    ).status_code == 200

    assert admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "staff",
            "userPassword": "staff-password-999",
        },
    ).status_code == 200

    user_client = TestClient(main.app)
    login_resp = user_client.post(
        "/api/auth/login",
        json={"username": "staff", "password": "staff-password-999"},
        headers={"User-Agent": "okhttp/4.12.0"},
    )
    assert login_resp.status_code == 200
    assert login_resp.json() == {
        "authenticated": True,
        "role": "user",
        "username": "staff",
        "canLogout": False,
    }
    return admin_client, user_client


def test_user_app_diagnostics_persists_scrubs_phones_and_mirrors_to_session_history(isolated_env):
    TestingSession, _ = isolated_env
    admin_client, user_client = _setup_admin_and_user_clients()

    # Report Android crash containing a phone number in reason and stack trace
    crash_res = user_client.post(
        "/api/user/app-diagnostics",
        json={
            "eventType": "android_crash",
            "severity": "error",
            "reason": "NullPointerException while calling +61 412 345 678",
            "detail": "java.lang.NullPointerException: client 0412-345-678\n\tat au.assistantui.employee.MainActivity.onCreate(MainActivity.kt:220)",
            "device": "Pixel 8 (Android App)",
            "appVersion": "1.5.0 (15)",
            "osVersion": "Android 15 (API 35)",
            "occurredAt": "2026-12-17T03:00:00Z",
        },
    )
    assert crash_res.status_code == 200
    crash_item = crash_res.json()["item"]
    assert crash_item["eventType"] == "android_crash"
    assert crash_item["severity"] == "error"
    assert "+61 412" not in (crash_item["reason"] or "")
    assert "0412-345-678" not in (crash_item["detail"] or "")
    assert "[redacted-phone]" in (crash_item["reason"] or "")
    assert "[redacted-phone]" in (crash_item["detail"] or "")

    # Report OS exit reason via legacy /api/employee/app-diagnostics alias
    exit_res = user_client.post(
        "/api/employee/app-diagnostics",
        json={
            "eventType": "android_exit_reason",
            "severity": "warning",
            "reason": "REASON_LOW_MEMORY",
            "detail": "reason=REASON_LOW_MEMORY status=0 importance=200",
            "device": "Pixel 8 (Android App)",
            "appVersion": "1.5.0 (15)",
            "osVersion": "Android 15 (API 35)",
            "occurredAt": "2026-12-17T03:05:00Z",
        },
    )
    assert exit_res.status_code == 200
    assert exit_res.json()["item"]["eventType"] == "android_exit_reason"

    # Verify DB persistence directly
    with TestingSession() as db:
        rows = db.query(UserAppDiagnosticEvent).all()
        types = {r.event_type for r in rows}
        assert "android_crash" in types
        assert "android_exit_reason" in types
        assert "login" in types  # mirrored from user_client login

    # Verify crash and app_exit were mirrored into userLoginHistory
    settings_res = admin_client.get("/api/settings/user-app")
    assert settings_res.status_code == 200
    history = settings_res.json()["userLoginHistory"]
    history_events = [item["event"] for item in history]
    assert "crash" in history_events
    assert "app_exit" in history_events
    assert "login" in history_events
    crash_hist = next(item for item in history if item["event"] == "crash")
    assert "0412" not in crash_hist.get("detail", "")
    assert "[redacted-phone]" in crash_hist.get("detail", "")


def test_admin_user_diagnostics_filtering_and_rbac_403_for_user(isolated_env):
    _, _ = isolated_env
    admin_client, user_client = _setup_admin_and_user_clients()

    # User MUST receive 403 Forbidden on admin diagnostics endpoint
    forbidden = user_client.get("/api/admin/user-diagnostics")
    assert forbidden.status_code == 403

    # Seed one crash and one webview error
    assert user_client.post(
        "/api/user/app-diagnostics",
        json={
            "eventType": "webview_error",
            "severity": "error",
            "reason": "TypeError: Cannot read properties of undefined",
            "detail": "TypeError at App.tsx:42",
        },
    ).status_code == 200

    # User logout endpoint is disabled (403) and preserves session; test record_user_logout mirroring directly
    logout_res = user_client.post("/api/auth/logout")
    assert logout_res.status_code == 403
    assert logout_res.json()["detail"] == "User logout is disabled."
    assert user_client.get("/api/auth/status").json() == {
        "authenticated": True,
        "role": "user",
        "username": "staff",
        "canLogout": False,
    }
    record_user_logout("staff", "okhttp/4.12.0")

    all_res = admin_client.get("/api/admin/user-diagnostics?category=all")
    assert all_res.status_code == 200
    all_body = all_res.json()
    assert all_body["total"] >= 3
    all_types = {item["eventType"] for item in all_body["items"]}
    assert {"login", "logout", "webview_error"}.issubset(all_types)

    crashes_res = admin_client.get("/api/admin/user-diagnostics?category=crashes")
    assert crashes_res.status_code == 200
    crash_items = crashes_res.json()["items"]
    assert len(crash_items) == 1
    assert crash_items[0]["eventType"] == "webview_error"

    auth_res = admin_client.get("/api/admin/user-diagnostics?category=auth")
    assert auth_res.status_code == 200
    auth_types = {item["eventType"] for item in auth_res.json()["items"]}
    assert auth_types == {"login", "logout"}


def test_fleeting_sse_offline_online_blips_collapsed_while_real_drops_preserved(isolated_env):
    _, _ = isolated_env
    tz = ZoneInfo("Australia/Hobart")
    t0 = datetime(2026, 12, 17, 10, 0, 0, tzinfo=tz)

    # Initial login + online + crash
    record_user_session_event("login", "staff", "Android App", at=t0)
    record_user_session_event("online", "staff", "Android App", at=t0 + timedelta(seconds=1))
    record_user_session_event("crash", "staff", "Android App", detail="OutOfMemoryError", at=t0 + timedelta(seconds=5))

    # Simulate 60 fleeting 1-second offline -> online SSE reconnect blips
    cursor = t0 + timedelta(seconds=20)
    for _ in range(60):
        record_user_session_event("offline", "staff", "Android App", at=cursor)
        record_user_session_event("online", "staff", "Android App", at=cursor + timedelta(seconds=1))
        cursor += timedelta(seconds=5)

    cfg = load_user_app_config()
    history = cfg["userLoginHistory"]
    # All 60 blips should have collapsed; only the original login, online, and crash remain!
    assert [entry["event"] for entry in history] == ["crash", "online", "login"]

    # Now simulate a real offline drop lasting 30 seconds (> 15s threshold)
    drop_time = cursor + timedelta(seconds=10)
    record_user_session_event("offline", "staff", "Android App", at=drop_time)
    record_user_session_event("online", "staff", "Android App", at=drop_time + timedelta(seconds=30))

    cfg_after = load_user_app_config()
    history_after = cfg_after["userLoginHistory"]
    assert [entry["event"] for entry in history_after] == ["online", "offline", "crash", "online", "login"]


def test_admin_auth_and_crash_diagnostics_isolated_from_user_history(isolated_env, monkeypatch):
    TestingSession, _ = isolated_env
    monkeypatch.setattr(main, "TEST_USER_USERNAME", "frank", raising=False)
    monkeypatch.setattr(main, "TEST_USER_PASSWORD", "frank-secret-123", raising=False)

    # Admin login with device metadata & installId
    admin_client = TestClient(main.app)
    login_res = admin_client.post(
        "/api/auth/login",
        json={
            "username": "admin",
            "password": "super-secret-admin",
            "device": "Pixel 9 (Android App)",
            "appVersion": "1.0.9 (109)",
            "osVersion": "Android 15 (API 35)",
            "installId": "ID-12345678",
        },
    )
    assert login_res.status_code == 200
    assert login_res.json()["canLogout"] is True

    # Configure Tori user account
    assert admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "tori",
            "userPassword": "tori-password-999",
        },
    ).status_code == 200

    # Admin crash diagnostic must attribute to admin and NOT pollute Tori's userLoginHistory
    crash_res = admin_client.post(
        "/api/user/app-diagnostics",
        json={
            "eventType": "android_crash",
            "severity": "error",
            "reason": "IllegalStateException: AudioTrack test",
            "detail": "java.lang.IllegalStateException",
            "device": "Pixel 9 (Android App) · ID-12345678",
            "appVersion": "1.0.9 (109)",
            "osVersion": "Android 15 (API 35)",
        },
    )
    assert crash_res.status_code == 200
    assert crash_res.json()["item"]["username"] == "admin"

    # Admin empty-body logout still works and records ADMIN_LOGOUT
    logout_res = admin_client.post("/api/auth/logout")
    assert logout_res.status_code == 200
    assert logout_res.json()["authenticated"] is False

    # Confirm user_app_config.json history was NOT touched by admin login/crash/logout
    cfg = load_user_app_config()
    assert cfg["userLoginHistory"] == []
    assert cfg["lastUserLoginAt"] is None
    assert cfg["lastUserLogoutAt"] is None

    # Confirm frank (is_test_user) remains silent on login/logout
    test_user_client = TestClient(main.app)
    frank_login = test_user_client.post(
        "/api/auth/login",
        json={"username": "frank", "password": "frank-secret-123"},
    )
    if frank_login.status_code == 200:
        assert test_user_client.post("/api/auth/logout").status_code == 200

    # Verify DB diagnostic rows contain ADMIN_LOGIN (with unredacted ID-12345678), ADMIN_LOGOUT, and admin crash
    with TestingSession() as db:
        rows = db.query(UserAppDiagnosticEvent).all()
        reasons = {r.reason for r in rows}
        assert "ADMIN_LOGIN" in reasons
        assert "ADMIN_LOGOUT" in reasons
        login_row = next(r for r in rows if r.reason == "ADMIN_LOGIN")
        assert "ID-12345678" in (login_row.device or "")
        assert "[redacted-phone]" not in (login_row.device or "")
        assert login_row.app_version == "1.0.9 (109)"
        assert login_row.username == "admin"
        # No frank events
        assert all(r.username != "frank" for r in rows)
