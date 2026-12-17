import uuid
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

import mobilemessage_service
import main


def configured_mobilemessage(monkeypatch):
    monkeypatch.setattr(
        mobilemessage_service,
        "load_config",
        lambda: {
            "outboundProvider": "mobilemessage",
            "mobilemessageEnabled": True,
            "username": "user",
            "password": "pass",
            "sender": "",
            "enabled": True,
        },
    )
    monkeypatch.setattr(mobilemessage_service, "_resolved_sender", None)


def configured_android_gateway(monkeypatch, *, sim_number=None, enabled=True):
    monkeypatch.setattr(
        mobilemessage_service,
        "load_config",
        lambda: {
            "outboundProvider": "android_gateway",
            "androidGatewayEnabled": enabled,
            "androidGatewayUrl": "https://sms-gateway-hub.fly.dev",
            "androidGatewayUsername": "agw_user",
            "androidGatewayPassword": "agw_secret",
            "androidGatewaySimNumber": sim_number,
            "androidGatewayWebhookSecret": "",
            "mobilemessageEnabled": True,
            "username": "mm_user",
            "password": "mm_pass",
            "sender": "61400000010",
            "enabled": True,
        },
    )


def test_default_outbound_uses_android_gateway_with_uuid_id_and_optional_sim(monkeypatch):
    configured_android_gateway(monkeypatch, sim_number=2)
    send_response = Mock(ok=True, status_code=202)
    send_response.json.return_value = {
        "id": str(uuid.uuid5(uuid.NAMESPACE_URL, "reply-very-long-idempotency-key-exceeding-36-chars")),
        "state": "Pending",
        "recipients": [{"phoneNumber": "+61411111111", "state": "Pending"}],
    }
    post = Mock(return_value=send_response)
    monkeypatch.setattr(mobilemessage_service.requests, "post", post)

    result = mobilemessage_service.send_sms(
        "0411 111 111",
        "Hello via Android Gateway",
        idempotency_key="reply-very-long-idempotency-key-exceeding-36-chars",
    )

    assert result["status"] == "success"
    assert result["provider"] == "android_gateway"
    assert post.call_args.args[0] == "https://sms-gateway-hub.fly.dev/api/3rdparty/v1/message"
    sent_json = post.call_args.kwargs["json"]
    assert sent_json["phoneNumbers"] == ["+61411111111"]
    assert sent_json["message"] == "Hello via Android Gateway"
    assert sent_json["simNumber"] == 2
    assert len(sent_json["id"]) == 36
    uuid.UUID(sent_json["id"])


def test_android_gateway_omits_sim_number_when_none_and_fails_closed_on_failed_state(monkeypatch):
    configured_android_gateway(monkeypatch, sim_number=None)
    failed_response = Mock(ok=True, status_code=200)
    failed_response.json.return_value = {
        "state": "Processed",
        "recipients": [{"phoneNumber": "+61411111111", "state": "Failed", "error": "Radio off for +61411111111"}],
    }
    post = Mock(return_value=failed_response)
    monkeypatch.setattr(mobilemessage_service.requests, "post", post)

    result = mobilemessage_service.send_sms("+61411111111", "Hello")

    assert "simNumber" not in post.call_args.kwargs["json"]
    assert result["status"] == "error"
    err = mobilemessage_service.delivery_error(result)
    assert err is not None
    assert "+61411111111" not in err
    assert "[redacted-phone]" in err


def test_android_gateway_fails_closed_when_disabled_or_unconfigured(monkeypatch):
    configured_android_gateway(monkeypatch, enabled=False)
    res_disabled = mobilemessage_service.send_sms("+61411111111", "Hello")
    assert res_disabled["status"] == "error"
    assert "disabled" in mobilemessage_service.delivery_error(res_disabled).lower()

    monkeypatch.setattr(
        mobilemessage_service,
        "load_config",
        lambda: {"outboundProvider": "android_gateway", "androidGatewayEnabled": True, "androidGatewayUrl": ""},
    )
    res_unconf = mobilemessage_service.send_sms("+61411111111", "Hello")
    assert res_unconf["status"] == "error"
    assert "not configured" in mobilemessage_service.delivery_error(res_unconf).lower()


