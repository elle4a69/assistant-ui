# Iteration 11: tools docs, cloud tools API vs TOOLS_API.md, templates CRUD/discover, atomic case limit, ext bridge inflight/stale
import os
import time
import threading
import concurrent.futures as cf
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


API = f"{_base()}/api"
LOCAL = "http://localhost:8350/api"  # long bridge tests (proxy may cut long requests)
CREATED_RUNS, CREATED_TPL = [], []


@pytest.fixture(scope="module", autouse=True)
def cleanup():
    yield
    env = dict(l.strip().split("=", 1) for l in open("/app/backend/.env") if "=" in l)
    db = MongoClient(env["MONGO_URL"].strip('"'))[env["DB_NAME"].strip('"')]
    for rid in CREATED_RUNS:
        db.case_items.delete_many({"run_id": rid})
        db.automation_runs.delete_one({"_id": ObjectId(rid)})
    for tid in CREATED_TPL:
        requests.delete(f"{API}/templates/{tid}")


# --- Docs ---
class TestDocs:
    def test_docs_markdown(self):
        r = requests.get(f"{API}/tools/docs")
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/markdown")
        assert "# Aether Tools API" in r.text and "You can control a web browser" in r.text

    def test_index_has_docs_and_endpoints(self):
        d = requests.get(f"{API}/tools").json()
        assert "docs" in d and "/api/tools/docs" in d["docs"]
        for k in ["POST /api/templates/discover", "GET /api/templates", "POST /api/templates", "PUT /api/templates/{id}",
                  "DELETE /api/templates/{id}", "POST /api/automation-runs/{run_id}/confirm", "POST /api/automation-runs/{run_id}/stop"]:
            assert k in d["endpoints"], k


# --- Cloud browser per TOOLS_API.md ---
class TestCloudTools:
    def test_full_session_flow(self):
        r = requests.post(f"{API}/tools/browser/open", json={"url": "https://quotes.toscrape.com/login"}, timeout=90)
        assert r.status_code == 200, r.text
        d = r.json()
        sid, snap = d["session_id"], d["snapshot"]
        try:
            for k in ("url", "title", "page_text", "elements"):
                assert k in snap, k
            els = snap["elements"]
            assert all("ref" in e and "tag" in e for e in els)
            user = next(e for e in els if e.get("name") == "username")
            pw = next(e for e in els if e.get("name") == "password")
            assert user["tag"] == "input" and pw.get("type") == "password"
            a = requests.post(f"{API}/tools/browser/{sid}/act", json={"action": {"type": "type", "ref": user["ref"], "text": "alice"}}, timeout=60).json()
            assert a["ok"] is True and "result" in a and "snapshot" in a
            assert any(e.get("name") == "username" and e.get("value") == "alice" for e in a["snapshot"]["elements"])
            bad = requests.post(f"{API}/tools/browser/{sid}/act", json={"action": {"type": "click", "ref": "e999"}}, timeout=60)
            assert bad.status_code == 200
            bj = bad.json()
            assert bj["ok"] is False and bj.get("error") and "snapshot" in bj
            s2 = requests.get(f"{API}/tools/browser/{sid}/snapshot").json()
            assert s2["url"].startswith("https://quotes.toscrape.com/login")
            sc = requests.get(f"{API}/tools/browser/{sid}/screenshot", timeout=60)
            assert sc.status_code == 200 and sc.headers["content-type"] == "image/jpeg" and sc.content[:2] == b"\xff\xd8"
            assert any(x["session_id"] == sid for x in requests.get(f"{API}/tools/browser").json())
        finally:
            dl = requests.delete(f"{API}/tools/browser/{sid}")
        assert dl.status_code == 200 and dl.json() == {"ok": True}
        assert requests.get(f"{API}/tools/browser/{sid}/snapshot").status_code == 404

    def test_private_host_400(self):
        r = requests.post(f"{API}/tools/browser/open", json={"url": "http://127.0.0.1:8350"}, timeout=30)
        assert r.status_code == 400

    def test_session_limit_429(self):
        opened, codes = [], []
        try:
            for _ in range(7):
                r = requests.post(f"{API}/tools/browser/open", json={"url": "https://example.com"}, timeout=90)
                codes.append(r.status_code)
                if r.status_code == 200:
                    opened.append(r.json()["session_id"])
                if r.status_code == 429:
                    break
            assert codes[-1] == 429, codes
            assert len(requests.get(f"{API}/tools/browser").json()) == 5
        finally:
            for s in opened:
                requests.delete(f"{API}/tools/browser/{s}")


