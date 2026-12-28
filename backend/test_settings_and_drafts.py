import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import main
from main import Base, Message, SettingsUpdateInput, Thread, ThreadEvent, find_oldest_catch_up_candidate


class FakeLearningResponses:
    def __init__(self, output_text):
        self.output_text = list(output_text) if isinstance(output_text, list) else output_text
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        output_text = self.output_text.pop(0) if isinstance(self.output_text, list) else self.output_text
        if callable(output_text):
            output_text = output_text(kwargs)
        return type("LearningResponse", (), {"output_text": output_text})()


class FakeLearningClient:
    def __init__(self, output_text):
        self.responses = FakeLearningResponses(output_text)


def make_db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=engine)
    return sessionmaker(bind=engine)()


def add_thread(db, thread_id: str, state: str = "needs-review"):
    now = datetime.utcnow()
    db.add(Thread(
        id=thread_id,
        customer_phone=f"+6140000{thread_id[-3:]}",
        state=state,
        priority="medium",
        sla_due_at=now + timedelta(hours=1),
        unread_count=0,
        created_at=now,
        updated_at=now,
    ))


def test_avatar_setting_can_be_saved_as_false(monkeypatch, tmp_path):
    settings_path = tmp_path / "message_ui_settings.json"
    monkeypatch.setattr(main, "MESSAGE_UI_SETTINGS_PATH", str(settings_path))

    result = main.update_settings(SettingsUpdateInput(showMessageAvatars=False))

    assert result == {"status": "success"}
    assert main.load_message_ui_settings() == {
        "showMessageAvatars": False,
        "catchUpLookbackDays": main.DEFAULT_CATCH_UP_LOOKBACK_DAYS,
        "routineCodeDeploymentPreAuthorised": False,
    }
    assert json.loads(settings_path.read_text(encoding="utf-8")) == {
        "showMessageAvatars": False,
        "catchUpLookbackDays": main.DEFAULT_CATCH_UP_LOOKBACK_DAYS,
        "routineCodeDeploymentPreAuthorised": False,
    }


def test_release_pre_authorisation_is_persisted_and_defaults_off(monkeypatch, tmp_path):
    settings_path = tmp_path / "message_ui_settings.json"
    monkeypatch.setattr(main, "MESSAGE_UI_SETTINGS_PATH", str(settings_path))

    assert main.load_message_ui_settings()["routineCodeDeploymentPreAuthorised"] is False

    main.update_settings(SettingsUpdateInput(routineCodeDeploymentPreAuthorised=True))

    assert main.load_message_ui_settings()["routineCodeDeploymentPreAuthorised"] is True


@pytest.mark.parametrize("invalid_value", [0, 31, 1.5, True, "not-a-day"])
def test_invalid_persisted_catch_up_days_use_default(monkeypatch, tmp_path, invalid_value):
    settings_path = tmp_path / "message_ui_settings.json"
    settings_path.write_text(json.dumps({"catchUpLookbackDays": invalid_value}), encoding="utf-8")
    monkeypatch.setattr(main, "MESSAGE_UI_SETTINGS_PATH", str(settings_path))

    assert main.load_message_ui_settings()["catchUpLookbackDays"] == main.DEFAULT_CATCH_UP_LOOKBACK_DAYS


def test_legacy_first_contact_settings_migrate_to_tori_only(monkeypatch, tmp_path):
    settings_path = tmp_path / "first_contact_autoresponder.json"
    settings_path.write_text(json.dumps({
        "enabled": True,
        "cooldownDays": 45,
        "delaySeconds": 12,
        "message": "Existing Tori greeting",
    }), encoding="utf-8")
    monkeypatch.setattr(main, "FIRST_CONTACT_AUTORESPONDER_PATH", str(settings_path))

    accounts = main.load_first_contact_autoresponders()

    assert accounts["primary"] == {
        "enabled": True,
        "cooldownDays": 45,
        "delaySeconds": 12,
        "message": "Existing Tori greeting",
    }
    assert accounts["secondary"] == main.FIRST_CONTACT_AUTORESPONDER_DEFAULT


def test_first_contact_settings_save_independent_accounts(monkeypatch, tmp_path):
    settings_path = tmp_path / "first_contact_autoresponder.json"
    monkeypatch.setattr(main, "FIRST_CONTACT_AUTORESPONDER_PATH", str(settings_path))
    payload = main.FirstContactAutoresponderAccountsInput(accounts={
        "primary": main.FirstContactAutoresponderInput(
            enabled=True, cooldownDays=30, delaySeconds=5, message="Tori hello",
        ),
        "secondary": main.FirstContactAutoresponderInput(
            enabled=True, cooldownDays=7, delaySeconds=20, message="Anonymous hello",
        ),
    })

    result = main.save_first_contact_autoresponder(payload)
    saved = json.loads(settings_path.read_text(encoding="utf-8"))

    assert result["status"] == "success"
    assert saved["accounts"]["primary"]["message"] == "Tori hello"
    assert saved["accounts"]["secondary"]["message"] == "Anonymous hello"


