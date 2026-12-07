"""Unit tests for Android SMS Gateway wakeup, metadata tracking, and pending delivery polling."""

from datetime import datetime, timedelta
from unittest.mock import Mock

from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

from backend import mobilemessage_service
from backend.core.database import Base, ensure_additive_schema
from backend.models.domain import Message, Thread, ThreadEvent
from backend.services import notification_service, phone_service, relay_service


def _make_db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return engine, sessionmaker(bind=engine)


def _agw_cfg():
    return {
        "outboundProvider": "android_gateway",
        "androidGatewayEnabled": True,
        "androidGatewayUrl": "https://sms-gateway-hub.fly.dev",
        "androidGatewayUsername": "agw_user",
        "androidGatewayPassword": "agw_secret",
        "androidGatewaySimNumber": None,
    }


def test_resolve_android_gateway_status_endpoint_uses_plural_messages():
    assert (
        mobilemessage_service._resolve_android_gateway_status_endpoint(
            "https://gw.example.com", "msg-123"
        )
        == "https://gw.example.com/api/3rdparty/v1/messages/msg-123"
    )
    assert (
        mobilemessage_service._resolve_android_gateway_status_endpoint(
            "https://gw.example.com/api/3rdparty/v1", "msg-123"
        )
        == "https://gw.example.com/api/3rdparty/v1/messages/msg-123"
    )
    assert (
        mobilemessage_service._resolve_android_gateway_status_endpoint(
            "https://gw.example.com/api/3rdparty/v1/message", "msg-123"
        )
        == "https://gw.example.com/api/3rdparty/v1/messages/msg-123"
    )
    assert (
        mobilemessage_service._resolve_android_gateway_status_endpoint(
            "https://gw.example.com/message/", "msg-123"
        )
        == "https://gw.example.com/api/3rdparty/v1/messages/msg-123"
    )
    assert (
        mobilemessage_service._resolve_android_gateway_status_endpoint(
            "https://gw.example.com/messages", "msg-123"
        )
        == "https://gw.example.com/api/3rdparty/v1/messages/msg-123"
    )


def test_send_via_android_gateway_returns_pending_metadata_and_guards_message_wakeup(monkeypatch):
    wakeups = []
    monkeypatch.setattr(
        relay_service,
        "trigger_gateway_wakeup",
        lambda **kwargs: wakeups.append(kwargs) or True,
    )

    resp = Mock()
    resp.status_code = 202
    resp.json.return_value = {"id": "gw-id-001", "state": "Pending"}
    monkeypatch.setattr(mobilemessage_service.requests, "post", lambda *a, **kw: resp)

    # /message wakeup URL must NOT trigger a doorbell wakeup
    monkeypatch.setenv("ANDROID_GATEWAY_WAKEUP_URL", "https://gw.example.com/api/3rdparty/v1/message")
    res1 = mobilemessage_service._send_via_android_gateway(_agw_cfg(), "61412345678", "Hello", "idem-1")
    assert res1["status"] == "success"
    assert res1["gatewayState"] == "pending"
    assert res1["gatewayMessageId"] == "gw-id-001"
    assert wakeups == []

    # Non-/message wakeup URL MUST trigger a cooldown=120s wakeup
    monkeypatch.setenv("ANDROID_GATEWAY_WAKEUP_URL", "https://gw.example.com/wakeup")
    res2 = mobilemessage_service._send_via_android_gateway(_agw_cfg(), "61412345678", "Hello", "idem-2")
    assert res2["status"] == "success"
    assert res2["gatewayState"] == "pending"
    assert res2["gatewayMessageId"] == "gw-id-001"
    assert len(wakeups) == 1
    assert wakeups[0]["cooldown_seconds"] == 120.0
    assert wakeups[0]["target_key"] == "pending_sms:gw-id-001"


def test_apply_gateway_dispatch_metadata_preserves_provider_message_id():
    msg = Message(
        id="msg-1",
        thread_id="thread-1",
        role="agent",
        text="Hi there",
        provider_message_id="existing-marker-123",
    )
    mobilemessage_service.apply_gateway_dispatch_metadata(
        msg,
        {
            "status": "success",
            "gatewayState": "pending",
            "gatewayMessageId": "gw-999",
        },
    )
    assert msg.provider_message_id == "existing-marker-123"
    assert msg.gateway_message_id == "gw-999"
    assert msg.delivery_status == "pending"

    serialized = phone_service._manual_reply_response(msg)
    assert serialized["deliveryStatus"] == "pending"


def test_ensure_additive_schema_adds_message_delivery_columns():
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE messages (id VARCHAR PRIMARY KEY, thread_id VARCHAR NOT NULL, role VARCHAR NOT NULL, text TEXT NOT NULL, provider_message_id VARCHAR, at DATETIME NOT NULL)"
        )
    ensure_additive_schema(engine)
    cols = {c["name"] for c in inspect(engine).get_columns("messages")}
    assert "delivery_status" in cols
    assert "gateway_message_id" in cols


