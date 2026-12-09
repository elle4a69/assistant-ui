import json

from bootcamp import (
    DEFAULT_STYLE_PROFILE,
    BootcampStore,
    BootcampRunner,
    StyleProfileStore,
    clarification_for_handoff,
    load_opening_messages,
    normalize_style_profile,
    render_style_profile,
)


def test_style_profile_is_bounded_and_rendered_as_behavior():
    profile = normalize_style_profile({"flirtiness": 99, "sarcasm": -4})

    assert profile["flirtiness"] == 5
    assert profile["sarcasm"] == 0
    rendered = render_style_profile(profile)
    assert "confidently flirtatious" in rendered
    assert "Do not use sarcasm" in rendered


def test_style_profile_apply_and_undo_are_atomic(tmp_path):
    profiles = StyleProfileStore(tmp_path)
    original = profiles.get_active()
    assert profiles.get_applied() is None
    changed = {**original, "warmth": 1, "wit": 5}

    profiles.apply(changed)
    assert profiles.get_active()["warmth"] == 1
    assert profiles.get_active()["wit"] == 5

    restored = profiles.undo()
    assert restored == original
    assert profiles.get_active() == original
    assert profiles.get_applied() is None


def test_openings_are_loaded_only_from_user_messages(tmp_path):
    source = tmp_path / "dataset.jsonl"
    source.write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "messages": [
                            {"role": "user", "content": "Are you free tonight?"},
                            {"role": "assistant", "content": "Possibly."},
                        ]
                    }
                ),
                json.dumps(
                    {
                        "messages": [
                            {"role": "assistant", "content": "Wrong first role"},
                            {"role": "user", "content": "Ignore this"},
                        ]
                    }
                ),
            ]
        ),
        encoding="utf-8",
    )

    assert load_opening_messages(source) == ["Are you free tonight?"]


def test_customer_answerable_uncertainty_becomes_a_clarifying_question():
    assert clarification_for_handoff(
        "They haven't said which service they mean.",
        "How much is it and how long does it take?",
    ) == "Which service were you interested in?"
    assert clarification_for_handoff(
        "Availability this week is not recorded.",
        "Do you have anything later this week?",
    ) == "What day and roughly what time were you thinking?"
    assert clarification_for_handoff(
        "Availability is not recorded.",
        "Are you free Friday at 8pm?",
    ) is None
    assert clarification_for_handoff(
        "Thursday evening availability is not recorded.",
        "Thursday, around 7 or 8—I just said that.",
    ) is None


def test_handoff_stores_no_customer_facing_reply(tmp_path):
    store = BootcampStore(tmp_path / "silent-handoff.db")
    runner = BootcampRunner(
        store,
        ["What is your cancellation policy?"],
        lambda history, profile: ("", "Cancellation policy is not recorded"),
        lambda persona, history, seed: seed or "Next",
        max_workers=1,
        message_delay_seconds=0,
    )

    run_id = runner.start(["cranky-carl"], 2, DEFAULT_STYLE_PROFILE)
    runner._threads[run_id].join(timeout=2)
    conversation = store.get_run(run_id)["conversations"][0]

    assert conversation["status"] == "handoff"
    assert conversation["needsHandoff"] is True
    assert [message["role"] for message in conversation["messages"]] == ["persona"]


def test_duplicate_tori_reply_is_silently_handed_off(tmp_path):
    store = BootcampStore(tmp_path / "duplicate-reply.db")
    runner = BootcampRunner(
        store,
        ["Are you free Thursday at 7?"],
        lambda history, profile: ("What day and roughly what time were you thinking?", None),
        lambda persona, history, seed: seed or "Thursday at 7, like I said.",
        max_workers=1,
        message_delay_seconds=0,
    )

    run_id = runner.start(["cranky-carl"], 3, DEFAULT_STYLE_PROFILE)
    runner._threads[run_id].join(timeout=2)
    conversation = store.get_run(run_id)["conversations"][0]

    assert conversation["status"] == "handoff"
    assert conversation["handoffReason"] == "Tori attempted to repeat the same reply"
    assert [message["role"] for message in conversation["messages"]] == [
        "persona", "tori", "persona"
    ]


def test_bootcamp_store_keeps_simulations_separate_and_persistent(tmp_path):
    store = BootcampStore(tmp_path / "bootcamp.db")
    run_id = store.create_run(["cranky-carl", "happy-harry"], 4, DEFAULT_STYLE_PROFILE)
    conversation_id = store.create_conversation(run_id, "cranky-carl", "Cranky Carl")
    store.add_message(conversation_id, "persona", "Why is this taking so long?")
    store.add_message(conversation_id, "tori", "What did you need to know?")

    snapshot = store.get_run(run_id)

    assert snapshot["status"] == "running"
    assert len(snapshot["conversations"]) == 1
    assert [message["role"] for message in snapshot["conversations"][0]["messages"]] == [
        "persona",
        "tori",
    ]
    assert store.count_messages() == 2


