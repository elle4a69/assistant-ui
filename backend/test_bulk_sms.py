import base64
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import main
from backend.services import bulk_sms_service


def _basic_auth(username: str = "admin", password: str = "bulk-sms-test-password") -> dict[str, str]:
    token = base64.b64encode(f"{username}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def _setup_test_env(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    main.Base.metadata.create_all(engine)
    testing_session = sessionmaker(bind=engine)

    def override_db():
        db = testing_session()
        try:
            yield db
        finally:
            db.close()

    main.app.dependency_overrides[main.get_db] = override_db
    monkeypatch.setattr(main, "SessionLocal", testing_session)
    monkeypatch.setattr(main, "AUTH_PASSWORD", "bulk-sms-test-password")
    monkeypatch.setattr(main, "AUTO_REPLY_GLOBAL_ENABLED", False)

    sent = []
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_sms",
        lambda phone, text, idempotency_key=None, account_key="primary": (
            sent.append((phone, text, idempotency_key, account_key))
            or {"status": "success", "gatewayMessageId": f"gw-{len(sent)}"}
        ),
    )
    monkeypatch.setattr(main.mobilemessage_service, "delivery_error", lambda _result: None)
    monkeypatch.setattr(
        main.mobilemessage_service,
        "matched_account_key_for_inbound_number",
        lambda _to: "primary",
    )
    return testing_session, sent


def test_bulk_sms_unlimited_dedup_validation_and_idempotency(monkeypatch):
    testing_session, sent = _setup_test_env(monkeypatch)
    try:
        client = TestClient(main.app)

        # >100 recipients (120 unique + 1 duplicate)
        raw_recipients = [f"0412345{idx:03d}" for idx in range(120)] + ["+61412345000"]
        payload = {
            "recipients": raw_recipients,
            "message": "Spring special update.",
            "smsAccountKey": "secondary",
            "clientRequestId": "bulk-unlimited-1",
            "ratePerMinute": 30,
        }
        resp = client.post("/api/settings/bulk-sms", headers=_basic_auth(), json=payload)
        assert resp.status_code == 200
        body = resp.json()
        assert body["duplicate"] is False
        assert body["totalRecipients"] == 120
        assert body["status"] == "running"
        assert body["includeOptOutFooter"] is True
        assert body["hideFromThread"] is True
        assert body["renderedMessage"] == "Spring special update.\n\nReply STOP to opt out"
        assert len(sent) == 0  # Enqueued for background pacing, not sent synchronously

        # Idempotent retry on same clientRequestId
        retry = client.post("/api/settings/bulk-sms", headers=_basic_auth(), json=payload)
        assert retry.status_code == 200
        retry_body = retry.json()
        assert retry_body["duplicate"] is True
        assert retry_body["id"] == body["id"]
        assert retry_body["totalRecipients"] == 120

        # Invalid positions capped at 20 in 422 error detail
        invalids = [f"bad-{i}" for i in range(25)]
        bad_resp = client.post(
            "/api/settings/bulk-sms",
            headers=_basic_auth(),
            json={**payload, "recipients": invalids, "clientRequestId": "bulk-bad-1"},
        )
        assert bad_resp.status_code == 422
        assert "... and 5 more" in bad_resp.json()["detail"]

        with testing_session() as db:
            assert db.query(main.BulkSmsCampaign).count() == 1
            assert db.query(main.BulkSmsRecipient).count() == 120
    finally:
        main.app.dependency_overrides.clear()


def test_bulk_sms_opt_out_footer_and_length_validation(monkeypatch):
    _setup_test_env(monkeypatch)
    try:
        client = TestClient(main.app)

        # Already contains "reply stop" (case-insensitive) -> no duplicate footer
        r1 = client.post(
            "/api/settings/bulk-sms",
            headers=_basic_auth(),
            json={
                "recipients": ["0412345678"],
                "message": "Hello! Reply STOP to unsubscribe.",
                "clientRequestId": "footer-dedup-1",
                "includeOptOutFooter": True,
            },
        )
        assert r1.status_code == 200
        assert r1.json()["renderedMessage"] == "Hello! Reply STOP to unsubscribe."

        # includeOptOutFooter=False -> no footer appended
        r2 = client.post(
            "/api/settings/bulk-sms",
            headers=_basic_auth(),
            json={
                "recipients": ["0412345678"],
                "message": "Plain update",
                "clientRequestId": "footer-off-1",
                "includeOptOutFooter": False,
            },
        )
        assert r2.status_code == 200
        assert r2.json()["renderedMessage"] == "Plain update"

        # 1595 chars + 23-char footer > 1600 -> 422
        r3 = client.post(
            "/api/settings/bulk-sms",
            headers=_basic_auth(),
            json={
                "recipients": ["0412345678"],
                "message": "A" * 1595,
                "clientRequestId": "footer-too-long-1",
                "includeOptOutFooter": True,
            },
        )
        assert r3.status_code == 422
    finally:
        main.app.dependency_overrides.clear()


