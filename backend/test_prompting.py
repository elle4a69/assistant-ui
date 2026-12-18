import os
import json
import main as main_module
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

os.environ["DATABASE_URL"] = "sqlite:///:memory:"

from main import (  # noqa: E402
    AVAILABILITY_REPLY_POLICY,
    SMSExampleIndex,
    get_live_services_context,
    build_model_input,
    build_model_instructions,
    build_read_only_calendar_context,
    build_sms_prompt_bundle,
    get_style_examples,
    should_process_sms_synchronously,
    sanitize_outgoing_urls,
    build_broad_availability_guidance,
    current_business_time,
    run_sms_reply_logic,
    suppress_recently_sent_links,
    suppress_unrequested_payment_details,
)


@dataclass
class StoredMessage:
    role: str
    text: str
    at: Optional[datetime] = None


def test_current_message_is_enriched_without_being_duplicated():
    history = [
        StoredMessage("customer", "Hey, how are you?"),
        StoredMessage("system", "Good, you?"),
        StoredMessage("customer", "When are you free?"),
    ]

    result = build_model_input(
        history,
        current_history_text="When are you free?",
        enriched_current_prompt="MESSAGE plus private calendar context",
    )

    assert result == [
        {"role": "user", "content": "Hey, how are you?"},
        {"role": "assistant", "content": "Good, you?"},
        {"role": "user", "content": "MESSAGE plus private calendar context"},
    ]


def test_missing_current_message_is_appended_as_enriched_prompt():
    result = build_model_input(
        [StoredMessage("customer", "Earlier message")],
        current_history_text="Latest message",
        enriched_current_prompt="Latest message with context",
    )

    assert result[-1] == {
        "role": "user",
        "content": "Latest message with context",
    }


def test_unapproved_drafts_are_marked_non_authoritative_in_model_history():
    result = build_model_input(
        [StoredMessage("draft", "Only 30 minutes is available at 1:30pm.")],
        current_history_text="Why?",
        enriched_current_prompt="Why?",
    )

    assert result[0]["role"] == "assistant"
    assert result[0]["content"].startswith("[UNAPPROVED DRAFT, NOT AUTHORITATIVE.")


def test_legacy_style_examples_are_disabled_by_default():
    assert get_style_examples("hello") == []
    instructions = build_model_instructions("Be natural.", [])
    assert instructions.startswith("Be natural.")
    assert AVAILABILITY_REPLY_POLICY in instructions


def test_model_instructions_use_live_minimum_booking_notice(monkeypatch):
    monkeypatch.setattr(main_module, "get_min_booking_notice_minutes", lambda: 15)

    instructions = build_model_instructions("Be natural.", [])

    assert "minimum booking advance notice is currently 15 minutes, from Settings" in instructions


def test_model_instructions_require_direct_context_answers_and_in_chat_booking():
    instructions = build_model_instructions("Be natural.", [])

    assert "Do not ask the customer what a term means" in instructions
    assert "Complete bookings in this conversation" in instructions
    assert "never a substitute for answering the question in chat" in instructions
    assert "Answer the customer's actual question first" in instructions
    assert "A greeting, flirt, tease, or vague opener" in instructions