def test_mobilemessage_send_uses_default_registered_sender_and_idempotency_key(monkeypatch):
    configured_mobilemessage(monkeypatch)
    sender_response = Mock(ok=True)
    sender_response.json.return_value = {
        "results": [{"sender": "61400000000", "is_default": True}]
    }
    send_response = Mock(ok=True, status_code=200)
    send_response.json.return_value = {
        "status": "complete",
        "results": [{"status": "success", "message_id": "one"}],
    }
    monkeypatch.setattr(mobilemessage_service.requests, "get", Mock(return_value=sender_response))
    post = Mock(return_value=send_response)
    monkeypatch.setattr(mobilemessage_service.requests, "post", post)

    result = mobilemessage_service.send_sms("+61411111111", "Hello", idempotency_key="reply-1")

    assert result["status"] == "success"
    assert post.call_args.kwargs["json"]["messages"][0]["sender"] == "61400000000"
    assert post.call_args.kwargs["headers"] == {"Idempotency-Key": "reply-1"}


def test_http_200_with_rejected_message_is_an_error(monkeypatch):
    configured_mobilemessage(monkeypatch)
    monkeypatch.setattr(mobilemessage_service, "_resolved_sender", "61400000000")
    send_response = Mock(ok=True, status_code=200)
    send_response.json.return_value = {
        "status": "complete",
        "results": [{"status": "error", "error": "sender is required"}],
    }
    monkeypatch.setattr(mobilemessage_service.requests, "post", Mock(return_value=send_response))

    result = mobilemessage_service.send_sms("0411111111", "Hello")

    assert result["status"] == "error"
    assert mobilemessage_service.delivery_error(result)


def test_invalid_australian_mobile_is_blocked_before_gateway_call(monkeypatch):
    configured_android_gateway(monkeypatch)
    get = Mock()
    post = Mock()
    monkeypatch.setattr(mobilemessage_service.requests, "get", get)
    monkeypatch.setattr(mobilemessage_service.requests, "post", post)

    result = mobilemessage_service.send_sms("+614123456789", "Hello")

    assert result == {
        "status": "error",
        "reason": (
            "Invalid destination phone number. Use an Australian mobile in "
            "04xx xxx xxx or +614xx xxx xxx format."
        ),
    }
    get.assert_not_called()
    post.assert_not_called()


def test_local_australian_mobile_is_normalized_for_mobilemessage_gateway(monkeypatch):
    configured_mobilemessage(monkeypatch)
    monkeypatch.setattr(mobilemessage_service, "_resolved_sender", "61400000000")
    send_response = Mock(ok=True, status_code=200)
    send_response.json.return_value = {
        "status": "complete",
        "results": [{"status": "success", "message_id": "one"}],
    }
    post = Mock(return_value=send_response)
    monkeypatch.setattr(mobilemessage_service.requests, "post", post)

    result = mobilemessage_service.send_sms("0432 172 314", "Hello")

    assert result["status"] == "success"
    assert post.call_args.kwargs["json"]["messages"][0]["to"] == "61432172314"


def test_booking_rejects_invalid_mobile_before_calendar_or_sms():
    db = Mock()
    payload = main.ManualBookingInput(
        serviceId="service-one",
        name="Test Customer",
        phone="+614123456789",
        startTime="2026-08-12T10:00:00Z",
    )

    with pytest.raises(HTTPException) as exc_info:
        main.create_manual_booking(payload, db)

    assert exc_info.value.status_code == 422
    assert "valid Australian mobile" in exc_info.value.detail
    db.rollback.assert_not_called()


def test_booking_preserves_availability_conflict_status(monkeypatch):
    db = Mock()
    payload = main.ManualBookingInput(
        serviceId="service-one",
        name="Test Customer",
        phone="0412 345 678",
        startTime="2026-08-12T10:00:00Z",
    )
    monkeypatch.setattr(
        main,
        "booking_availability_error",
        lambda *_args, **_kwargs: "The requested time is unavailable.",
    )

    with pytest.raises(HTTPException) as exc_info:
        main.create_manual_booking(payload, db)

    assert exc_info.value.status_code == 409
    assert exc_info.value.detail == "The requested time is unavailable."
    db.rollback.assert_called_once_with()


def test_unknown_account_key_and_mismatched_custom_sender_are_rejected(monkeypatch):
    monkeypatch.setattr(
        mobilemessage_service,
        "load_config",
        lambda: {
            "outboundProvider": "mobilemessage",
            "mobilemessageEnabled": True,
            "username": "one",
            "password": "p1",
            "sender": "61400000010",
            "enabled": True,
        },
    )
    post = Mock()
    monkeypatch.setattr(mobilemessage_service.requests, "post", post)

    unknown_res = mobilemessage_service.send_sms("0411111111", "Hi", account_key="secondary")
    assert unknown_res == {"status": "error", "reason": "Unknown SMS account"}

    wrong_sender = mobilemessage_service.send_sms(
        "0411111111",
        "Wrong identity",
        custom_sender="61420136756",
        account_key="primary",
    )
    assert wrong_sender["status"] == "error"
    assert "does not belong" in wrong_sender["reason"]
    post.assert_not_called()


