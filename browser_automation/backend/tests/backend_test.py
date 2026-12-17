"""Backend tests for Agent UI Control app."""
import os
import uuid
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL", "").rstrip("/")
if not BASE_URL:
    # fallback to frontend .env
    from pathlib import Path
    for line in Path("/app/frontend/.env").read_text().splitlines():
        if line.startswith("REACT_APP_BACKEND_URL="):
            BASE_URL = line.split("=", 1)[1].strip().rstrip("/")

API = f"{BASE_URL}/api"


@pytest.fixture(scope="module")
def session():
    s = requests.Session()
    s.headers.update({"Content-Type": "application/json"})
    return s


# ---------- Clients CRUD ----------
class TestClients:
    def test_root(self, session):
        r = session.get(f"{API}/")
        assert r.status_code == 200
        assert "message" in r.json()

    def test_list_clients_initial(self, session):
        r = session.get(f"{API}/clients")
        assert r.status_code == 200
        assert isinstance(r.json(), list)

    def test_create_and_persist(self, session):
        payload = {
            "full_name": f"TEST_User_{uuid.uuid4().hex[:6]}",
            "email": "test@example.com",
            "phone": "555-1111",
            "company": "TEST Co",
            "industry": "Finance",
            "company_size": "51-200",
            "tier": "Enterprise",
            "modules": ["Analytics"],
            "kickoff_date": "2026-02-01",
            "notes": "test note",
            "agreed_terms": True,
        }
        r = session.post(f"{API}/clients", json=payload)
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["full_name"] == payload["full_name"]
        assert data["tier"] == "Enterprise"
        assert "id" in data and data["id"]
        assert "_id" not in data  # mongo _id should be excluded
        cid = data["id"]

        # verify list contains it
        r2 = session.get(f"{API}/clients")
        assert r2.status_code == 200
        ids = [c["id"] for c in r2.json()]
        assert cid in ids

        # cleanup
        d = session.delete(f"{API}/clients/{cid}")
        assert d.status_code == 200

    def test_create_validation(self, session):
        r = session.post(f"{API}/clients", json={"full_name": "", "email": ""})
        assert r.status_code == 400

    def test_delete_invalid_id(self, session):
        r = session.delete(f"{API}/clients/not-a-valid-id")
        assert r.status_code == 400

    def test_delete_not_found(self, session):
        r = session.delete(f"{API}/clients/507f1f77bcf86cd799439011")
        assert r.status_code == 404


# ---------- Agent chat ----------
class TestAgent:
    def test_agent_chat_structure(self, session):
        sid = f"test-{uuid.uuid4().hex[:8]}"
        page_state = {
            "path": "/",
            "routes": ["/", "/onboarding", "/records"],
            "text": "Welcome home",
            "elements": [
                {"ref": "nav-onboarding", "tag": "a", "label": "Onboarding"}
            ],
        }
        r = session.post(
            f"{API}/agent/chat",
            json={"session_id": sid, "message": "hi", "page_state": page_state},
            timeout=90,
        )
        assert r.status_code == 200, r.text
        data = r.json()
        assert "say" in data
        assert "actions" in data and isinstance(data["actions"], list)
        assert "continue" in data

        # reset session
        d = session.delete(f"{API}/agent/sessions/{sid}")
        assert d.status_code == 200


# ---------- Agent Sessions (replay) ----------
class TestAgentSessions:
    def test_sessions_list_and_timeline_and_final_and_delete(self, session):
        sid = f"test-replay-{uuid.uuid4().hex[:8]}"
        page_state = {"path": "/onboarding", "routes": ["/", "/onboarding"], "text": "x", "elements": []}
        # Create a session via chat
        r = session.post(f"{API}/agent/chat",
                         json={"session_id": sid, "message": "hello", "page_state": page_state}, timeout=90)
        assert r.status_code == 200

        # List sessions
        r2 = session.get(f"{API}/agent/sessions")
        assert r2.status_code == 200
        sessions_list = r2.json()
        assert isinstance(sessions_list, list)
        found = [s for s in sessions_list if s["session_id"] == sid]
        assert found, "created session must appear in list"
        s0 = found[0]
        for k in ("session_id", "title", "steps", "created_at", "updated_at", "id"):
            assert k in s0

        # Timeline present
        r3 = session.get(f"{API}/agent/sessions/{sid}/timeline")
        assert r3.status_code == 200
        tl = r3.json()
        assert len(tl) >= 2
        kinds = {m.get("kind") for m in tl}
        assert "user" in kinds
        assert "assistant" in kinds
        for m in tl:
            assert "_id" not in m
            assert m["kind"] in {"user", "assistant", "observation", "final"}

        # Timeline 404 for unknown
        r4 = session.get(f"{API}/agent/sessions/unknown-xyz-123/timeline")
        assert r4.status_code == 404

        # Post final results
        rf = session.post(f"{API}/agent/sessions/{sid}/final",
                          json={"results": [{"ok": True, "label": "Full name"}], "path": "/records"})
        assert rf.status_code == 200
        assert rf.json().get("ok") is True

        # Verify final appears in timeline
        r5 = session.get(f"{API}/agent/sessions/{sid}/timeline")
        assert r5.status_code == 200
        assert any(m.get("kind") == "final" for m in r5.json())

        # Delete session
        d = session.delete(f"{API}/agent/sessions/{sid}")
        assert d.status_code == 200

        # Timeline now 404
        r6 = session.get(f"{API}/agent/sessions/{sid}/timeline")
        assert r6.status_code == 404


