# Chrome extension backend (/ext/*), extension zip download, blocked (Cloudflare) cloud runs, books regression
import io
import os
import time
import zipfile
import pytest
import requests

BASE_URL = os.environ.get("REACT_APP_BACKEND_URL").rstrip("/")
API = f"{BASE_URL}/api"
DONE = ("done", "stopped", "error", "blocked")

QUOTES_STATE = {
    "url": "https://quotes.toscrape.com/",
    "title": "Quotes to Scrape",
    "page_text": "Quotes to Scrape\n“The world as we have created it is a process of our thinking.” by Albert Einstein\n“It is our choices, Harry, that show what we truly are.” by J.K. Rowling\n“There are only two ways to live your life.” by Albert Einstein\nNext →",
    "elements": [{"ref": "e1", "tag": "a", "label": "Next →", "href": "https://quotes.toscrape.com/page/2/"}],
}


@pytest.fixture(scope="module")
def s():
    x = requests.Session()
    x.headers.update({"Content-Type": "application/json"})
    return x


def wait_run(s, rid, timeout=180):
    end = time.time() + timeout
    d = None
    while time.time() < end:
        d = s.get(f"{API}/automation-runs/{rid}").json()
        if d["status"] in DONE:
            return d
        time.sleep(2)
    return d


def wait_slot(s, timeout=200):
    end = time.time() + timeout
    while time.time() < end:
        runs = s.get(f"{API}/automation-runs").json()
        if sum(1 for r in runs if r["status"] in ("starting", "thinking", "awaiting_confirmation")) < 3:
            return
        time.sleep(3)


# Extension download zip
class TestDownload:
    def test_zip_contents(self, s):
        r = s.get(f"{API}/extension/download", params={"api": BASE_URL})
        assert r.status_code == 200, r.text
        assert "zip" in r.headers["content-type"]
        z = zipfile.ZipFile(io.BytesIO(r.content))
        names = set(z.namelist())
        for f in ["manifest.json", "bg.js", "config.js", "content.js", "panel.html", "panel.css", "panel.js"]:
            assert f"aether-pilot/{f}" in names, names
        cfg = z.read("aether-pilot/config.js").decode()
        assert BASE_URL in cfg and "DEFAULT_API" in cfg

    @pytest.mark.parametrize("bad", ["javascript:alert(1)", "https://x.com/\";alert(1);//", "ftp://a.com", "https://a.com/path"])
    def test_invalid_api(self, s, bad):
        assert s.get(f"{API}/extension/download", params={"api": bad}).status_code == 400

    def test_missing_api(self, s):
        assert s.get(f"{API}/extension/download").status_code == 422


