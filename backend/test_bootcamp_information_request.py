import json
from types import SimpleNamespace

import pytest

import main
from bootcamp import BootcampStore, DEFAULT_STYLE_PROFILE
from main import BootcampInformationRequestInput, respond_to_bootcamp_information_request


def test_bootcamp_information_request_saves_lesson_and_retries(monkeypatch, tmp_path):
    store = BootcampStore(tmp_path / "bootcamp-information.db")
    run_id = store.create_run(["cranky-carl"], 4, DEFAULT_STYLE_PROFILE)
    conversation_id = store.create_conversation(run_id, "cranky-carl", "Cranky Carl")
    customer_message_id = store.add_message(
        conversation_id,
        "persona",
        "Do you offer a couples service?",
    )
    store.update_conversation(
        conversation_id,
        status="handoff",
        current_turn=1,
        needs_handoff=True,
        handoff_reason="The couples policy is not recorded",
    )

    monkeypatch.setattr(main, "BOOTCAMP_STORE", store)
    monkeypatch.setattr(main, "generate_bootcamp_information_resolution", lambda *_args: {
        "customer_reply": "Yes, couples are welcome. What day were you thinking?",
        "knowledge_summary": "Couples are accepted for the couples service.",
    })
    saved = []
    monkeypatch.setattr(main, "save_learned_information", lambda *args: saved.append(args) or "learned_information.jsonl")

    result = respond_to_bootcamp_information_request(
        conversation_id,
        BootcampInformationRequestInput(
            information="Yes, couples are welcome for the couples service."
        ),
    )

    conversation = store.get_conversation(conversation_id)
    assert conversation is not None
    assert result["status"] == "success"
    assert conversation["needsHandoff"] is False
    assert conversation["handoffReason"] is None
    assert conversation["status"] == "completed"
    assert conversation["messages"][-1]["role"] == "tori"
    assert conversation["messages"][-1]["text"] == "Yes, couples are welcome. What day were you thinking?"
    assert conversation["messages"][-1]["meta"]["source"] == "information-request"
    assert saved[0][0] == f"bootcamp-{conversation_id}-{customer_message_id}"
    assert saved[0][1] == "Do you offer a couples service?"


def test_bootcamp_information_request_cannot_be_submitted_twice(monkeypatch, tmp_path):
    store = BootcampStore(tmp_path / "bootcamp-resolved.db")
    run_id = store.create_run(["cranky-carl"], 2, DEFAULT_STYLE_PROFILE)
    conversation_id = store.create_conversation(run_id, "cranky-carl", "Cranky Carl")
    store.add_message(conversation_id, "persona", "Question")
    store.update_conversation(conversation_id, status="completed")
    monkeypatch.setattr(main, "BOOTCAMP_STORE", store)

    try:
        respond_to_bootcamp_information_request(
            conversation_id,
            BootcampInformationRequestInput(information="Answer"),
        )
    except main.HTTPException as exc:
        assert exc.status_code == 409
    else:
        raise AssertionError("Expected a resolved request to be rejected")


def test_generate_bootcamp_information_resolution_parses_json_response(monkeypatch):
    captured = {}

    def fake_create(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            output_text=(
                '```json\n'
                '{"customer_reply": "Yes, couples are welcome.", '
                '"knowledge_summary": "Couples are welcome for the couples service."}\n'
                '```'
            )
        )

    fake_client = SimpleNamespace(responses=SimpleNamespace(create=fake_create))
    monkeypatch.setattr(main.bootcamp_service, "openai_client", fake_client)

    result = main.bootcamp_service.generate_bootcamp_information_resolution(
        history=[{"role": "persona", "text": "Do you offer a couples service?"}],
        style_profile=DEFAULT_STYLE_PROFILE,
        supplied_information="Yes, couples are welcome.",
    )

    assert result == {
        "customer_reply": "Yes, couples are welcome.",
        "knowledge_summary": "Couples are welcome for the couples service.",
    }
    assert captured["store"] is False
    assert "Do you offer a couples service?" in captured["input"][-1]["content"]


