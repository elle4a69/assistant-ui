import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from services.arrival_service import _arrival_call_link, _arrival_public_link, _hash_arrival_token
from services.auth_service import is_public_request
from starlette.requests import Request
from main import (
    Base,
    Message,
    Thread,
    ThreadEvent,
    get_threads,
    is_clear_customer_arrival,
    customer_arrival_has_been_recorded,
    record_customer_arrival_event,
    run_sms_reply_logic,
)


@pytest.mark.parametrize("message", [
    "I'm here",
    "Here.",
    "Arrived!",
    "Outside",
    "Downstairs",
    "We have arrived",
    "Just got here",
    "I'm at the front door",
    "I'm in the car park",
    "Waiting outside",
    "I've pulled up out front",
])
def test_clear_arrival_phrases_are_detected(message):
    assert is_clear_customer_arrival(message) is True


@pytest.mark.parametrize("message", [
    "I'm not there yet",
    "I'm on my way",
    "I'm almost there",
    "I'll be there in five minutes",
    "When I arrive, where should I park?",
    "Have you arrived?",
    "Can you send the address?",
    "Is there a car park downstairs?",
    "Is there parking outside",
    "Where is the carpark",
    "Can I park out front",
    "Do you have a car park downstairs",
])
def test_future_negative_and_question_phrases_do_not_trigger(message):
    assert is_clear_customer_arrival(message) is False


def test_arrival_event_is_deduplicated_and_exposed_in_thread_list():
    test_engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=test_engine)
    db = sessionmaker(bind=test_engine)()
    now = datetime.utcnow()
    thread = Thread(
        id="arrival-thread",
        customer_phone="+61412345678",
        state="auto-reply",
        priority="medium",
        sla_due_at=now + timedelta(hours=1),
        unread_count=1,
        created_at=now,
        updated_at=now,
    )
    message = Message(
        id="arrival-message",
        thread_id=thread.id,
        role="customer",
        text="I'm here",
        at=now,
    )
    db.add_all([thread, message])
    db.flush()

    assert record_customer_arrival_event(db, thread, message.id, "clear-phrase") is True
    assert record_customer_arrival_event(db, thread, message.id, "ai") is False
    db.commit()

    arrival_events = db.query(ThreadEvent).filter(
        ThreadEvent.thread_id == thread.id,
        ThreadEvent.type == "customer-arrived",
    ).all()
    assert len(arrival_events) == 1
    assert json.loads(arrival_events[0].meta)["source_message_id"] == message.id

    item = get_threads(
        search=None,
        filterStatus=None,
        filterPriority=None,
        onlyUnread=None,
        db=db,
    )[0]
    assert item["lastArrivalEventId"] == arrival_events[0].id
    assert item["lastArrivalAt"] is not None
    db.close()


def test_arrival_is_a_terminal_boundary_for_the_automated_responder():
    """A queued or retried AI job must not answer after a customer arrives."""
    test_engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=test_engine)
    db = sessionmaker(bind=test_engine)()
    now = datetime.utcnow()
    thread = Thread(
        id="arrival-no-auto-reply-thread",
        customer_phone="+61412345679",
        sms_account_key="primary",
        state="auto-reply",
        priority="medium",
        sla_due_at=now + timedelta(hours=1),
        unread_count=1,
        created_at=now,
        updated_at=now,
    )
    message = Message(
        id="arrival-no-auto-reply-message",
        thread_id=thread.id,
        role="customer",
        text="I'm here",
        provider_message_id="arrival-no-auto-reply-provider-message",
        at=now,
    )
    db.add_all([thread, message])
    db.flush()
    assert record_customer_arrival_event(db, thread, message.id, "clear-phrase") is True
    db.commit()

    # The reply flow must return before it builds a prompt or considers a reply.
    assert run_sms_reply_logic(
        db,
        thread.id,
        message.text,
        message.provider_message_id,
        now,
        dispatch_sms=True,
    ) == (False, False)

    events = db.query(ThreadEvent).filter(
        ThreadEvent.thread_id == thread.id,
        ThreadEvent.type == "ai-reply-cancelled",
    ).all()
    assert len(events) == 1
    assert json.loads(events[0].meta)["reason"] == "customer-arrived-no-auto-reply"
    assert db.query(Message).filter(
        Message.thread_id == thread.id,
        Message.role.in_(["system", "draft"]),
    ).count() == 0
    db.close()