def test_broad_afternoon_availability_asks_for_preferred_time(monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    hobart = ZoneInfo("Australia/Hobart")
    guidance = build_broad_availability_guidance(
        "Are you free this afternoon?",
        datetime(2026, 8, 3, 10, 0, tzinfo=hobart),
        [],
        {"Monday": {"day": "Monday", "enabled": True, "open": "12:00", "close": "17:00"}},
    )

    assert "has availability" in guidance
    assert "ask what time suits" in guidance
    assert "Do not list sample times" in guidance


def test_broad_evening_does_not_claim_availability_when_fully_busy():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    hobart = ZoneInfo("Australia/Hobart")
    guidance = build_broad_availability_guidance(
        "Got time this evening?",
        datetime(2026, 8, 3, 12, 0, tzinfo=hobart),
        [{
            "start": datetime(2026, 8, 3, 17, 0, tzinfo=hobart),
            "end": datetime(2026, 8, 4, 0, 0, tzinfo=hobart),
        }],
        {"Monday": {"day": "Monday", "enabled": True, "open": "00:00", "close": "23:59"}},
    )

    assert "has no valid" in guidance
    assert "Do not claim availability" in guidance


def test_live_reply_calendar_uses_current_clock_not_old_message_timestamp():
    import inspect

    source = inspect.getsource(run_sms_reply_logic)

    assert "now_local = current_business_time()" in source
    assert "suite = get_booking_tool_suite()" in source
    assert "suite.execute" in source
    assert "No generic appointment times are supplied here" in source
    assert "dt = now_local + timedelta(hours=1)" not in source
    assert "received_at_aware + timedelta(hours=1)" not in source
    assert current_business_time().tzinfo is not None


def test_style_index_does_not_use_an_unrelated_fallback(tmp_path):
    corpus = tmp_path / "examples.jsonl"
    corpus.write_text(
        '{"id": "t1", "intent": "booking_request", "review_status": "approved", "messages":[{"role":"user","content":"Want a visit?"},'
        '{"role":"assistant","content":"What did you have in mind?"}]}\n',
        encoding="utf-8",
    )

    index = SMSExampleIndex(corpus)

    assert index.search("quantum carburettor") == []


def test_live_service_settings_are_read_without_restart(tmp_path, monkeypatch):
    monkeypatch.setattr("main.DATA_DIR", str(tmp_path))
    services_path = tmp_path / "line_1_services.json"
    service = {
        "id": "one",
        "name": "Example service",
        "description": "Current description",
        "price": 200,
        "duration": 30,
        "showDuration": True,
    }
    services_path.write_text(json.dumps([service]), encoding="utf-8")

    assert "Price: $200" in get_live_services_context()

    service["price"] = 250
    services_path.write_text(json.dumps([service]), encoding="utf-8")

    assert "Price: $250" in get_live_services_context()


def test_application_startup_does_not_drop_the_database():
    source = Path(__file__).with_name("main.py").read_text(encoding="utf-8")
    startup_section = source.split("# RAG Knowledge Base Loader", maxsplit=1)[0]

    assert "Base.metadata.drop_all(bind=engine)" not in startup_section


def test_training_mode_skips_the_production_typing_delay(monkeypatch):
    monkeypatch.setattr("main.TRAINING_MODE_ENABLED", True)

    assert should_process_sms_synchronously(is_testing=False) is True

    monkeypatch.setattr("main.TRAINING_MODE_ENABLED", False)
    assert should_process_sms_synchronously(is_testing=True) is True
    assert should_process_sms_synchronously(is_testing=False, is_simulation=True) is True
    assert should_process_sms_synchronously(is_testing=False, is_simulation=False) is False


def test_bootcamp_calendar_context_is_current_read_only_and_uses_busy_periods(monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    hobart = ZoneInfo("Australia/Hobart")
    now = datetime(2026, 8, 3, 20, 0, tzinfo=hobart)
    monkeypatch.setattr(
        "main.load_working_hours",
        lambda: [{"day": "Thursday", "enabled": True, "open": "00:00", "close": "23:59"}],
    )
    monkeypatch.setattr(
        "main.calendar_service.get_busy_slots",
        lambda start, end: [{
            "start": datetime(2026, 8, 6, 10, 30, tzinfo=hobart),
            "end": datetime(2026, 8, 6, 11, 30, tzinfo=hobart),
        }],
    )

    context = build_read_only_calendar_context(now)

    assert "Monday 03 August 2026, 08:00 PM AEST" in context
    assert "Thursday 00:00-23:59" in context
    assert "Thursday 06 August 2026, 10:30 AM to 11:30 AM" in context
    assert "cannot create, change, cancel, or confirm a booking" in context


def test_outgoing_url_punctuation_is_removed_without_changing_the_url():
    assert sanitize_outgoing_urls(
        "Book here https://tori.passistant.biz/."
    ) == "Book here tori.passistant.biz"
    assert sanitize_outgoing_urls(
        "Try https://tori.passistant.biz/, then message me."
    ) == "Try tori.passistant.biz then message me."


def test_outgoing_sms_never_contains_em_or_en_dashes():
    cleaned = sanitize_outgoing_urls("I am free — what time suits? 4–6 pm works.")

    assert cleaned == "I am free, what time suits? 4-6 pm works."
    assert "—" not in cleaned
    assert "–" not in cleaned


def test_repeated_page_link_is_removed_unless_customer_requests_it_again():
    history = [
        StoredMessage("customer", "What services do you offer?"),
        StoredMessage("system", "Have a look at https://example.com/services"),
    ]

    suppressed = suppress_recently_sent_links(
        "Yep, I can help. Have a look at https://example.com/services",
        history,
        "Are you real?",
    )
    retained = suppress_recently_sent_links(
        "Here it is: https://example.com/services",
        history,
        "Can you send me the link again please?",
    )

    assert "https://example.com/services" not in suppressed
    assert "Yep, I can help." in suppressed
    assert retained == "Here it is: https://example.com/services"


def test_url_sent_over_24_hours_ago_is_not_stripped():
    now = datetime(2026, 8, 10, 12, 0, 0)
    history = [
        StoredMessage("customer", "What services do you offer?", at=now - timedelta(hours=30)),
        StoredMessage("system", "Have a look at tori.passistant.biz", at=now - timedelta(hours=25)),
    ]

    reply = "Yep, I can help. Have a look at tori.passistant.biz"
    result = suppress_recently_sent_links(
        reply,
        history,
        "Are you free today?",
        reference_time=now,
    )

    assert result == reply


def test_url_introduced_with_dangling_colon_is_not_stripped():
    now = datetime(2026, 8, 10, 12, 0, 0)
    history = [
        StoredMessage("system", "Check out tori.passistant.biz", at=now - timedelta(hours=2)),
    ]

    reply = "Here's the link to my bio page: tori.passistant.biz"
    result = suppress_recently_sent_links(
        reply,
        history,
        "Tell me more",
        reference_time=now,
    )

    assert result == reply


def test_identity_check_and_bio_request_do_not_strip_url():
    now = datetime(2026, 8, 10, 12, 0, 0)
    history = [
        StoredMessage("system", "Check out tori.passistant.biz", at=now - timedelta(hours=1)),
    ]

    reply = "It's Tori, have a look at tori.passistant.biz"
    assert suppress_recently_sent_links(
        reply,
        history,
        "Who is this?",
        reference_time=now,
    ) == reply
    assert suppress_recently_sent_links(
        reply,
        history,
        "do you have a bio?",
        reference_time=now,
    ) == reply


def test_recent_repeated_url_within_24_hours_is_still_stripped():
    now = datetime(2026, 8, 10, 12, 0, 0)
    history = [
        StoredMessage("agent", "Check out tori.passistant.biz", at=now - timedelta(hours=6)),
    ]

    result = suppress_recently_sent_links(
        "Yep, I can help. Have a look at tori.passistant.biz",
        history,
        "Are you free tonight?",
        reference_time=now,
    )

    assert "tori.passistant.biz" not in result
    assert "Yep, I can help." in result


def test_price_reply_does_not_volunteer_payment_terms():
    reply = "It's $200, cash on arrival and no deposit. What day and time were you after?"

    assert suppress_unrequested_payment_details(reply, "What do you want in return?") == (
        "It's $200. What day and time were you after?"
    )
    assert suppress_unrequested_payment_details(reply, "Is it cash on arrival and do I need a deposit?") == reply


def test_simulator_skips_delay_when_preapproval_is_off(monkeypatch):
    monkeypatch.setattr("main.TRAINING_MODE_ENABLED", False)

    assert should_process_sms_synchronously(
        is_testing=False,
        is_simulation=True,
    ) is True


def test_per_thread_flag_cannot_silently_override_global_ai():
    source = Path(__file__).with_name("main.py").read_text(encoding="utf-8")

    assert "thread.auto_reply_enabled and AUTO_REPLY_GLOBAL_ENABLED" not in source
    assert "not thread.auto_reply_enabled or not AUTO_REPLY_GLOBAL_ENABLED" not in source
    assert 'thread.state != "taken-over" and AUTO_REPLY_GLOBAL_ENABLED' not in source
    assert 'thread.state == "taken-over" or not AUTO_REPLY_GLOBAL_ENABLED' not in source


def test_system_prompt_bio_page_url_timing_rule():
    prompt = (Path(__file__).with_name("prompts") / "system_prompt.txt").read_text(encoding="utf-8")

    assert "{line_information_url}" in prompt
    assert 'as "my bio page"' in prompt
    assert "http://" not in prompt
    assert "https://" not in prompt
    assert "passistant.biz" not in prompt

    assert "1st reply: Share {line_information_url} immediately on your 1st reply" in prompt
    assert "asks for photos or pics" in prompt
    assert "asks who you are" in prompt
    assert "profile, bio, info, link, rates, or details" in prompt

    assert "2nd reply (default): Otherwise, proactively share {line_information_url} on your 2nd reply" in prompt
    assert "Do not forget or wait longer." in prompt

    assert "3rd reply (exception only): Only wait until your 3rd reply" in prompt
    assert "awkward or inappropriate" in prompt
    assert "never delay it past your 3rd reply" in prompt

    assert "Once {line_information_url} has already been shared in the thread, do not repeat it unless the customer asks again." in prompt


def test_sms_prompt_and_bundle_do_not_inject_anti_banter_guardrail():
    prompt = (Path(__file__).with_name("prompts") / "system_prompt.txt").read_text(encoding="utf-8")
    assert "Anti-banter" not in prompt
    assert "5-turn" not in prompt
    assert "—" not in prompt
    assert "–" not in prompt

    now = datetime(2026, 8, 10, 14, 0, 0, tzinfo=timezone.utc)
    history = []
    for i in range(8):
        history.append(StoredMessage("customer", f"Banter {i}", at=now - timedelta(minutes=50 - i * 5)))
        history.append(StoredMessage("system", f"Reply {i}", at=now - timedelta(minutes=49 - i * 5)))
    history.append(StoredMessage("customer", "Haha yeah just chilling", at=now))

    instructions, _, _, _ = build_sms_prompt_bundle(
        "Haha yeah just chilling",
        account_key="primary",
        now_local=now,
        booking_or_availability=False,
        retrieved_context="",
        history_messages=history,
    )
    assert "[Anti-Banter" not in instructions
    assert "5-turn" not in instructions
