"""Tests for thread MMS photo reply endpoint, snapshot storage, RBAC, and additive migration."""

import base64
from datetime import datetime, timedelta
import json
import os
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import main
from backend.core import config as core_config
from backend.core import database as core_db
from backend.core.database import Base, ensure_additive_schema, get_db
from backend.models.domain import Message, Thread, ThreadEvent
from backend.services.media_asset_service import (
    MAX_IMAGE_ASSET_BYTES,
    get_arrival_chat_image_state,
    get_thread_mms_image_state,
    save_arrival_chat_image,
    save_thread_mms_image,
)

PNG_BYTES = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
JPEG_BYTES = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x01\x00H\x00H\x00\x00\xff\xd9"


@pytest.fixture()
def mms_env(tmp_path, monkeypatch):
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
    monkeypatch.setattr(core_config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "EMPLOYEE_APP_CONFIG_PATH", str(tmp_path / "employee_app_config.json"))
    monkeypatch.setattr(main, "AUTH_USERNAME", "admin")
    monkeypatch.setattr(main, "AUTH_PASSWORD", "admin-pw-test")

    db = TestingSession()
    now = datetime.utcnow()
    thread = Thread(
        id="thread-mms-1",
        customer_phone="+61412345678",
        sms_account_key="primary",
        state="taken-over",
        priority="medium",
        sla_due_at=now + timedelta(hours=4),
        unread_count=2,
        created_at=now,
        updated_at=now,
    )
    db.add(thread)
    db.commit()
    db.close()

    admin_client = TestClient(main.app)
    assert admin_client.post("/api/auth/login", json={"username": "admin", "password": "admin-pw-test"}).status_code == 200
    assert (
        admin_client.post(
            "/api/settings/employee-app",
            json={
                "employeeEnabled": True,
                "employeeUsername": "staff",
                "employeePassword": "staff-pw-test",
                "arrivalWindowBeforeMinutes": 30,
                "arrivalWindowAfterMinutes": 30,
                "voiceCallEnabled": True,
                "allowCallBeforeCheckin": True,
            },
        ).status_code
        == 200
    )

    emp_client = TestClient(main.app)
    assert emp_client.post("/api/auth/login", json={"username": "staff", "password": "staff-pw-test"}).status_code == 200
    public_client = TestClient(main.app)

    yield TestingSession, tmp_path, admin_client, emp_client, public_client
    main.app.dependency_overrides.clear()


