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

        # Advance last_sent_at by 11s -> 2nd recipient dispatches and campaign completes
        with testing_session() as db:
            c = db.query(main.BulkSmsCampaign).filter(main.BulkSmsCampaign.id == campaign_id).first()
            c.last_sent_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(seconds=11)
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