def test_process_pending_gateway_messages_transitions(monkeypatch):
    engine, factory = _make_db()
    monkeypatch.setattr(
        notification_service,
        "_dyn",
        lambda name, fallback=None: factory if name == "SessionLocal" else fallback,
    )
    monkeypatch.setenv("NTFY_TOPIC", "test-topic")
    ntfy_posts = []

    class _NtfyResp:
        def raise_for_status(self):
            return None

    monkeypatch.setattr(
        notification_service.requests,
        "post",
        lambda *args, **kwargs: ntfy_posts.append((args, kwargs)) or _NtfyResp(),
    )

    now = datetime.utcnow()
    db = factory()
    try:
        sla_due = now + timedelta(hours=1)
        t1 = Thread(id="t-sent", customer_phone="61400000001", state="auto-reply", sla_due_at=sla_due)
        t2 = Thread(id="t-fail", customer_phone="61400000002", state="auto-reply", sla_due_at=sla_due)
        t3 = Thread(id="t-stall", customer_phone="61400000003", state="auto-reply", sla_due_at=sla_due)
        t4 = Thread(id="t-wake", customer_phone="61400000004", state="auto-reply", sla_due_at=sla_due)
        db.add_all([t1, t2, t3, t4])

        m_sent = Message(
            id="m-sent", thread_id="t-sent", role="agent", text="hi",
            delivery_status="pending", gateway_message_id="gw-sent",
            at=now - timedelta(seconds=45),
        )
        m_fail = Message(
            id="m-fail", thread_id="t-fail", role="agent", text="hi",
            delivery_status="pending", gateway_message_id="gw-fail",
            at=now - timedelta(seconds=45),
        )
        m_stall = Message(
            id="m-stall", thread_id="t-stall", role="agent", text="hi",
            delivery_status="pending", gateway_message_id="gw-stall",
            at=now - timedelta(seconds=650),
        )
        m_wake = Message(
            id="m-wake", thread_id="t-wake", role="agent", text="hi",
            delivery_status="pending", gateway_message_id="gw-wake",
            at=now - timedelta(seconds=45),
        )
        db.add_all([m_sent, m_fail, m_stall, m_wake])
        db.commit()

        status_map = {
            "gw-sent": {"ok": True, "state": "sent", "data": {}},
            "gw-fail": {"ok": True, "state": "failed", "data": {}},
            "gw-stall": {"ok": True, "state": "pending", "data": {}},
            "gw-wake": {"ok": True, "state": "pending", "data": {}},
        }
        monkeypatch.setattr(
            mobilemessage_service,
            "get_android_gateway_message_status",
            lambda gw_id: status_map[gw_id],
        )

        wakeups = []
        monkeypatch.setattr(
            relay_service,
            "trigger_gateway_wakeup",
            lambda **kwargs: wakeups.append(kwargs) or True,
        )

        # First run with /message wakeup URL: wakeup must NOT fire
        monkeypatch.setenv("ANDROID_GATEWAY_WAKEUP_URL", "https://gw.example.com/message")
        changed = relay_service.process_pending_gateway_messages(db)
        assert changed == 3
        assert wakeups == []

        db.refresh(m_sent)
        db.refresh(m_fail)
        db.refresh(m_stall)
        db.refresh(t2)
        assert m_sent.delivery_status == "sent"
        assert m_fail.delivery_status == "failed"
        assert t2.state == "needs-review"
        assert m_stall.delivery_status == "stalled"

        fail_events = db.query(ThreadEvent).filter(
            ThreadEvent.thread_id == "t-fail",
            ThreadEvent.type == "sms-delivery-failed",
        ).all()
        assert len(fail_events) == 1

        # Two ntfy notifications: 1 priority=5 for failed, 1 priority=4 for stalled
        assert len(ntfy_posts) == 2
        priorities = {kw["headers"]["Priority"] for _, kw in ntfy_posts}
        assert priorities == {"5", "4"}

        # Re-running with failed/stalled already transitioned does not resend ntfy,
        # and non-/message wakeup URL triggers wakeup for m_wake (>30s pending)
        monkeypatch.setenv("ANDROID_GATEWAY_WAKEUP_URL", "https://gw.example.com/wakeup")
        changed2 = relay_service.process_pending_gateway_messages(db)
        assert changed2 == 0
        assert len(ntfy_posts) == 2
        assert len(wakeups) == 1
        assert wakeups[0]["target_key"] == "pending_sms:m-wake"
        assert wakeups[0]["cooldown_seconds"] == 120.0
    finally:
        db.close()
