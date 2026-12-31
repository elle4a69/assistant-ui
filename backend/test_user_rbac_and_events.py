"""Comprehensive RBAC, cryptographic session isolation, PII scrubbing, and pool-safe SSE tests."""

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
    ArrivalCallSession,
    ArrivalSession,
    CalendarEvent,
    UserAppEvent,
    Thread,
)
from backend.services.user_service import (
    publish_user_event,
    redact_phone_numbers,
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
    monkeypatch.setattr(main, "AVAILABILITY_CONFIG_PATH", str(tmp_path / "availability_config.json"))
    monkeypatch.setattr(main, "WORKING_HOURS_PATH", str(tmp_path / "working_hours.json"))
    monkeypatch.setattr(main.calendar_service, "service", None)
    monkeypatch.setattr(main, "AUTH_USERNAME", "admin")
    monkeypatch.setattr(main, "AUTH_PASSWORD", "super-secret-admin")

    yield TestingSession, tmp_path
    main.app.dependency_overrides.clear()


def test_redact_phone_numbers_scrubs_au_and_intl_while_preserving_dates_uuids_and_links():
    sample = (
        "Client +61 412 345 678 / 0412-345-678 / 61498765432 / +1 (555) 234-5678 "
        "booked 2026-11-26T14:30:00+11:00 id 123e4567-e89b-12d3-a456-426614174000 "
        "link https://example.com/a/1234567890AbCdEf and tori.passistant.biz/a/12345678 for $250"
    )
    scrubbed = redact_phone_numbers(sample)
    assert "+61 412" not in scrubbed
    assert "0412-345-678" not in scrubbed
    assert "61498765432" not in scrubbed
    assert "555" not in scrubbed
    assert scrubbed.count("[redacted-phone]") == 4
    assert "2026-11-26T14:30:00+11:00" in scrubbed
    assert "123e4567-e89b-12d3-a456-426614174000" in scrubbed
    assert "/a/1234567890AbCdEf" in scrubbed
    assert "/a/12345678" in scrubbed
    assert "$250" in scrubbed


def test_employee_enable_rejected_with_409_when_admin_password_unset(isolated_env, monkeypatch):
    monkeypatch.setattr(main, "AUTH_PASSWORD", "")
    client = TestClient(main.app)
    res = client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "staff1",
            "userPassword": "staff-password-123",
        },
    )
    assert res.status_code == 409
    assert "APP_PASSWORD" in res.json()["detail"]