def test_bulk_sms_rate_limiting_hide_from_thread_and_echo_suppression(monkeypatch):
    testing_session, sent = _setup_test_env(monkeypatch)
    try:
        client = TestClient(main.app)
        resp = client.post(
            "/api/settings/bulk-sms",
            headers=_basic_auth(),
            json={
                "recipients": ["0412345678", "0412345679"],
                "message": "Hidden campaign message",
                "smsAccountKey": "primary",
                "clientRequestId": "rate-hide-1",
                "ratePerMinute": 6,  # 10s interval
                "hideFromThread": True,
            },
        )
        assert resp.status_code == 200
        campaign_id = resp.json()["id"]

        # First tick dispatches 1st recipient
        assert bulk_sms_service.process_bulk_sms_tick() == 1
        assert len(sent) == 1
        first_sent_phone = sent[0][0]
        assert first_sent_phone in {"+61412345678", "+61412345679"}
        assert sent[0][1] == "Hidden campaign message\n\nReply STOP to opt out"

        # Immediate second tick respects rate limit -> 0 dispatched
        assert bulk_sms_service.process_bulk_sms_tick() == 0
        assert len(sent) == 1

        # No Thread/Message/ThreadEvent created because hideFromThread=True
        with testing_session() as db:
            assert db.query(main.Thread).count() == 0
            assert db.query(main.Message).count() == 0
            assert db.query(main.ThreadEvent).count() == 0

        # Outbound echo webhook arrives for first_sent_phone even though thread is None
        echo_resp = client.post(
            "/webhooks/sms",
            json={
                "from": first_sent_phone,
                "to": "+61400000000",
                "body": "Hidden campaign message\n\nReply STOP to opt out",
                "message_id": "echo-bulk-1",
            },
        )
        assert echo_resp.status_code == 200
        assert echo_resp.json() == {"status": "ignored", "reason": "outbound_echo"}
        with testing_session() as db:
            assert db.query(main.Thread).count() == 0

        # Advance last_sent_at and next_send_at into the past -> 2nd recipient dispatches and campaign completes
        with testing_session() as db:
            now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
            c = db.query(main.BulkSmsCampaign).filter(main.BulkSmsCampaign.id == campaign_id).first()
            c.last_sent_at = now_utc - timedelta(seconds=11)
            c.next_send_at = now_utc - timedelta(seconds=1)
            db.commit()

        assert bulk_sms_service.process_bulk_sms_tick() == 1
        assert len(sent) == 2
        assert {sent[0][0], sent[1][0]} == {"+61412345678", "+61412345679"}

        detail = client.get(f"/api/settings/bulk-sms/campaigns/{campaign_id}", headers=_basic_auth())
        assert detail.status_code == 200
        assert detail.json()["status"] == "completed"
        assert detail.json()["sentCount"] == 2
        assert detail.json()["pendingCount"] == 0
    finally:
        main.app.dependency_overrides.clear()


def test_bulk_sms_hide_from_thread_false_records_thread_and_event(monkeypatch):
    testing_session, sent = _setup_test_env(monkeypatch)
    try:
        client = TestClient(main.app)
        resp = client.post(
            "/api/settings/bulk-sms",
            headers=_basic_auth(),
            json={
                "recipients": ["0412345678"],
                "message": "Visible campaign message",
                "smsAccountKey": "secondary",
                "clientRequestId": "visible-1",
                "hideFromThread": False,
            },
        )
        assert resp.status_code == 200
        assert bulk_sms_service.process_bulk_sms_tick() == 1
        assert len(sent) == 1
        with testing_session() as db:
            assert db.query(main.Thread).count() == 1
            msg = db.query(main.Message).filter(main.Message.role == "agent").first()
            assert msg is not None
            assert msg.text == "Visible campaign message\n\nReply STOP to opt out"
            assert db.query(main.ThreadEvent).filter(main.ThreadEvent.type == "bulk-sms-sent").count() == 1
    finally:
        main.app.dependency_overrides.clear()


