"""Tests for Daily / Temporary Agent Note persistence, API, RBAC, and prompt injection."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

import backend.main as main
from backend.services.settings_service import (
    get_active_daily_agent_note_context,
    load_daily_agent_note,
    save_daily_agent_note,
)
from backend.services.sms_service import build_sms_prompt_bundle

HOBART_TZ = ZoneInfo("Australia/Hobart")


@pytest.fixture
def daily_note_env(monkeypatch, tmp_path):
    note_path = tmp_path / "daily_agent_note.json"
    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "DAILY_AGENT_NOTE_PATH", str(note_path))
    monkeypatch.setattr(main, "USER_APP_CONFIG_PATH", str(tmp_path / "user_app_config.json"))
    monkeypatch.setattr(main, "AUTH_USERNAME", "admin")
    monkeypatch.setattr(main, "AUTH_PASSWORD", "admin-pw-test")

    admin_client = TestClient(main.app)
    login_res = admin_client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "admin-pw-test"},
    )
    assert login_res.status_code == 200

    public_client = TestClient(main.app)
    return tmp_path, note_path, admin_client, public_client


def test_get_daily_note_default_empty_state(daily_note_env):
    _, _, admin_client, _ = daily_note_env

    res = admin_client.get("/api/settings/daily-note")
    assert res.status_code == 200
    assert res.json() == {
        "note": "",
        "expiresAt": None,
        "updatedAt": None,
        "active": False,
    }
    assert get_active_daily_agent_note_context() == ""


def test_post_daily_note_presets_and_clear(daily_note_env):
    _, note_path, admin_client, _ = daily_note_env

    # end_of_today -> today 23:59:59 in Australia/Hobart
    res_today = admin_client.post(
        "/api/settings/daily-note",
        json={
            "note": "  Changed phone number today because someone was annoying me.  ",
            "expiresPreset": "end_of_today",
        },
    )
    assert res_today.status_code == 200
    body = res_today.json()
    assert body["status"] == "success"
    assert body["note"] == "Changed phone number today because someone was annoying me."
    assert body["updatedAt"] is not None
    assert body["expiresAt"] is not None
    parsed_today = datetime.fromisoformat(body["expiresAt"])
    assert parsed_today.hour == 23
    assert parsed_today.minute == 59
    assert parsed_today.second == 59
    assert note_path.exists()

    # 24h preset
    before_24h = datetime.now(timezone.utc)
    res_24h = admin_client.post(
        "/api/settings/daily-note",
        json={"note": "Running 15 minutes late this afternoon.", "expiresPreset": "24h"},
    )
    assert res_24h.status_code == 200
    body_24h = res_24h.json()
    assert body_24h["active"] is True
    exp_24h = datetime.fromisoformat(body_24h["expiresAt"]).astimezone(timezone.utc)
    delta_24h = exp_24h - before_24h
    assert timedelta(hours=23, minutes=59) <= delta_24h <= timedelta(hours=24, minutes=1)

    # 48h and 7d presets
    res_48h = admin_client.post(
        "/api/settings/daily-note",
        json={"note": "Away for 2 days.", "expiresPreset": "48h"},
    )
    assert res_48h.status_code == 200
    assert res_48h.json()["active"] is True

    res_7d = admin_client.post(
        "/api/settings/daily-note",
        json={"note": "Visiting Sydney all week.", "expiresPreset": "7d"},
    )
    assert res_7d.status_code == 200
    assert res_7d.json()["active"] is True

    # never preset -> expiresAt is None and active is True
    res_never = admin_client.post(
        "/api/settings/daily-note",
        json={"note": "Keep this until I clear it.", "expiresPreset": "never"},
    )
    assert res_never.status_code == 200
    body_never = res_never.json()
    assert body_never["expiresAt"] is None
    assert body_never["active"] is True

    # GET reflects persisted note
    get_res = admin_client.get("/api/settings/daily-note")
    assert get_res.status_code == 200
    assert get_res.json()["note"] == "Keep this until I clear it."
    assert get_res.json()["active"] is True

    # Clearing note (empty string) resets expiresAt=None and active=False
    res_clear = admin_client.post(
        "/api/settings/daily-note",
        json={"note": "   ", "expiresPreset": "24h"},
    )
    assert res_clear.status_code == 200
    body_clear = res_clear.json()
    assert body_clear["note"] == ""
    assert body_clear["expiresAt"] is None
    assert body_clear["active"] is False
    assert get_active_daily_agent_note_context() == ""


def test_post_daily_note_validation_422(daily_note_env):
    _, _, admin_client, _ = daily_note_env

    # > 2000 characters
    too_long = "a" * 2001
    res_long = admin_client.post(
        "/api/settings/daily-note",
        json={"note": too_long, "expiresPreset": "never"},
    )
    assert res_long.status_code == 422

    # Exactly 2000 characters is allowed
    exact_max = "b" * 2000
    res_exact = admin_client.post(
        "/api/settings/daily-note",
        json={"note": exact_max, "expiresPreset": "never"},
    )
    assert res_exact.status_code == 200
    assert len(res_exact.json()["note"]) == 2000

    # Invalid preset
    res_bad_preset = admin_client.post(
        "/api/settings/daily-note",
        json={"note": "Valid note", "expiresPreset": "12h"},
    )
    assert res_bad_preset.status_code == 422


def test_expired_daily_note_is_inactive_and_not_injected(daily_note_env):
    _, note_path, admin_client, _ = daily_note_env

    past_hobart = (datetime.now(HOBART_TZ) - timedelta(minutes=5)).isoformat()
    note_path.write_text(
        json.dumps(
            {
                "note": "Old expired note from yesterday.",
                "expiresAt": past_hobart,
                "updatedAt": past_hobart,
            }
        ),
        encoding="utf-8",
    )

    loaded = load_daily_agent_note()
    assert loaded["note"] == "Old expired note from yesterday."
    assert loaded["expiresAt"] == past_hobart
    assert loaded["active"] is False
    assert get_active_daily_agent_note_context() == ""

    res = admin_client.get("/api/settings/daily-note")
    assert res.status_code == 200
    assert res.json()["active"] is False

    instructions, _, _, _ = build_sms_prompt_bundle(
        "Hey why didn't you reply yesterday?",
        retrieved_context="",
    )
    assert "[Temporary Daily Note from Owner]" not in instructions
    assert "Old expired note from yesterday." not in instructions


def test_active_daily_note_injected_into_sms_prompt_bundle(daily_note_env):
    note_text = "Changed phone number today because someone was annoying me."
    saved = save_daily_agent_note(note_text, "24h")
    assert saved["active"] is True

    expected_block = (
        "[Temporary Daily Note from Owner]\n"
        "Use this context naturally ONLY when relevant to what the customer asks or mentions "
        "(do not bring it up unprompted if unrelated):\n"
        + note_text
    )
    assert get_active_daily_agent_note_context() == expected_block

    instructions, _, _, _ = build_sms_prompt_bundle(
        "Hey why didn't you reply yesterday?",
        retrieved_context="",
    )
    assert expected_block in instructions


def test_daily_note_admin_only_rbac(daily_note_env):
    _, _, admin_client, public_client = daily_note_env

    # Unauthenticated requests fail closed with 401
    assert public_client.get("/api/settings/daily-note").status_code == 401
    assert (
        public_client.post(
            "/api/settings/daily-note",
            json={"note": "Unauthorized", "expiresPreset": "24h"},
        ).status_code
        == 401
    )

    # Non-admin user session receives 403 Forbidden
    setup_res = admin_client.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "staff",
            "userPassword": "staff-pw-test",
        },
    )
    assert setup_res.status_code == 200

    user_client = TestClient(main.app)
    assert (
        user_client.post(
            "/api/auth/login",
            json={"username": "staff", "password": "staff-pw-test"},
        ).status_code
        == 200
    )
    assert user_client.get("/api/settings/daily-note").status_code == 403
    assert (
        user_client.post(
            "/api/settings/daily-note",
            json={"note": "User cannot write", "expiresPreset": "24h"},
        ).status_code
        == 403
    )