def test_line_profiles_persist_and_supply_line_variables(monkeypatch, tmp_path):
    profiles_path = tmp_path / "sms_line_profiles.json"
    monkeypatch.setattr(main, "LINE_PROFILES_PATH", str(profiles_path))
    main.save_line_profiles({
        "primary": {"displayName": "Line 1", "providerName": "Tori", "informationUrl": "https://tori.example", "userPrompt": "Tori prompt"},
        "secondary": {"displayName": "Line 2", "providerName": "Anonymous", "informationUrl": "https://anonymous.example", "userPrompt": "Anonymous prompt"},
    })

    assert main.get_line_profile("secondary")["userPrompt"] == "Anonymous prompt"
    assert main.effective_line_user_prompt("secondary", "Shared prompt") == "Anonymous prompt"
    variables = main.get_line_business_variable_values("secondary")
    assert variables["line_provider_name"] == "Anonymous"
    assert variables["line_information_url"] == "https://anonymous.example"
    assert variables["website"] == "https://anonymous.example"
    assert variables["booking_url"] == "https://anonymous.example"


def test_each_sms_line_can_disable_its_auto_responder_independently(monkeypatch, tmp_path):
    profiles_path = tmp_path / "sms_line_profiles.json"
    monkeypatch.setattr(main, "LINE_PROFILES_PATH", str(profiles_path))
    main.save_line_profiles({
        "primary": {"displayName": "Line 1", "providerName": "Tori", "informationUrl": "", "userPrompt": "", "autoReplyEnabled": False},
        "secondary": {"displayName": "Line 2", "providerName": "Anonymous", "informationUrl": "", "userPrompt": "", "autoReplyEnabled": True},
    })

    assert main.get_line_profile("primary")["autoReplyEnabled"] is False
    assert main.get_line_profile("secondary")["autoReplyEnabled"] is True
    assert main.account_allows_conversational_ai("primary") is False
    assert main.account_allows_conversational_ai("secondary") is True


def test_line_auto_reply_switch_persists_without_saving_other_line_fields(monkeypatch, tmp_path):
    profiles_path = tmp_path / "sms_line_profiles.json"
    monkeypatch.setattr(main, "LINE_PROFILES_PATH", str(profiles_path))
    main.save_line_profiles({
        "primary": {"displayName": "Line 1", "providerName": "Tori", "informationUrl": "", "userPrompt": "Keep this prompt", "autoReplyEnabled": True},
        "secondary": {"displayName": "Line 2", "providerName": "Anonymous", "informationUrl": "", "userPrompt": "", "autoReplyEnabled": True},
    })

    result = main.update_line_auto_reply("primary", main.LineAutoReplyInput(enabled=False))

    assert result["autoReplyEnabled"] is False
    assert main.get_line_profile("primary")["autoReplyEnabled"] is False
    assert main.get_line_profile("primary")["userPrompt"] == "Keep this prompt"
    assert main.get_line_profile("secondary")["autoReplyEnabled"] is True


def test_quick_replies_are_saved_independently_per_sms_line(monkeypatch, tmp_path):
    quick_replies_path = tmp_path / "quick_replies.json"
    monkeypatch.setattr(main, "QUICK_REPLIES_PATH", str(quick_replies_path))

    defaults = main.get_quick_replies("primary")
    result = main.update_quick_reply(
        "primary",
        0,
        main.QuickReplyInput(label="PLACE", content="12 Example Street\nMelbourne VIC"),
    )

    assert [reply["label"] for reply in defaults["replies"]] == ["ADDR", "LINK", "INFO", "TEXT 4", "TEXT 5"]
    assert result["replies"][0] == {
        "label": "PLACE",
        "content": "12 Example Street\nMelbourne VIC",
    }
    assert main.get_quick_replies("secondary")["replies"] == [
        {"label": "ADDR", "content": ""},
        {"label": "LINK", "content": ""},
        {"label": "INFO", "content": ""},
        {"label": "TEXT 4", "content": ""},
        {"label": "TEXT 5", "content": ""},
    ]
    assert json.loads(quick_replies_path.read_text(encoding="utf-8"))["accounts"]["primary"][0]["label"] == "PLACE"