def test_bulk_sms_scheduled_start_and_hobart_daily_window(monkeypatch):
    _setup_test_env(monkeypatch)
    try:
        client = TestClient(main.app)
        hobart_tz = ZoneInfo("Australia/Hobart")

        # Invalid window validation
        bad_win = client.post(
            "/api/settings/bulk-sms",
            headers=_basic_auth(),
            json={
                "recipients": ["0412345678"],
                "message": "Window test",
                "clientRequestId": "win-bad-1",
                "windowStartTime": "18:00",
                "windowEndTime": "09:00",
            },
        )
        assert bad_win.status_code == 422

        # Schedule 1 hour in the future in naive Australia/Hobart
        fixed_now_utc = datetime(2026, 6, 15, 0, 0, 0)  # 10:00 AM Australia/Hobart (AEST UTC+10)
        monkeypatch.setattr(bulk_sms_service, "_now_utc", lambda: fixed_now_utc)

        future_hobart = (fixed_now_utc.replace(tzinfo=timezone.utc).astimezone(hobart_tz) + timedelta(hours=1)).strftime(
            "%Y-%m-%dT%H:%M"
        )
        resp = client.post(
            "/api/settings/bulk-sms",
            headers=_basic_auth(),
            json={
                "recipients": ["0412345678"],
                "message": "Windowed scheduled message",
                "clientRequestId": "win-sched-1",
                "scheduledStartAt": future_hobart,
                "windowStartTime": "09:00",
                "windowEndTime": "10:30",  # 11:00 Hobart will be outside this window!
            },
        )
        assert resp.status_code == 200
        cid = resp.json()["id"]
        assert resp.json()["status"] == "scheduled"

        # Tick at 10:00 Hobart -> still scheduled
        assert bulk_sms_service.process_bulk_sms_tick() == 0

        # Advance to 11:05 Hobart (past scheduledStartAt, but outside 09:00..10:30 window) -> waiting_window
        monkeypatch.setattr(bulk_sms_service, "_now_utc", lambda: datetime(2026, 6, 15, 1, 5, 0))
        assert bulk_sms_service.process_bulk_sms_tick() == 0
        detail = client.get(f"/api/settings/bulk-sms/campaigns/{cid}", headers=_basic_auth())
        assert detail.json()["status"] == "waiting_window"

        # Advance to next day 09:15 Hobart (2026-06-15 23:15 UTC) -> inside window -> dispatches!
        monkeypatch.setattr(bulk_sms_service, "_now_utc", lambda: datetime(2026, 6, 15, 23, 15, 0))
        assert bulk_sms_service.process_bulk_sms_tick() == 1
        detail2 = client.get(f"/api/settings/bulk-sms/campaigns/{cid}", headers=_basic_auth())
        assert detail2.json()["status"] == "completed"
    finally:
        main.app.dependency_overrides.clear()


def test_bulk_sms_inbound_opt_out_and_no_false_positives(monkeypatch):
    testing_session, sent = _setup_test_env(monkeypatch)
    try:
        client = TestClient(main.app)

        # 1. Inbound "STOP" with no prior thread -> opt-out recorded, no thread/blocked contact created, confirmation sent
        stop_resp = client.post(
            "/webhooks/sms",
            json={
                "from": "0412 345 678",
                "to": "+61400000000",
                "body": "  STOP! ",
                "message_id": "in-stop-1",
            },
        )
        assert stop_resp.status_code == 200
        assert stop_resp.json() == {"status": "success", "bulk_sms_opted_out": True}
        assert len(sent) == 1
        assert sent[0][0] == "+61412345678"
        assert sent[0][1] == "You've been opted out of bulk messages."

        with testing_session() as db:
            assert db.query(main.BulkSmsOptOut).count() == 1
            assert db.query(main.BlockedContact).count() == 0
            assert db.query(main.Thread).count() == 0

        # Echo of confirmation SMS within 300s is suppressed
        echo_conf = client.post(
            "/webhooks/sms",
            json={
                "from": "+61412345678",
                "to": "+61400000000",
                "body": "You've been opted out of bulk messages.",
                "message_id": "in-stop-echo-1",
            },
        )
        assert echo_conf.status_code == 200
        assert echo_conf.json() == {"status": "ignored", "reason": "outbound_echo"}

        # 2. Normal booking inquiry from the SAME opted-out customer still creates a normal thread
        normal_resp = client.post(
            "/webhooks/sms",
            json={
                "from": "+61412345678",
                "to": "+61400000000",
                "body": "can I stop by at 3 for a massage?",
                "message_id": "in-normal-1",
            },
        )
        assert normal_resp.status_code == 200
        assert normal_resp.json().get("bulk_sms_opted_out") is None
        with testing_session() as db:
            assert db.query(main.Thread).count() == 1

        # 3. False-positive check: "cancel my 5pm booking" must NOT opt out
        cancel_resp = client.post(
            "/webhooks/sms",
            json={
                "from": "+61412345679",
                "to": "+61400000000",
                "body": "cancel my 5pm booking",
                "message_id": "in-cancel-1",
            },
        )
        assert cancel_resp.status_code == 200
        assert cancel_resp.json().get("bulk_sms_opted_out") is None

        # 4. Existing thread + "OPT OUT" -> records ThreadEvent("bulk-sms-opted-out") without marking unread
        opt_out_existing = client.post(
            "/webhooks/sms",
            json={
                "from": "+61412345679",
                "to": "+61400000000",
                "body": "Opt-Out",
                "message_id": "in-optout-2",
            },
        )
        assert opt_out_existing.status_code == 200
        assert opt_out_existing.json() == {"status": "success", "bulk_sms_opted_out": True}
        with testing_session() as db:
            assert db.query(main.ThreadEvent).filter(main.ThreadEvent.type == "bulk-sms-opted-out").count() == 1
    finally:
        main.app.dependency_overrides.clear()


