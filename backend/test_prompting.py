import os
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

os.environ["DATABASE_URL"] = "sqlite:///:memory:"

from main import (  # noqa: E402
    AVAILABILITY_REPLY_POLICY,
    SMSExampleIndex,
    get_live_services_context,
    build_anti_banter_guardrail_block,
    build_model_input,
    build_model_instructions,
    build_read_only_calendar_context,
    build_sms_prompt_bundle,
    compute_unbooked_reply_turn_count,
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


def test_system_prompt_includes_5_turn_anti_banter_wind_up_guardrail():
    prompt = (Path(__file__).with_name("prompts") / "system_prompt.txt").read_text(encoding="utf-8")

    assert "Anti-banter / 5-turn wind-up guardrail:" in prompt
    assert "by your 5th reply" in prompt
    assert "wind up the conversation on the next message" in prompt
    assert "Never refuse a client who actually gives concrete booking details" in prompt
    assert "—" not in prompt
    assert "–" not in prompt


def test_anti_banter_guardrail_triggers_at_5_unbooked_replies_and_not_at_4():
    now = datetime(2026, 8, 10, 14, 0, 0)
    # Interleave 4 outbound replies (mix of system and agent)
    four_turns = []
    for i in range(4):
        four_turns.append(StoredMessage("customer", f"Hey {i}", at=now - timedelta(minutes=30 - i * 4)))
        four_turns.append(
            StoredMessage(
                "system" if i % 2 == 0 else "agent",
                f"Haha cheeky {i}",
                at=now - timedelta(minutes=29 - i * 4),
            )
        )
    four_turns.append(StoredMessage("customer", "Still just chatting", at=now))

    assert compute_unbooked_reply_turn_count(four_turns) == 4
    assert build_anti_banter_guardrail_block(four_turns) == ""

    five_turns = list(four_turns) + [
        StoredMessage("system", "What time were you thinking?", at=now + timedelta(minutes=1)),
        StoredMessage("customer", "Dunno just bored", at=now + timedelta(minutes=2)),
    ]
    assert compute_unbooked_reply_turn_count(five_turns) == 5
    directive = build_anti_banter_guardrail_block(five_turns)
    assert "5 replies" in directive
    assert "wind up the conversation on THIS reply" in directive
    assert "concrete booking details" in directive
    assert "proceed with booking normally" in directive


def test_anti_banter_guardrail_does_not_trigger_for_pending_or_upcoming_bookings():
    now = datetime(2026, 8, 10, 14, 0, 0)
    six_turns = []
    for i in range(6):
        six_turns.append(StoredMessage("customer", f"Msg {i}", at=now - timedelta(minutes=40 - i * 5)))
        six_turns.append(StoredMessage("system", f"Reply {i}", at=now - timedelta(minutes=39 - i * 5)))
    six_turns.append(StoredMessage("customer", "Quick question", at=now))

    assert compute_unbooked_reply_turn_count(six_turns) == 6
    assert compute_unbooked_reply_turn_count(six_turns, has_pending_booking=True) == 0
    assert compute_unbooked_reply_turn_count(six_turns, has_upcoming_booking=True) == 0
    assert build_anti_banter_guardrail_block(six_turns, has_pending_booking=True) == ""
    assert build_anti_banter_guardrail_block(six_turns, has_upcoming_booking=True) == ""


def test_anti_banter_guardrail_ignores_replies_outside_24h_window_and_before_confirmation():
    now = datetime(2026, 8, 10, 14, 0, 0)

    # 5 replies older than 24 hours + 1 fresh reply should count as 1, not 6
    stale_and_fresh = []
    for i in range(5):
        stale_and_fresh.append(StoredMessage("customer", f"Old {i}", at=now - timedelta(hours=30, minutes=-i)))
        stale_and_fresh.append(StoredMessage("system", f"Old reply {i}", at=now - timedelta(hours=29, minutes=-i)))
    stale_and_fresh.append(StoredMessage("customer", "Hey back again", at=now - timedelta(minutes=5)))
    stale_and_fresh.append(StoredMessage("system", "Hey! What were you after?", at=now - timedelta(minutes=4)))
    stale_and_fresh.append(StoredMessage("customer", "Just checking in", at=now))

    assert compute_unbooked_reply_turn_count(stale_and_fresh) == 1
    assert build_anti_banter_guardrail_block(stale_and_fresh) == ""

    # 4 replies + booking confirmation + 2 fresh replies should count as 2
    after_confirmation = []
    for i in range(4):
        after_confirmation.append(StoredMessage("customer", f"Q {i}", at=now - timedelta(hours=3, minutes=-i * 5)))
        after_confirmation.append(StoredMessage("system", f"A {i}", at=now - timedelta(hours=3, minutes=-i * 5 - 1)))
    after_confirmation.append(
        StoredMessage("system", "All good, you're all booked in for 4pm!", at=now - timedelta(hours=2))
    )
    after_confirmation.append(StoredMessage("customer", "Actually can we chat about next week?", at=now - timedelta(minutes=15)))
    after_confirmation.append(StoredMessage("system", "Sure, what day suits?", at=now - timedelta(minutes=10)))
    after_confirmation.append(StoredMessage("customer", "Maybe Tuesday", at=now - timedelta(minutes=5)))
    after_confirmation.append(StoredMessage("system", "Let me know what time works", at=now - timedelta(minutes=2)))
    after_confirmation.append(StoredMessage("customer", "Cool", at=now))

    assert compute_unbooked_reply_turn_count(after_confirmation) == 2
    assert build_anti_banter_guardrail_block(after_confirmation) == ""


def test_build_sms_prompt_bundle_injects_anti_banter_directive_on_turn_5_plus():
    now = datetime(2026, 8, 10, 14, 0, 0, tzinfo=timezone.utc)

    def _make_history(reply_count: int):
        msgs = []
        for i in range(reply_count):
            msgs.append(StoredMessage("customer", f"Banter {i}", at=now - timedelta(minutes=50 - i * 5)))
            msgs.append(StoredMessage("system", f"Reply {i}", at=now - timedelta(minutes=49 - i * 5)))
        msgs.append(StoredMessage("customer", "Haha yeah just chilling", at=now))
        return msgs

    instructions_4, _, _, _ = build_sms_prompt_bundle(
        "Haha yeah just chilling",
        account_key="primary",
        now_local=now,
        booking_or_availability=False,
        retrieved_context="",
        history_messages=_make_history(4),
    )
    assert "[Anti-Banter Wind-Up Guardrail" not in instructions_4

    instructions_5, _, _, _ = build_sms_prompt_bundle(
        "Haha yeah just chilling",
        account_key="primary",
        now_local=now,
        booking_or_availability=False,
        retrieved_context="",
        history_messages=_make_history(5),
    )
    assert "[Anti-Banter Wind-Up Guardrail - 5 replies sent without a booking]" in instructions_5
    assert "wind up the conversation on THIS reply" in instructions_5

    instructions_booked, _, _, _ = build_sms_prompt_bundle(
        "Haha yeah just chilling",
        account_key="primary",
        now_local=now,
        booking_or_availability=False,
        retrieved_context="",
        history_messages=_make_history(6),
        has_upcoming_booking=True,
    )
    assert "[Anti-Banter Wind-Up Guardrail" not in instructions_booked

    instructions_pending, _, _, _ = build_sms_prompt_bundle(
        "Haha yeah just chilling",
        account_key="primary",
        now_local=now,
        booking_or_availability=False,
        retrieved_context="",
        history_messages=_make_history(6),
        has_pending_booking=True,
    )
    assert "[Anti-Banter Wind-Up Guardrail" not in instructions_pending
