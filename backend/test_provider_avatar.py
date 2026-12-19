"""Tests for provider avatar upload, deletion, public serving, and RBAC gating."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import backend.main as main
import backend.routes.settings as settings_routes

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00\x10JFIF\x00\x01" + b"\x00" * 32
WEBP_BYTES = b"RIFF\x24\x00\x00\x00WEBP" + b"\x00" * 24


@pytest.fixture
def isolated_avatar_env(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "USER_APP_CONFIG_PATH", str(tmp_path / "user_app_config.json"))
    monkeypatch.setattr(main, "AUTH_USERNAME", "admin")
    monkeypatch.setattr(main, "AUTH_PASSWORD", "super-secret-admin")
    # Ensure user_service reads/writes in tmp_path too
    monkeypatch.setattr(settings_routes, "DATA_DIR", str(tmp_path))
    return tmp_path


def _login_admin(client: TestClient) -> None:
    res = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "super-secret-admin"},
    )
    assert res.status_code == 200
    assert res.json() == {
        "authenticated": True,
        "role": "admin",
        "username": "admin",
        "canLogout": True,
    }


def _setup_and_login_user(tmp_path: Path) -> TestClient:
    admin = TestClient(main.app)
    _login_admin(admin)
    save_res = admin.post(
        "/api/settings/user-app",
        json={
            "userEnabled": True,
            "userUsername": "staff",
            "userPassword": "staff-password-999",
        },
    )
    assert save_res.status_code == 200

    emp = TestClient(main.app)
    login_res = emp.post(
        "/api/auth/login",
        json={"username": "staff", "password": "staff-password-999"},
    )
    assert login_res.status_code == 200
    assert login_res.json() == {
        "authenticated": True,
        "role": "user",
        "username": "staff",
        "canLogout": False,
    }
    return emp


def _expected_default_avatar_bytes() -> bytes:
    repo_root = Path(__file__).resolve().parent.parent
    for candidate in (
        repo_root / "frontend" / "dist" / "tori_avatar.jpg",
        repo_root / "frontend" / "public" / "tori_avatar.jpg",
    ):
        if candidate.is_file():
            return candidate.read_bytes()
    raise AssertionError("Default tori_avatar.jpg not found in frontend/dist or frontend/public")


def test_public_provider_avatar_default_unauthenticated_and_user(isolated_avatar_env):
    expected_bytes = _expected_default_avatar_bytes()

    unauth_client = TestClient(main.app)
    res = unauth_client.get("/api/public/provider-avatar")
    assert res.status_code == 200
    assert res.content == expected_bytes

    head_res = unauth_client.head("/api/public/provider-avatar")
    assert head_res.status_code == 200

    emp_client = _setup_and_login_user(isolated_avatar_env)
    emp_res = emp_client.get("/api/public/provider-avatar")
    assert emp_res.status_code == 200
    assert emp_res.content == expected_bytes


def test_provider_avatar_rbac_blocks_unauthenticated_and_user(isolated_avatar_env):
    unauth_client = TestClient(main.app)
    assert (
        unauth_client.post(
            "/api/settings/provider-avatar",
            files={"file": ("avatar.png", PNG_BYTES, "image/png")},
        ).status_code
        == 401
    )
    assert unauth_client.delete("/api/settings/provider-avatar").status_code == 401

    emp_client = _setup_and_login_user(isolated_avatar_env)
    assert (
        emp_client.post(
            "/api/settings/provider-avatar",
            files={"file": ("avatar.png", PNG_BYTES, "image/png")},
        ).status_code
        == 403
    )
    assert emp_client.delete("/api/settings/provider-avatar").status_code == 403


def test_provider_avatar_upload_validation_and_persistence(isolated_avatar_env):
    tmp_path = isolated_avatar_env
    admin = TestClient(main.app)
    _login_admin(admin)

    # Initial settings state
    init_settings = admin.get("/api/settings").json()
    assert init_settings["hasCustomProviderAvatar"] is False
    assert init_settings["providerAvatarUrl"] == "/api/public/provider-avatar"

    # Reject invalid bytes (even with .jpg filename) -> 415
    bad_res = admin.post(
        "/api/settings/provider-avatar",
        files={"file": ("fake.jpg", b"not-an-image", "image/jpeg")},
    )
    assert bad_res.status_code == 415

    # Reject GIF bytes -> 415 (only jpg, png, webp allowed)
    gif_res = admin.post(
        "/api/settings/provider-avatar",
        files={"file": ("anim.gif", b"GIF89a" + b"\x00" * 20, "image/gif")},
    )
    assert gif_res.status_code == 415

    # Reject > 5 MB -> 413
    oversized = b"\x89PNG\r\n\x1a\n" + b"\x00" * (5 * 1024 * 1024)
    big_res = admin.post(
        "/api/settings/provider-avatar",
        files={"file": ("big.png", oversized, "image/png")},
    )
    assert big_res.status_code == 413

    # Upload valid PNG with misleading .txt filename -> stored as provider_avatar.png
    upload_png = admin.post(
        "/api/settings/provider-avatar",
        files={"file": ("misleading.txt", PNG_BYTES, "text/plain")},
    )
    assert upload_png.status_code == 200
    body = upload_png.json()
    assert body["status"] == "ok"
    assert body["hasCustomProviderAvatar"] is True
    assert body["providerAvatarUrl"].startswith("/api/public/provider-avatar?v=")

    png_path = tmp_path / "static" / "provider_avatar.png"
    meta_path = tmp_path / "provider_avatar.json"
    assert png_path.is_file()
    assert png_path.read_bytes() == PNG_BYTES
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["filename"] == "provider_avatar.png"
    assert meta["mediaType"] == "image/png"
    assert meta["updatedAt"]

    # Public endpoint serves uploaded PNG bytes
    public_client = TestClient(main.app)
    pub_res = public_client.get("/api/public/provider-avatar")
    assert pub_res.status_code == 200
    assert pub_res.content == PNG_BYTES
    assert pub_res.headers["content-type"].startswith("image/png")

    # GET /api/settings reflects custom avatar
    settings_after_png = admin.get("/api/settings").json()
    assert settings_after_png["hasCustomProviderAvatar"] is True
    assert settings_after_png["providerAvatarUrl"] == body["providerAvatarUrl"]

    # Upload JPEG -> unlinks old provider_avatar.png and stores provider_avatar.jpg
    upload_jpg = admin.post(
        "/api/settings/provider-avatar",
        files={"file": ("photo.jpg", JPEG_BYTES, "image/jpeg")},
    )
    assert upload_jpg.status_code == 200
    assert not png_path.exists()
    jpg_path = tmp_path / "static" / "provider_avatar.jpg"
    assert jpg_path.is_file()
    assert jpg_path.read_bytes() == JPEG_BYTES

    pub_jpg_res = public_client.get("/api/public/provider-avatar")
    assert pub_jpg_res.status_code == 200
    assert pub_jpg_res.content == JPEG_BYTES
    assert pub_jpg_res.headers["content-type"].startswith("image/jpeg")

    # Upload WebP -> unlinks old provider_avatar.jpg and stores provider_avatar.webp
    upload_webp = admin.post(
        "/api/settings/provider-avatar",
        files={"file": ("photo.webp", WEBP_BYTES, "image/webp")},
    )
    assert upload_webp.status_code == 200
    assert not jpg_path.exists()
    webp_path = tmp_path / "static" / "provider_avatar.webp"
    assert webp_path.is_file()

    # Delete removes both image and metadata, restoring default fallback
    del_res = admin.delete("/api/settings/provider-avatar")
    assert del_res.status_code == 200
    assert del_res.json() == {
        "status": "ok",
        "providerAvatarUrl": "/api/public/provider-avatar",
        "hasCustomProviderAvatar": False,
    }
    assert not webp_path.exists()
    assert not meta_path.exists()

    settings_after_del = admin.get("/api/settings").json()
    assert settings_after_del["hasCustomProviderAvatar"] is False
    assert settings_after_del["providerAvatarUrl"] == "/api/public/provider-avatar"

    pub_default = public_client.get("/api/public/provider-avatar")
    assert pub_default.status_code == 200
    assert pub_default.content == _expected_default_avatar_bytes()