def test_quick_reply_rejects_unknown_slot(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "QUICK_REPLIES_PATH", str(tmp_path / "quick_replies.json"))

    with pytest.raises(main.HTTPException) as error:
        main.update_quick_reply("primary", 5, main.QuickReplyInput(label="INFO", content="Saved text"))

    assert error.value.status_code == 404


def test_clear_pending_drafts_removes_all_drafts_and_updates_threads():
    db = make_db()
    add_thread(db, "thread-001")
    add_thread(db, "thread-002")
    db.add_all([
        Message(id="customer-1", thread_id="thread-001", role="customer", text="Please reply", at=datetime.utcnow()),
        Message(id="draft-1", thread_id="thread-001", role="draft", text="First", at=datetime.utcnow()),
        Message(id="draft-2", thread_id="thread-001", role="draft", text="Second", at=datetime.utcnow()),
        Message(id="customer-2", thread_id="thread-002", role="customer", text="Already handled", at=datetime.utcnow()),
        Message(id="draft-3", thread_id="thread-002", role="draft", text="Third", at=datetime.utcnow()),
        Message(id="agent-1", thread_id="thread-002", role="agent", text="Keep me", at=datetime.utcnow()),
    ])
    db.commit()

    result = main.clear_pending_draft_messages(db)

    assert result == {"status": "success", "removedDrafts": 3, "affectedThreads": 2}
    assert db.query(Message).filter(Message.role == "draft").count() == 0
    assert db.query(Message).filter(Message.id == "agent-1").count() == 1
    assert {thread.state for thread in db.query(Thread).all()} == {"auto-reply"}
    events = db.query(ThreadEvent).filter(ThreadEvent.type == "drafts-cleared").all()
    assert len(events) == 2
    assert sorted(json.loads(event.meta)["count"] for event in events) == [1, 2]
    retry_thread, retry_message = find_oldest_catch_up_candidate(db)
    assert retry_thread.id == "thread-001"
    assert retry_message.id == "customer-1"
    assert main.clear_pending_draft_messages(db) == {
        "status": "success",
        "removedDrafts": 0,
        "affectedThreads": 0,
    }
    db.close()


def test_clear_review_only_threads_preserves_pending_drafts():
    db = make_db()
    add_thread(db, "thread-review-only")
    add_thread(db, "thread-with-draft")
    add_thread(db, "thread-auto", state="auto-reply")
    db.add_all([
        Message(id="draft-keep", thread_id="thread-with-draft", role="draft", text="Review me", at=datetime.utcnow()),
        Message(id="customer-auto", thread_id="thread-auto", role="customer", text="Keep state", at=datetime.utcnow()),
    ])
    db.commit()

    result = main.clear_review_only_threads(db)

    assert result == {"status": "success", "clearedThreads": 1, "draftReviewThreads": 1}
    assert db.query(Message).filter(Message.id == "draft-keep").count() == 1
    assert db.query(Thread).filter(Thread.id == "thread-review-only").one().state == "auto-reply"
    assert db.query(Thread).filter(Thread.id == "thread-with-draft").one().state == "needs-review"
    assert db.query(Thread).filter(Thread.id == "thread-auto").one().state == "auto-reply"
    event = db.query(ThreadEvent).filter(ThreadEvent.type == "review-status-cleared").one()
    assert event.thread_id == "thread-review-only"
    assert main.clear_review_only_threads(db) == {
        "status": "success", "clearedThreads": 0, "draftReviewThreads": 1,
    }
    db.close()


def test_clear_current_thread_review_flags_is_scoped_idempotent_and_preserves_messages():
    db = make_db()
    add_thread(db, "thread-current")
    add_thread(db, "thread-other")
    current = db.query(Thread).filter(Thread.id == "thread-current").one()
    current.sms_account_key = "secondary"
    current.pending_slots = json.dumps(["legacy-slot"])
    db.add_all([
        Message(id="customer-current", thread_id="thread-current", role="customer", text="Keep me", at=datetime.utcnow()),
        Message(id="draft-current", thread_id="thread-current", role="draft", text="Keep this too", at=datetime.utcnow()),
        Message(id="customer-other", thread_id="thread-other", role="customer", text="Untouched", at=datetime.utcnow()),
    ])
    db.commit()

    result = main.clear_thread_review_flags("thread-current", db)

    assert result == {"status": "success", "cleared": True, "state": "auto-reply"}
    assert db.query(Thread).filter(Thread.id == "thread-current").one().sms_account_key == "secondary"
    assert db.query(Thread).filter(Thread.id == "thread-current").one().pending_slots is None
    assert db.query(Thread).filter(Thread.id == "thread-other").one().state == "needs-review"
    assert db.query(Message).filter(Message.thread_id == "thread-current").count() == 2
    event = db.query(ThreadEvent).filter(ThreadEvent.type == "review-status-cleared").one()
    assert event.thread_id == "thread-current"
    assert event.agent_id == "message-review-clear"

    assert main.clear_thread_review_flags("thread-current", db) == {
        "status": "success", "cleared": False, "state": "auto-reply",
    }
    assert db.query(ThreadEvent).filter(ThreadEvent.type == "review-status-cleared").count() == 1
    db.close()