def test_arrival_hard_stop_expires_after_two_hours():
    test_engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=test_engine)
    db = sessionmaker(bind=test_engine)()
    now = datetime.utcnow()
    thread = Thread(
        id="expired-arrival-window-thread",
        customer_phone="+61412345670",
        sms_account_key="primary",
        state="auto-reply",
        priority="medium",
        sla_due_at=now + timedelta(hours=1),
        unread_count=0,
        created_at=now,
        updated_at=now,
    )
    db.add(thread)
    db.add(ThreadEvent(
        id="expired-arrival-window-event",
        thread_id=thread.id,
        type="customer-arrived",
        agent_id=None,
        meta="{}",
        at=now - timedelta(hours=2, minutes=1),
    ))
    db.commit()

    assert customer_arrival_has_been_recorded(db, thread.id) is False
    db.close()


def test_arrival_public_link_prefers_public_app_url_and_falls_back(monkeypatch):
    monkeypatch.setenv("PUBLIC_APP_URL", "https://tori.passistant.biz/")
    monkeypatch.setenv("FLY_APP_NAME", "assistant-ui-hub")
    assert _arrival_public_link("tok-1", base_url="https://internal.example/") == (
        "https://tori.passistant.biz/a/tok-1"
    )
    assert _arrival_public_link("tok-1", base_url="https://internal.example/", include_scheme=False) == (
        "tori.passistant.biz/a/tok-1"
    )

    monkeypatch.delenv("PUBLIC_APP_URL", raising=False)
    assert _arrival_public_link("tok-2", base_url="https://internal.example/") == (
        "https://internal.example/a/tok-2"
    )
    assert _arrival_public_link("tok-2", base_url="https://internal.example/", include_scheme=False) == (
        "internal.example/a/tok-2"
    )
    assert _arrival_public_link("tok-3") == "https://assistant-ui-hub.fly.dev/a/tok-3"
    assert _arrival_public_link("tok-3", include_scheme=False) == "assistant-ui-hub.fly.dev/a/tok-3"

    monkeypatch.delenv("FLY_APP_NAME", raising=False)
    assert _arrival_public_link("tok-4") == "http://localhost:5190/a/tok-4"
    assert _arrival_public_link("tok-4", include_scheme=False) == "localhost:5190/a/tok-4"


def test_arrival_call_link_prefers_public_app_url_and_falls_back(monkeypatch):
    monkeypatch.setenv("PUBLIC_APP_URL", "https://tori.passistant.biz/")
    monkeypatch.setenv("FLY_APP_NAME", "assistant-ui-hub")
    assert _arrival_call_link("tok-1", base_url="https://internal.example/") == (
        "https://tori.passistant.biz/c/tok-1"
    )
    assert _arrival_call_link("tok-1", base_url="https://internal.example/", include_scheme=False) == (
        "tori.passistant.biz/c/tok-1"
    )

    monkeypatch.delenv("PUBLIC_APP_URL", raising=False)
    assert _arrival_call_link("tok-2", base_url="https://internal.example/") == (
        "https://internal.example/c/tok-2"
    )
    assert _arrival_call_link("tok-2", base_url="https://internal.example/", include_scheme=False) == (
        "internal.example/c/tok-2"
    )
    assert _arrival_call_link("tok-3") == "https://assistant-ui-hub.fly.dev/c/tok-3"
    assert _arrival_call_link("tok-3", include_scheme=False) == "assistant-ui-hub.fly.dev/c/tok-3"

    monkeypatch.delenv("FLY_APP_NAME", raising=False)
    assert _arrival_call_link("tok-4") == "http://localhost:5190/c/tok-4"
    assert _arrival_call_link("tok-4", include_scheme=False) == "localhost:5190/c/tok-4"


def test_call_short_link_redirect_and_public_routes():
    from fastapi.testclient import TestClient
    import backend.main as main
    import backend.core.database as core_db
    from backend.models.domain import ArrivalSession
    from sqlalchemy.pool import StaticPool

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

    token = "CallTok12"
    with TestingSession() as db:
        db.add(
            ArrivalSession(
                id="sess-call-short-1",
                booking_id="bk-call-short-1",
                invite_token_hash=_hash_arrival_token(token),
                status="pending",
                expires_at=datetime.utcnow() + timedelta(hours=2),
            )
        )
        db.commit()

    main.app.dependency_overrides[core_db.get_db] = override_get_db
    try:
        client = TestClient(main.app)
        res = client.get(f"/c/{token}", follow_redirects=False)
        assert res.status_code == 302
        assert res.headers["location"] == f"/call#invite={token}"
        assert res.headers["cache-control"] == "no-store"
        assert res.headers["referrer-policy"] == "no-referrer"

        not_found = client.get("/c/bad-tok!", follow_redirects=False)
        assert not_found.status_code == 404

        call_res = client.get("/call", follow_redirects=False)
        assert call_res.status_code != 401
    finally:
        main.app.dependency_overrides.pop(core_db.get_db, None)

    for path in ("/call", f"/c/{token}"):
        req = Request({"type": "http", "method": "GET", "path": path, "headers": []})
        assert is_public_request(req) is True