# ---------- Agent streaming (SSE) ----------
class TestAgentStream:
    def test_stream_delta_then_result(self, session):
        sid = f"test-stream-{uuid.uuid4().hex[:8]}"
        page_state = {
            "path": "/",
            "routes": ["/", "/onboarding", "/records"],
            "text": "Welcome home",
            "elements": [{"ref": "nav-onboarding", "tag": "a", "label": "Onboarding"}],
        }
        payload = {"session_id": sid, "message": "hi", "page_state": page_state}
        with requests.post(f"{API}/agent/chat/stream", json=payload, stream=True, timeout=120) as r:
            assert r.status_code == 200, r.text
            assert "text/event-stream" in r.headers.get("Content-Type", "")
            events = []
            buf = ""
            for chunk in r.iter_content(chunk_size=None, decode_unicode=True):
                if not chunk:
                    continue
                buf += chunk
                while "\n\n" in buf:
                    line, buf = buf.split("\n\n", 1)
                    if line.startswith("data: "):
                        import json as _json
                        events.append(_json.loads(line[6:]))
                if any(e.get("type") in ("result", "error") for e in events):
                    break
        kinds = [e["type"] for e in events]
        assert "result" in kinds, f"no result event, got: {kinds}"
        # should have at least one delta before result (streaming)
        deltas = [e for e in events if e["type"] == "delta"]
        assert len(deltas) >= 1
        for d in deltas:
            assert isinstance(d.get("text"), str)
        result = [e for e in events if e["type"] == "result"][0]
        assert "say" in result and "actions" in result and "continue" in result
        assert isinstance(result["actions"], list)

        # Cleanup
        session.delete(f"{API}/agent/sessions/{sid}")

    def test_old_chat_endpoint_still_works(self, session):
        sid = f"test-nonstream-{uuid.uuid4().hex[:8]}"
        page_state = {"path": "/", "routes": ["/"], "text": "home", "elements": []}
        r = session.post(f"{API}/agent/chat",
                         json={"session_id": sid, "message": "hi", "page_state": page_state}, timeout=90)
        assert r.status_code == 200
        data = r.json()
        assert "say" in data and "actions" in data and "continue" in data
        session.delete(f"{API}/agent/sessions/{sid}")


# ---------- Voice ----------
class TestVoice:
    def test_providers(self, session):
        r = session.get(f"{API}/voice/providers")
        assert r.status_code == 200
        data = r.json()
        assert "openai" in data and "xai" in data
        assert isinstance(data["openai"], bool)
        assert isinstance(data["xai"], bool)
        # per iteration-5 request both keys are configured
        assert data["openai"] is True
        assert data["xai"] is True

    def test_openai_session_invalid_sdp(self, session):
        # Invalid SDP should return an error status (4xx from upstream propagated),
        # not a 500 crash.
        r = session.post(f"{API}/voice/openai/session", json={"sdp": "not-a-real-sdp"}, timeout=30)
        assert r.status_code != 500, f"server crashed on invalid sdp: {r.text}"
        assert r.status_code >= 400
        assert "detail" in r.json()

    def test_openai_session_unknown_voice(self, session):
        # Iteration-5: invalid voice name must be rejected with 400 BEFORE upstream call
        r = session.post(f"{API}/voice/openai/session",
                         json={"sdp": "v=0\r\n", "voice": "nope"}, timeout=15)
        assert r.status_code == 400, r.text
        detail = r.json().get("detail", "")
        assert "Unknown GPT-Live voice" in detail

    def test_openai_session_known_voice_accepted(self, session):
        # A valid voice name should pass validation and reach upstream.
        # With a bogus SDP, upstream returns 4xx — any non-400-Unknown response proves
        # the voice value is accepted. (We cannot test true success without real SDP;
        # main agent already verified quartz => session.started.)
        r = session.post(f"{API}/voice/openai/session",
                         json={"sdp": "not-a-real-sdp", "voice": "quartz"}, timeout=30)
        assert r.status_code != 500
        if r.status_code == 400:
            # must NOT be the "Unknown GPT-Live voice" branch
            assert "Unknown GPT-Live voice" not in r.json().get("detail", "")