def test_bulk_sms_pre_mark_and_mid_campaign_opt_out_skip(monkeypatch):
    testing_session, sent = _setup_test_env(monkeypatch)
    try:
        client = TestClient(main.app)

        # Pre-register +61412345678 as opted out and +61412345679 as blocked
        add_opt = client.post(
            "/api/settings/bulk-sms/opt-outs",
            headers=_basic_auth(),
            json={"phone": "0412345678", "smsAccountKey": "primary", "reason": "Requested by phone"},
        )
        assert add_opt.status_code == 200

        with testing_session() as db:
            db.add(
                main.BlockedContact(
                    sms_account_key="primary",
                    customer_phone="+61412345679",
                )
            )
            db.commit()

        resp = client.post(
            "/api/settings/bulk-sms",
            headers=_basic_auth(),
            json={
                "recipients": ["0412345678", "0412345679", "0412345680", "0412345681"],
                "message": "Mid-campaign skip test",
                "clientRequestId": "skip-mid-1",
                "ratePerMinute": 6,
            },
        )
        assert resp.status_code == 200
        cid = resp.json()["id"]
        assert resp.json()["skippedCount"] == 2
        assert resp.json()["pendingCount"] == 2

        # Mid-campaign opt-out of 0412345680 before tick runs
        client.post(
            "/api/settings/bulk-sms/opt-outs",
            headers=_basic_auth(),
            json={"phone": "0412345680", "smsAccountKey": "primary"},
        )

        # Single tick skips 0412345680 without consuming rate-limit slot and immediately sends 0412345681
        assert bulk_sms_service.process_bulk_sms_tick() == 1
        assert len(sent) == 1
        assert sent[0][0] == "+61412345681"

        detail = client.get(f"/api/settings/bulk-sms/campaigns/{cid}", headers=_basic_auth()).json()
        assert detail["status"] == "completed"
        assert detail["sentCount"] == 1
        assert detail["skippedCount"] == 3

        # Delete opt-out
        del_opt = client.delete(
            "/api/settings/bulk-sms/opt-outs?smsAccountKey=primary&phone=0412345680",
            headers=_basic_auth(),
        )
        assert del_opt.status_code == 200
    finally:
        main.app.dependency_overrides.clear()