def test_rbac_role_isolation_403_default_deny_and_epoch_revocation(isolated_env):
    TestingSession, _ = isolated_env
    admin_client = TestClient(main.app)
    assert admin_client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "super-secret-admin"},
    ).json() == {"authenticated": True, "role": "admin", "username": "admin", "canLogout": True}

    # Configure employee account via admin
    save_res = admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "staff",
            "userPassword": "staff-password-999",
            "newBookingChimeCount": 3,
            "webrtcTurnUrls": [
                "turn:turn.example.com:3478?transport=udp",
                "turns:turn.example.com:443?transport=tcp",
            ],
            "webrtcTurnUsername": "turnuser",
            "webrtcTurnPassword": "turnsecret",
            "webrtcForceRelay": True,
        },
    )
    assert save_res.status_code == 200
    settings_body = save_res.json()
    assert settings_body["userEnabled"] is True
    assert settings_body["hasUserPassword"] is True
    assert "userPassword" not in settings_body
    assert "userPasswordHash" not in settings_body
    assert "webrtcTurnPassword" not in settings_body
    assert settings_body["hasWebrtcTurnPassword"] is True

    # Seed a booking containing raw phone in summary and notes
    now_hobart = datetime.now(ZoneInfo("Australia/Hobart")).replace(tzinfo=None)
    with TestingSession() as db:
        t = Thread(
            id="t-rbac-1",
            customer_phone="+61412345678",
            sms_account_key="primary",
            state="resolved",
            priority="medium",
            sla_due_at=datetime.utcnow() + timedelta(hours=2),
            unread_count=0,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        b = CalendarEvent(
            id="b-rbac-1",
            summary="Sam 0412 345 678 - Relaxation 60m (Tori)",
            customer_phone="+61412345678",
            sms_account_key="primary",
            thread_id="t-rbac-1",
            start_time=now_hobart + timedelta(minutes=20),
            end_time=now_hobart + timedelta(minutes=80),
            status="scheduled",
            notes="Private note with phone +61412345678",
            amount=220,
        )
        db.add_all([t, b])
        db.commit()

    # Log in as employee
    emp_client = TestClient(main.app)
    emp_login = emp_client.post(
        "/api/auth/login",
        json={"username": "staff", "password": "staff-password-999"},
    )
    assert emp_login.status_code == 200
    assert emp_login.json() == {"authenticated": True, "role": "user", "username": "staff", "canLogout": False}
    assert emp_client.get("/api/auth/status").json() == {"authenticated": True, "role": "user", "username": "staff", "canLogout": False}

    # Allowlisted GET /api/calendar/bookings succeeds and scrubs PII
    emp_bookings = emp_client.get("/api/calendar/bookings")
    assert emp_bookings.status_code == 200
    item = next(x for x in emp_bookings.json() if x["id"] == "b-rbac-1")
    assert "[redacted-phone]" in item["summary"]
    assert "0412" not in item["summary"]
    assert "0412" not in item["clientName"]
    assert item["customerPhone"] is None
    assert item["notes"] == ""
    assert item["threadId"] is None
    assert item["amount"] == 220

    # Allowlisted availability, service add-ons & app-config succeed
    assert emp_client.get("/api/service-addons").status_code == 200
    assert emp_client.get("/api/settings/availability").status_code == 200
    assert emp_client.get("/api/settings/working-hours").status_code == 200
    app_cfg = emp_client.get("/api/user/app-config")
    assert app_cfg.status_code == 200
    assert app_cfg.json()["newBookingChimeCount"] == 3
    assert app_cfg.json()["webrtcForceRelay"] is True
    assert len(app_cfg.json()["webrtcIceServers"]) == 2

    # Public POST /api/calendar/bookings MUST return 403 Forbidden for employee (L2-B1)!
    create_attempt = emp_client.post(
        "/api/calendar/bookings",
        json={
            "serviceId": "srv-1",
            "name": "Blocked Attempt",
            "phone": "0412345678",
            "startTime": (now_hobart + timedelta(hours=3)).isoformat(),
        },
    )
    assert create_attempt.status_code == 403

    # Non-allowlisted admin endpoints MUST return 403 (NEVER 401)
    for method, forbidden_path in (
        ("GET", "/api/threads"),
        ("GET", "/api/settings"),
        ("GET", "/api/settings/support-tickets"),
        ("GET", "/api/settings/support-tickets/example-ticket"),
        ("POST", "/api/ui-agent/tickets"),
        ("DELETE", "/api/ui-agent/tickets"),
        ("GET", "/api/settings/user-app"),
        ("GET", "/api/settings/mobilemessage"),
        ("GET", "/api/push/config"),
        ("DELETE", "/api/calendar/bookings/b-rbac-1"),
        ("PUT", "/api/calendar/bookings/b-rbac-1"),
        ("POST", "/api/arrival/admin/bookings/b-rbac-1/invite"),
    ):
        resp = emp_client.request(method, forbidden_path, json={})
        assert resp.status_code == 403, f"Expected 403 for {method} {forbidden_path}, got {resp.status_code}"

    # Rotating employee password increments authEpoch and immediately revokes old cookie (401)
    rotate_res = admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "staff",
            "userPassword": "rotated-password-888",
        },
    )
    assert rotate_res.status_code == 200
    revoked_check = emp_client.get("/api/calendar/bookings")
    assert revoked_check.status_code == 401


def test_sse_events_stream_snapshot_replay_phone_scrubbing_and_retention(isolated_env):
    TestingSession, _ = isolated_env
    admin_client = TestClient(main.app)
    admin_client.post("/api/auth/login", json={"username": "admin", "password": "super-secret-admin"})
    admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "staff",
            "userPassword": "staff-password-999",
            "notifyOnlyDuringScheduledHours": False,
            "muteAudioDuringActiveBooking": False,
        },
    )
    emp_client = TestClient(main.app)
    emp_client.post("/api/auth/login", json={"username": "staff", "password": "staff-password-999"})

    now_utc = datetime.utcnow()
    now_hobart = datetime.now(ZoneInfo("Australia/Hobart")).replace(tzinfo=None)
    with TestingSession() as db:
        # Insert an 8-day-old event that should be pruned
        old_ev = UserAppEvent(
            event_type="new_booking",
            alert_id="booking:old",
            payload_json='{"title":"Old"}',
            created_at=now_utc - timedelta(days=8),
        )
        b = CalendarEvent(
            id="b-sse-1",
            summary="Jordan +61499888777 - Deep Tissue (Tori)",
            customer_phone="+61499888777",
            start_time=now_hobart,
            end_time=now_hobart + timedelta(hours=1),
            status="scheduled",
        )
        s = ArrivalSession(
            id="s-sse-1",
            booking_id="b-sse-1",
            invite_token_hash="hash-sse-1",
            status="active",
            expires_at=now_utc + timedelta(hours=2),
            activated_at=now_utc - timedelta(minutes=1),
            acknowledged_at=None,
            created_at=now_utc - timedelta(minutes=5),
            last_activity_at=now_utc - timedelta(minutes=1),
        )
        c = ArrivalCallSession(
            id="c-sse-1",
            arrival_session_id="s-sse-1",
            caller="client",
            status="ringing",
            offer_sdp="v=0\r\no=- 1 1 IN IP4 127.0.0.1\r\n",
            created_at=now_utc - timedelta(seconds=5),
            updated_at=now_utc - timedelta(seconds=5),
        )
        db.add_all([old_ev, b, s, c])
        db.commit()

    # Publish a live event containing forbidden keys and raw phone numbers
    ev_id = publish_user_event(
        event_type="arrival_message",
        alert_id="msg:test-1",
        payload={
            "category": "arrival_message",
            "behavior": "burst",
            "burstCount": 1,
            "forceMaxAlarmVolume": True,
            "title": "Msg from 0499 888 777",
            "bodyLines": ["Call me on +61499888777"],
            "customerPhone": "+61499888777",
            "notes": "secret note",
            "threadId": "secret-thread",
            "deepLinkPath": "/arrivals?session=s-sse-1",
        },
    )
    assert ev_id is not None

    # Stream initial snapshot + replay from Last-Event-ID: 1
    sse_res = emp_client.get(
        "/api/user/events?streamTimeoutSeconds=0.05",
        headers={"Last-Event-ID": str(ev_id - 1)},
    )
    assert sse_res.status_code == 200
    assert sse_res.headers["x-accel-buffering"] == "no"
    assert "no-cache" in sse_res.headers["cache-control"]
    body_text = sse_res.text
    assert "event: snapshot" in body_text
    assert "event: arrival_message" in body_text
    assert "arrival:s-sse-1" in body_text
    assert "call:c-sse-1" in body_text
    assert "0499" not in body_text
    assert "+61499888777" not in body_text
    assert "customerPhone" not in body_text
    assert "secret-thread" not in body_text

    # Verify >7-day-old event was pruned
    with TestingSession() as db:
        assert db.query(UserAppEvent).filter(UserAppEvent.alert_id == "booking:old").count() == 0