def test_bootcamp_message_speed_limit_is_bounded(tmp_path):
    runner = BootcampRunner(
        BootcampStore(tmp_path / "paced.db"),
        [],
        lambda history, profile: ("Reply", None),
        lambda persona, history, seed: seed or "Next",
        message_delay_seconds=99,
    )

    assert runner.message_delay_seconds == 10.0


def test_bootcamp_handoff_can_be_resolved_with_a_tori_retry(tmp_path):
    store = BootcampStore(tmp_path / "resolved-handoff.db")
    run_id = store.create_run(["cranky-carl"], 3, DEFAULT_STYLE_PROFILE)
    conversation_id = store.create_conversation(run_id, "cranky-carl", "Cranky Carl")
    store.add_message(conversation_id, "persona", "Do you allow couples?")
    store.update_conversation(
        conversation_id,
        status="handoff",
        needs_handoff=True,
        handoff_reason="Couples policy is not recorded",
    )

    pending = store.get_conversation(conversation_id)
    assert pending is not None
    assert pending["needsHandoff"] is True
    assert pending["styleProfile"] == DEFAULT_STYLE_PROFILE

    store.add_message(
        conversation_id,
        "tori",
        "Yes, couples are welcome.",
        {"source": "information-request"},
    )
    store.resolve_handoff(conversation_id)
    resolved = store.get_conversation(conversation_id)

    assert resolved is not None
    assert resolved["status"] == "completed"
    assert resolved["needsHandoff"] is False
    assert resolved["handoffReason"] is None
    assert resolved["messages"][-1]["text"] == "Yes, couples are welcome."


def test_bootcamp_prompts_ground_adult_companion_context_and_reject_unrelated_handoffs(monkeypatch):
    from types import SimpleNamespace
    import services.bootcamp_service as bootcamp_service

    captured: list[dict] = []

    class FakeResponses:
        def create(self, **kwargs):
            captured.append(kwargs)
            return SimpleNamespace(output_text="Sounds good, what are your rates for GFE?")

    monkeypatch.setattr(
        bootcamp_service,
        "openai_client",
        SimpleNamespace(responses=FakeResponses()),
    )
    monkeypatch.setattr(bootcamp_service, "build_read_only_calendar_context", lambda _now: "Available 2pm-5pm")
    monkeypatch.setattr(bootcamp_service, "load_ai_photos", lambda shareable_only=False: [])
    monkeypatch.setattr(
        bootcamp_service,
        "build_sms_prompt_bundle",
        lambda *_args, **_kwargs: ("Base instructions", "Enriched user prompt", {}, True),
    )

    persona_reply = bootcamp_service.generate_bootcamp_persona_reply(
        {"name": "Curly Carl", "prompt": "Be direct."},
        [{"role": "tori", "text": "Hi, how can I help?"}],
        seed=None,
    )
    assert persona_reply
    persona_instructions = captured[0]["instructions"]
    assert "independent adult companion" in persona_instructions
    assert "admin support" in persona_instructions
    assert "home organizing" in persona_instructions
    assert "haircuts" in persona_instructions

    tori_reply, handoff = bootcamp_service.generate_bootcamp_tori_reply(
        [{"role": "persona", "text": "Do you offer haircuts or admin support?"}],
        DEFAULT_STYLE_PROFILE,
    )
    assert tori_reply
    assert handoff is None
    tori_instructions = captured[1]["instructions"]
    assert tori_instructions.startswith("Base instructions")
    assert "Conversational booking rule:" in tori_instructions
    assert "Boot Camp uncertainty rule" not in tori_instructions