def test_bulk_sms_pause_resume_cancel_retry_failed_and_crash_recovery(monkeypatch):
    testing_session, sent = _setup_test_env(monkeypatch)
    try:
        client = TestClient(main.app)

        # Fail delivery on first recipient, succeed on retry
        should_fail = {"flag": True}
        monkeypatch.setattr(
            main.mobilemessage_service,
            "delivery_error",
            lambda _res: "Gateway offline" if should_fail["flag"] else None,
        )

        resp = client.post(
            "/api/settings/bulk-sms",
            headers=_basic_auth(),
            json={
                "recipients": ["0412345678", "0412345679"],
                "message": "Control lifecycle test",
                "clientRequestId": "lifecycle-1",
                "ratePerMinute": 30,
            },
        )
        cid = resp.json()["id"]

        # Pause -> 200, then pause again -> 409
        assert client.post(f"/api/settings/bulk-sms/campaigns/{cid}/pause", headers=_basic_auth()).status_code == 200
        assert client.post(f"/api/settings/bulk-sms/campaigns/{cid}/pause", headers=_basic_auth()).status_code == 409
        assert bulk_sms_service.process_bulk_sms_tick() == 0

        # Resume -> 200, then resume again -> 409
        assert client.post(f"/api/settings/bulk-sms/campaigns/{cid}/resume", headers=_basic_auth()).status_code == 200
        assert client.post(f"/api/settings/bulk-sms/campaigns/{cid}/resume", headers=_basic_auth()).status_code == 409

        # 1st tick fails one recipient; simulate server crash leaving the remaining pending recipient in 'sending'
        assert bulk_sms_service.process_bulk_sms_tick() == 1
        with testing_session() as db:
            r2 = (
                db.query(main.BulkSmsRecipient)
                .filter(
                    main.BulkSmsRecipient.campaign_id == cid,
                    main.BulkSmsRecipient.status == "pending",
                )
                .first()
            )
            assert r2 is not None
            r2.status = "sending"
            db.commit()

        assert bulk_sms_service.recover_interrupted_bulk_sms_recipients() == 1
        detail = client.get(f"/api/settings/bulk-sms/campaigns/{cid}", headers=_basic_auth()).json()
        assert detail["status"] == "completed_with_failures"
        assert detail["failedCount"] == 2

        # Retry failed -> moves failed back to pending, clears error, runs with success
        should_fail["flag"] = False
        retry_resp = client.post(f"/api/settings/bulk-sms/campaigns/{cid}/retry-failed", headers=_basic_auth())
        assert retry_resp.status_code == 200
        assert retry_resp.json()["status"] == "running"

        assert bulk_sms_service.process_bulk_sms_tick() == 1
        # Cancel remaining recipient
        cancel_resp = client.post(f"/api/settings/bulk-sms/campaigns/{cid}/cancel", headers=_basic_auth())
        assert cancel_resp.status_code == 200
        assert cancel_resp.json()["status"] == "cancelled"
        assert cancel_resp.json()["skippedCount"] == 1
        assert cancel_resp.json()["sentCount"] == 1
    finally:
        main.app.dependency_overrides.clear()


def test_bulk_sms_admin_only_rbac(monkeypatch, tmp_path):
    _setup_test_env(monkeypatch)
    monkeypatch.setattr(main, "USER_APP_CONFIG_PATH", str(tmp_path / "user_app_config.json"))
    try:
        client = TestClient(main.app)
        # Unauthenticated -> 401
        assert client.get("/api/settings/bulk-sms/campaigns").status_code == 401
        assert client.get("/api/settings/bulk-sms/opt-outs").status_code == 401

        # Enable user account via settings and log in as user -> 403
        main.save_user_app_config({
            "userEnabled": True,
            "userUsername": "staff",
            "userPassword": "staff-pass-123",
        })

        user_client = TestClient(main.app)
        assert user_client.post(
            "/api/auth/login",
            json={"username": "staff", "password": "staff-pass-123"},
        ).status_code == 200
        assert user_client.get("/api/settings/bulk-sms/campaigns").status_code == 403
        assert user_client.post("/api/settings/bulk-sms/opt-outs", json={"phone": "0412345678"}).status_code == 403
    finally:
        main.app.dependency_overrides.clear()


def test_build_recent_bulk_campaign_context_direct_general_and_empty(monkeypatch):
    testing_session, _sent = _setup_test_env(monkeypatch)
    try:
        with testing_session() as db:
            # No campaigns -> empty string
            assert bulk_sms_service.build_recent_bulk_campaign_context(db, "primary", "0412345678") == ""

            now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
            sent_at_utc = now_utc - timedelta(hours=2)
            expected_ts = (
                sent_at_utc.replace(tzinfo=timezone.utc)
                .astimezone(ZoneInfo("Australia/Hobart"))
                .strftime("%a %d %b at %I:%M %p")
            )

            campaign = main.BulkSmsCampaign(
                id="camp-ctx-1",
                client_request_id="req-ctx-1",
                sms_account_key="primary",
                message="Spring promo: 20% off facials this week!",
                rendered_message="Spring promo: 20% off facials this week!\n\nReply STOP to opt out",
                include_opt_out_footer=True,
                hide_from_thread=True,
                rate_per_minute=6,
                status="completed",
                total_recipients=1,
                sent_count=1,
                last_sent_at=sent_at_utc,
                created_at=sent_at_utc,
                updated_at=sent_at_utc,
            )
            recipient = main.BulkSmsRecipient(
                id="rec-ctx-1",
                campaign_id="camp-ctx-1",
                customer_phone="+61412345678",
                position=0,
                status="sent",
                sent_at=sent_at_utc,
            )
            db.add_all([campaign, recipient])
            db.commit()

            # Direct recipient match
            direct_ctx = bulk_sms_service.build_recent_bulk_campaign_context(db, "primary", "0412345678")
            assert "[Recent Outbound Bulk SMS Campaign Context]" in direct_ctx
            assert "You recently sent this customer the following message" in direct_ctx
            assert "Spring promo: 20% off facials this week!" in direct_ctx
            assert "Reply STOP to opt out" not in direct_ctx
            assert expected_ts in direct_ctx

            # Another phone on the same line -> general awareness note
            general_ctx = bulk_sms_service.build_recent_bulk_campaign_context(db, "primary", "0499888777")
            assert "[Recent Outbound Bulk SMS Campaign Context]" in general_ctx
            assert "this specific number was not matched as a direct recipient" in general_ctx
            assert "Spring promo: 20% off facials this week!" in general_ctx
            assert "Reply STOP to opt out" not in general_ctx
            assert expected_ts in general_ctx

            # Different account key -> empty string
            assert bulk_sms_service.build_recent_bulk_campaign_context(db, "secondary", "0412345678") == ""
    finally:
        main.app.dependency_overrides.clear()


