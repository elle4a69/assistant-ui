import json

import pytest
from fastapi import HTTPException

import main


def test_business_variables_persist_and_are_available_without_restart(tmp_path, monkeypatch):
    variables_path = tmp_path / "business_variables.json"
    monkeypatch.setattr(main, "BUSINESS_VARIABLES_PATH", str(variables_path))

    result = main.save_business_variables(main.BusinessVariablesInput(variables=[
        main.BusinessVariableInput(
            key="provider_name",
            label="Provider name",
            value="Taylor",
        ),
        main.BusinessVariableInput(
            key="street_address",
            label="Street address",
            value="10 Example Street",
        ),
    ]))

    assert result["status"] == "success"
    assert json.loads(variables_path.read_text(encoding="utf-8"))[0]["value"] == "Taylor"
    assert main.get_business_variable_values() == {
        "provider_name": "Taylor",
        "street_address": "10 Example Street",
    }
    assert "Provider name: Taylor" in main.get_live_business_variables_context()


def test_business_variable_renderer_supports_prompts_and_confirmations():
    rendered = main.render_template_variables(
        "Hi {name}, see {provider_name} at {street_address}. Keep {unknown} visible.",
        {
            "name": "Alex",
            "provider_name": "Taylor",
            "street_address": "10 Example Street",
        },
    )

    assert rendered == (
        "Hi Alex, see Taylor at 10 Example Street. Keep {unknown} visible."
    )


def test_customer_and_prompt_tokens_cannot_be_redefined(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "BUSINESS_VARIABLES_PATH", str(tmp_path / "variables.json"))

    with pytest.raises(HTTPException) as exc_info:
        main.save_business_variables(main.BusinessVariablesInput(variables=[
            main.BusinessVariableInput(key="name", label="Name", value="Wrong name")
        ]))

    assert exc_info.value.status_code == 422
    assert "reserved" in exc_info.value.detail


def test_blank_values_are_not_added_to_ai_context(tmp_path, monkeypatch):
    variables_path = tmp_path / "business_variables.json"
    variables_path.write_text(json.dumps([
        {"key": "suburb", "label": "Suburb", "value": ""},
        {"key": "website", "label": "Website", "value": "https://example.test"},
    ]), encoding="utf-8")
    monkeypatch.setattr(main, "BUSINESS_VARIABLES_PATH", str(variables_path))

    context = main.get_live_business_variables_context()

    assert "Suburb" not in context
    assert "Website: https://example.test" in context


def test_curation_variables_are_available_in_defaults():
    default_keys = {item["key"] for item in main.BUSINESS_VARIABLE_DEFAULTS}

    assert "booking_url" in default_keys


def test_live_business_variables_context_excludes_private_address_by_default(tmp_path, monkeypatch):
    variables_path = tmp_path / "business_variables.json"
    variables_path.write_text(json.dumps([
        {"key": "suburb", "label": "Suburb", "value": "Wantirna"},
        {"key": "state", "label": "State", "value": "VIC"},
        {"key": "street_address", "label": "Street address", "value": "137 Mountain Hwy"},
        {"key": "booking_arrival_notes", "label": "Booking arrival notes", "value": "Ring bell on arrival"},
    ]), encoding="utf-8")
    monkeypatch.setattr(main, "BUSINESS_VARIABLES_PATH", str(variables_path))

    public_context = main.get_live_business_variables_context()
    assert "Suburb: Wantirna" in public_context
    assert "State: VIC" in public_context
    assert "137 Mountain Hwy" not in public_context
    assert "Ring bell on arrival" not in public_context

    private_context = main.get_live_business_variables_context(include_private_address=True)
    assert "Suburb: Wantirna" in private_context
    assert "Street address: 137 Mountain Hwy" in private_context
    assert "Booking arrival notes: Ring bell on arrival" in private_context


def test_live_business_variables_context_excludes_service_addons_by_default(tmp_path, monkeypatch):
    variables_path = tmp_path / "business_variables.json"
    variables_path.write_text(json.dumps([
        {"key": "suburb", "label": "Suburb", "value": "Wantirna"},
    ]), encoding="utf-8")
    (tmp_path / "service_addons.json").write_text(json.dumps([
        {"name": "Natural Sex", "price": 100},
    ]), encoding="utf-8")
    monkeypatch.setattr(main, "BUSINESS_VARIABLES_PATH", str(variables_path))
    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))

    default_context = main.get_live_business_variables_context()
    assert "Suburb: Wantirna" in default_context
    assert "Service add-ons" not in default_context
    assert "Natural Sex" not in default_context

    addons_context = main.get_live_business_variables_context(include_service_addons=True)
    assert "Suburb: Wantirna" in addons_context
    assert "Service add-ons: Natural Sex: $100" in addons_context


def test_build_business_context_includes_service_addons_only_when_queried(tmp_path, monkeypatch):
    variables_path = tmp_path / "business_variables.json"
    variables_path.write_text(json.dumps([
        {"key": "suburb", "label": "Suburb", "value": "Wantirna"},
    ]), encoding="utf-8")
    (tmp_path / "service_addons.json").write_text(json.dumps([
        {"name": "Natural Sex", "price": 100},
    ]), encoding="utf-8")
    monkeypatch.setattr(main, "BUSINESS_VARIABLES_PATH", str(variables_path))
    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "get_live_services_context", lambda account_key="primary": "[Live services]")
    monkeypatch.setattr("backend.services.knowledge_service.retrieve_knowledge_chunks", lambda *a, **kw: [])

    general_context = main.build_business_context("What services do you offer?", account_key="primary")
    assert "Natural Sex" not in general_context

    addons_context = main.build_business_context("Do you offer any natural add-ons?", account_key="primary")
    assert "Service add-ons: Natural Sex" in addons_context
