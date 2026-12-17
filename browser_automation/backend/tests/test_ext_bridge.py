# Iteration 10: Tools API -> Chrome extension bridge (simulated extension), tools_open failure cleanup, ext_case limit
import os
import threading
import time
import pytest
import requests
from pymongo import MongoClient
from bson import ObjectId


def _base():
    url = os.environ.get("REACT_APP_BACKEND_URL")
    if not url:
        for line in open("/app/frontend/.env"):
            if line.startswith("REACT_APP_BACKEND_URL="):
                url = line.split("=", 1)[1].strip()
    return url.rstrip("/")


BASE = _base()
API = f"{BASE}/api"
CREATED_RUNS = []


@pytest.fixture(scope="module", autouse=True)
def cleanup():
    yield
    env = dict(l.strip().split("=", 1) for l in open("/app/backend/.env") if "=" in l)
    db = MongoClient(env["MONGO_URL"].strip('"'))[env["DB_NAME"].strip('"')]
    for rid in CREATED_RUNS:
        db.case_items.delete_many({"run_id": rid})
        db.automation_runs.delete_one({"_id": ObjectId(rid)})


# --- Not connected (must run before any long-poll) ---
class TestNotConnected:
    def test_status_disconnected(self):
        r = requests.get(f"{API}/tools/ext/status", timeout=15)
        assert r.status_code == 200
        d = r.json()
        if d["connected"]:
            pytest.skip("An extension is actually connected right now")
        assert d["connected"] is False

    def test_open_503(self):
        if requests.get(f"{API}/tools/ext/status").json()["connected"]:
            pytest.skip("extension connected")
        r = requests.post(f"{API}/tools/ext/open", json={"url": "https://quotes.toscrape.com"}, timeout=15)
        assert r.status_code == 503
        assert "not connected" in r.json()["detail"].lower()

    @pytest.mark.parametrize("method,path,body", [
        ("get", "/tools/ext/tabs", None), ("get", "/tools/ext/snapshot", None),
        ("post", "/tools/ext/act", {"action": {"type": "back"}}), ("get", "/tools/ext/screenshot", None),
        ("post", "/tools/ext/close", {}), ("post", "/tools/ext/case-search", {"url": "https://example.com", "limit": 2}),
    ])
    def test_other_ext_503(self, method, path, body):
        if requests.get(f"{API}/tools/ext/status").json()["connected"]:
            pytest.skip("extension connected")
        r = getattr(requests, method)(f"{API}{path}", json=body, timeout=15)
        assert r.status_code == 503, r.text

    def test_validation_400(self):
        assert requests.post(f"{API}/tools/ext/open", json={}).status_code == 400
        assert requests.post(f"{API}/tools/ext/act", json={}).status_code == 400
        assert requests.post(f"{API}/tools/ext/case-search", json={}).status_code == 400

    def test_tools_index_lists_ext(self):
        eps = requests.get(f"{API}/tools").json()["endpoints"]
        for k in ["GET /api/tools/ext/status", "GET /api/tools/ext/tabs", "POST /api/tools/ext/open", "GET /api/tools/ext/snapshot?tab_id=",
                  "POST /api/tools/ext/act", "GET /api/tools/ext/screenshot?tab_id=", "POST /api/tools/ext/close", "POST /api/tools/ext/case-search"]:
            assert k in eps, k