def test_clear_current_thread_review_flags_rejects_unknown_thread():
    db = make_db()

    with pytest.raises(main.HTTPException) as error:
        main.clear_thread_review_flags("missing", db)

    assert error.value.status_code == 404
    db.close()


def test_edited_draft_is_curated_after_approval(monkeypatch, tmp_path):
    client = FakeLearningClient(lambda kwargs: json.dumps({"classifications": [{
        "id": json.loads(kwargs["input"])["records"][0]["id"],
        "scope": "shared",
        "category": "service_specific",
        "retrieval_enabled": True,
    }]}))
    monkeypatch.setattr(main, "openai_client", client)
    monkeypatch.setattr(main, "KNOWLEDGE_DIR", str(tmp_path))
    monkeypatch.setattr(main, "KNOWLEDGE_CHUNKS", [])
    db = make_db()
    add_thread(db, "thread-101")
    thread = db.query(Thread).filter(Thread.id == "thread-101").one()
    thread.customer_phone = "locanto_learning_test"
    now = datetime.utcnow()
    db.add_all([
        Message(id="customer-learning", thread_id=thread.id, role="customer", text="Do you offer the natural service?", at=now),
        Message(id="draft-learning", thread_id=thread.id, role="draft", text="Initial draft", at=now + timedelta(seconds=1)),
    ])
    db.commit()

    main.update_draft_message(
        "draft-learning",
        main.DraftUpdateInput(text="Yes, natural service is available. Have a look at the service page too."),
        db,
    )
    result = main.approve_draft_message("draft-learning", db)

    saved = json.loads((tmp_path / main.LEARNED_INFORMATION_FILENAME).read_text(encoding="utf-8").strip())
    assert result["status"] == "success"
    assert result["learningSaved"] is True
    assert saved["type"] == "staff_edited_draft"
    assert saved["review_status"] == "approved"
    assert saved["retrieval_enabled"] is True
    assert result["learningCuration"] == "applied"
    assert saved["example_reply"].startswith("Yes, natural service")
    assert db.query(Message).filter(Message.id == "draft-learning").one().role == "agent"
    db.close()


def test_unedited_draft_without_reusable_guidance_is_safely_ignored(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "KNOWLEDGE_DIR", str(tmp_path))
    db = make_db()
    add_thread(db, "thread-102")
    thread = db.query(Thread).filter(Thread.id == "thread-102").one()
    thread.customer_phone = "locanto_unedited_test"
    now = datetime.utcnow()
    db.add_all([
        Message(id="customer-unedited", thread_id=thread.id, role="customer", text="Hello", at=now),
        Message(id="draft-unedited", thread_id=thread.id, role="draft", text="Hi there", at=now + timedelta(seconds=1)),
    ])
    db.commit()

    result = main.approve_draft_message("draft-unedited", db)

    assert result["learningSaved"] is False
    assert not (tmp_path / main.LEARNED_INFORMATION_FILENAME).exists()
    db.close()


def test_ai_response_correction_is_curated_automatically(monkeypatch, tmp_path):
    client = FakeLearningClient(lambda kwargs: json.dumps({"classifications": [{
        "id": json.loads(kwargs["input"])["records"][0]["id"],
        "scope": "primary",
        "category": "service_specific",
        "retrieval_enabled": True,
    }]}))
    monkeypatch.setattr(main, "openai_client", client)
    monkeypatch.setattr(main, "KNOWLEDGE_DIR", str(tmp_path))
    monkeypatch.setattr(main, "KNOWLEDGE_CHUNKS", [])
    db = make_db()
    add_thread(db, "thread-correction")
    thread = db.query(Thread).filter(Thread.id == "thread-correction").one()
    thread.sms_account_key = "primary"
    now = datetime.utcnow()
    db.add_all([
        Message(id="customer-correction", thread_id=thread.id, role="customer", text="Do you offer natural service?", at=now),
        Message(id="agent-correction", thread_id=thread.id, role="system", text="Yes, and see our service page.", at=now + timedelta(seconds=1)),
    ])
    db.commit()

    result = main.create_message_correction(
        "agent-correction",
        main.MessageCorrectionInput(correction="Do not mention the service page unless the customer asks for it.", suggested_reply="Yes, natural service is available. What would you like to know?"),
        db,
    )

    saved = json.loads((tmp_path / main.LEARNED_INFORMATION_FILENAME).read_text(encoding="utf-8").strip())
    assert result["status"] == "queued"
    assert result["draftMessageId"]
    assert saved["type"] == "ai_response_correction"
    assert saved["review_source"] == "message-correction"
    assert saved["source_message_id"] == "agent-correction"
    assert saved["review_status"] == "approved"
    assert saved["retrieval_enabled"] is True
    assert result["reviewStatus"] == "applied"
    assert "Do not mention the service page" in saved["instruction"]
    event = db.query(ThreadEvent).filter(ThreadEvent.type == "ai-response-correction-queued").one()
    assert json.loads(event.meta)["message_id"] == "agent-correction"
    correction_draft = db.query(Message).filter(Message.id == result["draftMessageId"]).one()
    assert correction_draft.role == "draft"
    assert correction_draft.text == "Yes, natural service is available. What would you like to know?"
    db.close()