# --- Templates ---
class TestTemplates:
    def test_discover_extension_503_when_disconnected(self):
        if requests.get(f"{API}/tools/ext/status").json()["connected"]:
            pytest.skip("extension connected")
        r = requests.post(f"{API}/templates/discover", json={"url": "https://quotes.toscrape.com/login", "via": "extension"}, timeout=30)
        assert r.status_code == 503

    def test_discover_cloud(self):
        r = requests.post(f"{API}/templates/discover", json={"url": "https://quotes.toscrape.com/login", "via": "cloud"}, timeout=90)
        assert r.status_code == 200, r.text
        d = r.json()
        for k in ("forms", "fields", "buttons", "counts"):
            assert k in d, k
        names = {f.get("name") for f in d["fields"]}
        assert {"username", "password"} <= names, names
        f0 = d["fields"][0]
        for k in ("key", "label", "type", "tag", "name", "selector", "required", "form", "visible", "default"):
            assert k in f0, k
        assert d["counts"]["fields"] == len(d["fields"])

    def test_crud(self):
        body = {"name": "TEST_tpl", "url": "quotes.toscrape.com/login", "via": "cloud",
                "fields": [{"key": "username", "label": "Username", "default": "x"}], "buttons": [], "forms": [], "notes": ""}
        c = requests.post(f"{API}/templates", json=body)
        assert c.status_code == 200
        t = c.json()
        CREATED_TPL.append(t["id"])
        assert t["url"].startswith("https://quotes.toscrape.com") and t["name"] == "TEST_tpl"
        assert any(x["id"] == t["id"] for x in requests.get(f"{API}/templates").json())
        u = requests.put(f"{API}/templates/{t['id']}", json={**body, "name": "TEST_tpl2"})
        assert u.status_code == 200 and u.json()["name"] == "TEST_tpl2"
        got = next(x for x in requests.get(f"{API}/templates").json() if x["id"] == t["id"])
        assert got["name"] == "TEST_tpl2" and got["fields"][0]["default"] == "x"
        assert requests.delete(f"{API}/templates/{t['id']}").status_code == 200
        assert requests.delete(f"{API}/templates/{t['id']}").status_code == 404
        assert requests.put(f"{API}/templates/{t['id']}", json=body).status_code == 404


# --- Atomic case limit ---
class TestCaseLimitAtomic:
    def test_concurrent_6_with_limit_3(self):
        rid = requests.post(f"{API}/ext/runs", json={"task": "TEST_atomic", "start_url": "https://example.com", "name": "TEST_atomic",
                                                    "kind": "case_search", "limit": 3}).json()["run_id"]
        CREATED_RUNS.append(rid)
        post = lambda i: requests.post(f"{LOCAL}/ext/runs/{rid}/case", json={"case": {"title": f"TEST_{i}", "url": f"https://example.com/{i}"}}).status_code
        with cf.ThreadPoolExecutor(6) as ex:
            codes = list(ex.map(post, range(6)))
        assert sorted(codes) == [200, 200, 200, 409, 409, 409], codes
        js = requests.get(f"{API}/case-runs/{rid}/json").json()
        assert js["collected_results"] == 3 and sorted(c["rank"] for c in js["cases"]) == [1, 2, 3]


# --- Bridge: inflight keeps connected beyond 45s; long command doesn't 503 later calls ---
class TestBridgeInflight:
    def test_long_command_keeps_connected(self):
        out = {}
        t1 = threading.Thread(target=lambda: out.update(a=requests.get(f"{LOCAL}/tools/ext/tabs", timeout=120)))
        # make connected
        cmd = {}
        poll = threading.Thread(target=lambda: cmd.update(c=requests.get(f"{LOCAL}/ext/commands/next?version=1.3.0", timeout=60).json()))
        poll.start()
        time.sleep(1)
        t1.start()
        poll.join(40)
        a_id = cmd["c"]["id"]
        assert a_id and cmd["c"]["op"] == "tabs"
        time.sleep(50)  # extension busy >45s without polling
        st = requests.get(f"{LOCAL}/tools/ext/status").json()
        assert st["connected"] is True, st
        t2 = threading.Thread(target=lambda: out.update(b=requests.get(f"{LOCAL}/tools/ext/snapshot?tab_id=5", timeout=120)))
        t2.start()
        time.sleep(1)
        requests.post(f"{LOCAL}/ext/commands/{a_id}/result", json={"ok": True, "result": [{"tab_id": 1}]})
        t1.join(20)
        assert out["a"].status_code == 200 and out["a"].json() == [{"tab_id": 1}]
        c2 = requests.get(f"{LOCAL}/ext/commands/next?version=1.3.0", timeout=60).json()
        assert c2["op"] == "snapshot" and c2["args"]["tab_id"] == 5
        requests.post(f"{LOCAL}/ext/commands/{c2['id']}/result", json={"ok": True, "result": {"url": "x"}})
        t2.join(20)
        assert out["b"].status_code == 200, out["b"].text


# --- Bridge: stale (timed-out) command is skipped ---
class TestBridgeStale:
    def test_timed_out_command_skipped(self):
        requests.get(f"{LOCAL}/ext/commands/next?version=1.3.0", timeout=60)  # connect
        r = requests.get(f"{LOCAL}/tools/ext/tabs", timeout=120)  # nobody picks it -> 424 after 90s
        assert r.status_code == 424, r.text
        t0 = time.time()
        c = requests.get(f"{LOCAL}/ext/commands/next?version=1.3.0", timeout=60).json()
        assert c == {"id": None}, c
        assert time.time() - t0 > 20
