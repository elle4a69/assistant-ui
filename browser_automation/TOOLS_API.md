# Aether Tools API: guide for IDE agents and scripts

This API lets an outside agent (Cursor, Claude Code, Copilot, Windsurf, a Python script, etc.) drive a web browser through Aether.

- **No key, no login.** It's meant for local use only. Don't expose it to the internet.
- **Base URL:** your Aether backend, e.g. `http://localhost:8350` when you run it locally. Every path below starts with `/api`.
- **Live index:** `GET /api/tools` lists every endpoint and action. This guide is also served at `GET /api/tools/docs` (markdown), so an agent can read it itself.
- All bodies are JSON (`Content-Type: application/json`). Errors come back as `{"detail": "message"}`.

---

## 1. Pick a browser

| | Cloud browser | Your Chrome (extension) |
|---|---|---|
| Runs on | the Aether server (headless-like Chromium) | your own Chrome window |
| Paths | `/api/tools/browser/...` | `/api/tools/ext/...` |
| Logins | paste cookies on open | uses whatever you're already logged into |
| Sites that block bots (Cloudflare, AustLII...) | often blocked | works (your own connection) |
| Needs | nothing | Chrome open, Aether Pilot extension installed, **Allow outside agents** on |
| Handle | `session_id` | `tab_id` |

**Rule of thumb:** use your Chrome for anything behind a login or bot protection. Use the cloud browser for quick public pages.

---

## 2. The loop every agent should follow

1. **Open** a page and get a `snapshot`.
2. **Read** `snapshot.elements` and find the element you need by its `label`, `tag`, `type` or `name`.
3. **Act** using that element's `ref` (e.g. `"e12"`).
4. Every act response includes a **fresh snapshot**. Use the new refs, because **refs can change after any action or navigation**.
5. Repeat. Close the session or tab when you're done.

### Snapshot shape
```json
{
  "url": "https://quotes.toscrape.com/login",
  "title": "Quotes to Scrape",
  "page_text": "visible text of the page (trimmed)...",
  "elements": [
    { "ref": "e2", "tag": "a", "label": "Login", "href": "https://quotes.toscrape.com/login" },
    { "ref": "e3", "tag": "input", "label": "Username", "type": "text", "name": "username", "value": "" },
    { "ref": "e4", "tag": "input", "label": "password", "type": "password", "name": "password", "value": "" },
    { "ref": "e5", "tag": "input", "label": "Login", "type": "submit", "value": "Login" }
  ]
}
```
Only visible, interactive elements are listed (links, buttons, inputs, selects, textareas, checkboxes, and ARIA buttons/options). Select elements may include their `options`.

---

## 3. Actions

Send one action per call as `{"action": {...}}` (cloud) or `{"tab_id": 123, "action": {...}}` (Chrome).

| Action | Example | Notes |
|---|---|---|
| navigate | `{"type":"navigate","url":"https://example.com"}` | go to a URL |
| back | `{"type":"back"}` | browser back |
| click | `{"type":"click","ref":"e5"}` | links, buttons, custom dropdown options |
| type | `{"type":"type","ref":"e3","text":"alice","submit":false}` | replaces the value. `submit:true` presses Enter afterwards |
| select | `{"type":"select","ref":"e7","value":"Australia"}` | native `<select>`, matched by value or visible text |
| check | `{"type":"check","ref":"e9","checked":true}` | checkbox or radio |
| press | `{"type":"press","key":"Enter"}` | any key: `Tab`, `Escape`, `ArrowDown`... |
| scroll | `{"type":"scroll","direction":"down"}` or `{"type":"scroll","ref":"e40"}` | page scroll, or scroll an element into view |
| wait | `{"type":"wait","ms":1500}` | let slow pages settle |

Act response: `{"ok": true, "result": "Clicked Login", "snapshot": {...}}`. If the action itself failed (for example, the element is gone), the call still returns HTTP 200 with `{"ok": false, "error": "...", "snapshot": {...}}`. Read the new snapshot and try again.

---

## 4. Cloud browser endpoints

| Method & path | Body / query | Returns |
|---|---|---|
| `POST /api/tools/browser/open` | `{"url": "...", "cookies": "optional"}` | `{session_id, snapshot}` |
| `GET /api/tools/browser/{session_id}/snapshot` | | snapshot |
| `POST /api/tools/browser/{session_id}/act` | `{"action": {...}}` | `{ok, result or error, snapshot}` |
| `GET /api/tools/browser/{session_id}/screenshot` | | `image/jpeg` |
| `DELETE /api/tools/browser/{session_id}` | | `{ok}` |
| `GET /api/tools/browser` | | open sessions `[{session_id, url, title}]` |

