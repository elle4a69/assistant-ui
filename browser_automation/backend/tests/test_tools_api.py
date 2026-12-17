# Local tools API tests: index, open/snapshot/act/screenshot/list/delete, guards (404/400/429)
import os
import pytest
import requests

BASE_URL = (os.environ.get("REACT_APP_BACKEND_URL") or open("/app/frontend/.env").read().split("REACT_APP_BACKEND_URL=")[1].split()[0]).rstrip("/")
API = f"{BASE_URL}/api"
opened = []


def open_session(url):
    r = requests.post(f"{API}/tools/browser/open", json={"url": url}, timeout=90)
    if r.status_code == 200:
        opened.append(r.json()["session_id"])
    return r


@pytest.fixture(scope="module", autouse=True)
def cleanup():
    yield
    for sid in opened:
        requests.delete(f"{API}/tools/browser/{sid}", timeout=30)


def find_ref(snap, pred):
    for e in snap["elements"]:
        if pred(e):
            return e["ref"]
    return None


def test_tools_index():
    r = requests.get(f"{API}/tools", timeout=20)
    assert r.status_code == 200
    d = r.json()
    assert "POST /api/tools/browser/open" in d["endpoints"]
    assert "DELETE /api/tools/browser/{session_id}" in d["endpoints"]
    assert any(a.startswith("click") for a in d["actions"])


def test_open_quotes_click_next_screenshot_list_delete():
    r = open_session("https://quotes.toscrape.com")
    assert r.status_code == 200, r.text
    d = r.json()
    sid = d["session_id"]
    assert isinstance(sid, str) and d.get("snapshot"), d
    snap = d["snapshot"]
    assert "quotes.toscrape.com" in snap["url"]
    assert len(snap["elements"]) > 5
    ref = find_ref(snap, lambda e: "Next" in (e.get("label") or ""))
    assert ref, [e.get("label") for e in snap["elements"]][:40]
    a = requests.post(f"{API}/tools/browser/{sid}/act", json={"action": {"type": "click", "ref": ref}}, timeout=60)
    assert a.status_code == 200, a.text
    ad = a.json()
    assert ad["ok"] is True, ad
    assert "/page/2/" in ad["snapshot"]["url"]
    # snapshot endpoint
    s = requests.get(f"{API}/tools/browser/{sid}/snapshot", timeout=30)
    assert s.status_code == 200 and "/page/2/" in s.json()["url"]
    # screenshot
    sc = requests.get(f"{API}/tools/browser/{sid}/screenshot", timeout=30)
    assert sc.status_code == 200
    assert sc.headers["content-type"].startswith("image/jpeg")
    assert sc.content[:3] == b"\xff\xd8\xff"
    # list
    lst = requests.get(f"{API}/tools/browser", timeout=30).json()
    assert any(x["session_id"] == sid and "/page/2/" in (x["url"] or "") for x in lst)
    # delete
    dl = requests.delete(f"{API}/tools/browser/{sid}", timeout=30)
    assert dl.status_code == 200 and dl.json()["ok"] is True
    opened.remove(sid)
    assert requests.get(f"{API}/tools/browser/{sid}/snapshot", timeout=20).status_code == 404
    assert requests.delete(f"{API}/tools/browser/{sid}", timeout=20).status_code == 404


def test_type_into_httpbin_form():
    r = open_session("https://httpbin.org/forms/post")
    assert r.status_code == 200, r.text
    sid = r.json()["session_id"]
    snap = r.json()["snapshot"]
    assert snap, r.json()
    ref = find_ref(snap, lambda e: e.get("tag") == "input" and "name" in (str(e.get("label", "")) + str(e.get("name", ""))).lower())
    if not ref:
        ref = find_ref(snap, lambda e: e.get("tag") == "input")
    assert ref, snap["elements"][:10]
    a = requests.post(f"{API}/tools/browser/{sid}/act", json={"action": {"type": "type", "ref": ref, "text": "TEST_Jane"}}, timeout=60).json()
    assert a["ok"] is True, a
    assert "TEST_Jane" in a["result"]
    el = [e for e in a["snapshot"]["elements"] if e["ref"] == ref]
    print("typed element:", el)


def test_unknown_sid_404():
    assert requests.get(f"{API}/tools/browser/nope123/snapshot", timeout=20).status_code == 404
    assert requests.post(f"{API}/tools/browser/nope123/act", json={"action": {"type": "back"}}, timeout=20).status_code == 404
    assert requests.get(f"{API}/tools/browser/nope123/screenshot", timeout=20).status_code == 404


@pytest.mark.parametrize("url", ["http://localhost:8350", "http://127.0.0.1", "http://169.254.169.254/latest"])
def test_private_url_rejected(url):
    r = requests.post(f"{API}/tools/browser/open", json={"url": url}, timeout=20)
    assert r.status_code == 400, r.text


def test_act_navigate_private_rejected():
    r = open_session("https://example.com")
    assert r.status_code == 200
    sid = r.json()["session_id"]
    a = requests.post(f"{API}/tools/browser/{sid}/act", json={"action": {"type": "navigate", "url": "http://localhost:8350/api/tools"}}, timeout=30).json()
    assert a["ok"] is False and "not allowed" in a["error"]


def test_session_cap_429():
    existing = len(requests.get(f"{API}/tools/browser", timeout=20).json())
    codes = []
    for _ in range(6 - existing):
        codes.append(open_session("https://example.com").status_code)
    assert codes[-1] == 429, codes
    assert all(c == 200 for c in codes[:-1]), codes