def test_bootcamp_tori_instructions_match_live_sms_prompt_bundle(monkeypatch):
    from types import SimpleNamespace
    import services.bootcamp_service as bootcamp_service

    captured: list[dict] = []
    bundle_calls: list[dict] = []

    class FakeResponses:
        def create(self, **kwargs):
            captured.append(kwargs)
            return SimpleNamespace(output_text="Yep, off-street parking is available out of sight.")

    def fake_bundle(query, **kwargs):
        bundle_calls.append({"query": query, **kwargs})
        return ("Base instructions", "Enriched user prompt", {}, bool(kwargs.get("booking_or_availability")))

    monkeypatch.setattr(
        bootcamp_service,
        "openai_client",
        SimpleNamespace(responses=FakeResponses()),
    )
    monkeypatch.setattr(bootcamp_service, "build_read_only_calendar_context", lambda _now: "Available 2pm-5pm")
    monkeypatch.setattr(bootcamp_service, "build_sms_prompt_bundle", fake_bundle)
    monkeypatch.setattr(
        bootcamp_service,
        "load_ai_photos",
        lambda shareable_only=False: [{"id": "photo-1", "label": "Selfie"}],
    )

    expected_discovery_tools = {
        "get_current_time",
        "list_booking_services",
        "get_times_today",
        "get_times_tomorrow",
        "get_next_available",
        "check_exact_time",
    }

    # Non-booking turn passes active style_profile and tool_choice="auto"
    monkeypatch.setattr(bootcamp_service, "is_booking_or_availability_turn", lambda _text: False)
    tori_reply, handoff = bootcamp_service.generate_bootcamp_tori_reply(
        [{"role": "persona", "text": "Is parking discreet and private?"}],
        DEFAULT_STYLE_PROFILE,
    )
    assert tori_reply == "Yep, off-street parking is available out of sight."
    assert handoff is None
    assert captured[0]["instructions"].startswith("Base instructions")
    assert "Hard calendar authority:" not in captured[0]["instructions"]
    assert "Conversational booking rule:" in captured[0]["instructions"]
    assert "Available gallery photos" in captured[0]["instructions"]
    assert "Boot Camp uncertainty rule" not in captured[0]["instructions"]
    assert captured[0]["tool_choice"] == "auto"
    tool_names_0 = {t["name"] for t in captured[0]["tools"]}
    assert expected_discovery_tools.issubset(tool_names_0)
    assert "propose_booking" in tool_names_0
    assert "send_ai_photos" in tool_names_0
    assert bundle_calls[0]["use_line_user_prompt"] is True
    assert bundle_calls[0]["booking_or_availability"] is False
    assert bundle_calls[0]["style_profile"] == DEFAULT_STYLE_PROFILE

    # Booking/availability turn passes style_profile=None and tool_choice="required"
    monkeypatch.setattr(bootcamp_service, "is_booking_or_availability_turn", lambda _text: True)
    tori_reply, handoff = bootcamp_service.generate_bootcamp_tori_reply(
        [{"role": "persona", "text": "Are you free tonight at 8pm?"}],
        DEFAULT_STYLE_PROFILE,
    )
    assert tori_reply
    assert handoff is None
    assert captured[1]["instructions"].startswith("Base instructions")
    assert "Hard calendar authority:" in captured[1]["instructions"]
    assert "Conversational booking rule:" in captured[1]["instructions"]
    assert "Boot Camp uncertainty rule" not in captured[1]["instructions"]
    assert captured[1]["tool_choice"] == "required"
    tool_names_1 = {t["name"] for t in captured[1]["tools"]}
    assert expected_discovery_tools.issubset(tool_names_1)
    assert "propose_booking" in tool_names_1
    assert "send_ai_photos" in tool_names_1
    assert bundle_calls[1]["use_line_user_prompt"] is True
    assert bundle_calls[1]["booking_or_availability"] is True
    assert bundle_calls[1]["style_profile"] is None