def test_sse_replay_skips_stale_booking_end_warning_and_keeps_recent(isolated_env):
    TestingSession, _ = isolated_env
    admin_client = TestClient(main.app)
    admin_client.post("/api/auth/login", json={"username": "admin", "password": "super-secret-admin"})
    admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "staff",
            "userPassword": "staff-password-999",
            "notifyOnlyDuringScheduledHours": False,
            "muteAudioDuringActiveBooking": False,
        },
    )
    emp_client = TestClient(main.app)
    emp_client.post("/api/auth/login", json={"username": "staff", "password": "staff-password-999"})

    now_utc = datetime.utcnow()
    with TestingSession() as db:
        anchor_ev = UserAppEvent(
            event_type="new_booking",
            alert_id="booking:anchor",
            payload_json=json.dumps({"title": "Anchor"}),
            created_at=now_utc - timedelta(minutes=30),
        )
        stale_end_ev = UserAppEvent(
            event_type="booking_end_warning",
            alert_id="booking_end:stale-sess",
            payload_json=json.dumps({
                "category": "booking_end_warning",
                "title": "Stale End Warning",
                "dedupeKey": "booking-end-warning:stale-sess:1",
            }),
            created_at=now_utc - timedelta(minutes=20),
        )
        old_arrival_ev = UserAppEvent(
            event_type="arrival_message",
            alert_id="msg:old-ok",
            payload_json=json.dumps({
                "category": "arrival_message",
                "title": "Old Arrival Msg",
            }),
            created_at=now_utc - timedelta(minutes=20),
        )
        recent_end_ev = UserAppEvent(
            event_type="booking_end_warning",
            alert_id="booking_end:recent-sess",
            payload_json=json.dumps({
                "category": "booking_end_warning",
                "title": "Recent End Warning",
                "dedupeKey": "booking-end-warning:recent-sess:1",
            }),
            created_at=now_utc - timedelta(minutes=1),
        )
        db.add_all([anchor_ev, stale_end_ev, old_arrival_ev, recent_end_ev])
        db.commit()
        anchor_id = anchor_ev.id
        stale_id = stale_end_ev.id
        recent_id = recent_end_ev.id

    sse_res = emp_client.get(
        "/api/user/events?streamTimeoutSeconds=0.05",
        headers={"Last-Event-ID": str(anchor_id)},
    )
    assert sse_res.status_code == 200
    body_text = sse_res.text
    assert "Stale End Warning" not in body_text
    assert f"id: {stale_id}\n" not in body_text
    assert "Old Arrival Msg" in body_text
    assert "Recent End Warning" in body_text
    assert f"id: {recent_id}\n" in body_text


