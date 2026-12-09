import asyncio
import json
import uuid
from datetime import datetime, timedelta

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import main
from backend.core.database import Base
from backend.models import ArrivalSession, Message, Thread, ThreadEvent
from backend.services import sms_service


def make_session_factory():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


def _seed_thread(
    db,
    *,
    thread_id: str | None = None,
    phone: str = "+61412345678",
    account_key: str = "primary",
    state: str = "auto-reply",
    auto_reply_enabled: bool = True,
    updated_at: datetime | None = None,
) -> Thread:
    now = updated_at or datetime.utcnow()
    thread = Thread(
        id=thread_id or str(uuid.uuid4()),
        customer_phone=phone,
        sms_account_key=account_key,
        state=state,
        sla_due_at=now + timedelta(minutes=15),
        auto_reply_enabled=auto_reply_enabled,
        created_at=now,
        updated_at=now,
    )
    db.add(thread)
    db.commit()
    return thread


def _seed_message(
    db,
    thread_id: str,
    *,
    role: str = "customer",
    text: str = "Hi, are you free at 2pm?",
    at: datetime | None = None,
) -> Message:
    msg = Message(
        id=str(uuid.uuid4()),
        thread_id=thread_id,
        role=role,
        text=text,
        at=at or datetime.utcnow(),
    )
    db.add(msg)
    db.commit()
    return msg


def test_recovers_recent_unanswered_customer_sms_once(monkeypatch):
    session_factory = make_session_factory()
    monkeypatch.setattr(main, "SessionLocal", session_factory)
    monkeypatch.setattr(main, "AUTO_REPLY_GLOBAL_ENABLED", True)
    monkeypatch.setattr(main, "account_allows_conversational_ai", lambda key: key == "primary")

    now = datetime.utcnow()
    db = session_factory()
    thread = _seed_thread(db, updated_at=now - timedelta(minutes=2))
    customer_msg = _seed_message(db, thread.id, at=now - timedelta(minutes=2))
    db.close()

    calls = []

    def fake_process_sms_reply(thread_id, body, msg_id, received_at):
        # Verify startup-reply-recovery was committed BEFORE calling reply execution
        check_db = session_factory()
        try:
            ev = (
                check_db.query(ThreadEvent)
                .filter(
                    ThreadEvent.thread_id == thread_id,
                    ThreadEvent.type == "startup-reply-recovery",
                )
                .first()
            )
            assert ev is not None
            assert ev.agent_id == "system"
            assert json.loads(ev.meta) == {"customer_message_id": customer_msg.id}
        finally:
            check_db.close()
        calls.append((thread_id, body, msg_id, received_at))

    monkeypatch.setattr(sms_service, "_process_sms_reply", fake_process_sms_reply)

    first_recovered = sms_service.recover_interrupted_sms_replies_once(max_age_minutes=10)
    second_recovered = sms_service.recover_interrupted_sms_replies_once(max_age_minutes=10)

    assert first_recovered == [thread.id]
    assert second_recovered == []
    assert calls == [(thread.id, customer_msg.text, customer_msg.id, customer_msg.at)]

    verify_db = session_factory()
    recovery_events = (
        verify_db.query(ThreadEvent)
        .filter(
            ThreadEvent.thread_id == thread.id,
            ThreadEvent.type == "startup-reply-recovery",
        )
        .all()
    )
    assert len(recovery_events) == 1
    verify_db.close()


def test_skips_threads_with_blocking_events_or_subsequent_messages(monkeypatch):
    session_factory = make_session_factory()
    monkeypatch.setattr(main, "SessionLocal", session_factory)
    monkeypatch.setattr(main, "AUTO_REPLY_GLOBAL_ENABLED", True)
    monkeypatch.setattr(main, "account_allows_conversational_ai", lambda key: key == "primary")

    now = datetime.utcnow()
    db = session_factory()

    for idx, event_type in enumerate(("booking_decision", "information-request", "customer-arrived")):
        t = _seed_thread(db, phone=f"+6141000000{idx}", updated_at=now - timedelta(minutes=2))
        m = _seed_message(db, t.id, at=now - timedelta(minutes=2))
        db.add(ThreadEvent(
            id=str(uuid.uuid4()),
            thread_id=t.id,
            type=event_type,
            agent_id="system",
            at=m.at + timedelta(seconds=5),
        ))
        db.commit()

    for idx, reply_role in enumerate(("agent", "draft")):
        t = _seed_thread(db, phone=f"+6142000000{idx}", updated_at=now - timedelta(minutes=2))
        m = _seed_message(db, t.id, at=now - timedelta(minutes=2))
        _seed_message(db, t.id, role=reply_role, text="Handled", at=m.at + timedelta(seconds=5))

    arrival_thread = _seed_thread(db, phone="+61430000001", updated_at=now - timedelta(minutes=2))
    _seed_message(db, arrival_thread.id, at=now - timedelta(minutes=2))
    db.add(ArrivalSession(
        id=str(uuid.uuid4()),
        booking_id="booking-1",
        thread_id=arrival_thread.id,
        sms_account_key="primary",
        invite_token_hash="invite-hash-1",
        status="active",
        expires_at=now + timedelta(hours=2),
    ))
    db.commit()
    db.close()

    calls = []
    monkeypatch.setattr(sms_service, "_process_sms_reply", lambda *args: calls.append(args))

    recovered = sms_service.recover_interrupted_sms_replies_once(max_age_minutes=10)
    assert recovered == []
    assert calls == []


def test_skips_old_taken_over_and_disabled_threads(monkeypatch):
    session_factory = make_session_factory()
    monkeypatch.setattr(main, "SessionLocal", session_factory)
    monkeypatch.setattr(main, "AUTO_REPLY_GLOBAL_ENABLED", True)
    monkeypatch.setattr(main, "account_allows_conversational_ai", lambda key: key == "primary")

    now = datetime.utcnow()
    db = session_factory()

    # Old customer message (> 10 minutes)
    old_thread = _seed_thread(db, phone="+61440000001", updated_at=now - timedelta(minutes=15))
    _seed_message(db, old_thread.id, at=now - timedelta(minutes=15))

    # Taken-over thread
    taken_over_thread = _seed_thread(
        db,
        phone="+61440000002",
        state="taken-over",
        updated_at=now - timedelta(minutes=2),
    )
    _seed_message(db, taken_over_thread.id, at=now - timedelta(minutes=2))

    # Auto-reply disabled thread
    disabled_thread = _seed_thread(
        db,
        phone="+61440000003",
        auto_reply_enabled=False,
        updated_at=now - timedelta(minutes=2),
    )
    _seed_message(db, disabled_thread.id, at=now - timedelta(minutes=2))

    db.close()

    calls = []
    monkeypatch.setattr(sms_service, "_process_sms_reply", lambda *args: calls.append(args))

    recovered = sms_service.recover_interrupted_sms_replies_once(max_age_minutes=10)
    assert recovered == []
    assert calls == []


def test_async_startup_runner_handles_unexpected_errors(monkeypatch):
    def boom(*, max_age_minutes=10):
        raise RuntimeError("db unavailable")

    monkeypatch.setattr(sms_service, "recover_interrupted_sms_replies_once", boom)
    result = asyncio.run(
        sms_service.recover_interrupted_sms_replies(
            startup_delay_seconds=0,
            max_age_minutes=10,
        )
    )
    assert result == []