def test_ai_response_correction_rejects_customer_messages():
    db = make_db()
    add_thread(db, "thread-correction-customer")
    db.add(Message(id="customer-only", thread_id="thread-correction-customer", role="customer", text="Hello", at=datetime.utcnow()))
    db.commit()

    with pytest.raises(main.HTTPException) as error:
        main.create_message_correction(
            "customer-only",
            main.MessageCorrectionInput(correction="This should be corrected."),
            db,
        )

    assert error.value.status_code == 400
    db.close()


def test_manual_learning_is_ai_structured_saved_and_reindexed(monkeypatch, tmp_path):
    client = FakeLearningClient([
        json.dumps({
            "topic": "Customer changes a requested booking time",
            "applies_when": "A customer asks to move a booking that belongs to them.",
            "instruction": "Check the customer's existing booking before offering replacement times.",
            "example_reply": "I can check whether that new time is available for you.",
        }),
        lambda kwargs: json.dumps({"classifications": [{
            "id": json.loads(kwargs["input"])["records"][0]["id"],
            "scope": "shared", "category": "generic", "retrieval_enabled": True,
        }]}),
    ])
    monkeypatch.setattr(main, "openai_client", client)
    monkeypatch.setattr(main, "KNOWLEDGE_DIR", str(tmp_path))
    monkeypatch.setattr(main, "KNOWLEDGE_CHUNKS", [])

    result = main.create_manual_learning(main.ManualLearningInput(
        topic="changing booking times",
        guidance="Check that it is their booking first, then offer the closest valid time.",
    ))

    lines = (tmp_path / main.LEARNED_INFORMATION_FILENAME).read_text(encoding="utf-8").splitlines()
    saved = json.loads(lines[0])
    assert result["status"] == "success"
    assert result["filename"] == main.LEARNED_INFORMATION_FILENAME
    assert saved["type"] == "manual_guidance"
    assert saved["owner_topic"] == "changing booking times"
    assert "owner_guidance" not in saved
    assert "Instruction: Check the customer's existing booking" in saved["text"]
    assert client.responses.calls[0]["store"] is False
    assert saved["review_status"] == "pending"
    assert saved["retrieval_enabled"] is False
    assert main.retrieve_knowledge_chunks("change booking time") == []


def test_approved_learning_is_retrievable_but_editing_returns_it_to_review(monkeypatch, tmp_path):
    client = FakeLearningClient(lambda kwargs: json.dumps({"classifications": [{
        "id": json.loads(kwargs["input"])["records"][0]["id"],
        "scope": "primary", "category": "service_specific", "retrieval_enabled": True,
    }]}))
    monkeypatch.setattr(main, "openai_client", client)
    monkeypatch.setattr(main, "KNOWLEDGE_DIR", str(tmp_path))
    monkeypatch.setattr(main, "KNOWLEDGE_CHUNKS", [])
    entry = {
        "id": "review-1", "type": "manual_guidance", "text": "Natural service details.",
        "scope": "primary", "review_status": "pending", "retrieval_enabled": False,
    }
    main._upsert_learned_information_entry(entry)

    approved = main.approve_learned_information_entry("review-1")
    assert approved["review_status"] == "approved"
    assert approved["retrieval_enabled"] is True
    assert main.retrieve_knowledge_chunks("natural service", account_key="primary")

    updated = main.replace_learned_information_entry("review-1", {
        "text": "Changed natural service details.", "review_status": "pending", "retrieval_enabled": False,
    })
    assert updated["review_status"] == "pending"
    assert main.retrieve_knowledge_chunks("natural service", account_key="primary") == []