def test_arrival_quick_replies_defaults_employee_update_persistence_and_validation(isolated_env):
    admin_client = TestClient(main.app)
    admin_client.post("/api/auth/login", json={"username": "admin", "password": "super-secret-admin"})
    admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "staff",
            "userPassword": "staff-password-999",
            "newBookingChimeCount": 4,
        },
    )

    emp_client = TestClient(main.app)
    assert emp_client.post("/api/auth/login", json={"username": "staff", "password": "staff-password-999"}).status_code == 200

    # 1. GET /api/employee/app-config includes 6 arrivalQuickReplies defaults
    cfg_res = emp_client.get("/api/user/app-config")
    assert cfg_res.status_code == 200
    cfg_data = cfg_res.json()
    assert len(cfg_data["arrivalQuickReplies"]) == 6
    assert cfg_data["arrivalQuickReplies"][0] == {
        "slot": 0,
        "label": "5min",
        "message": "Give me 5 mins, won't be long!",
    }
    assert cfg_data["arrivalQuickReplies"][5] == {
        "slot": 5,
        "label": "Call me",
        "message": "All set, tap Call or message me when you're at the door.",
    }
    initial_version = cfg_data["configVersion"]

    # Sensitive /api/settings/employee-app remains blocked for employee
    assert emp_client.get("/api/settings/user-app").status_code == 403

    # 2. PUT /api/arrival/admin/quick-replies succeeds for employee role and persists across reloads
    updated_items = [
        {"slot": 0, "label": "2min", "message": "Be right there in 2 mins!"},
        {"slot": 1, "label": "10min", "message": "Give me 10 mins, won't be long!"},
        {"slot": 2, "label": "15min", "message": "Running 15 mins behind, thanks for waiting!"},
        {"slot": 3, "label": "Ready", "message": "Come on up now."},
        {"slot": 4, "label": "Door", "message": "Come to the front door and head inside."},
        {"slot": 5, "label": "Call me", "message": "Tap Call when you arrive."},
    ]
    put_res = emp_client.put("/api/arrival/admin/quick-replies", json={"arrivalQuickReplies": updated_items})
    assert put_res.status_code == 200
    put_body = put_res.json()
    assert put_body["status"] == "ok"
    assert put_body["arrivalQuickReplies"] == updated_items

    # Verify persistence via fresh employee & admin reads, without touching other fields
    reloaded_emp = emp_client.get("/api/user/app-config").json()
    assert reloaded_emp["arrivalQuickReplies"] == updated_items
    assert reloaded_emp["configVersion"] == initial_version + 1
    assert reloaded_emp["newBookingChimeCount"] == 4

    reloaded_admin = admin_client.get("/api/settings/user-app").json()
    assert reloaded_admin["arrivalQuickReplies"] == updated_items
    assert reloaded_admin["newBookingChimeCount"] == 4

    # 3. Reject empty label, empty message, >20-char label, or wrong item count with 400/422
    bad_empty_label = [dict(item) for item in updated_items]
    bad_empty_label[0]["label"] = "   "
    assert emp_client.put("/api/arrival/admin/quick-replies", json={"arrivalQuickReplies": bad_empty_label}).status_code in {400, 422}

    bad_empty_msg = [dict(item) for item in updated_items]
    bad_empty_msg[1]["message"] = ""
    assert emp_client.put("/api/arrival/admin/quick-replies", json={"arrivalQuickReplies": bad_empty_msg}).status_code in {400, 422}

    bad_long_label = [dict(item) for item in updated_items]
    bad_long_label[2]["label"] = "x" * 21
    assert emp_client.put("/api/arrival/admin/quick-replies", json={"arrivalQuickReplies": bad_long_label}).status_code in {400, 422}

    assert emp_client.put("/api/arrival/admin/quick-replies", json={"arrivalQuickReplies": updated_items[:5]}).status_code in {400, 422}



def test_legacy_employee_config_auto_migrates_to_user_app_config_with_credentials(isolated_env):
    _, tmp_path = isolated_env
    from backend.services.user_service import hash_user_password, load_user_app_config

    legacy_hash = hash_user_password("legacy-staff-pw-123")
    legacy_path = tmp_path / "employee_app_config.json"
    user_path = tmp_path / "user_app_config.json"
    assert not user_path.exists()

    legacy_path.write_text(
        json.dumps(
            {
                "employeeEnabled": True,
                "employeeUsername": "legacyuser",
                "employeePasswordHash": legacy_hash,
                "authEpoch": 3,
                "newBookingChimeCount": 5,
            }
        ),
        encoding="utf-8",
    )

    loaded = load_user_app_config()
    assert loaded["userEnabled"] is True
    assert loaded["userUsername"] == "legacyuser"
    assert loaded["userPasswordHash"] == legacy_hash
    assert loaded["authEpoch"] == 3
    assert loaded["newBookingChimeCount"] == 5

    # Auto-migrated file is persisted at user_app_config.json with new keys
    assert user_path.exists()
    persisted = json.loads(user_path.read_text(encoding="utf-8"))
    assert persisted["userEnabled"] is True
    assert persisted["userUsername"] == "legacyuser"
    assert persisted["userPasswordHash"] == legacy_hash
    assert "employeeEnabled" not in persisted
    assert "employeeUsername" not in persisted
    assert "employeePasswordHash" not in persisted

    # Migrated credentials authenticate as role="user"
    client = TestClient(main.app)
    login_res = client.post(
        "/api/auth/login",
        json={"username": "legacyuser", "password": "legacy-staff-pw-123"},
    )
    assert login_res.status_code == 200
    assert login_res.json() == {"authenticated": True, "role": "user", "username": "legacyuser", "canLogout": False}


