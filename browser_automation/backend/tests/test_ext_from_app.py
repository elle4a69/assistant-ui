# "Run From App" extension features: frames, remote approvals, remote stop, zip manifest
import base64
import io
import json
import os
import zipfile

import pytest
import requests

BASE_URL = (os.environ.get("REACT_APP_BACKEND_URL") or open("/app/frontend/.env").read().split("REACT_APP_BACKEND_URL=")[1].split()[0]).rstrip("/")
API = f"{BASE_URL}/api"

# 1x1 jpeg
JPEG_B64 = ("/9j/4AAQSkZJRgABAQEASABIAAD/2wBDAP//////////////////////////////////////////////////////////////////////////////////////"
            "wgALCAABAAEBAREA/8QAFBABAAAAAAAAAAAAAAAAAAAAAP/aAAgBAQABPxA=")


@pytest.fixture
def s():
    x = requests.Session()
    x.headers.update({"Content-Type": "application/json"})
    return x


def new_run(s, name="TEST_from_app"):
    r = s.post(f"{API}/ext/runs", json={"task": "TEST task", "start_url": "https://example.com", "name": name})
    assert r.status_code == 200
    return r.json()["run_id"]


# Frames
class TestFrames:
    def test_frame_roundtrip(self, s):
        rid = new_run(s)
        assert s.get(f"{API}/automation-runs/{rid}").json()["has_frame"] is False
        assert s.get(f"{API}/automation-runs/{rid}/frame").status_code == 404
        r = s.post(f"{API}/ext/runs/{rid}/frame", json={"image": f"data:image/jpeg;base64,{JPEG_B64}"})
        assert r.status_code == 200 and r.json()["ok"] is True
        g = s.get(f"{API}/automation-runs/{rid}/frame")
        assert g.status_code == 200
        assert g.headers["content-type"].startswith("image/jpeg")
        assert g.content == base64.b64decode(JPEG_B64)
        assert s.get(f"{API}/automation-runs/{rid}").json()["has_frame"] is True

    def test_frame_too_large(self, s):
        rid = new_run(s)
        big = base64.b64encode(b"\xff" * 1_600_000).decode()
        r = s.post(f"{API}/ext/runs/{rid}/frame", json={"image": f"data:image/jpeg;base64,{big}"})
        assert r.status_code == 413

    def test_frame_invalid_base64(self, s):
        rid = new_run(s)
        r = s.post(f"{API}/ext/runs/{rid}/frame", json={"image": "data:image/jpeg;base64,abc"})
        print("invalid b64 status", r.status_code)
        assert r.status_code < 500

    def test_frame_unknown_run(self, s):
        r = s.post(f"{API}/ext/runs/000000000000000000000000/frame", json={"image": f"data:image/jpeg;base64,{JPEG_B64}"})
        print("frame unknown run status", r.status_code)
        assert r.status_code == 404


