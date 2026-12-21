"""Tests for the Landing Page Images & Media Manager backend and RBAC rules."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import backend.main as main
from backend.services.media_asset_service import (
    LANDING_MEDIA_SLOTS,
    MAX_IMAGE_ASSET_BYTES,
    MAX_VIDEO_ASSET_BYTES,
)

# Minimal valid magic-byte payloads
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 32
MP4_BYTES = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32
SVG_BYTES = b"<svg xmlns='http://www.w3.org/2000/svg'></svg>"

ADMIN_AUTH = ("admin", "super-secret-admin")


@pytest.fixture
def client_env(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "AUTH_USERNAME", "admin")
    monkeypatch.setattr(main, "AUTH_PASSWORD", "super-secret-admin")
    monkeypatch.setattr(main, "USER_APP_CONFIG_PATH", str(tmp_path / "user_app_config.json"))
    monkeypatch.setattr(main, "TEST_USER_USERNAME", "frank")
    monkeypatch.setattr(main, "TEST_USER_PASSWORD", "frank-pass")
    client = TestClient(main.app)
    return client, tmp_path


def test_list_all_9_landing_media_slots_with_defaults(client_env):
    client, _ = client_env
    res = client.get("/api/settings/landing-media", auth=ADMIN_AUTH)
    assert res.status_code == 200
    items = res.json()["items"]
    assert len(items) == 9
    expected_ids = [
        "hero",
        "gallery_1",
        "gallery_2",
        "gallery_3",
        "video_1",
        "gallery_4",
        "gallery_5",
        "gallery_6",
        "video_2",
    ]
    assert [item["slotId"] for item in items] == expected_ids
    for item in items:
        slot = LANDING_MEDIA_SLOTS[item["slotId"]]
        assert item["label"] == slot["label"]
        assert item["kind"] == slot["kind"]
        assert item["defaultUrl"] == f"/images/{slot['default_file']}"
        assert item["url"] == f"/api/public/landing-media/{item['slotId']}"
        assert item["isCustom"] is False
        assert item["updatedAt"] is None


def test_upload_image_persists_and_serves_with_no_store(client_env):
    client, tmp_path = client_env
    res = client.post(
        "/api/settings/landing-media/hero",
        files={"file": ("hero.png", PNG_BYTES, "image/png")},
        auth=ADMIN_AUTH,
    )
    assert res.status_code == 200
    item = res.json()["item"]
    assert item["slotId"] == "hero"
    assert item["isCustom"] is True
    assert item["contentType"] == "image/png"
    assert item["sizeBytes"] == len(PNG_BYTES)
    assert item["url"].startswith("/api/public/landing-media/hero?v=")
    assert (tmp_path / "static" / "landing" / "hero.png").is_file()
    assert (tmp_path / "static" / "landing" / "hero.json").is_file()

    # Public fetch serves the custom PNG with Cache-Control: no-store
    pub = client.get("/api/public/landing-media/hero")
    assert pub.status_code == 200
    assert "no-store" in (pub.headers.get("cache-control") or "")
    assert pub.headers.get("content-type") == "image/png"
    assert pub.content == PNG_BYTES

    # Replacing with JPEG unlinks old PNG extension
    res2 = client.post(
        "/api/settings/landing-media/hero",
        files={"file": ("hero.jpg", JPEG_BYTES, "image/jpeg")},
        auth=ADMIN_AUTH,
    )
    assert res2.status_code == 200
    assert not (tmp_path / "static" / "landing" / "hero.png").exists()
    assert (tmp_path / "static" / "landing" / "hero.jpg").is_file()

    pub2 = client.get("/api/public/landing-media/hero")
    assert pub2.status_code == 200
    assert pub2.headers.get("content-type") == "image/jpeg"
    assert pub2.content == JPEG_BYTES


def test_upload_video_and_reject_mismatched_mime(client_env):
    client, _ = client_env
    # Valid MP4 to video slot succeeds
    res = client.post(
        "/api/settings/landing-media/video_1",
        files={"file": ("clip.mp4", MP4_BYTES, "video/mp4")},
        auth=ADMIN_AUTH,
    )
    assert res.status_code == 200
    item = res.json()["item"]
    assert item["isCustom"] is True
    assert item["contentType"] == "video/mp4"

    pub = client.get("/api/public/landing-media/video_1")
    assert pub.status_code == 200
    assert "no-store" in (pub.headers.get("cache-control") or "")
    assert pub.headers.get("content-type") == "video/mp4"
    assert pub.content == MP4_BYTES

    # Image uploaded to video slot -> 415
    bad_video = client.post(
        "/api/settings/landing-media/video_1",
        files={"file": ("photo.png", PNG_BYTES, "image/png")},
        auth=ADMIN_AUTH,
    )
    assert bad_video.status_code == 415

    # Video uploaded to image slot -> 415
    bad_img_video = client.post(
        "/api/settings/landing-media/gallery_1",
        files={"file": ("clip.mp4", MP4_BYTES, "video/mp4")},
        auth=ADMIN_AUTH,
    )
    assert bad_img_video.status_code == 415

    # SVG uploaded to image slot -> 415
    bad_svg = client.post(
        "/api/settings/landing-media/gallery_1",
        files={"file": ("evil.svg", SVG_BYTES, "image/svg+xml")},
        auth=ADMIN_AUTH,
    )
    assert bad_svg.status_code == 415


def test_oversized_upload_returns_413(client_env):
    client, _ = client_env
    too_big_image = PNG_BYTES + b"\x00" * (MAX_IMAGE_ASSET_BYTES + 1)
    res_img = client.post(
        "/api/settings/landing-media/gallery_2",
        files={"file": ("big.png", too_big_image, "image/png")},
        auth=ADMIN_AUTH,
    )
    assert res_img.status_code == 413

    too_big_video = MP4_BYTES + b"\x00" * (MAX_VIDEO_ASSET_BYTES + 1)
    res_vid = client.post(
        "/api/settings/landing-media/video_2",
        files={"file": ("big.mp4", too_big_video, "video/mp4")},
        auth=ADMIN_AUTH,
    )
    assert res_vid.status_code == 413


def test_unknown_and_traversal_slot_rejected(client_env):
    client, _ = client_env
    from backend.services.media_asset_service import get_landing_media_slot, resolve_landing_media_file

    for bad_slot in ("../secret", "..\\secret", "unknown", "hero.png", "gallery_99"):
        with pytest.raises(ValueError):
            get_landing_media_slot(bad_slot)
        with pytest.raises(ValueError):
            resolve_landing_media_file(bad_slot)

    for bad_slot in ("unknown", "..%5Csecret", "hero.png", "gallery_99"):
        res_post = client.post(
            f"/api/settings/landing-media/{bad_slot}",
            files={"file": ("x.png", PNG_BYTES, "image/png")},
            auth=ADMIN_AUTH,
        )
        assert res_post.status_code in (400, 404)
        res_del = client.delete(f"/api/settings/landing-media/{bad_slot}", auth=ADMIN_AUTH)
        assert res_del.status_code in (400, 404)
        res_get = client.get(f"/api/public/landing-media/{bad_slot}")
        assert res_get.status_code == 404


def test_delete_reverts_cleanly_to_bundled_default(client_env):
    client, tmp_path = client_env
    upload = client.post(
        "/api/settings/landing-media/hero",
        files={"file": ("custom.png", PNG_BYTES, "image/png")},
        auth=ADMIN_AUTH,
    )
    assert upload.status_code == 200
    assert (tmp_path / "static" / "landing" / "hero.png").is_file()

    deleted = client.delete("/api/settings/landing-media/hero", auth=ADMIN_AUTH)
    assert deleted.status_code == 200
    item = deleted.json()["item"]
    assert item["isCustom"] is False
    assert item["url"] == "/api/public/landing-media/hero"
    assert not (tmp_path / "static" / "landing" / "hero.png").exists()
    assert not (tmp_path / "static" / "landing" / "hero.json").exists()

    # Idempotent second delete
    deleted_again = client.delete("/api/settings/landing-media/hero", auth=ADMIN_AUTH)
    assert deleted_again.status_code == 200
    assert deleted_again.json()["item"]["isCustom"] is False

    # Public endpoint serves bundled default image
    pub = client.get("/api/public/landing-media/hero")
    assert pub.status_code == 200
    assert "no-store" in (pub.headers.get("cache-control") or "")
    assert pub.content != PNG_BYTES


def test_public_get_head_allowed_and_non_admin_post_denied(client_env):
    client, _ = client_env

    # Unauthenticated GET & HEAD are allowed
    pub_get = client.get("/api/public/landing-media/hero")
    assert pub_get.status_code == 200
    pub_head = client.head("/api/public/landing-media/hero")
    assert pub_head.status_code == 200

    # Unauthenticated POST is denied (401)
    unauth_post = client.post(
        "/api/settings/landing-media/hero",
        files={"file": ("hero.png", PNG_BYTES, "image/png")},
    )
    assert unauth_post.status_code in (401, 403)

    # Non-admin user (test user) POST is denied (403)
    user_post = client.post(
        "/api/settings/landing-media/hero",
        files={"file": ("hero.png", PNG_BYTES, "image/png")},
        auth=("frank", "frank-pass"),
    )
    assert user_post.status_code == 403
