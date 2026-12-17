import json
from datetime import datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import main
from backend.models import (
    BulkSmsCampaign,
    BulkSmsOptOut,
    BulkSmsRecipient,
    Message,
    Thread,
    ThreadEvent,
)
from backend.services.sms_service import run_sms_reply_logic


def _make_testing_session(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    main.Base.metadata.create_all(engine)
    testing_session = sessionmaker(bind=engine)

    monkeypatch.setattr(main, "SessionLocal", testing_session)
    monkeypatch.setattr(main, "TRAINING_MODE_ENABLED", False)
    monkeypatch.setattr(main, "AUTO_REPLY_GLOBAL_ENABLED", True)
    monkeypatch.setattr(main, "account_allows_conversational_ai", lambda _key: True)
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_sms",
        lambda phone, text, idempotency_key=None, account_key="primary": {
            "status": "success",
            "gatewayMessageId": "gw-dnc-1",
        },
    )
    monkeypatch.setattr(main.mobilemessage_service, "delivery_error", lambda _result: None)
    return testing_session


def _make_fake_dnc_openai_client(reason: str, final_reply: str):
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
                            name="add_to_bulk_sms_dnc",
                            call_id="call-dnc-1",
                            arguments=json.dumps({"reason": reason}),
                        )
                    ],
                    output_text="",
                )
            return SimpleNamespace(
                output=[],
                output_text=final_reply,
            )

    return SimpleNamespace(responses=_FakeResponses())


def test_add_to_bulk_sms_dnc_schema_and_live_execution(monkeypatch):
    testing_session = _make_testing_session(monkeypatch)
    now = datetime.utcnow()

    with testing_session() as db:
        thread = Thread(
            id="t-dnc-live",
            customer_phone="+61455123456",
            sms_account_key="primary",
            state="auto-reply",
            sla_due_at=now + timedelta(hours=24),
        )
        msg = Message(
            id="m-dnc-1",
            thread_id="t-dnc-live",
            role="customer",
            text="I asked you before not to message me again, wrong number.",
            provider_message_id="pm-dnc-1",
            at=now,
        )
        campaign = BulkSmsCampaign(
            id="camp-dnc-1",
            client_request_id="req-dnc-1",
            sms_account_key="primary",
            message="Weekend promo",
            rendered_message="Weekend promo\n\nReply STOP to opt out",
            include_opt_out_footer=True,
            hide_from_thread=True,
            rate_per_minute=10,
            status="running",
            total_recipients=1,
            created_at=now,
        )
        recipient = BulkSmsRecipient(
            id="recip-dnc-1",
            campaign_id="camp-dnc-1",
            customer_phone="+61455123456",
            position=0,
            status="pending",
        )
        db.add_all([thread, msg, campaign, recipient])
        db.commit()

    fake_ai = _make_fake_dnc_openai_client(
        reason="Caller said wrong number and previously asked not to be contacted",
        final_reply="So sorry about that, I've removed your number from our list and won't message you again.",
    )
    monkeypatch.setattr(main, "openai_client", fake_ai)

    with testing_session() as db:
        run_sms_reply_logic(
            db,
            "t-dnc-live",
            "I asked you before not to message me again, wrong number.",
            "pm-dnc-1",
            now,
        )

    assert len(fake_ai.responses.calls) == 2

    # 1. Verify schema and instructions on first call
    first_call = fake_ai.responses.calls[0]
    dnc_tools = [t for t in first_call["tools"] if t.get("name") == "add_to_bulk_sms_dnc"]
    assert len(dnc_tools) == 1
    dnc_schema = dnc_tools[0]
    assert dnc_schema["type"] == "function"
    assert dnc_schema["strict"] is True
    assert dnc_schema["parameters"]["required"] == ["reason"]
    assert dnc_schema["parameters"]["properties"]["reason"]["type"] == "string"
    assert dnc_schema["parameters"]["additionalProperties"] is False
    assert "add_to_bulk_sms_dnc" in first_call["instructions"]

    # 2. Verify tool output was sent back to the model on second call
    second_call_input = fake_ai.responses.calls[1]["input"]
    tool_outputs = [
        item for item in second_call_input
        if isinstance(item, dict) and item.get("type") == "function_call_output" and item.get("call_id") == "call-dnc-1"
    ]
    assert len(tool_outputs) == 1
    parsed_output = json.loads(tool_outputs[0]["output"])
    assert parsed_output["status"] == "added_to_dnc"

    # 3. Verify DB persistence: BulkSmsOptOut, BulkSmsRecipient skipped, ThreadEvent recorded
    with testing_session() as db:
        opt_out = db.query(BulkSmsOptOut).filter(
            BulkSmsOptOut.sms_account_key == "primary",
            BulkSmsOptOut.customer_phone == "+61455123456",
        ).one()
        assert opt_out.source == "ai_dnc_tool"
        assert opt_out.trigger_text == "Caller said wrong number and previously asked not to be contacted"

        recip = db.query(BulkSmsRecipient).filter(BulkSmsRecipient.id == "recip-dnc-1").one()
        assert recip.status == "skipped_opted_out"

        ev = db.query(ThreadEvent).filter(
            ThreadEvent.thread_id == "t-dnc-live",
            ThreadEvent.type == "bulk-sms-opted-out",
        ).one()
        ev_meta = json.loads(ev.meta)
        assert ev_meta["source"] == "ai_dnc_tool"
        assert ev_meta["phone"] == "+61455123456"
        assert ev_meta["reason"] == "Caller said wrong number and previously asked not to be contacted"

        reply_msg = db.query(Message).filter(
            Message.thread_id == "t-dnc-live",
            Message.role == "system",
        ).one()
        assert "removed your number" in reply_msg.text


