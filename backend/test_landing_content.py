"""Tests for the Inline On-Page Website Editor backend, SSR, and RBAC rules."""

from __future__ import annotations

import json
import pytest
from fastapi.testclient import TestClient

import backend.main as main
from backend.services.landing_content_service import DEFAULT_LANDING_CONTENT

ADMIN_AUTH = ("admin", "super-secret-admin")
USER_AUTH = ("frank", "frank-pass")


@pytest.fixture
def client_env(monkeypatch, tmp_path):
    monkeypatch.setattr(main, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(main, "AUTH_USERNAME", "admin")
    monkeypatch.setattr(main, "AUTH_PASSWORD", "super-secret-admin")
    monkeypatch.setattr(main, "USER_APP_CONFIG_PATH", str(tmp_path / "user_app_config.json"))
    monkeypatch.setattr(main, "TEST_USER_USERNAME", "frank")
    monkeypatch.setattr(main, "TEST_USER_PASSWORD", "frank-pass")
    client = TestClient(main.app)
    return client, tmp_path


def test_default_load_save_read_and_reset(client_env):
    client, tmp_path = client_env

    # Default load when landing_content.json does not exist
    res = client.get("/api/settings/landing-content", auth=ADMIN_AUTH)
    assert res.status_code == 200
    body = res.json()
    assert body["isCustom"] is False
    assert body["updatedAt"] is None
    assert body["content"] == DEFAULT_LANDING_CONTENT
    assert body["defaults"] == DEFAULT_LANDING_CONTENT

    # PUT save custom content (including CRLF normalization and outer whitespace trimming)
    updated = dict(DEFAULT_LANDING_CONTENT)
    updated["heroTitle"] = "  Tori VIP  "
    updated["aboutParagraph1"] = "Line one.\r\nLine two."
    put_res = client.put("/api/settings/landing-content", json=updated, auth=ADMIN_AUTH)
    assert put_res.status_code == 200
    put_body = put_res.json()
    assert put_body["isCustom"] is True
    assert isinstance(put_body["updatedAt"], str) and put_body["updatedAt"].isdigit()
    assert put_body["content"]["heroTitle"] == "Tori VIP"
    assert put_body["content"]["aboutParagraph1"] == "Line one.\nLine two."
    assert (tmp_path / "landing_content.json").is_file()

    # GET reads back persisted custom content
    get_res = client.get("/api/settings/landing-content", auth=ADMIN_AUTH)
    assert get_res.status_code == 200
    assert get_res.json()["isCustom"] is True
    assert get_res.json()["content"]["heroTitle"] == "Tori VIP"
    assert get_res.json()["content"]["aboutParagraph1"] == "Line one.\nLine two."

    # DELETE resets to defaults and removes file
    del_res = client.delete("/api/settings/landing-content", auth=ADMIN_AUTH)
    assert del_res.status_code == 200
    del_body = del_res.json()
    assert del_body["isCustom"] is False
    assert del_body["updatedAt"] is None
    assert del_body["content"] == DEFAULT_LANDING_CONTENT
    assert not (tmp_path / "landing_content.json").exists()


def test_validation_rejects_blank_fields_and_extra_keys(client_env):
    client, _ = client_env

    blank_payload = dict(DEFAULT_LANDING_CONTENT)
    blank_payload["heroTitle"] = "   \r\n  "
    res_blank = client.put("/api/settings/landing-content", json=blank_payload, auth=ADMIN_AUTH)
    assert res_blank.status_code == 422

    extra_payload = dict(DEFAULT_LANDING_CONTENT)
    extra_payload["unexpectedField"] = "nope"
    res_extra = client.put("/api/settings/landing-content", json=extra_payload, auth=ADMIN_AUTH)
    assert res_extra.status_code == 422


def test_corrupt_landing_content_json_fails_closed(client_env):
    client, tmp_path = client_env
    content_file = tmp_path / "landing_content.json"
    content_file.write_text("{not valid json", encoding="utf-8")

    # API GET fails closed with 500
    res_api = client.get("/api/settings/landing-content", auth=ADMIN_AUTH)
    assert res_api.status_code == 500

    # SSR on / and /landing.html also fails closed with 500
    res_root = client.get("/")
    assert res_root.status_code == 500
    res_html = client.get("/landing.html")
    assert res_html.status_code == 500

    # Invalid structure (non-string value) also fails closed
    content_file.write_text(
        json.dumps({"content": {**DEFAULT_LANDING_CONTENT, "heroTitle": 123}}),
        encoding="utf-8",
    )
    res_bad_type = client.get("/api/settings/landing-content", auth=ADMIN_AUTH)
    assert res_bad_type.status_code == 500


def test_rbac_on_landing_content_and_editor_script(client_env):
    client, _ = client_env

    # Anonymous -> 401
    assert client.get("/api/settings/landing-content").status_code == 401
    assert client.put("/api/settings/landing-content", json=DEFAULT_LANDING_CONTENT).status_code == 401
    assert client.delete("/api/settings/landing-content").status_code == 401
    assert client.get("/landing-editor.js").status_code == 401

    # Non-admin user role -> 403
    assert client.get("/api/settings/landing-content", auth=USER_AUTH).status_code == 403
    assert (
        client.put("/api/settings/landing-content", json=DEFAULT_LANDING_CONTENT, auth=USER_AUTH).status_code
        == 403
    )
    assert client.delete("/api/settings/landing-content", auth=USER_AUTH).status_code == 403
    assert client.get("/landing-editor.js", auth=USER_AUTH).status_code == 403

    # Admin -> 200 and Cache-Control: no-store on /landing-editor.js
    assert client.get("/api/settings/landing-content", auth=ADMIN_AUTH).status_code == 200
    editor_res = client.get("/landing-editor.js", auth=ADMIN_AUTH)
    assert editor_res.status_code == 200
    assert "no-store" in (editor_res.headers.get("cache-control") or "")


def test_ssr_renders_custom_text_escapes_xss_handles_backslashes_and_preserves_year(client_env):
    client, _ = client_env

    custom = dict(DEFAULT_LANDING_CONTENT)
    custom["heroTitle"] = "Tori <script>alert(1)</script>"
    custom["aboutParagraph1"] = r"Backslash group \1 and \g<0> stay safe."
    custom["footerText"] = "Tori Custom Studio."

    put_res = client.put("/api/settings/landing-content", json=custom, auth=ADMIN_AUTH)
    assert put_res.status_code == 200

    for path in ("/", "/landing.html"):
        res = client.get(path)
        assert res.status_code == 200
        html_body = res.text
        assert "Tori &lt;script&gt;alert(1)&lt;/script&gt;" in html_body
        assert "<script>alert(1)</script>" not in html_body
        assert r"Backslash group \1 and \g&lt;0&gt; stay safe." in html_body
        assert '<span id="year"></span>' in html_body
        assert 'data-landing-field="footerText">Tori Custom Studio.</span>' in html_body


def test_script_injection_admin_vs_anonymous_vs_passwordless_dev(client_env, monkeypatch):
    client, _ = client_env

    # Anonymous when AUTH_PASSWORD is set -> NO landing-editor.js
    anon_root = client.get("/")
    assert anon_root.status_code == 200
    assert "/landing-editor.js" not in anon_root.text

    # Non-admin user when AUTH_PASSWORD is set -> NO landing-editor.js
    user_client = TestClient(main.app)
    user_root = user_client.get("/", auth=USER_AUTH)
    assert user_root.status_code == 200
    assert "/landing-editor.js" not in user_root.text

    # Admin via Basic Auth -> landing-editor.js injected
    admin_client = TestClient(main.app)
    admin_root = admin_client.get("/", auth=ADMIN_AUTH)
    assert admin_root.status_code == 200
    assert '<script defer src="/landing-editor.js"></script>' in admin_root.text

    admin_html = admin_client.get("/landing.html", auth=ADMIN_AUTH)
    assert admin_html.status_code == 200
    assert '<script defer src="/landing-editor.js"></script>' in admin_html.text

    # Passwordless local dev (AUTH_PASSWORD == "") -> landing-editor.js injected for non-user requests
    monkeypatch.setattr(main, "AUTH_PASSWORD", "")
    dev_client = TestClient(main.app)
    dev_root = dev_client.get("/")
    assert dev_root.status_code == 200
    assert '<script defer src="/landing-editor.js"></script>' in dev_root.text
