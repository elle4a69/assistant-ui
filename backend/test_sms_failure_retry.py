"""Focused tests for bounded, idempotent outbound SMS failure recovery."""

from datetime import datetime, timedelta
import json

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.core.database import Base
from backend.models.domain import Message, OutboundSmsRetry, Thread, ThreadEvent
from backend.services.sms_retry_service import (
    retry_failed_outbound_sms,
    select_retryable_sms_failures,
)


def _db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def _thread(db, thread_id: str, route: str = "primary") -> Thread:
    item = Thread(
        id=thread_id,
        customer_phone=f"+test-{thread_id}",
        sms_account_key=route,
        state="needs-review",
        sla_due_at=datetime.utcnow() + timedelta(hours=1),
    )
    db.add(item)
    return item


def _failed(db, message_id: str, thread_id: str, at: datetime, text: str = "Original reply") -> Message:
    item = Message(
        id=message_id,
        thread_id=thread_id,
        role="draft",
        text=text,
        at=at,
    )
    db.add(item)
    db.add(ThreadEvent(
        id=f"event-{message_id}",
        thread_id=thread_id,
        type="draft-created",
        at=at,
        meta=json.dumps({"message_id": message_id, "source": "sms-delivery-failed"}),
    ))
    return item


class _Gateway:
    def __init__(self, failure=None):
        self.failure = failure
        self.calls = []

    def send_sms(self, phone, text, *, idempotency_key, account_key):
        self.calls.append((phone, text, idempotency_key, account_key))
        return {
            "status": "error" if self.failure else "success",
            "gatewayMessageId": None if self.failure else "gateway-accepted-1",
            "gatewayState": "pending",
        }

    def delivery_error(self, _result):
        return self.failure

    def apply_gateway_dispatch_metadata(self, message, result):
        message.gateway_message_id = result.get("gatewayMessageId")
        message.delivery_status = result.get("gatewayState")


def test_selection_excludes_delivered_superseded_cancelled_and_duplicate_records():
    db = _db()
    now = datetime.utcnow().replace(microsecond=0)
    for name in ("eligible", "delivered", "superseded", "cancelled", "duplicate", "not-failure"):
        _thread(db, name)

    _failed(db, "m-eligible", "eligible", now)
    db.add(Message(
        id="m-delivered", thread_id="delivered", role="agent", text="Already there",
        delivery_status="delivered", gateway_message_id="gw-delivered", at=now,
    ))
    _failed(db, "m-superseded", "superseded", now, "Same reply")
    db.add(Message(
        id="m-superseding", thread_id="superseded", role="agent", text="Same reply",
        delivery_status="pending", gateway_message_id="gw-later", at=now + timedelta(seconds=1),
    ))
    cancelled = _failed(db, "m-cancelled", "cancelled", now)
    cancelled.delivery_status = "cancelled"
    _failed(db, "m-duplicate", "duplicate", now)
    db.add(OutboundSmsRetry(
        id="attempt-existing", source_message_id="m-duplicate", retry_message_id="retry-existing",
        thread_id="duplicate", sms_account_key="primary", status="claimed", created_at=now,
    ))
    db.add(Message(
        id="m-not-failure", thread_id="not-failure", role="draft", text="Training draft", at=now,
    ))
    db.commit()

    selected, has_more = select_retryable_sms_failures(
        db,
        incident_start=now - timedelta(minutes=1),
        incident_end=now + timedelta(minutes=1),
        limit=10,
    )

    assert [item.id for item in selected] == ["m-eligible"]
    assert has_more is False


def test_retry_is_bounded_reuses_original_content_and_route_and_runs_once():
    db = _db()
    now = datetime.utcnow().replace(microsecond=0)
    _thread(db, "secondary-thread", route="secondary")
    _failed(db, "failed-original", "secondary-thread", now, "Exact stored body")
    db.commit()
    gateway = _Gateway()

    dry_run = retry_failed_outbound_sms(
        db, gateway,
        incident_start=now - timedelta(minutes=1), incident_end=now + timedelta(minutes=1),
        limit=1, dry_run=True,
    )
    assert dry_run == {
        "dryRun": True,
        "eligibleCount": 1,
        "hasMore": False,
        "outcomes": [{"sourceMessageId": "failed-original", "status": "eligible"}],
    }
    assert gateway.calls == []

    result = retry_failed_outbound_sms(
        db, gateway,
        incident_start=now - timedelta(minutes=1), incident_end=now + timedelta(minutes=1),
        limit=1, dry_run=False,
    )
    assert len(gateway.calls) == 1
    assert gateway.calls[0][1] == "Exact stored body"
    assert gateway.calls[0][3] == "secondary"
    assert result["outcomes"][0]["status"] == "accepted"

    repeat = retry_failed_outbound_sms(
        db, gateway,
        incident_start=now - timedelta(minutes=1), incident_end=now + timedelta(minutes=1),
        limit=1, dry_run=False,
    )
    assert repeat["eligibleCount"] == 0
    assert len(gateway.calls) == 1

    attempt = db.query(OutboundSmsRetry).one()
    retry_message = db.query(Message).filter(Message.id == attempt.retry_message_id).one()
    assert (attempt.status, attempt.sms_account_key, attempt.gateway_message_id) == (
        "accepted", "secondary", "gateway-accepted-1",
    )
    assert retry_message.text == "Exact stored body"
    assert retry_message.provider_message_id == "retry-of:failed-original"
    assert db.query(ThreadEvent).filter(ThreadEvent.type == "sms-retry-accepted").count() == 1


def test_failed_retry_records_outcome_without_creating_duplicate_outbound_message():
    db = _db()
    now = datetime.utcnow().replace(microsecond=0)
    _thread(db, "failure-thread")
    _failed(db, "failed-source", "failure-thread", now)
    db.commit()

    result = retry_failed_outbound_sms(
        db, _Gateway(failure="gateway unavailable"),
        incident_start=now - timedelta(minutes=1), incident_end=now + timedelta(minutes=1),
        limit=10, dry_run=False,
    )

    assert result["outcomes"][0]["status"] == "failed"
    attempt = db.query(OutboundSmsRetry).one()
    assert attempt.status == "failed"
    assert attempt.error == "gateway unavailable"
    assert db.query(Message).filter(Message.provider_message_id == "retry-of:failed-source").count() == 0
    assert db.query(ThreadEvent).filter(ThreadEvent.type == "sms-retry-failed").count() == 1