def test_additive_migration_adds_messages_image_url_idempotently():
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                CREATE TABLE messages (
                    id VARCHAR PRIMARY KEY,
                    thread_id VARCHAR NOT NULL,
                    role VARCHAR NOT NULL,
                    text TEXT NOT NULL,
                    provider_message_id VARCHAR,
                    at DATETIME NOT NULL
                )
                """
            )
        )
    ensure_additive_schema(engine)
    ensure_additive_schema(engine)

    cols = {col["name"] for col in inspect(engine).get_columns("messages")}
    assert "image_url" in cols
    assert "delivery_status" in cols
    assert "gateway_message_id" in cols


def test_shared_snapshot_helpers_isolate_thread_mms_and_arrival_chat(tmp_path, monkeypatch):
    monkeypatch.setattr(core_config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))

    msg_id = str(uuid.uuid4())
    mms_saved = save_thread_mms_image(msg_id, PNG_BYTES)
    arr_saved = save_arrival_chat_image(msg_id, JPEG_BYTES)

    assert mms_saved["url"] == f"/api/settings/thread-mms/{msg_id}"
    assert arr_saved["url"] == f"/api/public/arrival-chat-image/{msg_id}"
    assert os.path.isfile(mms_saved["filePath"])
    assert os.path.isfile(arr_saved["filePath"])
    assert mms_saved["filePath"] != arr_saved["filePath"]

    mms_state = get_thread_mms_image_state(msg_id)
    arr_state = get_arrival_chat_image_state(msg_id)
    assert mms_state["hasImage"] is True
    assert mms_state["mediaType"] == "image/png"
    assert arr_state["hasImage"] is True
    assert arr_state["mediaType"] == "image/jpeg"


def test_reply_mms_and_thread_mms_image_rbac(mms_env):
    _, _, admin_client, emp_client, public_client = mms_env
    msg_id = str(uuid.uuid4())

    assert (
        public_client.post(
            "/api/threads/thread-mms-1/reply-mms",
            files={"file": ("photo.png", PNG_BYTES, "image/png")},
        ).status_code
        == 401
    )
    assert public_client.get(f"/api/settings/thread-mms/{msg_id}").status_code == 401
    assert public_client.head(f"/api/settings/thread-mms/{msg_id}").status_code == 401

    assert (
        emp_client.post(
            "/api/threads/thread-mms-1/reply-mms",
            files={"file": ("photo.png", PNG_BYTES, "image/png")},
        ).status_code
        == 403
    )
    assert emp_client.get(f"/api/settings/thread-mms/{msg_id}").status_code == 403
    assert emp_client.head(f"/api/settings/thread-mms/{msg_id}").status_code == 403

    assert admin_client.get(f"/api/settings/thread-mms/{msg_id}").status_code == 404


def test_reply_mms_validation_413_415_422_404(mms_env, monkeypatch):
    _, _, admin_client, _, _ = mms_env
    called = []
    monkeypatch.setattr(main.mobilemessage_service, "send_mms", lambda *a, **kw: called.append((a, kw)) or {"status": "success"})

    oversized = PNG_BYTES + (b"\x00" * (MAX_IMAGE_ASSET_BYTES + 1 - len(PNG_BYTES)))
    res_413 = admin_client.post(
        "/api/threads/thread-mms-1/reply-mms",
        files={"file": ("big.png", oversized, "image/png")},
    )
    assert res_413.status_code == 413

    res_415 = admin_client.post(
        "/api/threads/thread-mms-1/reply-mms",
        files={"file": ("bad.txt", b"not-an-image", "text/plain")},
    )
    assert res_415.status_code == 415

    res_422 = admin_client.post(
        "/api/threads/thread-mms-1/reply-mms",
        files={"file": ("photo.png", PNG_BYTES, "image/png")},
        data={"text": "x" * 1601},
    )
    assert res_422.status_code == 422

    res_404 = admin_client.post(
        "/api/threads/missing-thread/reply-mms",
        files={"file": ("photo.png", PNG_BYTES, "image/png")},
        data={"text": "hello"},
    )
    assert res_404.status_code == 404
    assert called == []


def test_reply_mms_fail_closed_leaves_no_orphan_snapshot_or_db_row(mms_env, monkeypatch):
    TestingSession, tmp_path, admin_client, _, _ = mms_env
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_mms",
        lambda *a, **kw: {
            "status": "error",
            "provider": "android_gateway",
            "code": 502,
            "reason": "Gateway offline",
        },
    )

    res = admin_client.post(
        "/api/threads/thread-mms-1/reply-mms",
        files={"file": ("photo.png", PNG_BYTES, "image/png")},
        data={"text": "See attached", "agentId": "agent-1", "clientRequestId": "req-fail"},
    )
    assert res.status_code == 502

    db = TestingSession()
    try:
        assert db.query(Message).filter(Message.thread_id == "thread-mms-1").count() == 0
        assert db.query(ThreadEvent).filter(ThreadEvent.thread_id == "thread-mms-1").count() == 0
    finally:
        db.close()

    mms_dir = tmp_path / "static" / "thread_mms"
    assert not mms_dir.exists() or list(mms_dir.iterdir()) == []


def test_reply_mms_success_dedupe_empty_captions_and_serving(mms_env, monkeypatch):
    _, _, admin_client, _, _ = mms_env
    dispatches = []

    def fake_send_mms(to_phone, text, attachments, idempotency_key=None, account_key="primary"):
        dispatches.append(
            {
                "to_phone": to_phone,
                "text": text,
                "attachments": attachments,
                "idempotency_key": idempotency_key,
                "account_key": account_key,
            }
        )
        return {
            "status": "success",
            "provider": "android_gateway",
            "gatewayMessageId": f"gw-{len(dispatches)}",
            "gatewayState": "pending",
        }

    monkeypatch.setattr(main.mobilemessage_service, "send_mms", fake_send_mms)

    # First empty-caption photo with clientRequestId="req-1"
    res1 = admin_client.post(
        "/api/threads/thread-mms-1/reply-mms",
        files={"file": ("photo1.png", PNG_BYTES, "image/png")},
        data={"text": "   ", "agentId": "agent-1", "clientRequestId": "req-1"},
    )
    assert res1.status_code == 200
    body1 = res1.json()
    msg_id_1 = body1["id"]
    assert body1["duplicate"] is False
    assert body1["text"] == "[MMS Photo]"
    assert body1["imageUrl"] == f"/api/settings/thread-mms/{msg_id_1}"
    assert body1["deliveryStatus"] == "pending"
    assert len(dispatches) == 1
    assert dispatches[0]["text"] == ""
    assert dispatches[0]["idempotency_key"] == msg_id_1
    assert dispatches[0]["attachments"] == [
        {
            "contentType": "image/png",
            "name": f"mms_{msg_id_1}.png",
            "data": base64.b64encode(PNG_BYTES).decode("ascii"),
        }
    ]

    # Duplicate clientRequestId="req-1" returns existing message without calling send_mms again
    res_dup = admin_client.post(
        "/api/threads/thread-mms-1/reply-mms",
        files={"file": ("photo1.png", PNG_BYTES, "image/png")},
        data={"text": "", "agentId": "agent-1", "clientRequestId": "req-1"},
    )
    assert res_dup.status_code == 200
    body_dup = res_dup.json()
    assert body_dup["duplicate"] is True
    assert body_dup["id"] == msg_id_1
    assert len(dispatches) == 1

    # Second empty-caption photo with a different clientRequestId must NOT collide
    res2 = admin_client.post(
        "/api/threads/thread-mms-1/reply-mms",
        files={"file": ("photo2.jpg", JPEG_BYTES, "image/jpeg")},
        data={"text": "", "agentId": "agent-1", "clientRequestId": "req-2"},
    )
    assert res2.status_code == 200
    body2 = res2.json()
    msg_id_2 = body2["id"]
    assert body2["duplicate"] is False
    assert msg_id_2 != msg_id_1
    assert body2["imageUrl"] == f"/api/settings/thread-mms/{msg_id_2}"
    assert len(dispatches) == 2

    # Thread detail serializes imageUrl on messages
    detail_res = admin_client.get("/api/threads/thread-mms-1")
    assert detail_res.status_code == 200
    messages = detail_res.json()["messages"]
    assert len(messages) == 2
    assert {m["imageUrl"] for m in messages} == {
        f"/api/settings/thread-mms/{msg_id_1}",
        f"/api/settings/thread-mms/{msg_id_2}",
    }

    # Admin GET and HEAD serve snapshot with Cache-Control: no-store
    get_img = admin_client.get(f"/api/settings/thread-mms/{msg_id_1}")
    assert get_img.status_code == 200
    assert "no-store" in get_img.headers.get("cache-control", "")
    assert get_img.headers.get("content-type") == "image/png"
    assert get_img.content == PNG_BYTES

    head_img = admin_client.head(f"/api/settings/thread-mms/{msg_id_1}")
    assert head_img.status_code == 200
    assert "no-store" in head_img.headers.get("cache-control", "")

    # Invalid UUID -> 404
    assert admin_client.get("/api/settings/thread-mms/not-a-uuid").status_code == 404


def _make_large_image_bytes(fmt: str = "PNG", width: int = 1600, height: int = 1200, mode: str = "RGBA") -> bytes:
    import io
    import random
    from PIL import Image

    rng = random.Random(42)
    # Use pseudo-random RGB bytes so PNG/JPEG output reliably exceeds 500 KB
    channels = 4 if mode == "RGBA" else 3
    raw = bytes(rng.getrandbits(8) for _ in range(width * height * channels))
    img = Image.frombytes(mode, (width, height), raw)
    buf = io.BytesIO()
    if fmt == "JPEG":
        img.convert("RGB").save(buf, format="JPEG", quality=95)
    else:
        img.save(buf, format="PNG")
    return buf.getvalue()


def test_optimize_mms_image_attachment_resizes_large_and_preserves_small():
    from backend.services.media_asset_service import (
        MMS_MAX_TOTAL_IMAGE_BYTES,
        UnsupportedImageError,
        optimize_mms_image_attachment,
    )

    large_png = _make_large_image_bytes(fmt="PNG", width=1600, height=1200, mode="RGBA")
    assert len(large_png) > 500 * 1024

    out_bytes, out_ext, out_mime = optimize_mms_image_attachment(large_png)
    assert len(out_bytes) <= MMS_MAX_TOTAL_IMAGE_BYTES
    assert out_ext == "jpg"
    assert out_mime == "image/jpeg"
    assert out_bytes.startswith(b"\xff\xd8\xff")

    # Small image passes through unchanged
    small_bytes, small_ext, small_mime = optimize_mms_image_attachment(PNG_BYTES)
    assert small_bytes == PNG_BYTES
    assert small_ext == "png"
    assert small_mime == "image/png"

    # Corrupt image with valid magic header raises UnsupportedImageError
    with pytest.raises(UnsupportedImageError):
        optimize_mms_image_attachment(b"\xff\xd8\xff\xe0" + b"\x00" * 300_000, max_bytes=1024)


def test_send_mms_optimizes_attachments_without_mutating_caller_and_fails_closed(monkeypatch):
    from backend import mobilemessage_service
    from backend.services.media_asset_service import MMS_MAX_TOTAL_IMAGE_BYTES

    posted_payloads = []

    class _OkResp:
        status_code = 202

        @staticmethod
        def json():
            return {"id": "gw-mms-1", "state": "Pending"}

    monkeypatch.setattr(
        mobilemessage_service,
        "load_config",
        lambda: {
            "outboundProvider": "android_gateway",
            "androidGatewayEnabled": True,
            "androidGatewayUrl": "https://gw.example.com",
            "androidGatewayUsername": "u",
            "androidGatewayPassword": "p",
        },
    )
    monkeypatch.setattr(
        mobilemessage_service.requests,
        "post",
        lambda url, json=None, **kw: posted_payloads.append(json) or _OkResp(),
    )

    large_png = _make_large_image_bytes(fmt="PNG", width=1600, height=1200, mode="RGBA")
    orig_b64 = base64.b64encode(large_png).decode("ascii")
    caller_attachments = [
        {"contentType": "image/png", "name": "huge_photo.png", "data": orig_b64}
    ]
    caller_snapshot = [dict(item) for item in caller_attachments]

    res = mobilemessage_service.send_mms("+61412345678", "Photo", caller_attachments)
    assert res["status"] == "success"
    assert caller_attachments == caller_snapshot
    assert len(posted_payloads) == 1
    sent_att = posted_payloads[0]["mmsMessage"]["attachments"][0]
    assert sent_att["name"] == "huge_photo.jpg"
    assert sent_att["contentType"] == "image/jpeg"
    sent_raw = base64.b64decode(sent_att["data"])
    assert len(sent_raw) <= MMS_MAX_TOTAL_IMAGE_BYTES

    # Multi-image (4 large attachments) keeps total raw bytes <= 280 KB
    posted_payloads.clear()
    multi_attachments = [
        {"contentType": "image/png", "name": f"img_{i}.png", "data": orig_b64}
        for i in range(4)
    ]
    res_multi = mobilemessage_service.send_mms("+61412345678", "Four", multi_attachments)
    assert res_multi["status"] == "success"
    sent_multi = posted_payloads[0]["mmsMessage"]["attachments"]
    assert len(sent_multi) == 4
    total_raw = sum(len(base64.b64decode(a["data"])) for a in sent_multi)
    assert total_raw <= MMS_MAX_TOTAL_IMAGE_BYTES

    # Corrupt base64 / unreadable image bytes fail closed without raising or posting
    posted_payloads.clear()
    err_b64 = mobilemessage_service.send_mms(
        "+61412345678",
        "Bad",
        [{"contentType": "image/jpeg", "name": "bad.jpg", "data": "not-valid-base64!!!"}],
    )
    assert err_b64["status"] == "error"
    assert err_b64["provider"] == "android_gateway"
    assert posted_payloads == []

    corrupt_img_b64 = base64.b64encode(b"\xff\xd8\xff\xe0" + b"\x00" * 300_000).decode("ascii")
    err_img = mobilemessage_service.send_mms(
        "+61412345678",
        "Corrupt",
        [{"contentType": "image/jpeg", "name": "corrupt.jpg", "data": corrupt_img_b64}],
    )
    assert err_img["status"] == "error"
    assert err_img["provider"] == "android_gateway"
    assert posted_payloads == []
