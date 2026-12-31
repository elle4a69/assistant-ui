from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import main
from services import business_assistant_service as business


def test_business_assistant_hard_excludes_coding_and_deployment_tools():
    names = business.BUSINESS_ASSISTANT_TOOL_NAMES
    assert "start_coding_task" not in names
    assert "read_code_file" not in names
    assert "inspect_code_changes" not in names
    assert "propose_code_deployment" not in names
    assert "execute_code_deployment" not in names
    assert "propose_runtime_change" not in names
    assert "execute_runtime_change" not in names
    assert "draft_business_rule" in names
    assert "confirm_business_rule" in names
    assert "list_curator_questions" in names
    assert "create_maintenance_handoff" in names
    assert "clear_thread_review_tags" in names
    assert "remember_operational_learning" in names


def test_business_assistant_instructions_define_user_level_boundary():
    text = business.business_assistant_instructions("{}", "[]", "")
    assert "absolutely no coding" in text
    assert "onboarding" in text
    assert "ask one clear question at a time" in text
    assert "explicit confirmation" in text
    assert "create_maintenance_handoff" in text
    assert "remove the Needs Review tag" in text


def test_business_assistant_rejects_hidden_engineering_tool(monkeypatch):
    db = SimpleNamespace()
    result = business.execute_business_assistant_tool(
        db,
        "start_coding_task",
        {"title": "x"},
        "do it",
    )
    assert result["status"] == "rejected"
    assert "maintenance/engineering" in result["reason"]


def test_confirmation_requires_affirmative_quote(monkeypatch):
    monkeypatch.setattr(business, "list_learned_information", lambda: [{
        "id": "manual-1",
        "source_type": "manual_guidance",
    }])
    called = []
    monkeypatch.setattr(
        business,
        "approve_learned_information_entry",
        lambda entry_id: called.append(entry_id) or {
            "retrieval_enabled": True,
            "scope": "primary",
            "review_status": "approved",
        },
    )
    rejected = business.execute_business_assistant_tool(
        SimpleNamespace(),
        "confirm_business_rule",
        {"entry_id": "manual-1", "confirmation_quote": "maybe"},
        "",
    )
    assert rejected["status"] == "rejected"
    assert called == []

    confirmed = business.execute_business_assistant_tool(
        SimpleNamespace(),
        "confirm_business_rule",
        {"entry_id": "manual-1", "confirmation_quote": "yes"},
        "",
    )
    assert confirmed["status"] == "confirmed"
    assert confirmed["active_for_replies"] is True
    assert called == ["manual-1"]


def test_private_internal_record_does_not_become_owner_question():
    record = {
        "id": "private-1",
        "type": "manual_guidance",
        "source_type": "manual_guidance",
        "canonical_key": "internal-note",
        "scope": "internal",
        "sms_account_key": "internal",
        "topic": "Internal note",
        "text": "Internal operational note.",
        "created_at": "2030-01-01T00:00:00Z",
        "updated_at": "2030-01-01T00:00:00Z",
        "status": "quarantined",
        "revision": 1,
        "review_status": "pending",
        "retrieval_enabled": False,
        "category": "internal_or_uncertain",
    }
    findings = main.inspect_knowledge_integrity([record])
    assert not any(item["finding_type"] == "owner_answer_required" for item in findings)


def test_technical_handoff_becomes_ticket_and_queues_safe_coding_work(monkeypatch):
    engine = create_engine("sqlite:///:memory:")
    main.Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine)()
    calls = []
    monkeypatch.setattr(business, "_operations_start_coding_task", lambda *args, **kwargs: (
        calls.append((args, kwargs)) or {"status": "started", "task_id": "coding-task-1"}
    ))

    result = business.execute_business_assistant_tool(
        db,
        "create_maintenance_handoff",
        {
            "title": "Booking screen does not save",
            "category": "bug",
            "observed_behavior": "The save control returns to the form without confirming the booking.",
            "affected_area": "Booking form",
            "user_impact": "Customers cannot complete a booking.",
            "evidence": "Reproduced in the customer simulator.",
            "desired_outcome": "A valid booking is saved and a confirmation is shown.",
        },
        "The booking form is broken.",
    )

    assert result["status"] == "ticket_created"
    assert result["ticket_status"] == "engineering_in_progress"
    ticket = db.get(main.SupportTicket, result["ticket_id"])
    assert ticket.coding_task_id == "coding-task-1"
    assert ticket.category == "bug"
    assert ticket.observed_behavior == "The save control returns to the form without confirming the booking."
    assert ticket.affected_area == "Booking form"
    assert ticket.user_impact == "Customers cannot complete a booking."
    assert ticket.evidence == "Reproduced in the customer simulator."
    assert ticket.desired_outcome == "A valid booking is saved and a confirmation is shown."
    assert calls[0][1]["support_ticket_id"] == ticket.id
    assert calls[0][1]["auto_propose_deployment"] is True
    db.close()