def test_legacy_employee_app_events_table_auto_migrates_in_ensure_additive_schema(tmp_path):
    from sqlalchemy import inspect as sa_inspect

    db_path = tmp_path / "legacy_events.db"
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )
    with engine.begin() as conn:
        conn.exec_driver_sql(
            """
            CREATE TABLE employee_app_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_type VARCHAR(64) NOT NULL,
                alert_id VARCHAR(128),
                payload_json TEXT NOT NULL,
                created_at DATETIME NOT NULL
            )
            """
        )
        conn.exec_driver_sql(
            "CREATE INDEX ix_employee_app_events_created_at ON employee_app_events (created_at)"
        )
        conn.exec_driver_sql(
            """
            INSERT INTO employee_app_events (event_type, alert_id, payload_json, created_at)
            VALUES ('new_booking', 'booking:legacy-1', '{"summary":"Test"}', '2026-01-01 00:00:00')
            """
        )

    core_db.ensure_additive_schema(engine)

    inspector = sa_inspect(engine)
    assert inspector.has_table("user_app_events")
    assert not inspector.has_table("employee_app_events")

    with engine.connect() as conn:
        rows = conn.exec_driver_sql(
            "SELECT event_type, alert_id, payload_json FROM user_app_events"
        ).fetchall()
    assert len(rows) == 1
    assert rows[0] == ("new_booking", "booking:legacy-1", '{"summary":"Test"}')
    engine.dispose()