- You can have at most **5 sessions** open at once (more gives 429). A session closes itself after **15 minutes** without use.
- `cookies` accepts a JSON export from a cookie extension or a raw `name=value; name2=value2` header string.
- Private or internal addresses are blocked (400).

## 5. Your Chrome endpoints (extension)

Setup, once: open the app's **Automate** or **Cases** page, then download the extension. Unzip it, go to `chrome://extensions`, turn on Developer mode, click **Load unpacked** and pick the `aether-pilot` folder. Then go to the side panel, open settings and turn on **Allow outside agents**. Keep Chrome open.

| Method & path | Body / query | Returns |
|---|---|---|
| `GET /api/tools/ext/status` | | `{connected, version}`. **Check this first.** |
| `GET /api/tools/ext/tabs` | | `[{tab_id, url, title, active, window_id}]` |
| `POST /api/tools/ext/open` | `{"url": "..."}` | `{tab_id, snapshot}` (new tab) |
| `GET /api/tools/ext/snapshot?tab_id=123` | | snapshot |
| `POST /api/tools/ext/act` | `{"tab_id": 123, "action": {...}}` | `{ok, result, snapshot}` |
| `GET /api/tools/ext/screenshot?tab_id=123` | | `image/jpeg` (Chrome brings that tab to the front to take it) |
| `POST /api/tools/ext/close` | `{"tab_id": 123}` | `{ok}` |
| `POST /api/tools/ext/case-search` | `{"url": "<results page>", "limit": 50}` | `{run_id}`. See section 7 |

- The extension runs **one command at a time**, in order. Send calls one after another. Don't fire them in parallel.
- If you leave out `tab_id`, the command uses the last tab you worked in, or the active tab if there isn't one.
- Each call waits up to 90 seconds for Chrome to answer.

## 6. Templates (field discovery)

| Method & path | Body | Returns |
|---|---|---|
| `POST /api/templates/discover` | `{"url": "...", "via": "cloud" \| "extension", "cookies": "optional"}` | `{url, title, forms[], fields[], buttons[], counts}` |
| `GET /api/templates` | | saved templates |
| `POST /api/templates` | `{name, url, via, fields, buttons, forms, notes}` | saved template |
| `PUT /api/templates/{id}` | same as POST | updated |
| `DELETE /api/templates/{id}` | | `{ok}` |

Each discovered field has `key`, `label`, `type`, `tag`, `name`, `id`, `selector`, `required`, `placeholder`, `options`, `form`, `section`, `frame`, `visible` and `default`. Use a template as a fill plan: open the page, find each field's element in the snapshot by `label`/`name`, then `type`/`select`/`check` it.

## 7. Whole tasks done by Aether's own AI agent

Instead of driving every step, you can hand over a goal:

| Method & path | Body | Returns |
|---|---|---|
| `POST /api/automation-runs` | `{"start_url": "...", "task": "plain-English goal", "cookies": "optional"}` | `{run_id}` (cloud browser) |
| `GET /api/automation-runs/{run_id}` | | `{status, step, url, logs[], messages[], data, pending}` |
| `POST /api/automation-runs/{run_id}/confirm` | `{"approve": true}` | approve or deny a paused risky action |
| `POST /api/automation-runs/{run_id}/stop` | | stop |
| `GET /api/automation-runs/{run_id}/csv?name=<dataset>` | | CSV of an extracted dataset |
| `GET /api/case-runs/{run_id}/json` | | combined JSON from a case search |
| `GET /api/automation-runs` | | recent runs |

`status` is one of `starting`, `running`, `thinking`, `awaiting_confirmation`, `done`, `stopped`, `blocked` or `error`. Poll every 2 to 3 seconds until it's `done`, `stopped`, `blocked` or `error`. Extracted tables are in `data.<dataset>.columns` and `data.<dataset>.rows`. When `awaiting_confirmation`, `pending` shows the action waiting for approval (submit, pay, delete, send...).

---

## 8. Errors

| Code | Meaning | What to do |
|---|---|---|
| 400 | bad input, blocked address, or the extension command failed | read `detail` and fix the call |
| 404 | session, tab or run not found | reopen, since it may have expired |
| 409 | nothing to confirm, or the run already finished | carry on |
| 424 | the page could not load, or Chrome didn't answer in time | retry once, or switch browser type |
| 429 | 5 cloud sessions already open | close one |
| 503 | the Chrome extension isn't connected | open Chrome, check **Allow outside agents** is on, then wait about 5 seconds |

---

## 9. Quick start

