# Manual probe: risky confirmation flow on httpbin pizza form (deny path)
import os, time, requests, json
API = os.environ["REACT_APP_BACKEND_URL"].rstrip("/") + "/api"
rid = requests.post(f"{API}/automation-runs", json={"start_url": "https://httpbin.org/forms/post", "task": "Fill the pizza order form with demo data and submit the order"}).json()["run_id"]
print("rid", rid)
end = time.time() + 240
seen = False
while time.time() < end:
    d = requests.get(f"{API}/automation-runs/{rid}").json()
    if d["status"] == "awaiting_confirmation" and not seen:
        seen = True
        print("PENDING", json.dumps(d["pending"]))
        print("URL", d["url"])
        print(requests.post(f"{API}/automation-runs/{rid}/confirm", json={"approve": False}).json())
    if d["status"] in ("done", "stopped", "error"):
        break
    time.sleep(1.5)
print("FINAL", d["status"], d["url"], "seen_confirm", seen)
for l in d["logs"]:
    print("LOG", l["ok"], l["text"])
for m in d["messages"]:
    print("MSG", m["text"])