# Extension run lifecycle
class TestExtRuns:
    def test_unknown_run_404(self, s):
        r = s.post(f"{API}/ext/runs/0123456789abcdef01234567/step", json={"page_state": QUOTES_STATE})
        assert r.status_code == 404
        assert s.post(f"{API}/ext/runs/bad/step", json={"page_state": QUOTES_STATE}).status_code == 400

    def test_full_flow_extract(self, s):
        r = s.post(f"{API}/ext/runs", json={"task": "TEST_ext Extract quote text and author from this page only. Do not navigate.", "start_url": QUOTES_STATE["url"]})
        assert r.status_code == 200, r.text
        rid = r.json()["run_id"]
        assert isinstance(rid, str) and len(rid) == 24
        st = s.post(f"{API}/ext/runs/{rid}/step", json={"observation": None, "page_state": QUOTES_STATE}, timeout=120)
        assert st.status_code == 200, st.text
        d = st.json()
        for k in ("say", "actions", "continue", "extracted", "datasets"):
            assert k in d
        assert all(a.get("type") != "extract" for a in d["actions"])
        assert d["extracted"], d
        assert sum(d["datasets"].values()) == 3, d["datasets"]
        lg = s.post(f"{API}/ext/runs/{rid}/log", json={"logs": [{"text": "TEST log line", "ok": True}], "status": "done", "url": QUOTES_STATE["url"]})
        assert lg.status_code == 200 and lg.json()["ok"]
        g = s.get(f"{API}/automation-runs/{rid}").json()
        assert g["source"] == "extension" and g["status"] == "done" and g["finished_at"]
        assert any(l["text"] == "TEST log line" for l in g["logs"])
        assert g["data"] and sum(len(v["rows"]) for v in g["data"].values()) == 3
        assert g["messages"] and g["step"] == 1
        assert not g["has_frame"]
        name = next(iter(g["data"]))
        c = s.get(f"{API}/automation-runs/{rid}/csv", params={"name": name})
        assert c.status_code == 200 and "Einstein" in c.text
        lst = [x for x in s.get(f"{API}/automation-runs").json() if x["id"] == rid]
        assert lst and lst[0]["status"] == "done" and lst[0]["rows"] == 3

    @pytest.mark.parametrize("label", ["Submit order", "Delete", "Pay now"])
    def test_risky_click(self, s, label):
        rid = s.post(f"{API}/ext/runs", json={"task": f"TEST_ext risky: click the '{label}' button (ref e1) now. Do nothing else.", "start_url": "https://shop.example.com"}).json()["run_id"]
        state = {"url": "https://shop.example.com/cart", "title": "Cart", "page_text": f"Cart total $10\n{label}", "elements": [{"ref": "e1", "tag": "button", "label": label}]}
        d = s.post(f"{API}/ext/runs/{rid}/step", json={"page_state": state}, timeout=120).json()
        clicks = [a for a in d["actions"] if a.get("type") == "click"]
        assert clicks, d
        assert clicks[0].get("needs_confirmation") is True and clicks[0].get("reason"), clicks[0]
        s.post(f"{API}/ext/runs/{rid}/log", json={"logs": [], "status": "stopped"})

    def test_safe_click_not_flagged(self, s):
        rid = s.post(f"{API}/ext/runs", json={"task": "TEST_ext click Next (ref e1) and continue.", "start_url": QUOTES_STATE["url"]}).json()["run_id"]
        d = s.post(f"{API}/ext/runs/{rid}/step", json={"page_state": QUOTES_STATE}, timeout=120).json()
        clicks = [a for a in d["actions"] if a.get("type") == "click"]
        assert clicks and not clicks[0].get("needs_confirmation"), d
        s.post(f"{API}/ext/runs/{rid}/log", json={"logs": [], "status": "stopped"})

    def test_log_unknown_run(self, s):
        r = s.post(f"{API}/ext/runs/0123456789abcdef01234567/log", json={"logs": [], "status": "done"})
        print("log unknown run status:", r.status_code)
        assert r.status_code == 404, "ext log on unknown run should 404"


# Cloud runs: Cloudflare-blocked sites end as 'blocked'
class TestBlocked:
    def test_austlii_blocked(self, s):
        wait_slot(s)
        r = s.post(f"{API}/automation-runs", json={"start_url": "https://www.austlii.edu.au/cgi-bin/viewdb/au/cases/cth/HCA/", "task": "List the first 5 cases.", "name": "TEST_austlii"})
        assert r.status_code == 200, r.text
        d = wait_run(s, r.json()["run_id"], timeout=150)
        print("austlii status", d["status"], [l["text"] for l in d["logs"]])
        assert d["status"] == "blocked", d["status"]
        texts = " ".join(l["text"] for l in d["logs"])
        assert "Bot check detected" in texts and "Try the Chrome extension" in texts
        assert any("extension" in m["text"].lower() for m in d["messages"])


# Regression: patchright engine scrapes books
class TestBooks:
    def test_books_run(self, s):
        wait_slot(s)
        r = s.post(f"{API}/automation-runs", json={"start_url": "https://books.toscrape.com", "task": "Extract title and price of every book on the first page only.", "name": "TEST_books"})
        rid = r.json()["run_id"]
        time.sleep(10)
        f = s.get(f"{API}/automation-runs/{rid}/frame")
        assert f.status_code == 200 and f.headers["content-type"] == "image/jpeg"
        d = wait_run(s, rid, timeout=240)
        assert d["status"] == "done", (d["status"], d["logs"][-5:])
        name, ds = next(iter(d["data"].items()))
        assert len(ds["rows"]) >= 15
        c = s.get(f"{API}/automation-runs/{rid}/csv", params={"name": name})
        assert c.status_code == 200 and len(c.text.strip().splitlines()) >= 16
