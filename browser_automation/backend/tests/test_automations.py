# Web Automations: saved automation CRUD, ad-hoc runs, SSRF guard, live run, frame, CSV, stop
import os
import time
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
API = f"{BASE_URL}/api"
DONE = ("done", "stopped", "error", "blocked")


@pytest.fixture(scope="module")
def s():
    x = requests.Session()
    x.headers.update({"Content-Type": "application/json"})
    return x


def wait_run(s, rid, timeout=240, until=DONE):
    end = time.time() + timeout
    d = None
    while time.time() < end:
        d = s.get(f"{API}/automation-runs/{rid}").json()
        if d["status"] in until:
            return d
        time.sleep(2)
    return d


def wait_slot(s, timeout=200):
    end = time.time() + timeout
    while time.time() < end:
        runs = s.get(f"{API}/automation-runs").json()
        if sum(1 for r in runs if r["status"] not in DONE) < 3:
            return
        time.sleep(3)


# SSRF guard: private hosts rejected
class TestSafety:
    @pytest.mark.parametrize("url", ["http://localhost:8350", "http://127.0.0.1", "http://10.0.0.5", "http://169.254.169.254/latest", "file:///etc/passwd"])
    def test_private_hosts_rejected(self, s, url):
        r = s.post(f"{API}/automation-runs", json={"start_url": url, "task": "x"})
        assert r.status_code == 400, r.text
        assert "not allowed" in r.json()["detail"]

    def test_invalid_run_id(self, s):
        assert s.get(f"{API}/automation-runs/notanid").status_code == 400
        assert s.get(f"{API}/automation-runs/0123456789abcdef01234567").status_code == 404

    def test_confirm_stop_without_active(self, s):
        assert s.post(f"{API}/automation-runs/0123456789abcdef01234567/confirm", json={"approve": True}).status_code == 409
        assert s.post(f"{API}/automation-runs/0123456789abcdef01234567/stop").status_code == 409


# Saved automations CRUD + cookies handling
class TestCRUD:
    def test_full_crud(self, s):
        r = s.post(f"{API}/automations", json={"name": "TEST_auto", "start_url": "quotes.toscrape.com", "task": "t1", "cookies": "a=1; b=2"})
        assert r.status_code == 200, r.text
        a = r.json()
        assert a["cookie_count"] == 2 and "cookies" not in a
        assert a["start_url"] == "https://quotes.toscrape.com"
        aid = a["id"]
        lst = s.get(f"{API}/automations").json()
        found = [x for x in lst if x["id"] == aid]
        assert found and "cookies" not in found[0] and found[0]["cookie_count"] == 2
        # update without cookies keeps them
        u = s.put(f"{API}/automations/{aid}", json={"name": "TEST_auto2", "start_url": "https://quotes.toscrape.com", "task": "t2", "cookies": ""}).json()
        assert u["name"] == "TEST_auto2" and u["task"] == "t2" and u["cookie_count"] == 2
        # update with JSON export cookies
        u = s.put(f"{API}/automations/{aid}", json={"name": "TEST_auto2", "start_url": "https://quotes.toscrape.com", "task": "t2",
                                                     "cookies": '[{"name":"x","value":"1","domain":".toscrape.com","sameSite":"no_restriction","secure":true},{"name":"y","value":"2"},{"name":"z","value":"3"}]'}).json()
        assert u["cookie_count"] == 3
        # clear cookies
        u = s.put(f"{API}/automations/{aid}", json={"name": "TEST_auto2", "start_url": "https://quotes.toscrape.com", "task": "t2", "clear_cookies": True}).json()
        assert u["cookie_count"] == 0
        # invalid cookies
        r = s.put(f"{API}/automations/{aid}", json={"name": "n", "start_url": "https://quotes.toscrape.com", "task": "t", "cookies": "[{bad json"})
        assert r.status_code == 400
        # delete
        assert s.delete(f"{API}/automations/{aid}").json()["ok"] is True
        assert not [x for x in s.get(f"{API}/automations").json() if x["id"] == aid]
        assert s.put(f"{API}/automations/{aid}", json={"name": "n", "start_url": "a.com", "task": "t"}).status_code == 404
        assert s.post(f"{API}/automations/{aid}/run").status_code == 404

    def test_invalid_cookies_create(self, s):
        r = s.post(f"{API}/automations", json={"name": "TEST_bad", "start_url": "a.com", "task": "t", "cookies": '[{"value":"no name"}]'})
        assert r.status_code == 400
        r = s.post(f"{API}/automation-runs", json={"start_url": "https://quotes.toscrape.com", "task": "t", "cookies": "{bad"})
        assert r.status_code == 400

    def test_garbage_cookie_text_without_equals(self, s):
        # 'hello world' has no name=value pairs -> ideally 400, currently accepted with 0 cookies
        r = s.post(f"{API}/automations", json={"name": "TEST_garbage", "start_url": "a.com", "task": "t", "cookies": "hello world"})
        if r.status_code == 200:
            s.delete(f"{API}/automations/{r.json()['id']}")
        assert r.status_code == 400, f"accepted garbage cookies: {r.text}"


