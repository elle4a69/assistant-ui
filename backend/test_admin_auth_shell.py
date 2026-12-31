from fastapi.testclient import TestClient
from starlette.requests import Request

import main


def request_for(path: str, method: str = "GET") -> Request:
    return Request({
        "type": "http",
        "http_version": "1.1",
        "method": method,
        "scheme": "https",
        "path": path,
        "raw_path": path.encode("ascii"),
        "query_string": b"",
        "headers": [],
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 443),
    })


def test_portal_pages_can_load_the_login_shell_without_an_admin_cookie():
    expected_paths = {
        "/agent-console",
        "/arrivals",
        "/assistant",
        "/bookings",
        "/bootcamp",
        "/chat",
        "/settings",
        "/sim",
        "/tally",
    }

    assert main.PORTAL_SPA_PATHS == expected_paths
    assert all(main.is_public_request(request_for(path)) for path in expected_paths)


def test_portal_write_requests_and_admin_apis_remain_protected():
    assert not main.is_public_request(request_for("/arrivals", "POST"))
    assert not main.is_public_request(request_for("/api/threads"))
    assert not main.is_public_request(request_for("/api/settings"))


def test_arrival_and_public_pwa_icon_assets_never_trigger_basic_auth(monkeypatch):
    monkeypatch.setattr(main, "AUTH_PASSWORD", "test-admin-secret-pw")
    client = TestClient(main.app)

    public_paths = [
        "/arrival",
        "/manifest.json",
        "/sw.js",
        "/favicon.ico",
        "/tori_avatar.jpg",
        "/pwa-icon-192.svg",
        "/pwa-icon-512.svg",
        "/apple-touch-icon.png",
        "/apple-touch-icon-precomposed.png",
    ]
    for path in public_paths:
        response = client.get(path)
        assert response.status_code != 401, f"{path} unexpectedly returned 401"
        assert "www-authenticate" not in {k.lower() for k in response.headers}, (
            f"{path} unexpectedly returned WWW-Authenticate header"
        )

    protected = client.get("/api/threads")
    assert protected.status_code == 401
    tickets = client.get("/api/settings/support-tickets")
    assert tickets.status_code == 401
    ticket_detail = client.get("/api/settings/support-tickets/example-ticket")
    assert ticket_detail.status_code == 401
    ui_agent_tickets = client.get("/api/ui-agent/tickets")
    assert ui_agent_tickets.status_code == 401
