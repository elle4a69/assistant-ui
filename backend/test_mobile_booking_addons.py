import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import main
from backend.routes.booking import _resolve_booking_addons
from backend.schemas.domain import ManualBookingInput


def test_manual_booking_payload_retains_unique_addon_ids():
    payload = ManualBookingInput(
        serviceId="massage",
        addonIds=[" hot-stones ", "aroma", "hot-stones"],
        name="Alex",
        phone="0412345678",
        startTime="2026-12-08T01:00:00Z",
    )

    assert payload.addonIds == ["hot-stones", "aroma"]


def test_booking_addons_are_limited_to_the_selected_service():
    service = {"id": "massage", "addonIds": ["hot-stones"]}
    catalogue = [
        {"id": "hot-stones", "name": "Hot stones", "price": 35, "duration": 15},
        {"id": "unrelated", "name": "Unrelated", "price": 10, "duration": 5},
    ]

    assert _resolve_booking_addons(service, "massage", ["hot-stones"], catalogue) == [catalogue[0]]
    with pytest.raises(HTTPException) as exc:
        _resolve_booking_addons(service, "massage", ["unrelated"], catalogue)
    assert exc.value.status_code == 422


def test_selected_addons_are_included_in_the_created_booking(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "PROMPTS_DIR", str(tmp_path / "prompts"))
    monkeypatch.setattr(main, "booking_availability_error", lambda *_args: None)
    created = {}
    monkeypatch.setattr(
        main.calendar_service,
        "create_booking",
        lambda **kwargs: created.update(kwargs) or "mobile-addon-booking",
    )
    monkeypatch.setattr(
        main.mobilemessage_service,
        "send_sms",
        lambda *_args, **_kwargs: {"status": "success"},
    )
    monkeypatch.setattr(main.mobilemessage_service, "delivery_error", lambda _result: None)
    client = TestClient(main.app)

    service_response = client.post("/api/services", json={"services": [{
        "id": "massage",
        "name": "Massage",
        "description": "",
        "price": 180,
        "duration": 60,
        "addonIds": ["hot-stones"],
    }]})
    assert service_response.status_code == 200
    addon_response = client.post("/api/service-addons", json={"addons": [{
        "id": "hot-stones",
        "name": "Hot stones",
        "description": "",
        "price": 35,
        "duration": 15,
    }]})
    assert addon_response.status_code == 200

    response = client.post("/api/calendar/bookings", json={
        "serviceId": "massage",
        "addonIds": ["hot-stones"],
        "name": "Mobile Client",
        "phone": "+61412345678",
        "startTime": "2027-01-08T01:00:00Z",
    })

    assert response.status_code == 200, response.text
    assert response.json()["addons"] == [{"id": "hot-stones", "name": "Hot stones"}]
    assert "Massage + Hot stones" in response.json()["smsSent"]
    assert int((created["end"] - created["start"]).total_seconds() / 60) == 75
    assert created["summary"] == "Mobile Client - Massage + Hot stones (Tori)"