def test_bulk_approval_applies_the_normal_safety_gate(monkeypatch, tmp_path):
    def classification_response(kwargs):
        entry_id = json.loads(kwargs["input"])["records"][0]["id"]
        return json.dumps({"classifications": [{
            "id": entry_id, "scope": "shared", "category": "generic", "retrieval_enabled": True,
        }]})

    monkeypatch.setattr(main, "openai_client", FakeLearningClient(classification_response))
    monkeypatch.setattr(main, "KNOWLEDGE_DIR", str(tmp_path))
    monkeypatch.setattr(main, "KNOWLEDGE_CHUNKS", [])
    main._upsert_learned_information_entry({
        "id": "safe", "type": "manual_guidance", "text": "Clients can ask about services.",
        "scope": "shared", "review_status": "pending", "retrieval_enabled": False,
    })
    main._upsert_learned_information_entry({
        "id": "price", "type": "manual_guidance", "text": "The price is $200.",
        "scope": "shared", "review_status": "pending", "retrieval_enabled": False,
    })

    result = main.approve_pending_learned_information()

    assert result == {"processed": 2, "active": 1, "restricted": 1}
    entries = {entry["id"]: entry for entry in main.list_learned_information()}
    assert entries["safe"]["retrieval_enabled"] is True
    assert entries["price"]["retrieval_enabled"] is False


def test_sms_pair_preview_is_view_only_and_separates_candidate_from_rejection(monkeypatch):
    db = make_db()
    add_thread(db, "preview-1")
    now = datetime.utcnow()
    db.add_all([
        Message(id="preview-customer", thread_id="preview-1", role="customer", text="What services do you offer?", at=now),
        Message(id="preview-agent", thread_id="preview-1", role="agent", text="I can explain the services available.", at=now + timedelta(minutes=1)),
    ])
    db.commit()
    monkeypatch.setattr(main, "openai_client", FakeLearningClient(json.dumps({"results": [{
        "id": "preview-agent", "disposition": "candidate", "reason": "Durable service enquiry pattern.",
        "topic": "Service enquiries", "applies_when": "A customer asks about services.",
        "instruction": "Explain the current service catalogue.", "example_reply": "I can explain the current services.",
    }]})))

    preview = main.preview_sms_pair_learnings(db, limit=5)

    assert preview["sampled"] == 1
    assert len(preview["candidates"]) == 1
    assert preview["candidates"][0]["account_key"] == "primary"
    assert preview["rejected"] == []
    assert main.list_learned_information() == []
    db.close()


def test_sms_pair_templates_keep_variables_then_enter_review_queue(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "KNOWLEDGE_DIR", str(tmp_path))
    monkeypatch.setattr(main, "KNOWLEDGE_CHUNKS", [])

    result = main.save_sms_pair_learning_candidates([{
        "id": "source-agent-1",
        "account_key": "secondary",
        "topic": "Service and information link",
        "applies_when": "A customer asks what is offered or wants more information.",
        "instruction": "Explain the relevant {service} from the current catalogue and offer {line_information_url} if useful.",
        "example_reply": "I can tell you about {service}. Have a look at {line_information_url} too if you want.",
    }])

    assert result == {"created": 1, "skipped": 0}
    entry = main.list_learned_information()[0]
    assert entry["scope"] == "secondary"
    assert entry["review_status"] == "pending"
    assert entry["retrieval_enabled"] is False
    assert "{service_name}" in entry["text"]
    assert "{information_url}" in entry["text"]

    rendered = main.render_style_examples(
        [("What do you offer?", entry["example_reply"])],
        {"line_information_url": "https://line-two.example/info"},
    )
    assert rendered[0][1] == "I can tell you about the relevant service. Have a look at https://line-two.example/info too if you want."


def test_sms_pair_template_rejects_literal_price_but_allows_price_token(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "KNOWLEDGE_DIR", str(tmp_path))
    safe = main.save_sms_pair_learning_candidates([{
        "id": "safe-template",
        "account_key": "primary",
        "topic": "Price enquiry",
        "applies_when": "A customer asks about cost.",
        "instruction": "Use the current catalogue for the {service} and {price}.",
        "example_reply": "The current price for {service} is {price}.",
    }])
    unsafe = main.save_sms_pair_learning_candidates([{
        "id": "old-price",
        "account_key": "primary",
        "topic": "Old price",
        "applies_when": "A customer asks about cost.",
        "instruction": "Quote the old price.",
        "example_reply": "It is $200.",
    }])

    assert safe == {"created": 1, "skipped": 0}
    assert unsafe == {"created": 1, "skipped": 0}
    assert "{service_price}" in main.list_learned_information()[0]["text"]