def test_inbound_mobilemessage_matching_works_independently_of_outbound_provider(monkeypatch):
    configured_android_gateway(monkeypatch)
    assert mobilemessage_service.matched_account_key_for_inbound_number("04 0000 0010") == "primary"
    assert mobilemessage_service.matched_account_key_for_inbound_number("+61 400 000 010") == "primary"

    for bad_dest in (None, "", "   ", "61499999999"):
        assert mobilemessage_service.matched_account_key_for_inbound_number(bad_dest) is None

    monkeypatch.setattr(
        mobilemessage_service,
        "load_config",
        lambda: {
            "outboundProvider": "android_gateway",
            "mobilemessageEnabled": False,
            "sender": "61400000010",
            "enabled": False,
        },
    )
    assert mobilemessage_service.matched_account_key_for_inbound_number("61400000010") is None


def test_gateway_settings_do_not_expose_saved_passwords_or_webhook_secret(monkeypatch):
    monkeypatch.setattr(
        main.mobilemessage_service,
        "load_config",
        lambda: {
            "outboundProvider": "android_gateway",
            "androidGatewayEnabled": True,
            "androidGatewayUrl": "https://sms-gateway-hub.fly.dev",
            "androidGatewayUsername": "agw_user",
            "androidGatewayPassword": "agw_secret_value",
            "androidGatewaySimNumber": 1,
            "androidGatewayWebhookSecret": "wh_secret_value",
            "mobilemessageEnabled": True,
            "username": "user",
            "password": "secret",
            "sender": "61400000000",
            "enabled": True,
        },
    )

    result = main.get_mobilemessage_settings()

    assert result["outboundProvider"] == "android_gateway"
    assert result["password"] == ""
    assert result["hasPassword"] is True
    assert result["androidGatewayPassword"] == ""
    assert result["hasAndroidGatewayPassword"] is True
    assert result["androidGatewayWebhookSecret"] == ""
    assert result["hasAndroidGatewayWebhookSecret"] is True


def test_android_gateway_409_duplicate_id_treated_as_idempotent_success(monkeypatch):
    configured_android_gateway(monkeypatch)
    conflict_resp = Mock()
    conflict_resp.status_code = 409
    conflict_resp.text = '{"message":"message with the same ID already exists"}'
    conflict_resp.json.return_value = {"message": "message with the same ID already exists"}
    post = Mock(return_value=conflict_resp)
    monkeypatch.setattr(mobilemessage_service.requests, "post", post)

    result = mobilemessage_service.send_sms(
        "0411111111",
        "Hey Justin, still on your way?",
        idempotency_key="appt-wf:case-123:followup:1",
    )

    assert result["status"] == "success"
    assert result["provider"] == "android_gateway"
    assert result["already_exists"] is True
    assert result["idempotent_duplicate"] is True
    assert result["gatewayMessageId"] == mobilemessage_service._normalize_gateway_message_id("appt-wf:case-123:followup:1")
    assert mobilemessage_service.delivery_error(result) is None


def test_android_gateway_409_non_duplicate_or_missing_idempotency_fails_closed(monkeypatch):
    configured_android_gateway(monkeypatch)

    # 1. Missing idempotency_key -> must fail closed even on 409 duplicate body
    conflict_resp = Mock()
    conflict_resp.status_code = 409
    conflict_resp.text = '{"message":"message with the same ID already exists"}'
    conflict_resp.json.return_value = {"message": "message with the same ID already exists"}
    monkeypatch.setattr(mobilemessage_service.requests, "post", Mock(return_value=conflict_resp))

    no_key_res = mobilemessage_service.send_sms("0411111111", "Hello without key")
    assert no_key_res["status"] == "error"
    assert no_key_res["code"] == 409
    assert mobilemessage_service.delivery_error(no_key_res) is not None

    # 2. Unrelated 409 error -> must fail closed even with idempotency_key
    other_409 = Mock()
    other_409.status_code = 409
    other_409.text = '{"message":"device conflict: sim busy"}'
    other_409.json.return_value = {"message": "device conflict: sim busy"}
    monkeypatch.setattr(mobilemessage_service.requests, "post", Mock(return_value=other_409))

    other_res = mobilemessage_service.send_sms(
        "0411111111",
        "Hello with key",
        idempotency_key="appt-wf:case-123:followup:2",
    )
    assert other_res["status"] == "error"
    assert other_res["code"] == 409
    assert "HTTP 409" in (mobilemessage_service.delivery_error(other_res) or "")