def test_generate_bootcamp_tori_reply_uses_shared_sms_prompt_bundle(monkeypatch, tmp_path):
    (tmp_path / "system_prompt.txt").write_text(
        "You are {business_name}. Link: {line_information_url}. Time: {current_time}.",
        encoding="utf-8",
    )
    (tmp_path / "user_prompt.txt").write_text(
        "Customer: {message}\nContext:\n{knowledge}\nCalendar:\n{slots}",
        encoding="utf-8",
    )
    (tmp_path / "line_1_services.json").write_text(
        json.dumps([
            {
                "id": "gfe-60",
                "name": "1 hr Girlfriend Experience (GFE)",
                "price": 550,
                "duration": 60,
                "showDuration": True,
                "description": "Warm, unrushed company.",
            },
            {
                "id": "special-pkg",
                "name": "Special Package",
                "price": 400,
                "duration": 45,
                "showDuration": False,
                "description": "Custom experience.",
            },
        ]),
        encoding="utf-8",
    )

    monkeypatch.setattr(main, "PROMPTS_DIR", str(tmp_path))
    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(
        main,
        "effective_line_user_prompt",
        lambda account_key, tmpl: f"[LINE-PROMPT:{account_key}]\n{tmpl}",
    )
    monkeypatch.setattr(
        main,
        "get_line_business_variable_values",
        lambda _account_key: {
            "business_name": "Tori",
            "line_information_url": "https://example.com/tori",
            "website_url": "https://example.com/site",
        },
    )
    monkeypatch.setattr(
        main.bootcamp_service,
        "build_read_only_calendar_context",
        lambda _now: "Read-only calendar snapshot",
    )

    captured = {}

    def fake_create(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            output_text="1hr GFE is $550, cash on arrival and no deposit."
        )

    fake_client = SimpleNamespace(responses=SimpleNamespace(create=fake_create))
    monkeypatch.setattr(main.bootcamp_service, "openai_client", fake_client)

    reply, handoff_reason = main.bootcamp_service.generate_bootcamp_tori_reply(
        history=[{"role": "persona", "text": "How much is 1hr GFE?"}],
        style_profile=DEFAULT_STYLE_PROFILE,
    )

    assert handoff_reason is None
    assert reply == "1hr GFE is $550."
    instructions = captured["instructions"]
    user_content = captured["input"][-1]["content"]
    assert "Provider isolation rule:" in instructions
    assert "Safety rule:" in instructions
    assert "Boot Camp uncertainty rule" not in instructions
    assert "Current SMS line information link: example.com/tori." in instructions
    assert "https://example.com/tori" not in instructions
    assert "[LINE-PROMPT:primary]" in user_content
    assert "[Authority matrix]" in user_content
    assert "[Quick service & rate summary]" in user_content
    assert "- 1 hr Girlfriend Experience (GFE) (60 mins): $550" in user_content
    assert "- Special Package: $400" in user_content
    assert "Special Package (45 mins)" not in user_content


@pytest.mark.parametrize(
    "uncertain_or_casual_reply",
    [
        "Wantirna. I don't have the 1hr GFE rate here though.",
        "Wantirna. I don't have the 30 or 60 min rates handy, sorry.",
        "Sorry, that rate is not listed.",
        "I don't know the rate for 90 mins.",
        "I can't quote for that without checking.",
        "Let me check and get back to you.",
    ],
)
def test_generate_bootcamp_tori_reply_passes_uncertain_replies_through_without_refusal_handoff(
    monkeypatch,
    uncertain_or_casual_reply,
):
    assert main.BOOTCAMP_REFUSAL_RE.search(uncertain_or_casual_reply) is not None
    fake_client = SimpleNamespace(
        responses=SimpleNamespace(
            create=lambda **_kwargs: SimpleNamespace(output_text=uncertain_or_casual_reply)
        )
    )
    monkeypatch.setattr(main.bootcamp_service, "openai_client", fake_client)
    monkeypatch.setattr(
        main.bootcamp_service,
        "build_read_only_calendar_context",
        lambda _now: "Read-only calendar snapshot",
    )

    reply, handoff_reason = main.bootcamp_service.generate_bootcamp_tori_reply(
        history=[{"role": "persona", "text": "Where are you and how much for 1hr GFE?"}],
        style_profile=DEFAULT_STYLE_PROFILE,
    )

    assert handoff_reason is None
    assert reply == uncertain_or_casual_reply


def test_generate_bootcamp_tori_reply_explicit_handoff_marker_returns_reason_directly(monkeypatch):
    fake_client = SimpleNamespace(
        responses=SimpleNamespace(
            create=lambda **_kwargs: SimpleNamespace(
                output_text="[[HANDOFF: Missing 90 min rate]]"
            )
        )
    )
    monkeypatch.setattr(main.bootcamp_service, "openai_client", fake_client)
    monkeypatch.setattr(
        main.bootcamp_service,
        "build_read_only_calendar_context",
        lambda _now: "Read-only calendar snapshot",
    )

    reply, handoff_reason = main.bootcamp_service.generate_bootcamp_tori_reply(
        history=[{"role": "persona", "text": "How much for 90 mins?"}],
        style_profile=DEFAULT_STYLE_PROFILE,
    )

    assert reply == ""
    assert handoff_reason == "Missing 90 min rate"


@pytest.mark.parametrize(
    "normal_reply",
    [
        "I don't have EFTPOS here, cash only.",
        "I don't have availability here tonight, sorry.",
        "You don't have to pay a deposit here.",
        "Let me know if you don't know the details yet.",
    ],
)
def test_generate_bootcamp_tori_reply_normal_replies_do_not_trigger_refusal_handoff(
    monkeypatch,
    normal_reply,
):
    assert main.BOOTCAMP_REFUSAL_RE.search(normal_reply) is None
    fake_client = SimpleNamespace(
        responses=SimpleNamespace(
            create=lambda **_kwargs: SimpleNamespace(output_text=normal_reply)
        )
    )
    monkeypatch.setattr(main.bootcamp_service, "openai_client", fake_client)
    monkeypatch.setattr(
        main.bootcamp_service,
        "build_read_only_calendar_context",
        lambda _now: "Read-only calendar snapshot",
    )

    reply, handoff_reason = main.bootcamp_service.generate_bootcamp_tori_reply(
        history=[{"role": "persona", "text": "Do you take card or cash and are you free tonight?"}],
        style_profile=DEFAULT_STYLE_PROFILE,
    )

    assert handoff_reason is None
    assert reply == normal_reply