def test_retrieved_sms_template_renders_only_the_receiving_line(monkeypatch):
    monkeypatch.setattr(main, "KNOWLEDGE_CHUNKS", [{
        "source": "learned_information.jsonl",
        "type": "text",
        "text": "Offer {service} and {line_information_url}.",
        "scope": "secondary",
        "retrieval_enabled": True,
    }])
    monkeypatch.setattr(main, "get_line_business_variable_values", lambda account_key: {
        "line_information_url": "https://line-two.example/info",
    })
    monkeypatch.setattr(main, "get_live_business_variables_context", lambda: "")
    monkeypatch.setattr(main, "get_live_services_context", lambda _account_key: "")

    context = main.build_business_context("service details", account_key="secondary")

    assert "the relevant service" in context
    assert "https://line-two.example/info" in context
    assert "{service}" not in context
    assert "{line_information_url}" not in context


def test_learning_redraft_stays_pending_and_is_labelled(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "KNOWLEDGE_DIR", str(tmp_path))
    monkeypatch.setattr(main, "openai_client", FakeLearningClient(json.dumps({
        "topic": "Arrival timing",
        "applies_when": "A customer asks when to arrive.",
        "instruction": "Ask the customer to arrive at their booked appointment time.",
        "example_reply": "Please arrive at your booked time.",
    })))
    main._upsert_learned_information_entry({
        "id": "redraft-1", "topic": "arrival", "text": "Customers should arrive on time.",
        "scope": "shared", "review_status": "pending", "retrieval_enabled": False,
    })

    redrafted = main.redraft_learned_information_entry("redraft-1")

    assert redrafted["review_source"] == "ai-redrafted"
    assert redrafted["review_status"] == "pending"
    assert redrafted["retrieval_enabled"] is False
    assert "Ask the customer to arrive" in redrafted["text"]


def test_learning_draft_rejects_literal_urls(monkeypatch):
    monkeypatch.setattr(main, "openai_client", FakeLearningClient(json.dumps({
        "topic": "Booking link",
        "applies_when": "A customer asks for a booking link.",
        "instruction": "Send https://example.com.",
        "example_reply": "https://example.com",
    })))

    with pytest.raises(main.HTTPException, match="literal URL"):
        main.generate_manual_learning("Booking link", "Send the booking link.")


def test_redraft_all_only_processes_pending_entries(monkeypatch):
    monkeypatch.setattr(main, "list_learned_information", lambda: [
        {"id": "pending", "review_status": "pending"},
        {"id": "approved", "review_status": "approved"},
    ])
    processed = []
    monkeypatch.setattr(main, "redraft_learned_information_entry", lambda entry_id: processed.append(entry_id) or {})

    assert main.redraft_all_pending_learned_information() == {"processed": 1, "failed": 0}
    assert processed == ["pending"]


def test_manual_learning_fails_closed_when_ai_is_unavailable(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "openai_client", None)
    monkeypatch.setattr(main, "KNOWLEDGE_DIR", str(tmp_path))

    with pytest.raises(main.HTTPException) as exc_info:
        main.create_manual_learning(main.ManualLearningInput(
            topic="a topic",
            guidance="some guidance",
        ))

    assert exc_info.value.status_code == 503
    assert not (tmp_path / main.LEARNED_INFORMATION_FILENAME).exists()


def test_manual_learning_saves_nothing_for_invalid_ai_json(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "openai_client", FakeLearningClient("not valid json"))
    monkeypatch.setattr(main, "KNOWLEDGE_DIR", str(tmp_path))

    with pytest.raises(main.HTTPException) as exc_info:
        main.create_manual_learning(main.ManualLearningInput(
            topic="a topic",
            guidance="some guidance",
        ))

    assert exc_info.value.status_code == 502
    assert not (tmp_path / main.LEARNED_INFORMATION_FILENAME).exists()