# Live run end-to-end on quotes.toscrape.com, frame + CSV + list
class TestLiveRun:
    def test_quotes_run(self, s):
        wait_slot(s)
        r = s.post(f"{API}/automation-runs", json={"start_url": "https://quotes.toscrape.com", "task": "Extract each quote, its author and tags from the first page.", "name": "TEST_quotes"})
        assert r.status_code == 200, r.text
        rid = r.json()["run_id"]
        time.sleep(8)
        f = s.get(f"{API}/automation-runs/{rid}/frame")
        assert f.status_code == 200 and f.headers["content-type"] == "image/jpeg" and len(f.content) > 1000
        d = wait_run(s, rid)
        assert d["status"] == "done", d
        assert d["data"], d["logs"]
        name, ds = next(iter(d["data"].items()))
        assert len(ds["rows"]) >= 10, len(ds["rows"])
        assert d["messages"] and d["logs"]
        f = s.get(f"{API}/automation-runs/{rid}/frame")
        assert f.status_code == 200
        c = s.get(f"{API}/automation-runs/{rid}/csv", params={"name": name})
        assert c.status_code == 200 and "text/csv" in c.headers["content-type"]
        assert len(c.text.strip().splitlines()) >= 11
        assert s.get(f"{API}/automation-runs/{rid}/csv", params={"name": "nope"}).status_code == 404
        runs = s.get(f"{API}/automation-runs").json()
        me = [x for x in runs if x["id"] == rid][0]
        assert me["status"] == "done" and me["rows"] == len(ds["rows"])

    def test_stop_run(self, s):
        wait_slot(s)
        r = s.post(f"{API}/automation-runs", json={"start_url": "https://books.toscrape.com", "task": "Extract title and price of every book on the first 10 pages.", "name": "TEST_stop"})
        rid = r.json()["run_id"]
        wait_run(s, rid, timeout=60, until=("running", "thinking"))
        time.sleep(5)
        assert s.post(f"{API}/automation-runs/{rid}/stop").json()["ok"] is True
        d = wait_run(s, rid, timeout=90)
        assert d["status"] == "stopped", d["status"]
        assert s.post(f"{API}/automation-runs/{rid}/stop").status_code == 409

    def test_saved_run(self, s):
        wait_slot(s)
        a = s.post(f"{API}/automations", json={"name": "TEST_saved_run", "start_url": "https://quotes.toscrape.com", "task": "Tell me the title of the page, extract nothing."}).json()
        r = s.post(f"{API}/automations/{a['id']}/run")
        assert r.status_code == 200
        rid = r.json()["run_id"]
        d = wait_run(s, rid, timeout=120)
        assert d["status"] == "done" and d["automation_id"] == a["id"]
        lst = [x for x in s.get(f"{API}/automations").json() if x["id"] == a["id"]][0]
        assert lst["last_run_at"]
        assert [x for x in s.get(f"{API}/automation-runs", params={"automation_id": a["id"]}).json() if x["id"] == rid]
        s.delete(f"{API}/automations/{a['id']}")
