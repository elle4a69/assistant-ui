# Case Search backend API tests: ext run creation (kind/limit), /case append, json export, guards
import json
import os
import pytest
import requests

BASE_URL = (os.environ.get("REACT_APP_BACKEND_URL") or open("/app/frontend/.env").read().split("REACT_APP_BACKEND_URL=")[1].split()[0]).rstrip("/")
API = f"{BASE_URL}/api"

CASE = lambda n: {"url": f"https://example.com/cases/{n}", "title": f"TEST_Case {n}", "heading": f"TEST_Heading {n}", "citation": f"[2020] HCA {n}",
                  "citations": [f"[2020] HCA {n}"], "fields": {"Court": "HCA"}, "metadata": {},
                  "sections": [{"title": "Preamble", "level": 0, "anchor": None, "paragraphs": [{"text": "p", "markdown": "[a](https://example.com/a)", "links": []}], "links": [], "text": "p"}],
                  "links": [{"text": "a", "href": "https://example.com/a", "raw_href": "/a", "internal": True, "in_page": False, "section": 0}],
                  "stats": {"sections": 1, "paragraphs": 1, "links": 1}}

created = []


def mk(kind="case_search", limit=5):
    r = requests.post(f"{API}/ext/runs", json={"task": "TEST_case search", "start_url": "https://example.com/list", "name": "TEST_case", "kind": kind, "limit": limit})
    assert r.status_code == 200, r.text
    rid = r.json()["run_id"]
    created.append(rid)
    return rid


@pytest.fixture(scope="module", autouse=True)
def cleanup():
    yield
    # No DELETE /automation-runs endpoint exists -> clean directly in Mongo
    from bson import ObjectId
    from pymongo import MongoClient
    env = dict(l.split("=", 1) for l in open("/app/backend/.env").read().splitlines() if "=" in l)
    db = MongoClient(env["MONGO_URL"].strip('"'))[env["DB_NAME"].strip('"')]
    db.case_items.delete_many({"run_id": {"$in": created}})
    db.automation_runs.delete_many({"_id": {"$in": [ObjectId(r) for r in created]}})


def test_create_case_run_kind_limit():
    rid = mk()
    d = requests.get(f"{API}/automation-runs/{rid}").json()
    assert d["kind"] == "case_search" and d["limit"] == 5 and d["status"] == "running" and d["source"] == "extension"


def test_list_includes_kind():
    rid = mk()
    lst = requests.get(f"{API}/automation-runs").json()
    item = next(x for x in lst if x["id"] == rid)
    assert item["kind"] == "case_search"
    assert all("kind" in x for x in lst)


def test_case_append_rows_and_json_order():
    rid = mk()
    for n in (1, 2, 3):
        r = requests.post(f"{API}/ext/runs/{rid}/case", json={"case": CASE(n)})
        assert r.status_code == 200 and r.json()["count"] == n
    d = requests.get(f"{API}/automation-runs/{rid}").json()
    rows = d["data"]["cases"]["rows"]
    assert len(rows) == 3 and rows[0]["title"] == "TEST_Heading 1" and rows[2]["citation"] == "[2020] HCA 3"
    assert set(["title", "citation", "sections", "paragraphs", "links", "url"]) <= set(d["data"]["cases"]["columns"])
    j = requests.get(f"{API}/case-runs/{rid}/json")
    assert j.status_code == 200 and "attachment" in j.headers.get("content-disposition", "")
    body = json.loads(j.text)
    assert body["source_url"] == "https://example.com/list" and body["requested_results"] == 5 and body["collected_results"] == 3
    assert [c["rank"] for c in body["cases"]] == [1, 2, 3]
    assert body["cases"][1]["title"] == "TEST_Case 2" and "_id" not in body["cases"][0]
    for k in ("status", "generated_at"):
        assert k in body


def test_json_empty_run_valid():
    rid = mk()
    body = requests.get(f"{API}/case-runs/{rid}/json").json()
    assert body["cases"] == [] and body["collected_results"] == 0


def test_case_after_done_409():
    rid = mk()
    assert requests.post(f"{API}/ext/runs/{rid}/log", json={"logs": [], "status": "done"}).status_code == 200
    r = requests.post(f"{API}/ext/runs/{rid}/case", json={"case": CASE(1)})
    assert r.status_code == 409


def test_case_after_stop_409():
    rid = mk()
    requests.post(f"{API}/automation-runs/{rid}/stop")
    r = requests.post(f"{API}/ext/runs/{rid}/case", json={"case": CASE(1)})
    assert r.status_code == 409
    assert requests.post(f"{API}/ext/runs/{rid}/log", json={"logs": []}).json()["stop"] is True


def test_case_on_agent_run_404():
    rid = mk(kind="agent", limit=None)
    assert requests.post(f"{API}/ext/runs/{rid}/case", json={"case": CASE(1)}).status_code == 404
    assert requests.get(f"{API}/case-runs/{rid}/json").status_code == 404


def test_case_unknown_run_404():
    assert requests.post(f"{API}/ext/runs/000000000000000000000000/case", json={"case": CASE(1)}).status_code == 404


def test_case_invalid_payload_422():
    rid = mk()
    assert requests.post(f"{API}/ext/runs/{rid}/case", json={"nocase": 1}).status_code == 422


def test_case_beyond_limit():
    # Edge: server does not enforce limit (informational)
    rid = mk(limit=1)
    requests.post(f"{API}/ext/runs/{rid}/case", json={"case": CASE(1)})
    r = requests.post(f"{API}/ext/runs/{rid}/case", json={"case": CASE(2)})
    print("beyond-limit status", r.status_code)
    assert r.status_code in (200, 409)