# Approvals
class TestApprovals:
    def test_pending_confirm_flow(self, s):
        rid = new_run(s)
        r = s.post(f"{API}/ext/runs/{rid}/pending", json={"action": {"type": "click", "ref": "e1", "label": "Submit order", "reason": "x"}})
        assert r.status_code == 200
        run = s.get(f"{API}/automation-runs/{rid}").json()
        assert run["status"] == "awaiting_confirmation"
        assert run["pending"]["label"] == "Submit order"
        assert run["pending"]["reason"] == "x"
        assert run["pending"]["action"]["ref"] == "e1"
        c = s.get(f"{API}/ext/runs/{rid}/control").json()
        assert c == {"decision": None, "stop": False}
        r = s.post(f"{API}/automation-runs/{rid}/confirm", json={"approve": True})
        assert r.status_code == 200
        c = s.get(f"{API}/ext/runs/{rid}/control").json()
        assert c["decision"] is True and c["stop"] is False
        run = s.get(f"{API}/automation-runs/{rid}").json()
        assert run["pending"] is None and run["status"] == "running"
        assert s.post(f"{API}/automation-runs/{rid}/confirm", json={"approve": True}).status_code == 409

    def test_deny(self, s):
        rid = new_run(s)
        s.post(f"{API}/ext/runs/{rid}/pending", json={"action": {"type": "click", "ref": "e2", "label": "Pay now"}})
        assert s.post(f"{API}/automation-runs/{rid}/confirm", json={"approve": False}).status_code == 200
        assert s.get(f"{API}/ext/runs/{rid}/control").json()["decision"] is False

    def test_second_pending_resets_decision(self, s):
        rid = new_run(s)
        s.post(f"{API}/ext/runs/{rid}/pending", json={"action": {"type": "click", "ref": "e2", "label": "Pay"}})
        s.post(f"{API}/automation-runs/{rid}/confirm", json={"approve": True})
        s.post(f"{API}/ext/runs/{rid}/pending", json={"action": {"type": "click", "ref": "e3", "label": "Delete"}})
        assert s.get(f"{API}/ext/runs/{rid}/control").json()["decision"] is None

    def test_pending_unknown_run(self, s):
        r = s.post(f"{API}/ext/runs/000000000000000000000000/pending", json={"action": {"type": "click"}})
        assert r.status_code in (404, 409)  # unknown or inactive run
        assert s.get(f"{API}/ext/runs/000000000000000000000000/control").status_code == 404

    def test_pending_on_finished_run(self, s):
        rid = new_run(s)
        s.post(f"{API}/ext/runs/{rid}/log", json={"logs": [], "status": "done"})
        r = s.post(f"{API}/ext/runs/{rid}/pending", json={"action": {"type": "click", "ref": "e1", "label": "Pay"}})
        st = s.get(f"{API}/automation-runs/{rid}").json()["status"]
        print("pending on done run ->", r.status_code, st)
        assert st == "done", "finished run revived to awaiting_confirmation"


# Stop
class TestStop:
    def test_stop_flow(self, s):
        rid = new_run(s)
        assert s.post(f"{API}/automation-runs/{rid}/stop").status_code == 200
        assert s.get(f"{API}/ext/runs/{rid}/control").json()["stop"] is True
        lr = s.post(f"{API}/ext/runs/{rid}/log", json={"logs": [{"text": "x"}]})
        assert lr.status_code == 200 and lr.json()["stop"] is True
        st = s.post(f"{API}/ext/runs/{rid}/step", json={"observation": None, "page_state": {"url": "https://example.com", "elements": []}})
        assert st.status_code == 409
        s.post(f"{API}/ext/runs/{rid}/log", json={"logs": [], "status": "stopped"})
        assert s.get(f"{API}/automation-runs/{rid}").json()["status"] == "stopped"

    def test_stop_while_awaiting(self, s):
        rid = new_run(s)
        s.post(f"{API}/ext/runs/{rid}/pending", json={"action": {"type": "click", "ref": "e1", "label": "Pay"}})
        assert s.post(f"{API}/automation-runs/{rid}/stop").status_code == 200
        c = s.get(f"{API}/ext/runs/{rid}/control").json()
        assert c["stop"] is True and c["decision"] is False
        assert s.get(f"{API}/automation-runs/{rid}").json()["pending"] is None

    def test_stop_finished(self, s):
        rid = new_run(s)
        s.post(f"{API}/ext/runs/{rid}/log", json={"logs": [], "status": "done"})
        assert s.post(f"{API}/automation-runs/{rid}/stop").status_code == 409


# Zip manifest
class TestZip:
    def test_manifest(self, s):
        r = s.get(f"{API}/extension/download", params={"api": BASE_URL})
        assert r.status_code == 200
        z = zipfile.ZipFile(io.BytesIO(r.content))
        names = z.namelist()
        assert "aether-pilot/runner.js" in names and "aether-pilot/bridge.js" in names
        m = json.loads(z.read("aether-pilot/manifest.json"))
        assert tuple(map(int, m["version"].split("."))) >= (1, 2, 0)
        cs = m["content_scripts"][0]
        assert cs["matches"] == [f"{BASE_URL}/*"] and cs["js"] == ["bridge.js"]
        assert BASE_URL in z.read("aether-pilot/config.js").decode()
