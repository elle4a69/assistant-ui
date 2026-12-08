"""Tests for AI Photo gallery, admin endpoints, outbound MMS, and sms_service tool queuing."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import backend.core.database as core_db
import backend.main as main
import backend.mobilemessage_service as mobilemessage_service
from backend.core.database import Base, get_db
from backend.models.domain import Message, Thread, ThreadEvent
from backend.services.ai_photo_service import (
    MAX_AI_PHOTO_BYTES,
    get_ai_photo_file_path,
    load_ai_photo_attachments,
    update_ai_photo,
)
from backend.services.sms_service import run_sms_reply_logic

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00\x10JFIF\x00\x01" + b"\x00" * 32
WEBP_BYTES = b"RIFF\x24\x00\x00\x00WEBP" + b"\x00" * 24


@pytest.fixture
def isolated_ai_photo_env(monkeypatch, tmp_path):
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
    monkeypatch.setattr(main, "EMPLOYEE_APP_CONFIG_PATH", str(tmp_path / "employee_app_config.json"))
    monkeypatch.setattr(main, "AUTH_USERNAME", "admin")
    monkeypatch.setattr(main, "AUTH_PASSWORD", "super-secret-admin")

    yield TestingSession, tmp_path
    main.app.dependency_overrides.clear()


def _login_admin() -> TestClient:
    client = TestClient(main.app)
    res = client.post(
        "/api/auth/login",
        json={"username": "admin", "password": "super-secret-admin"},
    )
    assert res.status_code == 200
    return client


def _login_employee(admin_client: TestClient) -> TestClient:
    save_res = admin_client.post(
        "/api/settings/employee-app",
        json={
            "employeeEnabled": True,
            "employeeUsername": "staff",
            "employeePassword": "staff-password-999",
        },
    )
    assert save_res.status_code == 200
    emp = TestClient(main.app)
    res = emp.post(
        "/api/auth/login",
        json={"username": "staff", "password": "staff-password-999"},
    )
    assert res.status_code == 200
    return emp


def test_ai_photos_rbac_and_crud_endpoints(isolated_ai_photo_env):
    _, tmp_path = isolated_ai_photo_env
    unauth = TestClient(main.app)
    assert unauth.get("/api/settings/ai-photos").status_code == 401
    assert unauth.post("/api/settings/ai-photos", files={"file": ("p.png", PNG_BYTES, "image/png")}).status_code == 401
    assert unauth.delete("/api/settings/ai-photos/abc").status_code == 401
    assert unauth.patch("/api/settings/ai-photos/abc", json={"label": "x"}).status_code == 401
    assert unauth.get("/api/settings/ai-photos/abc/file").status_code == 401

    admin = _login_admin()
    emp = _login_employee(admin)
    assert emp.get("/api/settings/ai-photos").status_code == 403
    assert emp.post("/api/settings/ai-photos", files={"file": ("p.png", PNG_BYTES, "image/png")}).status_code == 403
    assert emp.delete("/api/settings/ai-photos/abc").status_code == 403
    assert emp.patch("/api/settings/ai-photos/abc", json={"label": "x"}).status_code == 403
    assert emp.get("/api/settings/ai-photos/abc/file").status_code == 403

    # Validation: 415 bad bytes / GIF, 413 > 1.5MB
    assert admin.post(
        "/api/settings/ai-photos",
        files={"file": ("fake.jpg", b"not-an-image", "image/jpeg")},
    ).status_code == 415
    assert admin.post(
        "/api/settings/ai-photos",
        files={"file": ("anim.gif", b"GIF89a" + b"\x00" * 20, "image/gif")},
    ).status_code == 415
    assert admin.post(
        "/api/settings/ai-photos",
        files={"file": ("big.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * MAX_AI_PHOTO_BYTES, "image/png")},
    ).status_code == 413

    # Upload PNG + WebP
    up1 = admin.post(
        "/api/settings/ai-photos",
        data={"label": "Studio exterior"},
        files={"file": ("wrong.txt", PNG_BYTES, "text/plain")},
    )
    assert up1.status_code == 200
    photo1 = up1.json()["photo"]
    assert photo1["mediaType"] == "image/png"
    assert photo1["filename"].endswith(".png")
    assert photo1["label"] == "Studio exterior"
    assert photo1["okToShare"] is True
    assert photo1["url"] == f"/api/settings/ai-photos/{photo1['id']}/file"

    up2 = admin.post(
        "/api/settings/ai-photos",
        data={"label": "Room"},
        files={"file": ("room.webp", WEBP_BYTES, "image/webp")},
    )
    assert up2.status_code == 200
    photo2 = up2.json()["photo"]
    assert photo2["mediaType"] == "image/webp"
    assert photo2["url"] == f"/api/settings/ai-photos/{photo2['id']}/file"

    # List & Serve & Path Traversal Protection
    listed = admin.get("/api/settings/ai-photos").json()["photos"]
    assert [p["id"] for p in listed] == [photo1["id"], photo2["id"]]
    assert [p["url"] for p in listed] == [
        f"/api/settings/ai-photos/{photo1['id']}/file",
        f"/api/settings/ai-photos/{photo2['id']}/file",
    ]

    served = admin.get(f"/api/settings/ai-photos/{photo1['id']}/file")
    assert served.status_code == 200
    assert served.content == PNG_BYTES

    assert get_ai_photo_file_path("../../etc/passwd") is None
    assert admin.get("/api/settings/ai-photos/missing-id/file").status_code == 404

    # Patch: 400 empty payload, 404 missing, 200 update label/clear label/toggle okToShare
    assert admin.patch(f"/api/settings/ai-photos/{photo1['id']}", json={}).status_code == 400
    assert admin.patch("/api/settings/ai-photos/missing-id", json={"label": "Updated"}).status_code == 404
    assert update_ai_photo("../../etc/passwd", label="Updated") is None

    patch_label = admin.patch(f"/api/settings/ai-photos/{photo1['id']}", json={"label": "Updated studio"})
    assert patch_label.status_code == 200
    assert patch_label.json()["photo"]["label"] == "Updated studio"
    assert patch_label.json()["photo"]["okToShare"] is True

    patch_clear_and_hide = admin.patch(
        f"/api/settings/ai-photos/{photo1['id']}",
        json={"label": "   ", "okToShare": False},
    )
    assert patch_clear_and_hide.status_code == 200
    assert patch_clear_and_hide.json()["photo"]["label"] == ""
    assert patch_clear_and_hide.json()["photo"]["okToShare"] is False

    # Attachments helper skips okToShare=False
    assert load_ai_photo_attachments([photo1["id"]]) == []
    assert [a["name"] for a in load_ai_photo_attachments([photo1["id"], photo2["id"]])] == [photo2["filename"]]

    # Re-enable okToShare on photo1 and verify attachments helper returns it
    patch_show = admin.patch(f"/api/settings/ai-photos/{photo1['id']}", json={"okToShare": True})
    assert patch_show.status_code == 200
    assert patch_show.json()["photo"]["okToShare"] is True

    # Attachments helper
    atts = load_ai_photo_attachments([photo1["id"]])
    assert len(atts) == 1
    assert atts[0]["contentType"] == "image/png"
    assert atts[0]["name"] == photo1["filename"]
    assert base64.b64decode(atts[0]["data"]) == PNG_BYTES

    # Delete
    assert admin.delete("/api/settings/ai-photos/missing-id").status_code == 404
    del_res = admin.delete(f"/api/settings/ai-photos/{photo1['id']}")
    assert del_res.status_code == 200
    assert del_res.json() == {"status": "ok", "deletedPhotoId": photo1["id"]}
    assert not (tmp_path / "ai_photos" / photo1["filename"]).exists()
    assert admin.get(f"/api/settings/ai-photos/{photo1['id']}/file").status_code == 404


def test_send_mms_android_gateway_payload_and_mobilemessage_fail_closed(monkeypatch):
    posted = []

    class _Resp:
        status_code = 200

        def json(self):
            return {"id": "mms-1", "state": "Pending"}

    def _fake_post(url, json=None, auth=None, timeout=None):
        posted.append({"url": url, "json": json, "timeout": timeout})
        return _Resp()

    monkeypatch.setattr(mobilemessage_service.requests, "post", _fake_post)

    # 1. Fail closed when outboundProvider is mobilemessage
    monkeypatch.setattr(
        mobilemessage_service,
        "load_config",
        lambda: {"outboundProvider": "mobilemessage", "username": "u", "password": "p"},
    )
    mm_res = mobilemessage_service.send_mms(
        "+61412345678",
        "Here are the photos",
        attachments=[{"contentType": "image/jpeg", "name": "a.jpg", "data": "AAAA"}],
    )
    assert mm_res["status"] == "error"
    assert mm_res["provider"] == "mobilemessage"
    assert "MMS is not supported" in mm_res["reason"]
    assert len(posted) == 0

    # 2. Android SMS Gateway MMS payload
    monkeypatch.setattr(
        mobilemessage_service,
        "load_config",
        lambda: {
            "outboundProvider": "android_gateway",
            "androidGatewayEnabled": True,
            "androidGatewayUrl": "https://sms.example.test",
            "androidGatewayUsername": "gw-user",
            "androidGatewayPassword": "gw-pass",
            "androidGatewaySimNumber": 2,
        },
    )
    attachments = [{"contentType": "image/jpeg", "name": "photo.jpg", "data": base64.b64encode(JPEG_BYTES).decode("ascii")}]
    gw_res = mobilemessage_service.send_mms(
        "0412 345 678",
        "Here are the studio photos",
        attachments=attachments,
        idempotency_key="msg-uuid-123",
    )
    assert gw_res["status"] == "success"
    assert len(posted) == 1
    assert posted[0]["url"] == "https://sms.example.test/api/3rdparty/v1/message"
    assert posted[0]["timeout"] == 30
    assert posted[0]["json"] == {
        "phoneNumbers": ["+61412345678"],
        "mmsMessage": {
            "text": "Here are the studio photos",
            "attachments": attachments,
        },
        "id": mobilemessage_service._normalize_gateway_message_id("msg-uuid-123"),
        "simNumber": 2,
    }


def _make_fake_openai_client(photo_id: str):
    class _FakeResponses:
        def __init__(self):
            self.calls = []

        def create(self, **kwargs):
            self.calls.append(kwargs)
            if len(self.calls) == 1:
                return SimpleNamespace(
                    output=[
                        SimpleNamespace(
                            type="function_call",
                            name="send_ai_photos",
                            call_id="call-photo-1",
                            arguments=json.dumps({"photo_ids": [photo_id]}),
                        )
                    ],
                    output_text="",
                )
            return SimpleNamespace(
                output=[],
                output_text="Sure, here is a photo of our studio.",
            )

    return SimpleNamespace(responses=_FakeResponses())


def test_sms_service_send_ai_photos_training_vs_live_mms(isolated_ai_photo_env, monkeypatch):
    TestingSession, _ = isolated_ai_photo_env
    admin = _login_admin()
    photo = admin.post(
        "/api/settings/ai-photos",
        data={"label": "Studio"},
        files={"file": ("studio.jpg", JPEG_BYTES, "image/jpeg")},
    ).json()["photo"]

    now = datetime.utcnow()
    with TestingSession() as db:
        db.add_all([
            Thread(
                id="t-photo-train",
                customer_phone="+61455111222",
                sms_account_key="primary",
                state="auto-reply",
                sla_due_at=now + timedelta(hours=24),
            ),
            Thread(
                id="t-photo-live",
                customer_phone="+61455111333",
                sms_account_key="primary",
                state="auto-reply",
                sla_due_at=now + timedelta(hours=24),
            ),
        ])
        db.add_all([
            Message(id="mc-1", thread_id="t-photo-train", role="customer", text="Can I see a photo?", at=now),
            Message(id="mc-2", thread_id="t-photo-live", role="customer", text="Can I see a photo?", at=now),
        ])
        db.commit()

    mms_calls = []
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_mms",
        lambda to_phone, text, attachments=None, idempotency_key=None, account_key="primary": (
            mms_calls.append((to_phone, text, attachments, idempotency_key, account_key))
            or {"status": "success", "provider": "android_gateway"}
        ),
    )

    # 1. training_mode=True -> NO MMS sent, draft-created meta includes queuedAiPhotoIds
    fake_ai_train = _make_fake_openai_client(photo["id"])
    monkeypatch.setattr(main, "openai_client", fake_ai_train)
    monkeypatch.setattr(main, "TRAINING_MODE_ENABLED", True)

    with TestingSession() as db:
        run_sms_reply_logic(db, "t-photo-train", "Can I see a photo?", "pm-train-1", now)

    assert len(mms_calls) == 0
    tool_names = [t["name"] for t in fake_ai_train.responses.calls[0]["tools"]]
    assert "send_ai_photos" in tool_names
    assert photo["id"] in fake_ai_train.responses.calls[0]["instructions"]

    with TestingSession() as db:
        ev = db.query(ThreadEvent).filter(
            ThreadEvent.thread_id == "t-photo-train",
            ThreadEvent.type == "draft-created",
        ).one()
        meta = json.loads(ev.meta)
        assert meta["queuedAiPhotoIds"] == [photo["id"]]

    # 2. Live -> calls send_mms with Base64 attachments and records mmsPhotoIds
    fake_ai_live = _make_fake_openai_client(photo["id"])
    monkeypatch.setattr(main, "openai_client", fake_ai_live)
    monkeypatch.setattr(main, "TRAINING_MODE_ENABLED", False)

    with TestingSession() as db:
        run_sms_reply_logic(db, "t-photo-live", "Can I see a photo?", "pm-live-1", now)

    assert len(mms_calls) == 1
    assert mms_calls[0][0] == "+61455111333"
    assert len(mms_calls[0][2]) == 1
    assert base64.b64decode(mms_calls[0][2][0]["data"]) == JPEG_BYTES

    with TestingSession() as db:
        ev_live = db.query(ThreadEvent).filter(
            ThreadEvent.thread_id == "t-photo-live",
            ThreadEvent.type == "auto-reply-sent",
        ).one()
        meta_live = json.loads(ev_live.meta)
        assert meta_live["mmsPhotoIds"] == [photo["id"]]


def test_sms_service_omits_non_shareable_ai_photos(isolated_ai_photo_env, monkeypatch):
    TestingSession, _ = isolated_ai_photo_env
    admin = _login_admin()
    shareable = admin.post(
        "/api/settings/ai-photos",
        data={"label": "Front lounge"},
        files={"file": ("lounge.jpg", JPEG_BYTES, "image/jpeg")},
    ).json()["photo"]
    hidden = admin.post(
        "/api/settings/ai-photos",
        data={"label": "Private office"},
        files={"file": ("office.png", PNG_BYTES, "image/png")},
    ).json()["photo"]

    patch_res = admin.patch(
        f"/api/settings/ai-photos/{hidden['id']}",
        json={"okToShare": False},
    )
    assert patch_res.status_code == 200
    assert patch_res.json()["photo"]["okToShare"] is False

    now = datetime.utcnow()
    with TestingSession() as db:
        db.add_all([
            Thread(
                id="t-photo-partial",
                customer_phone="+61455111444",
                sms_account_key="primary",
                state="auto-reply",
                sla_due_at=now + timedelta(hours=24),
            ),
            Thread(
                id="t-photo-none",
                customer_phone="+61455111555",
                sms_account_key="primary",
                state="auto-reply",
                sla_due_at=now + timedelta(hours=24),
            ),
        ])
        db.add_all([
            Message(id="mc-partial", thread_id="t-photo-partial", role="customer", text="Got photos?", at=now),
            Message(id="mc-none", thread_id="t-photo-none", role="customer", text="Got photos?", at=now),
        ])
        db.commit()

    class _NoToolResponses:
        def __init__(self):
            self.calls = []

        def create(self, **kwargs):
            self.calls.append(kwargs)
            return SimpleNamespace(output=[], output_text="Here are our details.")

    # 1. One shareable, one hidden -> only shareable in instructions, send_ai_photos tool present
    fake_partial = SimpleNamespace(responses=_NoToolResponses())
    monkeypatch.setattr(main, "openai_client", fake_partial)
    monkeypatch.setattr(main, "TRAINING_MODE_ENABLED", True)

    with TestingSession() as db:
        run_sms_reply_logic(db, "t-photo-partial", "Got photos?", "pm-partial-1", now)

    partial_call = fake_partial.responses.calls[0]
    partial_tool_names = [t["name"] for t in partial_call["tools"]]
    assert "send_ai_photos" in partial_tool_names
    assert shareable["id"] in partial_call["instructions"]
    assert "Front lounge" in partial_call["instructions"]
    assert hidden["id"] not in partial_call["instructions"]
    assert "Private office" not in partial_call["instructions"]

    # 2. All photos hidden -> send_ai_photos tool omitted and no gallery section in instructions
    assert admin.patch(f"/api/settings/ai-photos/{shareable['id']}", json={"okToShare": False}).status_code == 200

    fake_none = SimpleNamespace(responses=_NoToolResponses())
    monkeypatch.setattr(main, "openai_client", fake_none)

    with TestingSession() as db:
        run_sms_reply_logic(db, "t-photo-none", "Got photos?", "pm-none-1", now)

    none_call = fake_none.responses.calls[0]
    none_tool_names = [t["name"] for t in none_call["tools"]]
    assert "send_ai_photos" not in none_tool_names
    assert "Available gallery photos" not in none_call["instructions"]
    assert shareable["id"] not in none_call["instructions"]
    assert hidden["id"] not in none_call["instructions"]
