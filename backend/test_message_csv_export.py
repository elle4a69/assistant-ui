import base64
import csv
import io
from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import main


def _basic_auth(password: str = "export-test-password") -> dict[str, str]:
    token = base64.b64encode(f"admin:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def _export_client(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    main.Base.metadata.create_all(engine)
    testing_session = sessionmaker(bind=engine)

    def override_db():
        with testing_session() as db:
            yield db

    main.app.dependency_overrides[main.get_db] = override_db
    monkeypatch.setattr(main, "AUTH_PASSWORD", "export-test-password")
    return TestClient(main.app), testing_session


def test_message_csv_export_requires_auth_and_safely_exports_all_thread_fields(monkeypatch):
    client, testing_session = _export_client(monkeypatch)
    now = datetime(2026, 8, 30, 12, 30, 0)
    try:
        with testing_session() as db:
            db.add_all([
                main.Thread(
                    id="conversation-1",
                    customer_phone="+61412345678",
                    sms_account_key="primary",
                    sla_due_at=now + timedelta(hours=1),
                ),
                main.Thread(
                    id="=unsafe-conversation",
                    customer_phone="@unsafe-contact",
                    sms_account_key="secondary",
                    sla_due_at=now + timedelta(hours=1),
                ),
            ])
            db.flush()
            db.add_all([
                main.Message(
                    id="message-1",
                    thread_id="conversation-1",
                    role="customer",
                    text='Hello, "team"\nSecond line',
                    at=now,
                ),
                main.Message(
                    id="message-2",
                    thread_id="=unsafe-conversation",
                    role="agent",
                    text="  =HYPERLINK(\"https://example.invalid\")",
                    at=now + timedelta(seconds=1),
                ),
            ])
            db.commit()

        assert client.get("/api/settings/messages/export.csv").status_code == 401

        response = client.get(
            "/api/settings/messages/export.csv",
            headers=_basic_auth(),
        )
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/csv")
        assert response.headers["content-disposition"].startswith(
            'attachment; filename="messages-export-'
        )
        rows = list(csv.DictReader(io.StringIO(response.text)))
        assert rows == [
            {
                "account_identifier": "primary",
                "timestamp": "2026-08-30T12:30:00Z",
                "direction": "inbound",
                "message_body": 'Hello, "team"\nSecond line',
                "conversation_reference": "conversation-1",
                "contact_reference": "'+61412345678",
            },
            {
                "account_identifier": "secondary",
                "timestamp": "2026-08-30T12:30:01Z",
                "direction": "outbound",
                "message_body": "'  =HYPERLINK(\"https://example.invalid\")",
                "conversation_reference": "'=unsafe-conversation",
                "contact_reference": "'@unsafe-contact",
            },
        ]
    finally:
        main.app.dependency_overrides.clear()


def test_message_csv_export_empty_dataset_returns_header_only(monkeypatch):
    client, _testing_session = _export_client(monkeypatch)
    try:
        response = client.get(
            "/api/settings/messages/export.csv",
            headers=_basic_auth(),
        )
        assert response.status_code == 200
        assert response.text == (
            "account_identifier,timestamp,direction,message_body,"
            "conversation_reference,contact_reference\r\n"
        )
    finally:
        main.app.dependency_overrides.clear()


def test_message_csv_export_filters_hobart_dates_keywords_sort_and_422(monkeypatch):
    client, testing_session = _export_client(monkeypatch)
    try:
        # 2026-08-30 in Australia/Hobart (AEST, UTC+10) is:
        #   [2026-08-29 14:00:00 UTC, 2026-08-30 14:00:00 UTC)
        with testing_session() as db:
            db.add_all([
                main.Thread(
                    id="thread-a",
                    customer_phone="+61411111111",
                    sms_account_key="primary",
                    sla_due_at=datetime(2026, 8, 30, 12, 0, 0),
                ),
                main.Thread(
                    id="thread-b",
                    customer_phone="+61422222222",
                    sms_account_key="secondary",
                    sla_due_at=datetime(2026, 8, 30, 12, 0, 0),
                ),
            ])
            db.flush()
            db.add_all([
                # Before Hobart 2026-08-30 (2026-08-29 13:59:59 UTC == 2026-08-29 23:59:59 Hobart)
                main.Message(
                    id="msg-before",
                    thread_id="thread-a",
                    role="customer",
                    text="Booking inquiry",
                    at=datetime(2026, 8, 29, 13, 59, 59),
                ),
                # Start boundary (2026-08-29 14:00:00 UTC == 2026-08-30 00:00:00 Hobart)
                main.Message(
                    id="msg-in-1",
                    thread_id="thread-a",
                    role="customer",
                    text="Weekend SPECIAL booking please",
                    at=datetime(2026, 8, 29, 14, 0, 0),
                ),
                # Excluded by excludeKeywords
                main.Message(
                    id="msg-excluded",
                    thread_id="thread-a",
                    role="agent",
                    text="Booking cancelled by customer",
                    at=datetime(2026, 8, 30, 1, 0, 0),
                ),
                # Included via second include keyword
                main.Message(
                    id="msg-in-2",
                    thread_id="thread-b",
                    role="customer",
                    text="Interested in promo rate",
                    at=datetime(2026, 8, 30, 13, 59, 59),
                ),
                # End exclusive boundary (2026-08-30 14:00:00 UTC == 2026-08-31 00:00:00 Hobart)
                main.Message(
                    id="msg-after",
                    thread_id="thread-a",
                    role="customer",
                    text="Booking follow up",
                    at=datetime(2026, 8, 30, 14, 0, 0),
                ),
            ])
            db.commit()

        res = client.get(
            "/api/settings/messages/export.csv",
            params={
                "startDate": "2026-08-30",
                "endDate": "2026-08-30",
                "includeKeywords": "booking\npromo",
                "excludeKeywords": "cancelled, spam",
                "sortOrder": "desc",
            },
            headers=_basic_auth(),
        )
        assert res.status_code == 200
        rows = list(csv.DictReader(io.StringIO(res.text)))
        assert [r["message_body"] for r in rows] == [
            "Interested in promo rate",
            "Weekend SPECIAL booking please",
        ]

        # Invalid date format -> 422
        bad_fmt = client.get(
            "/api/settings/messages/export.csv",
            params={"startDate": "30-08-2026"},
            headers=_basic_auth(),
        )
        assert bad_fmt.status_code == 422

        # startDate > endDate -> 422
        bad_range = client.get(
            "/api/settings/messages/export.csv",
            params={"startDate": "2026-08-31", "endDate": "2026-08-30"},
            headers=_basic_auth(),
        )
        assert bad_range.status_code == 422
    finally:
        main.app.dependency_overrides.clear()


def test_bulk_sms_audience_preview_filtering_dedup_exclusions_and_sort(monkeypatch):
    client, testing_session = _export_client(monkeypatch)
    try:
        with testing_session() as db:
            db.add_all([
                # Valid clean contact 1 (earlier)
                main.Thread(
                    id="t-clean-1",
                    customer_phone="0412 345 678",
                    sms_account_key="primary",
                    sla_due_at=datetime(2026, 8, 30, 12, 0, 0),
                ),
                # Valid clean contact 2 (later, non-canonical format)
                main.Thread(
                    id="t-clean-2",
                    customer_phone="61498765432",
                    sms_account_key="primary",
                    sla_due_at=datetime(2026, 8, 30, 12, 0, 0),
                ),
                # Contact with one matching include message and one exclude message -> contact-level exclusion
                main.Thread(
                    id="t-exclude-contact",
                    customer_phone="+61433333333",
                    sms_account_key="primary",
                    sla_due_at=datetime(2026, 8, 30, 12, 0, 0),
                ),
                # Opted out on primary
                main.Thread(
                    id="t-optout",
                    customer_phone="+61444444444",
                    sms_account_key="primary",
                    sla_due_at=datetime(2026, 8, 30, 12, 0, 0),
                ),
                # Blocked on primary
                main.Thread(
                    id="t-blocked",
                    customer_phone="+61455555555",
                    sms_account_key="primary",
                    sla_due_at=datetime(2026, 8, 30, 12, 0, 0),
                ),
                # Invalid AU mobile (landline / handle)
                main.Thread(
                    id="t-invalid-1",
                    customer_phone="0262001111",
                    sms_account_key="primary",
                    sla_due_at=datetime(2026, 8, 30, 12, 0, 0),
                ),
                # Secondary account thread (ignored when smsAccountKey=primary)
                main.Thread(
                    id="t-secondary",
                    customer_phone="+61466666666",
                    sms_account_key="secondary",
                    sla_due_at=datetime(2026, 8, 30, 12, 0, 0),
                ),
            ])
            db.flush()
            db.add_all([
                main.Message(
                    id="m-c1-1",
                    thread_id="t-clean-1",
                    role="customer",
                    text="Hi, I want a booking",
                    at=datetime(2026, 8, 30, 1, 0, 0),
                ),
                main.Message(
                    id="m-c1-2",
                    thread_id="t-clean-1",
                    role="agent",
                    text="Confirmed for Tuesday",
                    at=datetime(2026, 8, 30, 2, 0, 0),
                ),
                main.Message(
                    id="m-c2-1",
                    thread_id="t-clean-2",
                    role="customer",
                    text="Any promo available?",
                    at=datetime(2026, 8, 30, 5, 0, 0),
                ),
                # Outside date window (before 2026-08-30 Hobart)
                main.Message(
                    id="m-c2-old",
                    thread_id="t-clean-2",
                    role="customer",
                    text="Old message",
                    at=datetime(2026, 8, 29, 10, 0, 0),
                ),
                # Contact-level exclusion: message 1 matches include, message 2 matches exclude
                main.Message(
                    id="m-ex-1",
                    thread_id="t-exclude-contact",
                    role="customer",
                    text="Booking request",
                    at=datetime(2026, 8, 30, 3, 0, 0),
                ),
                main.Message(
                    id="m-ex-2",
                    thread_id="t-exclude-contact",
                    role="customer",
                    text="Please do not text me again (complaint)",
                    at=datetime(2026, 8, 30, 4, 0, 0),
                ),
                main.Message(
                    id="m-oo-1",
                    thread_id="t-optout",
                    role="customer",
                    text="Booking quote",
                    at=datetime(2026, 8, 30, 3, 0, 0),
                ),
                main.Message(
                    id="m-bl-1",
                    thread_id="t-blocked",
                    role="customer",
                    text="Booking quote",
                    at=datetime(2026, 8, 30, 3, 0, 0),
                ),
                main.Message(
                    id="m-inv-1",
                    thread_id="t-invalid-1",
                    role="customer",
                    text="Booking from landline",
                    at=datetime(2026, 8, 30, 3, 0, 0),
                ),
                main.Message(
                    id="m-inv-2",
                    thread_id="t-invalid-1",
                    role="agent",
                    text="Reply to landline",
                    at=datetime(2026, 8, 30, 3, 5, 0),
                ),
                main.Message(
                    id="m-sec-1",
                    thread_id="t-secondary",
                    role="customer",
                    text="Booking on secondary",
                    at=datetime(2026, 8, 30, 6, 0, 0),
                ),
            ])
            db.add(
                main.BulkSmsOptOut(
                    sms_account_key="primary",
                    customer_phone="+61444444444",
                    source="inbound_stop",
                )
            )
            # Opt-out on secondary should NOT affect primary preview
            db.add(
                main.BulkSmsOptOut(
                    sms_account_key="secondary",
                    customer_phone="+61412345678",
                    source="inbound_stop",
                )
            )
            db.add(
                main.BlockedContact(
                    sms_account_key="primary",
                    customer_phone="+61455555555",
                )
            )
            db.commit()

        # Default sortOrder=desc
        res = client.get(
            "/api/settings/bulk-sms/audience-preview",
            params={
                "startDate": "2026-08-30",
                "endDate": "2026-08-30",
                "includeKeywords": "booking, promo",
                "excludeKeywords": "complaint",
                "smsAccountKey": "primary",
            },
            headers=_basic_auth(),
        )
        assert res.status_code == 200
        body = res.json()
        assert body["totalMatchedMessages"] == 3
        assert body["totalCleanRecipients"] == 2
        assert body["excludedOptedOut"] == 1
        assert body["excludedBlocked"] == 1
        assert body["excludedInvalid"] == 1
        assert body["recipients"] == [
            {
                "phone": "+61498765432",
                "lastMessageAt": "2026-08-30T05:00:00Z",
                "messageCount": 1,
                "sampleText": "Any promo available?",
            },
            {
                "phone": "+61412345678",
                "lastMessageAt": "2026-08-30T02:00:00Z",
                "messageCount": 2,
                "sampleText": "Confirmed for Tuesday",
            },
        ]

        # sortOrder=asc reverses recipient order
        res_asc = client.get(
            "/api/settings/bulk-sms/audience-preview",
            params={
                "startDate": "2026-08-30",
                "endDate": "2026-08-30",
                "includeKeywords": "booking, promo",
                "excludeKeywords": "complaint",
                "sortOrder": "asc",
                "smsAccountKey": "primary",
            },
            headers=_basic_auth(),
        )
        assert res_asc.status_code == 200
        assert [r["phone"] for r in res_asc.json()["recipients"]] == [
            "+61412345678",
            "+61498765432",
        ]

        # Invalid date range -> 422
        bad = client.get(
            "/api/settings/bulk-sms/audience-preview",
            params={"startDate": "2026-09-02", "endDate": "2026-09-01"},
            headers=_basic_auth(),
        )
        assert bad.status_code == 422
    finally:
        main.app.dependency_overrides.clear()


def test_bulk_sms_audience_preview_admin_only_rbac(monkeypatch, tmp_path):
    client, _testing_session = _export_client(monkeypatch)
    monkeypatch.setattr(main, "USER_APP_CONFIG_PATH", str(tmp_path / "user_app_config.json"))
    try:
        # Unauthenticated -> 401
        assert client.get("/api/settings/bulk-sms/audience-preview").status_code == 401

        # Authenticated user role -> 403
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
        assert user_client.get("/api/settings/bulk-sms/audience-preview").status_code == 403
    finally:
        main.app.dependency_overrides.clear()