def test_bootcamp_tori_booking_tool_loop_simulates_confirmation_without_writes(monkeypatch):
    from types import SimpleNamespace
    import services.booking_service as booking_service
    import services.bootcamp_service as bootcamp_service

    slot_start = "2026-12-10T20:00:00+11:00"
    slot_end = "2026-12-10T21:00:00+11:00"
    api_calls: list[dict] = []
    suite_calls: list[tuple[str, dict]] = []
    confirm_calls: list[tuple] = []

    class FakeSuite:
        def execute(self, name, args):
            suite_calls.append((name, args))
            return {
                "status": "ok",
                "service_id": "gfe-60",
                "exact_slot": {
                    "service_id": "gfe-60",
                    "start_time": slot_start,
                    "end_time": slot_end,
                },
            }

    class FakeResponses:
        def create(self, **kwargs):
            api_calls.append(kwargs)
            round_idx = len(api_calls)
            if round_idx == 1:
                return SimpleNamespace(
                    output=[
                        SimpleNamespace(
                            type="function_call",
                            call_id="call_check",
                            name="check_exact_time",
                            arguments=json.dumps({
                                "service_id": "gfe-60",
                                "start_time": slot_start,
                            }),
                        )
                    ]
                )
            if round_idx == 2:
                return SimpleNamespace(
                    output=[
                        SimpleNamespace(
                            type="function_call",
                            call_id="call_propose",
                            name="propose_booking",
                            arguments=json.dumps({
                                "service_id": "gfe-60",
                                "start_time": slot_start,
                                "customer_name": "Alex",
                                "notes": None,
                            }),
                        )
                    ]
                )
            return SimpleNamespace(output=[], output_text="All good, see you tomorrow at 8pm.")

    monkeypatch.setattr(
        bootcamp_service,
        "openai_client",
        SimpleNamespace(responses=FakeResponses()),
    )
    monkeypatch.setattr(bootcamp_service, "build_read_only_calendar_context", lambda _now: "Available 8pm")
    monkeypatch.setattr(
        bootcamp_service,
        "build_sms_prompt_bundle",
        lambda *_args, **_kwargs: ("Base instructions", "Enriched user prompt", {}, True),
    )
    monkeypatch.setattr(bootcamp_service, "is_booking_or_availability_turn", lambda _text: True)
    monkeypatch.setattr(bootcamp_service, "load_ai_photos", lambda shareable_only=False: [])
    monkeypatch.setattr(bootcamp_service, "get_booking_tool_suite", lambda _acct: FakeSuite())
    monkeypatch.setattr(
        bootcamp_service,
        "propose_conversational_booking",
        lambda thread, **kwargs: {
            "status": "awaiting_confirmation",
            "proposal": {
                "service_id": kwargs["service_id"],
                "start_time": kwargs["start_time"],
                "customer_name": kwargs["customer_name"],
                "customer_phone": thread.customer_phone,
            },
        },
    )
    monkeypatch.setattr(
        booking_service,
        "confirm_conversational_booking",
        lambda *args, **kwargs: confirm_calls.append((args, kwargs)),
    )

    reply, handoff = bootcamp_service.generate_bootcamp_tori_reply(
        [{"role": "persona", "text": "I'm Alex, book me for 1hr GFE tomorrow at 8pm."}],
        DEFAULT_STYLE_PROFILE,
    )

    assert handoff is None
    assert reply == "All good, see you tomorrow at 8pm."
    assert len(api_calls) == 3
    assert api_calls[0]["tool_choice"] == "required"
    assert api_calls[1]["tool_choice"] == "auto"
    assert api_calls[2]["tool_choice"] == "auto"
    assert suite_calls == [("check_exact_time", {"service_id": "gfe-60", "start_time": slot_start})]
    assert confirm_calls == []

    # Verify simulated confirmation payload was returned to the model for propose_booking
    propose_output_item = next(
        item for item in api_calls[2]["input"]
        if isinstance(item, dict) and item.get("call_id") == "call_propose" and item.get("type") == "function_call_output"
    )
    propose_payload = json.loads(propose_output_item["output"])
    assert propose_payload["status"] == "confirmed"
    assert propose_payload["simulated"] is True
    assert propose_payload["booking"]["service_id"] == "gfe-60"
    assert propose_payload["booking"]["customer_name"] == "Alex"


def test_bootcamp_tori_send_ai_photos_validates_gallery_and_simulates_queue(monkeypatch):
    from types import SimpleNamespace
    import services.bootcamp_service as bootcamp_service

    api_calls: list[dict] = []

    class FakeResponses:
        def create(self, **kwargs):
            api_calls.append(kwargs)
            if len(api_calls) == 1:
                return SimpleNamespace(
                    output=[
                        SimpleNamespace(
                            type="function_call",
                            call_id="call_photo_valid",
                            name="send_ai_photos",
                            arguments=json.dumps({"photo_ids": ["pic-1"]}),
                        ),
                        SimpleNamespace(
                            type="function_call",
                            call_id="call_photo_invalid",
                            name="send_ai_photos",
                            arguments=json.dumps({"photo_ids": ["missing-id"]}),
                        ),
                    ]
                )
            return SimpleNamespace(output=[], output_text="Here is a photo of me.")

    monkeypatch.setattr(
        bootcamp_service,
        "openai_client",
        SimpleNamespace(responses=FakeResponses()),
    )
    monkeypatch.setattr(bootcamp_service, "build_read_only_calendar_context", lambda _now: "Available")
    monkeypatch.setattr(
        bootcamp_service,
        "build_sms_prompt_bundle",
        lambda *_args, **_kwargs: ("Base instructions", "Enriched user prompt", {}, False),
    )
    monkeypatch.setattr(bootcamp_service, "is_booking_or_availability_turn", lambda _text: False)
    monkeypatch.setattr(
        bootcamp_service,
        "load_ai_photos",
        lambda shareable_only=False: [{"id": "pic-1", "label": "Portrait"}],
    )

    reply, handoff = bootcamp_service.generate_bootcamp_tori_reply(
        [{"role": "persona", "text": "Can you send me a photo?"}],
        DEFAULT_STYLE_PROFILE,
    )

    assert handoff is None
    assert reply == "Here is a photo of me."
    assert len(api_calls) == 2

    outputs_by_call = {
        item["call_id"]: json.loads(item["output"])
        for item in api_calls[1]["input"]
        if isinstance(item, dict) and item.get("type") == "function_call_output"
    }
    assert outputs_by_call["call_photo_valid"] == {
        "status": "queued",
        "simulated": True,
        "photo_ids": ["pic-1"],
    }
    assert outputs_by_call["call_photo_invalid"]["status"] == "rejected"
    assert outputs_by_call["call_photo_invalid"]["invalid_ids"] == ["missing-id"]