def test_inbound_reply_to_hidden_bulk_campaign_skips_first_contact_and_injects_context(monkeypatch):
    from types import SimpleNamespace

    testing_session, sent = _setup_test_env(monkeypatch)
    captured_instructions = []

    class _StubResponses:
        def create(self, **kwargs):
            captured_instructions.append(kwargs.get("instructions", ""))
            return SimpleNamespace(output=[], output_text="Thanks for reaching out! We'd love to help with that.")

    class _StubOpenAI:
        responses = _StubResponses()

    monkeypatch.setattr(main, "AUTO_REPLY_GLOBAL_ENABLED", True)
    monkeypatch.setattr(main, "account_allows_conversational_ai", lambda _key: True)
    monkeypatch.setattr(
        main,
        "load_first_contact_autoresponder",
        lambda _key: {
            "enabled": True,
            "cooldownDays": 30,
            "delaySeconds": 0,
            "message": "Cold first-contact greeting",
        },
    )
    monkeypatch.setattr(main, "openai_client", _StubOpenAI())

    try:
        with testing_session() as db:
            now_utc = datetime.now(timezone.utc).replace(tzinfo=None)
            sent_at_utc = now_utc - timedelta(minutes=20)
            db.add_all([
                main.BulkSmsCampaign(
                    id="camp-reply-1",
                    client_request_id="req-reply-1",
                    sms_account_key="primary",
                    message="Hi! We have last-minute Friday slots open.",
                    rendered_message="Hi! We have last-minute Friday slots open.\n\nReply STOP to opt out",
                    include_opt_out_footer=True,
                    hide_from_thread=True,
                    rate_per_minute=6,
                    status="completed",
                    total_recipients=1,
                    sent_count=1,
                    last_sent_at=sent_at_utc,
                    created_at=sent_at_utc,
                    updated_at=sent_at_utc,
                ),
                main.BulkSmsRecipient(
                    id="rec-reply-1",
                    campaign_id="camp-reply-1",
                    customer_phone="+61412345678",
                    position=0,
                    status="sent",
                    sent_at=sent_at_utc,
                ),
            ])
            db.commit()

        client = TestClient(main.app)
        resp = client.post(
            "/webhooks/sms",
            json={
                "from": "0412345678",
                "to": "61400000000",
                "body": "Ooh yes please, tell me more about it!",
                "message_id": "inbound-campaign-reply-1",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body.get("first_contact_auto_reply") is not True
        assert len(captured_instructions) == 1
        assert "[Recent Outbound Bulk SMS Campaign Context]" in captured_instructions[0]
        assert "Hi! We have last-minute Friday slots open." in captured_instructions[0]
        assert "Reply STOP to opt out" not in captured_instructions[0]
        with testing_session() as db:
            sys_msgs = db.query(main.Message).filter(main.Message.role == "system").all()
            assert any("Thanks for reaching out! We'd love to help with that." in m.text for m in sys_msgs)
    finally:
        main.app.dependency_overrides.clear()


def test_compute_jittered_interval_seconds_bounds_and_variance():
    samples_6 = [bulk_sms_service._compute_jittered_interval_seconds(6) for _ in range(200)]
    assert all(7.0 <= delay <= 13.0 for delay in samples_6)
    assert len(set(samples_6)) > 1

    samples_30 = [bulk_sms_service._compute_jittered_interval_seconds(30) for _ in range(200)]
    assert all(1.1 <= delay <= 2.9 for delay in samples_30)
    assert all(delay >= 1.0 for delay in samples_30)
    assert len(set(samples_30)) > 1


def test_bulk_sms_tick_persists_and_honors_exact_jittered_next_send_at(monkeypatch):
    testing_session, sent = _setup_test_env(monkeypatch)
    try:
        client = TestClient(main.app)
        t0 = datetime(2026, 6, 15, 2, 0, 0)
        current_time = {"now": t0}
        jitter_calls = []

        monkeypatch.setattr(bulk_sms_service, "_now_utc", lambda: current_time["now"])

        def _fake_jitter(rate_per_minute: int) -> float:
            jitter_calls.append(rate_per_minute)
            return 12.4

        monkeypatch.setattr(bulk_sms_service, "_compute_jittered_interval_seconds", _fake_jitter)

        resp = client.post(
            "/api/settings/bulk-sms",
            headers=_basic_auth(),
            json={
                "recipients": ["0412345678", "0412345679"],
                "message": "Jitter pacing test",
                "smsAccountKey": "primary",
                "clientRequestId": "jitter-pacing-1",
                "ratePerMinute": 6,
            },
        )
        assert resp.status_code == 200
        campaign_id = resp.json()["id"]

        # First tick dispatches 1st recipient and persists jittered next_send_at = t0 + 12.4s
        assert bulk_sms_service.process_bulk_sms_tick() == 1
        assert len(sent) == 1
        assert jitter_calls == [6]

        expected_next = t0 + timedelta(seconds=12.4)
        with testing_session() as db:
            c = db.query(main.BulkSmsCampaign).filter(main.BulkSmsCampaign.id == campaign_id).first()
            assert c.next_send_at == expected_next

        # Intermediate ticks before t0 + 12.4s (even past unjittered 10s!) must wait and NOT re-roll jitter
        for offset_sec in (5.0, 10.5, 12.3):
            current_time["now"] = t0 + timedelta(seconds=offset_sec)
            assert bulk_sms_service.process_bulk_sms_tick() == 0
            assert len(sent) == 1
            assert jitter_calls == [6]
            with testing_session() as db:
                c = db.query(main.BulkSmsCampaign).filter(main.BulkSmsCampaign.id == campaign_id).first()
                assert c.next_send_at == expected_next

        # At exact next_send_at (t0 + 12.4s), 2nd recipient dispatches and campaign completes (next_send_at = None)
        current_time["now"] = expected_next
        assert bulk_sms_service.process_bulk_sms_tick() == 1
        assert len(sent) == 2
        with testing_session() as db:
            c = db.query(main.BulkSmsCampaign).filter(main.BulkSmsCampaign.id == campaign_id).first()
            assert c.status == "completed"
            assert c.next_send_at is None
    finally:
        main.app.dependency_overrides.clear()


def test_is_bulk_sms_opt_out_message_natural_phrases_and_false_positive_guards():
    positive_cases = [
        "STOP",
        "  stop! ",
        "STOP ALL",
        "stopall",
        "UNSUBSCRIBE",
        "opt out",
        "opt-out",
        "optout",
        "please opt me out",
        "stop calling",
        "Stop messaging me please",
        "stop texting me",
        "stop contacting this number",
        "stop sending me texts",
        "stop sms",
        "stop texts",
        "stop messages",
        "quit texting",
        "quit messaging",
        "quit calling",
        "don't message me again",
        "don\u2019t message me anymore",
        "dont message",
        "do not message",
        "don't text me",
        "dont text me",
        "do not text",
        "don't call",
        "dont call",
        "do not call",
        "don't contact me",
        "do not contact this number",
        "never message me",
        "never text me again",
        "never call me",
        "never contact me",
        "no more messages",
        "no more texts",
        "no more sms",
        "no more calls",
        "please unsubscribe me",
        "unsubscribe from this",
        "take me off your list",
        "remove me from your list",
        "remove my number",
        "delete my number",
        "lose my number",
        "leave me alone",
        "do not disturb me",
        "put me on the do not call list",
        "add me to do not call",
        "put me on your dnc list",
    ]
    for phrase in positive_cases:
        assert bulk_sms_service.is_bulk_sms_opt_out_message(phrase) is True, f"Expected opt-out match for: {phrase!r}"

    negative_cases = [
        None,
        "",
        "   ",
        "I'll stop by at 4pm",
        "bus stop",
        "can't stop thinking about you",
        "message me the address",
        "call me when ready",
        "don't worry about it",
        "don't be late",
        "cancel my 3pm booking",
        "cancel",
        "don't send the address yet",
        "Hi, are you free today at 2pm?",
    ]
    for phrase in negative_cases:
        assert bulk_sms_service.is_bulk_sms_opt_out_message(phrase) is False, f"Unexpected opt-out match for: {phrase!r}"


def test_inbound_natural_opt_out_persists_and_skips_pending_campaign_recipients(monkeypatch):
    testing_session, sent = _setup_test_env(monkeypatch)
    monkeypatch.setattr(main, "AUTO_REPLY_GLOBAL_ENABLED", True)
    try:
        client = TestClient(main.app)

        # Create a campaign with two pending recipients on primary and one on secondary
        resp_primary = client.post(
            "/api/settings/bulk-sms",
            headers=_basic_auth(),
            json={
                "recipients": ["0412345678", "0412345679"],
                "message": "Weekend promo",
                "smsAccountKey": "primary",
                "clientRequestId": "natural-opt-out-primary",
                "ratePerMinute": 6,
            },
        )
        assert resp_primary.status_code == 200
        primary_cid = resp_primary.json()["id"]

        resp_secondary = client.post(
            "/api/settings/bulk-sms",
            headers=_basic_auth(),
            json={
                "recipients": ["0412345678"],
                "message": "Secondary line promo",
                "smsAccountKey": "secondary",
                "clientRequestId": "natural-opt-out-secondary",
                "ratePerMinute": 6,
            },
        )
        assert resp_secondary.status_code == 200
        secondary_cid = resp_secondary.json()["id"]

        # Inbound natural opt-out phrase on primary line
        inbound_resp = client.post(
            "/webhooks/sms",
            json={
                "from": "0412 345 678",
                "to": "+61400000000",
                "body": "Stop messaging me please!",
                "message_id": "in-natural-optout-1",
            },
        )
        assert inbound_resp.status_code == 200
        assert inbound_resp.json() == {"status": "success", "bulk_sms_opted_out": True}

        # Confirmation SMS sent, no AI reply sent
        assert len(sent) == 1
        assert sent[0][0] == "+61412345678"
        assert sent[0][1] == "You've been opted out of bulk messages."

        # Persisted in BulkSmsOptOut AND pending recipient immediately marked skipped_opted_out on primary only
        with testing_session() as db:
            opt_out = (
                db.query(main.BulkSmsOptOut)
                .filter(
                    main.BulkSmsOptOut.sms_account_key == "primary",
                    main.BulkSmsOptOut.customer_phone == "+61412345678",
                )
                .first()
            )
            assert opt_out is not None
            assert opt_out.source == "inbound_stop"
            assert opt_out.trigger_text == "Stop messaging me please!"

            primary_rec = (
                db.query(main.BulkSmsRecipient)
                .filter(
                    main.BulkSmsRecipient.campaign_id == primary_cid,
                    main.BulkSmsRecipient.customer_phone == "+61412345678",
                )
                .first()
            )
            assert primary_rec is not None
            assert primary_rec.status == "skipped_opted_out"

            other_rec = (
                db.query(main.BulkSmsRecipient)
                .filter(
                    main.BulkSmsRecipient.campaign_id == primary_cid,
                    main.BulkSmsRecipient.customer_phone == "+61412345679",
                )
                .first()
            )
            assert other_rec is not None
            assert other_rec.status == "pending"

            secondary_rec = (
                db.query(main.BulkSmsRecipient)
                .filter(
                    main.BulkSmsRecipient.campaign_id == secondary_cid,
                    main.BulkSmsRecipient.customer_phone == "+61412345678",
                )
                .first()
            )
            assert secondary_rec is not None
            assert secondary_rec.status == "pending"

        detail_before_tick = client.get(
            f"/api/settings/bulk-sms/campaigns/{primary_cid}",
            headers=_basic_auth(),
        ).json()
        assert detail_before_tick["skippedCount"] == 1
        assert detail_before_tick["pendingCount"] == 1

        # Running tick sends only to the remaining pending recipient on primary (and secondary)
        assert bulk_sms_service.process_bulk_sms_tick() == 2
        sent_phones_after_opt_out = [(p, acct) for p, _txt, _idem, acct in sent[1:]]
        assert ("+61412345679", "primary") in sent_phones_after_opt_out
        assert ("+61412345678", "primary") not in sent_phones_after_opt_out
        assert ("+61412345678", "secondary") in sent_phones_after_opt_out

        detail_after_tick = client.get(
            f"/api/settings/bulk-sms/campaigns/{primary_cid}",
            headers=_basic_auth(),
        ).json()
        assert detail_after_tick["status"] == "completed"
        assert detail_after_tick["sentCount"] == 1
        assert detail_after_tick["skippedCount"] == 1
    finally:
        main.app.dependency_overrides.clear()