# --- Long-poll + simulated extension round-trip ---
class TestBridge:
    def test_longpoll_empty_then_connected(self):
        t0 = time.time()
        r = requests.get(f"{API}/ext/commands/next?version=TEST_9.9.9", timeout=60)
        el = time.time() - t0
        assert r.status_code == 200
        assert r.json() == {"id": None}
        assert 20 <= el <= 40, el
        s = requests.get(f"{API}/tools/ext/status").json()
        assert s["connected"] is True and s["version"] == "TEST_9.9.9"

    def _roundtrip(self, call, result):
        out = {}
        th = threading.Thread(target=lambda: out.update(r=call()))
        th.start()
        cmd = requests.get(f"{API}/ext/commands/next?version=TEST_9.9.9", timeout=60).json()
        assert cmd["id"], cmd
        requests.post(f"{API}/ext/commands/{cmd['id']}/result", json=result, timeout=15)
        th.join(30)
        return cmd, out["r"]

    def test_open_roundtrip(self):
        cmd, r = self._roundtrip(lambda: requests.post(f"{API}/tools/ext/open", json={"url": "quotes.toscrape.com"}, timeout=60),
                                 {"ok": True, "result": {"tab_id": 7, "snapshot": {"url": "https://quotes.toscrape.com/"}}})
        assert cmd["op"] == "open" and cmd["args"]["url"].startswith("https://quotes.toscrape.com")
        assert r.status_code == 200 and r.json()["tab_id"] == 7

    def test_error_result_400(self):
        cmd, r = self._roundtrip(lambda: requests.get(f"{API}/tools/ext/snapshot?tab_id=99", timeout=60),
                                 {"ok": False, "error": "No tab with id: 99"})
        assert cmd["op"] == "snapshot" and cmd["args"]["tab_id"] == 99
        assert r.status_code == 400 and "99" in r.json()["detail"]

    def test_screenshot_decodes_jpeg(self):
        import base64
        jpg = b"\xff\xd8\xff\xe0TESTJPEG"
        cmd, r = self._roundtrip(lambda: requests.get(f"{API}/tools/ext/screenshot", timeout=60),
                                 {"ok": True, "result": "data:image/jpeg;base64," + base64.b64encode(jpg).decode()})
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content == jpg

    def test_case_search_limit_clamped(self):
        cmd, r = self._roundtrip(lambda: requests.post(f"{API}/tools/ext/case-search", json={"url": "example.com", "limit": 9999}, timeout=60),
                                 {"ok": True, "result": {"run_id": "x"}})
        assert cmd["op"] == "case_search" and cmd["args"]["limit"] == 500

    def test_result_unknown_id_ok(self):
        r = requests.post(f"{API}/ext/commands/doesnotexist/result", json={"ok": True})
        assert r.status_code == 200


# --- tools/browser/open failure cleanup ---
class TestToolsOpenFailure:
    def test_unreachable_host_not_listed(self):
        before = {s["session_id"] for s in requests.get(f"{API}/tools/browser").json()}
        r = requests.post(f"{API}/tools/browser/open", json={"url": "https://nonexistent-domain-xyz-123.com"}, timeout=60)
        assert r.status_code in (400, 424), r.text
        after = {s["session_id"] for s in requests.get(f"{API}/tools/browser").json()}
        assert after <= before

    def test_timeout_page_502_not_listed(self):
        # public host that resolves but connection refused port -> navigation error -> 502
        before = {s["session_id"] for s in requests.get(f"{API}/tools/browser").json()}
        r = requests.post(f"{API}/tools/browser/open", json={"url": "http://example.com:81"}, timeout=90)
        assert r.status_code == 424, r.text
        # NOTE: Cloudflare replaces 502 bodies with an HTML page on the public URL, so detail is lost
        if r.headers.get("content-type", "").startswith("application/json"):
            assert "Could not open page" in r.json()["detail"]
        after = {s["session_id"] for s in requests.get(f"{API}/tools/browser").json()}
        assert after <= before


# --- ext_case limit enforcement ---
class TestCaseLimit:
    def test_limit_2_third_409(self):
        rid = requests.post(f"{API}/ext/runs", json={"task": "TEST_case limit", "start_url": "https://example.com", "name": "TEST_case_limit",
                                                    "kind": "case_search", "limit": 2}).json()["run_id"]
        CREATED_RUNS.append(rid)
        codes = [requests.post(f"{API}/ext/runs/{rid}/case", json={"case": {"title": f"TEST_{i}", "url": f"https://example.com/{i}"}}).status_code
                 for i in range(3)]
        assert codes == [200, 200, 409], codes
        js = requests.get(f"{API}/case-runs/{rid}/json").json()
        assert js["collected_results"] == 2 and len(js["cases"]) == 2 and js["requested_results"] == 2