def test_legacy_employee_hmac_cookie_and_employee_route_aliases(isolated_env):
    import base64
    import hashlib
    import hmac

    from backend.core.config import AUTH_COOKIE_NAME
    from backend.services.auth_service import _legacy_employee_hmac_key
    from backend.services.user_service import load_user_app_config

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

    # Also verify /api/settings/employee-app alias works for admin
    alias_get = admin_client.get("/api/settings/employee-app")
    assert alias_get.status_code == 200
    assert alias_get.json()["userUsername"] == "staff"

    # Mint a legacy "employee:..." HMAC session cookie
    from datetime import timezone

    cfg = load_user_app_config()
    expires_at = int((datetime.now(timezone.utc) + timedelta(hours=1)).timestamp())
    payload = f"employee:{cfg['userUsername']}:{cfg['authEpoch']}:{expires_at}"
    sig = hmac.new(
        _legacy_employee_hmac_key("super-secret-admin", cfg["userPasswordHash"]),
        payload.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    legacy_cookie = base64.urlsafe_b64encode(f"{payload}:{sig}".encode("utf-8")).decode("ascii")

    legacy_client = TestClient(main.app)
    legacy_client.cookies.set(AUTH_COOKIE_NAME, legacy_cookie)

    status_res = legacy_client.get("/api/auth/status")
    assert status_res.status_code == 200
    assert status_res.json() == {"authenticated": True, "role": "user", "username": "staff", "canLogout": False}

    # Legacy /api/employee/* aliases work for authenticated user session
    assert legacy_client.get("/api/employee/app-config").status_code == 200
    assert legacy_client.get("/api/employee/voice-trigger-settings").status_code == 200
    with legacy_client.stream("GET", "/api/employee/events?streamTimeoutSeconds=0.05") as stream_res:
        assert stream_res.status_code == 200

    # Admin-only routes remain 403 even with legacy employee cookie
    assert legacy_client.get("/api/settings/employee-app").status_code == 403


def test_user_app_config_android_update_metadata_and_caching(isolated_env, monkeypatch):
    import requests as requests_lib
    import backend.services.user_service as user_svc

    user_svc.clear_android_update_manifest_cache()
    monkeypatch.delenv("ANDROID_LATEST_VERSION_CODE", raising=False)
    monkeypatch.delenv("ANDROID_LATEST_VERSION_NAME", raising=False)
    monkeypatch.delenv("ANDROID_APK_URL", raising=False)
    monkeypatch.delenv("ANDROID_APK_SHA256", raising=False)
    monkeypatch.setenv(
        "ANDROID_UPDATE_MANIFEST_URL",
        "https://github.com/elle4a69/assistant-ui/releases/download/android-latest/version.json",
    )

    admin_client = TestClient(main.app)
    assert admin_client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "super-secret-admin"},
    ).status_code == 200

    valid_sha = "A" * 64
    fetch_calls = []
    now_clock = [1000.0]

    class _FakeResp:
        def __init__(self, payload):
            self._payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    def _fake_get_ok(url, timeout=0):
        fetch_calls.append((url, timeout))
        return _FakeResp(
            {
                "versionCode": 107,
                "versionName": "1.0.7",
                "apkUrl": "https://github.com/elle4a69/assistant-ui/releases/download/android-latest/assistant-ui-user.apk",
                "sha256": valid_sha,
            }
        )

    monkeypatch.setattr(user_svc.time, "monotonic", lambda: now_clock[0])
    monkeypatch.setattr(user_svc.requests, "get", _fake_get_ok)

    res1 = admin_client.get("/api/user/app-config")
    assert res1.status_code == 200
    body1 = res1.json()
    assert body1["androidLatestVersionCode"] == 107
    assert body1["androidLatestVersionName"] == "1.0.7"
    assert body1["androidApkUrl"] == "https://github.com/elle4a69/assistant-ui/releases/download/android-latest/assistant-ui-user.apk"
    assert body1["androidApkSha256"] == valid_sha.lower()
    assert len(fetch_calls) == 1
    assert fetch_calls[0][1] == 3.0

    # Within 5-minute positive TTL: served from cache without hitting requests.get
    now_clock[0] += 120.0
    res2 = admin_client.get("/api/user/app-config")
    assert res2.status_code == 200
    assert res2.json()["androidLatestVersionCode"] == 107
    assert len(fetch_calls) == 1

    # After 5-minute TTL expires and upstream fails: returns None gracefully & negative-caches for 60s
    now_clock[0] += 200.0

    def _fake_get_fail(url, timeout=0):
        fetch_calls.append((url, timeout))
        raise requests_lib.Timeout("timed out")

    monkeypatch.setattr(user_svc.requests, "get", _fake_get_fail)
    res3 = admin_client.get("/api/user/app-config")
    assert res3.status_code == 200
    body3 = res3.json()
    assert body3["androidLatestVersionCode"] is None
    assert body3["androidLatestVersionName"] is None
    assert body3["androidApkUrl"] is None
    assert body3["androidApkSha256"] is None
    assert len(fetch_calls) == 2

    # Within 60s negative TTL cooldown: does not re-fetch
    now_clock[0] += 30.0
    res4 = admin_client.get("/api/user/app-config")
    assert res4.status_code == 200
    assert res4.json()["androidLatestVersionCode"] is None
    assert len(fetch_calls) == 2

    # After 60s negative TTL expires, invalid manifest (http:// apkUrl, bad sha256, non-int versionCode) returns None
    now_clock[0] += 40.0

    def _fake_get_invalid(url, timeout=0):
        fetch_calls.append((url, timeout))
        return _FakeResp(
            {
                "versionCode": -5,
                "versionName": "1.0.8",
                "apkUrl": "http://insecure.example.com/app.apk",
                "sha256": "not-a-sha256",
            }
        )

    monkeypatch.setattr(user_svc.requests, "get", _fake_get_invalid)
    res5 = admin_client.get("/api/user/app-config")
    assert res5.status_code == 200
    body5 = res5.json()
    assert body5["androidLatestVersionCode"] is None
    assert body5["androidLatestVersionName"] is None
    assert body5["androidApkUrl"] is None
    assert body5["androidApkSha256"] is None
    assert len(fetch_calls) == 3

    # Full env overrides bypass network fetch
    monkeypatch.setenv("ANDROID_LATEST_VERSION_CODE", "202")
    monkeypatch.setenv("ANDROID_LATEST_VERSION_NAME", "1.0.102")
    monkeypatch.setenv("ANDROID_APK_URL", "https://cdn.example.com/assistant-ui-user.apk")
    monkeypatch.setenv("ANDROID_APK_SHA256", "b" * 64)
    res6 = admin_client.get("/api/user/app-config")
    assert res6.status_code == 200
    body6 = res6.json()
    assert body6["androidLatestVersionCode"] == 202
    assert body6["androidLatestVersionName"] == "1.0.102"
    assert body6["androidApkUrl"] == "https://cdn.example.com/assistant-ui-user.apk"
    assert body6["androidApkSha256"] == "b" * 64
    assert len(fetch_calls) == 3

    user_svc.clear_android_update_manifest_cache()