def test_public_webpage_toggle_and_guarding(monkeypatch, tmp_path):
    import base64
    from fastapi.testclient import TestClient
    from backend.schemas.domain import SettingsUpdateInput
    import backend.services.settings_service as ss

    webpage_path = tmp_path / "public_webpage.json"
    monkeypatch.setattr(ss, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "PUBLIC_WEBPAGE_PATH", str(webpage_path))

    # Defaults to True
    assert ss.load_public_webpage_enabled() is True

    # Disable via update_settings
    main.update_settings(SettingsUpdateInput(publicWebpageEnabled=False))
    assert ss.load_public_webpage_enabled() is False

    client = TestClient(main.app)

    # When disabled, unauthenticated public landing page returns 503
    res_landing = client.get("/")
    assert res_landing.status_code == 503
    assert "Website is currently offline" in res_landing.text

    res_booking = client.get("/booking")
    assert res_booking.status_code == 503

    # Admin with valid auth can still access
    auth_header = {"Authorization": "Basic " + base64.b64encode(b"admin:testpass").decode()}
    monkeypatch.setattr(main, "AUTH_PASSWORD", "testpass")
    res_admin = client.get("/settings", headers=auth_header)
    assert res_admin.status_code != 503

    # Re-enable via dedicated endpoint
    res_enable = client.post("/api/settings/webpage", json={"enabled": True}, headers=auth_header)
    assert res_enable.status_code == 200
    assert ss.load_public_webpage_enabled() is True


def test_http_first_contact_autoresponder_primary_only_preserves_secondary(monkeypatch, tmp_path):
    import base64
    from fastapi.testclient import TestClient

    settings_path = tmp_path / "first_contact_autoresponder.json"
    settings_path.write_text(json.dumps({
        "accounts": {
            "primary": {
                "enabled": False,
                "cooldownDays": 30,
                "delaySeconds": 0,
                "message": "",
            },
            "secondary": {
                "enabled": True,
                "cooldownDays": 7,
                "delaySeconds": 15,
                "message": "Existing secondary greeting",
            },
        }
    }), encoding="utf-8")
    monkeypatch.setattr(main, "FIRST_CONTACT_AUTORESPONDER_PATH", str(settings_path))
    monkeypatch.setattr(main, "AUTH_PASSWORD", "testpass")

    client = TestClient(main.app)
    auth_header = {"Authorization": "Basic " + base64.b64encode(b"admin:testpass").decode()}

    post_res = client.post(
        "/api/settings/first-contact-autoresponder",
        json={
            "accounts": {
                "primary": {
                    "enabled": True,
                    "cooldownDays": 14,
                    "delaySeconds": 5,
                    "message": "Hello from Tori",
                }
            }
        },
        headers=auth_header,
    )
    assert post_res.status_code == 200
    post_body = post_res.json()
    assert post_body["status"] == "success"
    assert post_body["accounts"]["primary"] == {
        "enabled": True,
        "cooldownDays": 14,
        "delaySeconds": 5,
        "message": "Hello from Tori",
    }

    get_res = client.get("/api/settings/first-contact-autoresponder", headers=auth_header)
    assert get_res.status_code == 200
    get_body = get_res.json()
    assert get_body["enabled"] is True
    assert get_body["cooldownDays"] == 14
    assert get_body["delaySeconds"] == 5
    assert get_body["message"] == "Hello from Tori"
    assert get_body["accounts"]["primary"] == {
        "enabled": True,
        "cooldownDays": 14,
        "delaySeconds": 5,
        "message": "Hello from Tori",
    }
    assert get_body["accounts"]["secondary"] == {
        "enabled": True,
        "cooldownDays": 7,
        "delaySeconds": 15,
        "message": "Existing secondary greeting",
    }


def test_http_first_contact_autoresponder_rejects_invalid_accounts_without_wiping(monkeypatch, tmp_path):
    import base64
    from fastapi.testclient import TestClient

    settings_path = tmp_path / "first_contact_autoresponder.json"
    initial_primary = {
        "enabled": True,
        "cooldownDays": 14,
        "delaySeconds": 5,
        "message": "Keep my greeting",
    }
    settings_path.write_text(json.dumps({
        "accounts": {
            "primary": initial_primary,
        }
    }), encoding="utf-8")
    monkeypatch.setattr(main, "FIRST_CONTACT_AUTORESPONDER_PATH", str(settings_path))
    monkeypatch.setattr(main, "AUTH_PASSWORD", "testpass")

    client = TestClient(main.app)
    auth_header = {"Authorization": "Basic " + base64.b64encode(b"admin:testpass").decode()}

    bad_unknown = client.post(
        "/api/settings/first-contact-autoresponder",
        json={
            "accounts": {
                "unknown": {
                    "enabled": True,
                    "cooldownDays": 10,
                    "delaySeconds": 2,
                    "message": "Should fail",
                }
            }
        },
        headers=auth_header,
    )
    assert bad_unknown.status_code == 422

    bad_empty = client.post(
        "/api/settings/first-contact-autoresponder",
        json={"accounts": {}},
        headers=auth_header,
    )
    assert bad_empty.status_code == 422

    get_res = client.get("/api/settings/first-contact-autoresponder", headers=auth_header)
    assert get_res.status_code == 200
    assert get_res.json()["accounts"]["primary"] == initial_primary