### Python helper (recommended, no installs)
Get it straight into your project:
```bash
curl -o aether_browser.py "http://localhost:8350/api/tools/python?api=http://localhost:8350"
```
```python
from aether_browser import Browser

with Browser() as b:                    # your Chrome if connected, else the cloud browser ("chrome"/"cloud" to force)
    b.open("https://quotes.toscrape.com/login")
    b.fill({"Username": "alice", "Password": "secret"}, submit="Login")   # find by label/name/placeholder or ref
    print(b.url, b.title, b.text[:300])
    b.screenshot("page.jpg")
```
| Method | Does |
|---|---|
| `open(url)` / `goto(url)` / `back()` / `refresh()` | open a page (new tab or session), navigate, re-read |
| `click(t)` · `type(t, text, submit=False)` · `select(t, value)` · `check(t, True)` · `press(key)` · `scroll("down" \| t)` · `wait(ms)` | actions; `t` is a ref (`"e5"`), label text, name or placeholder |
| `fill({label: value, ...}, submit=None)` | fill many fields; bools tick checkboxes, selects are chosen |
| `find(t, tag=None)` · `find_all(text)` · `elements` · `text` · `url` · `title` | read the page. Buttons and fields win over links with the same text; pass `tag="a"` to target a link |
| `wait_for(text, timeout=20)` | wait until text appears |
| `screenshot(path=None)` | JPEG bytes |
| `tabs()` · `use_tab(tab_id)` | work in an existing Chrome tab |
| `discover(url=None)` | deep field scan (Templates) |
| `run_task(start_url, task)` · `approve(id)` · `deny(id)` · `stop(id)` | hand a whole goal to Aether's AI agent |
| `case_search(url, limit)` | case search in your Chrome, returns the combined JSON |
| `close()` | close the tab or session (automatic with `with`) |

Errors raise `AetherError` (`.status`, `.detail`). An element that isn't found raises `LookupError`, which lists the labels on the page. Set `AETHER_API` to change the server without editing the code.

### curl
```bash
API=http://localhost:8350
curl -s $API/api/tools/ext/status
TAB=$(curl -s -X POST $API/api/tools/ext/open -H 'Content-Type: application/json' -d '{"url":"https://quotes.toscrape.com/login"}' | python3 -c "import sys,json;print(json.load(sys.stdin)['tab_id'])")
curl -s -X POST $API/api/tools/ext/act -H 'Content-Type: application/json' -d "{\"tab_id\":$TAB,\"action\":{\"type\":\"type\",\"ref\":\"e3\",\"text\":\"alice\"}}"
```

### Python
```python
import requests
API = "http://localhost:8350/api"

def find(snap, label):
    return next(e["ref"] for e in snap["elements"] if label.lower() in (e.get("label") or "").lower())

r = requests.post(f"{API}/tools/browser/open", json={"url": "https://quotes.toscrape.com/login"}).json()
sid, snap = r["session_id"], r["snapshot"]
snap = requests.post(f"{API}/tools/browser/{sid}/act", json={"action": {"type": "type", "ref": find(snap, "username"), "text": "alice"}}).json()["snapshot"]
snap = requests.post(f"{API}/tools/browser/{sid}/act", json={"action": {"type": "type", "ref": find(snap, "password"), "text": "secret", "submit": True}}).json()["snapshot"]
print(snap["url"], snap["title"])
requests.delete(f"{API}/tools/browser/{sid}")
```

### JavaScript (Node 18+)
```js
const API = "http://localhost:8350/api";
const post = (p, b) => fetch(API + p, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(b) }).then((r) => r.json());
const { tab_id, snapshot } = await post("/tools/ext/open", { url: "https://books.toscrape.com" });
const next = snapshot.elements.find((e) => /next/i.test(e.label || ""));
const res = await post("/tools/ext/act", { tab_id, action: { type: "click", ref: next.ref } });
console.log(res.snapshot.url);
```

---

## 10. Paste this into your IDE agent's rules / instructions

```
You can control a web browser through the Aether Tools API at http://localhost:8350/api (no key).
Read GET /api/tools/docs once for the full reference.
- Easiest from Python: curl -o aether_browser.py "http://localhost:8350/api/tools/python?api=http://localhost:8350"
  then `from aether_browser import Browser` (b.open, b.fill, b.click, b.type, b.text, b.close).
- Prefer my own Chrome: first GET /api/tools/ext/status. If connected, use /api/tools/ext/* with tab_id.
  Otherwise use the cloud browser /api/tools/browser/* with session_id.
- Loop: open -> read snapshot.elements -> act with one action using an element "ref" -> use the NEW snapshot
  returned by act (refs change after every action) -> repeat.
- Find elements by label/name/type in snapshot.elements; read page content from snapshot.page_text.
- Send extension commands one at a time (never in parallel).
- Never submit, pay, delete or send anything without asking me first.
- When finished, close the tab (/api/tools/ext/close) or session (DELETE /api/tools/browser/{id}).
- For long goals you may instead POST /api/automation-runs {start_url, task} and poll GET /api/automation-runs/{id}.
```