def test_user_login_tracking_notification_and_live_online_status(isolated_env, monkeypatch):
    import backend.routes.auth as auth_routes
    import backend.core.state as core_state

    sent_notifications = []

    def _fake_send_notification(**kwargs):
        sent_notifications.append(kwargs)
        return True

    monkeypatch.setattr(auth_routes, "send_notification", _fake_send_notification)

    admin_client = TestClient(main.app)
    assert admin_client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "super-secret-admin"},
    ).status_code == 200

    # Enable user account
    save_res = admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "staff",
            "userPassword": "staff-password-123",
        },
    )
    assert save_res.status_code == 200
    initial_settings = admin_client.get("/api/settings/user-app").json()
    assert initial_settings["lastUserLoginAt"] is None
    assert initial_settings["lastUserLoginDevice"] is None
    assert initial_settings["lastUserLogoutAt"] is None
    assert initial_settings["userLoginHistory"] == []
    assert initial_settings["userOnline"] is False
    assert initial_settings["activeUserConnections"] == 0

    # 1. User login persists lastUserLoginAt, lastUserLoginDevice, userLoginHistory (with event="login"), and queues user_login notification
    user_client = TestClient(main.app)
    login_res = user_client.post(
        "/api/auth/login",
        json={"username": "staff", "password": "staff-password-123"},
        headers={"User-Agent": "okhttp/4.12.0"},
    )
    assert login_res.status_code == 200
    assert login_res.json() == {"authenticated": True, "role": "user", "username": "staff", "canLogout": False}

    settings_after_login = admin_client.get("/api/settings/user-app").json()
    first_login_at = settings_after_login["lastUserLoginAt"]
    assert isinstance(first_login_at, str) and first_login_at
    assert settings_after_login["lastUserLoginDevice"] == "Android App"
    assert settings_after_login["lastUserLogoutAt"] is None
    assert len(settings_after_login["userLoginHistory"]) == 1
    assert settings_after_login["userLoginHistory"][0] == {
        "event": "login",
        "at": first_login_at,
        "username": "staff",
        "device": "Android App",
    }

    assert len(sent_notifications) == 1
    notif = sent_notifications[0]
    assert notif["notification_type"] == "user_login"
    assert notif["title"] == "User App Login"
    assert notif["message"] == "staff logged in (Android App)"
    assert notif["click_url"] == "/settings"
    assert notif["priority"] == 2
    assert notif["dedupe_key"] == f"user-login:{first_login_at}"

    # 2. Admin login and admin logout do NOT pollute lastUserLoginAt, lastUserLogoutAt, or userLoginHistory
    admin_relogin = admin_client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "super-secret-admin"},
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
    )
    assert admin_relogin.status_code == 200
    assert len(sent_notifications) == 1
    admin_logout_res = admin_client.post(
        "/api/auth/logout",
        headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
    )
    assert admin_logout_res.status_code == 200
    assert admin_client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "super-secret-admin"},
    ).status_code == 200

    settings_after_admin = admin_client.get("/api/settings/user-app").json()
    assert settings_after_admin["lastUserLoginAt"] == first_login_at
    assert settings_after_admin["lastUserLoginDevice"] == "Android App"
    assert settings_after_admin["lastUserLogoutAt"] is None
    assert settings_after_admin["userLoginHistory"] == [
        {"event": "login", "at": first_login_at, "username": "staff", "device": "Android App"}
    ]

    # 3. User logout is disabled (returns 403 and preserves session); record_user_logout still works directly
    user_logout_res = user_client.post(
        "/api/auth/logout",
        headers={"User-Agent": "okhttp/4.12.0"},
    )
    assert user_logout_res.status_code == 403
    assert user_logout_res.json()["detail"] == "User logout is disabled."
    assert user_client.get("/api/auth/status").json() == {"authenticated": True, "role": "user", "username": "staff", "canLogout": False}

    from backend.services.user_service import record_user_logout

    record_user_logout("staff", "okhttp/4.12.0")

    settings_after_logout = admin_client.get("/api/settings/user-app").json()
    first_logout_at = settings_after_logout["lastUserLogoutAt"]
    assert isinstance(first_logout_at, str) and first_logout_at
    assert len(settings_after_logout["userLoginHistory"]) == 2
    assert settings_after_logout["userLoginHistory"][0] == {
        "event": "logout",
        "at": first_logout_at,
        "username": "staff",
        "device": "Android App",
    }
    assert settings_after_logout["userLoginHistory"][1] == {
        "event": "login",
        "at": first_login_at,
        "username": "staff",
        "device": "Android App",
    }

    # 4. Saving settings via POST /api/settings/user-app preserves lastUserLoginAt, lastUserLogoutAt, and userLoginHistory
    update_res = admin_client.post(
        "/api/settings/user-app",
        json={"userEnabled": True, "userUsername": "staff", "newBookingChimeCount": 4},
    )
    assert update_res.status_code == 200
    updated_body = update_res.json()
    assert updated_body["newBookingChimeCount"] == 4
    assert updated_body["lastUserLoginAt"] == first_login_at
    assert updated_body["lastUserLoginDevice"] == "Android App"
    assert updated_body["lastUserLogoutAt"] == first_logout_at
    assert updated_body["userLoginHistory"] == [
        {"event": "logout", "at": first_logout_at, "username": "staff", "device": "Android App"},
        {"event": "login", "at": first_login_at, "username": "staff", "device": "Android App"},
    ]

    # 5. SSE stream records online (0 -> 1) and offline (1 -> 0) transitions cleanly
    assert user_client.post(
        "/api/auth/login",
        json={"username": "staff", "password": "staff-password-123"},
        headers={"User-Agent": "okhttp/4.12.0"},
    ).status_code == 200
    sse_res = user_client.get(
        "/api/user/events?streamTimeoutSeconds=0.05",
        headers={"User-Agent": "okhttp/4.12.0"},
    )
    assert sse_res.status_code == 200
    settings_after_sse = admin_client.get("/api/settings/user-app").json()
    recent_events = [entry["event"] for entry in settings_after_sse["userLoginHistory"][:3]]
    assert recent_events == ["offline", "online", "login"]
    assert settings_after_sse["userOnline"] is False
    assert settings_after_sse["activeUserConnections"] == 0

    # 6. userOnline / activeUserConnections reflects active _user_sse_waiters
    fake_waiter = (object(), object())
    with core_state._user_sse_lock:
        core_state._user_sse_waiters.add(fake_waiter)
    try:
        online_settings = admin_client.get("/api/settings/user-app").json()
        assert online_settings["userOnline"] is True
        assert online_settings["activeUserConnections"] == 1
    finally:
        with core_state._user_sse_lock:
            core_state._user_sse_waiters.discard(fake_waiter)

    offline_settings = admin_client.get("/api/settings/user-app").json()
    assert offline_settings["userOnline"] is False
    assert offline_settings["activeUserConnections"] == 0