def test_add_to_bulk_sms_dnc_invalid_phone_fails_closed(monkeypatch):
    testing_session = _make_testing_session(monkeypatch)
    now = datetime.utcnow()

    with testing_session() as db:
        db.add(Thread(
            id="t-dnc-invalid",
            customer_phone="not-a-valid-phone",
            sms_account_key="primary",
            state="auto-reply",
            sla_due_at=now + timedelta(hours=24),
        ))
        db.add(Message(
            id="m-dnc-inv-1",
            thread_id="t-dnc-invalid",
            role="customer",
            text="Please take me off your list",
            provider_message_id="pm-dnc-inv-1",
            at=now,
        ))
        db.commit()

    fake_ai = _make_fake_dnc_openai_client(
        reason="Client asked to be removed from list",
        final_reply="[[HANDOFF: Unable to add invalid phone number to DNC list]]",
    )
    monkeypatch.setattr(main, "openai_client", fake_ai)

    with testing_session() as db:
        run_sms_reply_logic(
            db,
            "t-dnc-invalid",
            "Please take me off your list",
            "pm-dnc-inv-1",
            now,
        )

    assert len(fake_ai.responses.calls) == 2
    second_call_input = fake_ai.responses.calls[1]["input"]
    tool_outputs = [
        item for item in second_call_input
        if isinstance(item, dict) and item.get("type") == "function_call_output" and item.get("call_id") == "call-dnc-1"
    ]
    assert len(tool_outputs) == 1
    parsed_output = json.loads(tool_outputs[0]["output"])
    assert parsed_output["status"] == "error"
    assert parsed_output["status"] != "added_to_dnc"
    assert parsed_output.get("error")

    with testing_session() as db:
        assert db.query(BulkSmsOptOut).count() == 0
        assert (
            db.query(ThreadEvent)
            .filter(ThreadEvent.thread_id == "t-dnc-invalid", ThreadEvent.type == "bulk-sms-opted-out")
            .count()
            == 0
        )


def test_add_to_bulk_sms_dnc_simulation_does_not_mutate_live_dnc(monkeypatch):
    testing_session = _make_testing_session(monkeypatch)
    now = datetime.utcnow()

    with testing_session() as db:
        db.add(Thread(
            id="t-dnc-sim",
            customer_phone="+61455999888",
            sms_account_key="primary",
            state="auto-reply",
            sla_due_at=now + timedelta(hours=24),
        ))
        db.add(Message(
            id="m-dnc-sim-1",
            thread_id="t-dnc-sim",
            role="customer",
            text="Take me off your list please",
            provider_message_id="pm-dnc-sim-1",
            at=now,
        ))
        db.commit()

    fake_ai = _make_fake_dnc_openai_client(
        reason="Simulation opt-out test",
        final_reply="No worries, I've taken you off our list.",
    )
    monkeypatch.setattr(main, "openai_client", fake_ai)

    with testing_session() as db:
        run_sms_reply_logic(
            db,
            "t-dnc-sim",
            "Take me off your list please",
            "pm-dnc-sim-1",
            now,
            dispatch_sms=False,
            is_simulation=True,
        )

    assert len(fake_ai.responses.calls) == 2
    second_call_input = fake_ai.responses.calls[1]["input"]
    tool_outputs = [
        item for item in second_call_input
        if isinstance(item, dict) and item.get("type") == "function_call_output" and item.get("call_id") == "call-dnc-1"
    ]
    assert len(tool_outputs) == 1
    parsed_output = json.loads(tool_outputs[0]["output"])
    assert parsed_output["status"] == "dry_run"

    with testing_session() as db:
        assert db.query(BulkSmsOptOut).count() == 0
        assert (
            db.query(ThreadEvent)
            .filter(ThreadEvent.thread_id == "t-dnc-sim", ThreadEvent.type == "bulk-sms-opted-out")
            .count()
            == 0
        )