def test_business_assistant_remember_operational_learning_persists_and_rejects_private_data():
    engine = create_engine("sqlite:///:memory:")
    main.Base.metadata.create_all(bind=engine)
    db = sessionmaker(bind=engine)()

    try:
        result = business.execute_business_assistant_tool(
            db,
            "remember_operational_learning",
            {
                "category": "preference",
                "title": "Preferred summary style",
                "content": "Keep owner operational summaries concise with bullet points first.",
                "evidence": "Owner requested concise bulleted summaries during onboarding.",
            },
            "",
        )
        assert result["status"] == "remembered"
        row = db.get(main.OperationsMemory, result["memory_id"])
        assert row is not None
        assert row.active is True
        assert row.category == "preference"
        assert row.title == "Preferred summary style"

        rejected_pii = business.execute_business_assistant_tool(
            db,
            "remember_operational_learning",
            {
                "category": "preference",
                "title": "Customer email",
                "content": "Reach out to customer@example.com for follow-up.",
                "evidence": "Owner mentioned email.",
            },
            "",
        )
        assert rejected_pii["status"] == "rejected"

        rejected_secret = business.execute_business_assistant_tool(
            db,
            "remember_operational_learning",
            {
                "category": "decision",
                "title": "Service credential",
                "content": "Use api_key: supersecretvalue123 when checking status.",
                "evidence": "Owner pasted key.",
            },
            "",
        )
        assert rejected_secret["status"] == "rejected"
        assert db.query(main.OperationsMemory).count() == 1
    finally:
        db.close()


def test_business_assistant_instructions_voice_mode_toggle():
    default_text = business.business_assistant_instructions("{}", "[]", "", voice_mode=False)
    assert "VOICE MODE BREVITY" not in default_text
    assert "under 30 words" not in default_text

    voice_text = business.business_assistant_instructions("{}", "[]", "", voice_mode=True)
    assert "VOICE MODE BREVITY" in voice_text
    assert "1-2 short sentences (aim for under 30 words)" in voice_text
    assert "stop speaking immediately" in voice_text
    assert voice_text.index("VOICE MODE BREVITY") < voice_text.index("Current bounded system snapshot:")


def test_realtime_session_uses_voice_mode_and_450_max_output_tokens(monkeypatch):
    import asyncio
    from urllib import request as url_request
    from routes import operations as ops_routes
    from services import operations_service

    captured_voice_flags = []
    captured_instructions = []

    def fake_instructions(snapshot, memory="[]", conversation="", voice_mode=False):
        captured_voice_flags.append(voice_mode)
        return business.business_assistant_instructions(
            snapshot,
            memory,
            conversation,
            voice_mode=voice_mode,
        )

    def fake_create_realtime(sdp, snapshot, memory="[]", conversation="", *, instructions_override=None, tool_schemas_override=None):
        captured_instructions.append(instructions_override)
        return "v=0\r\n"

    monkeypatch.setattr(ops_routes, "ensure_operations_owner_working_style", lambda db: None)
    monkeypatch.setattr(ops_routes, "build_operations_ai_snapshot", lambda db: "{}")
    monkeypatch.setattr(ops_routes, "build_operations_ai_memory_context", lambda db: "[]")
    monkeypatch.setattr(ops_routes, "_build_agent_conversation_context", lambda db, **kwargs: "")
    monkeypatch.setattr(ops_routes, "business_assistant_instructions", fake_instructions)
    monkeypatch.setattr(ops_routes, "create_operations_realtime_session", fake_create_realtime)

    class _FakeRequest:
        headers = {"content-type": "application/sdp"}

        async def body(self):
            return b"v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\n"

    response = asyncio.run(ops_routes.start_operations_realtime_session(_FakeRequest(), SimpleNamespace()))
    assert response.status_code == 200
    assert captured_voice_flags == [True]
    assert "VOICE MODE BREVITY" in captured_instructions[0]

    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    captured_body = []

    class _FakeUpstreamResponse:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self):
            return b"v=0\r\n"

    def fake_urlopen(req, timeout=20):
        captured_body.append(req.data.decode("utf-8"))
        return _FakeUpstreamResponse()

    monkeypatch.setattr(url_request, "urlopen", fake_urlopen)
    sdp_answer = operations_service.create_operations_realtime_session(
        "v=0\r\n",
        "{}",
        "[]",
        "",
        instructions_override=captured_instructions[0],
        tool_schemas_override=business.BUSINESS_ASSISTANT_TOOLS,
    )
    assert sdp_answer == "v=0\r\n"
    raw_body = captured_body[0]
    session_marker = 'name="session"\r\nContent-Type: application/json\r\n\r\n'
    session_json_str = raw_body.split(session_marker, 1)[1].split("\r\n--", 1)[0]
    session_payload = json.loads(session_json_str)
    assert session_payload["max_output_tokens"] == 450