def test_user_session_history_legacy_default_and_250_entry_cap(isolated_env):
    _, tmp_path = isolated_env
    from backend.services.user_service import load_user_app_config, record_user_session_event

    # Seed a legacy entry without "event" and confirm it defaults to "login"
    cfg_path = tmp_path / "user_app_config.json"
    cfg_path.write_text(
        json.dumps(
            {
                "userEnabled": True,
                "userUsername": "tori",
                "userLoginHistory": [
                    {
                        "at": "2026-12-01T10:00:00+11:00",
                        "username": "tori",
                        "device": "Android App",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    loaded = load_user_app_config()
    assert loaded["userLoginHistory"] == [
        {
            "event": "login",
            "at": "2026-12-01T10:00:00+11:00",
            "username": "tori",
            "device": "Android App",
        }
    ]

    # Recording 255 events retains the 250 most recent
    for idx in range(255):
        ev = "login" if idx % 2 == 0 else "logout"
        record_user_session_event(ev, "tori", f"Device {idx}")
    capped = load_user_app_config()
    assert len(capped["userLoginHistory"]) == 250
    assert capped["userLoginHistory"][0]["device"] == "Device 254"
    assert capped["userLoginHistory"][0]["event"] == "login"
    assert capped["userLoginHistory"][-1]["device"] == "Device 5"


def test_user_logout_disabled_rolling_365_day_renewal_and_admin_logout_intact(isolated_env):
    from backend.core.config import AUTH_COOKIE_NAME, AUTH_SESSION_MAX_AGE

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
            "userPassword": "staff-password-123",
        },
    ).status_code == 200

    user_client = TestClient(main.app)
    login_res = user_client.post(
        "/api/auth/login",
        json={"username": "staff", "password": "staff-password-123"},
    )
    assert login_res.status_code == 200
    initial_cookie = user_client.cookies.get(AUTH_COOKIE_NAME)
    assert initial_cookie

    # User logout MUST return 403, NOT delete the cookie, and keep user authenticated
    logout_res = user_client.post("/api/auth/logout")
    assert logout_res.status_code == 403
    assert logout_res.json()["detail"] == "User logout is disabled."
    assert "set-cookie" not in {k.lower() for k in logout_res.headers.keys()}
    assert user_client.cookies.get(AUTH_COOKIE_NAME) == initial_cookie

    # GET /api/auth/status keeps user authenticated AND rolls the 365-day session cookie forward
    status_res = user_client.get("/api/auth/status")
    assert status_res.status_code == 200
    assert status_res.json() == {"authenticated": True, "role": "user", "username": "staff", "canLogout": False}
    set_cookie_header = status_res.headers.get("set-cookie", "")
    assert f"{AUTH_COOKIE_NAME}=" in set_cookie_header
    assert f"Max-Age={AUTH_SESSION_MAX_AGE}" in set_cookie_header
    assert user_client.get("/api/user/app-config").status_code == 200

    # Admin logout continues to work identically (returns 200 and clears session)
    admin_status_before = admin_client.get("/api/auth/status")
    assert admin_status_before.status_code == 200
    assert admin_status_before.json() == {"authenticated": True, "role": "admin", "username": "admin", "canLogout": True}

    admin_logout_res = admin_client.post("/api/auth/logout")
    assert admin_logout_res.status_code == 200
    assert admin_logout_res.json() == {"authenticated": False, "role": None, "username": None, "canLogout": False}
    assert admin_client.get("/api/auth/status").json() == {"authenticated": False, "role": None, "username": None, "canLogout": False}
