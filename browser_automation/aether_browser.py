"""Aether browser helper: drive your Chrome (Aether Pilot extension) or the cloud browser in a few lines.

    from aether_browser import Browser
    with Browser() as b:                      # your Chrome if connected, else the cloud browser
        b.open("https://quotes.toscrape.com/login")
        b.type("Username", "alice")
        b.type("Password", "secret", submit=True)
        print(b.url, b.text[:200])

Plain Python 3.8+, no installs. Full API guide: GET <api>/api/tools/docs
"""
import json
import os
import re
import time
import urllib.error
import urllib.request

DEFAULT_API = os.environ.get("AETHER_API", "http://localhost:8350")
DONE = ("done", "stopped", "blocked", "error")


class AetherError(Exception):
    def __init__(self, status, detail):
        super().__init__(f"[{status}] {detail}")
        self.status, self.detail = status, detail


class Browser:
    """mode: "auto" (Chrome if connected, else cloud), "chrome" or "cloud"."""

    def __init__(self, api=None, mode="auto", cookies=None, timeout=120):
        self.api = (api or DEFAULT_API).rstrip("/") + "/api"
        self.cookies, self.timeout = cookies, timeout
        if mode == "auto":
            mode = "chrome" if self.chrome_connected() else "cloud"
        if mode not in ("chrome", "cloud"):
            raise ValueError("mode must be 'auto', 'chrome' or 'cloud'")
        self.mode, self.session_id, self.tab_id, self.snapshot = mode, None, None, {}

    # ---------- HTTP ----------
    def _req(self, method, path, body=None, raw=False):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.api + path, data=data, method=method, headers={"Content-Type": "application/json", "User-Agent": "aether-browser/1.0 (python)"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                out = r.read()
        except urllib.error.HTTPError as e:
            text = e.read().decode(errors="replace")
            try:
                text = json.loads(text).get("detail", text)
            except ValueError:
                pass
            raise AetherError(e.code, text) from None
        except urllib.error.URLError as e:
            raise AetherError(0, f"Cannot reach Aether at {self.api}: {e.reason}") from None
        return out if raw else json.loads(out or b"null")

    # ---------- status ----------
    def chrome_connected(self):
        try:
            return bool(self._req("GET", "/tools/ext/status").get("connected"))
        except AetherError:
            return False

    @property
    def url(self):
        return self.snapshot.get("url")

    @property
    def title(self):
        return self.snapshot.get("title")

    @property
    def text(self):
        return self.snapshot.get("page_text", "")

    @property
    def elements(self):
        return self.snapshot.get("elements", [])

    # ---------- pages ----------
    def open(self, url):
        """Open url (a new tab in Chrome, or a new cloud session). Returns the snapshot."""
        if self.mode == "chrome":
            r = self._req("POST", "/tools/ext/open", {"url": url})
            self.tab_id, self.snapshot = r["tab_id"], r["snapshot"]
        else:
            if self.session_id:
                return self.goto(url)
            r = self._req("POST", "/tools/browser/open", {"url": url, "cookies": self.cookies})
            self.session_id, self.snapshot = r["session_id"], r["snapshot"]
        return self.snapshot

    def refresh(self):
        """Re-read the current page."""
        if self.mode == "chrome":
            q = f"?tab_id={self.tab_id}" if self.tab_id else ""
            self.snapshot = self._req("GET", f"/tools/ext/snapshot{q}")
        else:
            self.snapshot = self._req("GET", f"/tools/browser/{self._sid()}/snapshot")
        return self.snapshot

    def tabs(self):
        """Your Chrome tabs (Chrome mode only)."""
        return self._req("GET", "/tools/ext/tabs")

    def use_tab(self, tab_id):
        """Work in an existing Chrome tab."""
        self.mode, self.tab_id = "chrome", tab_id
        return self.refresh()

    def screenshot(self, path=None):
        """Return JPEG bytes; also write them to path if given."""
        if self.mode == "chrome":
            q = f"?tab_id={self.tab_id}" if self.tab_id else ""
            img = self._req("GET", f"/tools/ext/screenshot{q}", raw=True)
        else:
            img = self._req("GET", f"/tools/browser/{self._sid()}/screenshot", raw=True)
        if path:
            with open(path, "wb") as f:
                f.write(img)
        return img

    def close(self):
        try:
            if self.mode == "chrome" and self.tab_id:
                self._req("POST", "/tools/ext/close", {"tab_id": self.tab_id})
            elif self.session_id:
                self._req("DELETE", f"/tools/browser/{self.session_id}")
        except AetherError:
            pass
        self.session_id = self.tab_id = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ---------- finding elements ----------
    def find(self, target, tag=None):
        """Element by ref ("e12") or by label / name / placeholder / value (exact match first, then contains; buttons/fields before links)."""
        if isinstance(target, dict):
            return target
        els = [e for e in self.elements if not tag or e.get("tag") == tag]
        if re.fullmatch(r"e\d+", str(target)):
            for e in els:
                if e["ref"] == target:
                    return e
        t = str(target).strip().lower()
        keys = ("label", "name", "placeholder", "value", "type")
        els = sorted(els, key=lambda e: e.get("tag") == "a")  # prefer form controls/buttons over links on ties
        for match in (lambda v: v == t, lambda v: t in v):
            for e in els:
                if any(match(str(e.get(k) or "").strip().lower()) for k in keys):
                    return e
        labels = ", ".join(repr(e.get("label")) for e in els[:40] if e.get("label"))
        raise LookupError(f"No element matching {target!r}. Some labels on the page: {labels}")

    def find_all(self, text, tag=None):
        t = text.lower()
        return [e for e in self.elements if (not tag or e.get("tag") == tag) and t in str(e.get("label") or "").lower()]

    # ---------- actions ----------
    def act(self, action):
        """Run one raw action dict, e.g. {"type": "click", "ref": "e5"}. Raises AetherError if it fails."""
        if self.mode == "chrome":
            r = self._req("POST", "/tools/ext/act", {"tab_id": self.tab_id, "action": action})
            self.tab_id = r.get("tab_id", self.tab_id)
        else:
            r = self._req("POST", f"/tools/browser/{self._sid()}/act", {"action": action})
        self.snapshot = r.get("snapshot") or self.snapshot
        if not r.get("ok", True):
            raise AetherError(200, r.get("error") or "Action failed")
        return r.get("result")

    def click(self, target):
        return self.act({"type": "click", "ref": self.find(target)["ref"]})

    def type(self, target, text, submit=False):
        return self.act({"type": "type", "ref": self.find(target)["ref"], "text": str(text), "submit": submit})

    def select(self, target, value):
        return self.act({"type": "select", "ref": self.find(target)["ref"], "value": str(value)})

    def check(self, target, checked=True):
        return self.act({"type": "check", "ref": self.find(target)["ref"], "checked": checked})

    def press(self, key):
        return self.act({"type": "press", "key": key})

    def scroll(self, direction="down", target=None):
        a = {"type": "scroll", "ref": self.find(target)["ref"]} if target else {"type": "scroll", "direction": direction}
        return self.act(a)

    def goto(self, url):
        self.act({"type": "navigate", "url": url})
        return self.snapshot

    def back(self):
        return self.act({"type": "back"})

    def wait(self, ms=1000):
        return self.act({"type": "wait", "ms": ms})

    def wait_for(self, text, timeout=20):
        """Wait until text appears in the page text or an element label."""
        end = time.time() + timeout
        while time.time() < end:
            if text.lower() in self.text.lower() or self.find_all(text):
                return True
            time.sleep(1)
            self.refresh()
        raise TimeoutError(f"{text!r} did not appear within {timeout}s")

    def fill(self, values, submit=None):
        """Fill several fields: {"Full name": "Ann", "Country": "Australia", "Agree": True}. Optionally click submit."""
        for target, value in values.items():
            el = self.find(target)
            if isinstance(value, bool):
                self.check(el, value)
            elif el.get("tag") == "select":
                self.select(el, value)
            else:
                self.type(el, value)
        if submit:
            self.click(submit)
        return self.snapshot

    # ---------- bigger jobs ----------
    def discover(self, url=None):
        """Deep-scan a page for every form field (Templates feature)."""
        via = "extension" if self.mode == "chrome" else "cloud"
        return self._req("POST", "/templates/discover", {"url": url or self.url, "via": via, "cookies": self.cookies})

    def run_task(self, start_url, task, wait=True, poll=3):
        """Let Aether's own AI agent do a whole task in the cloud browser. Returns the run (status, logs, data)."""
        rid = self._req("POST", "/automation-runs", {"start_url": start_url, "task": task, "cookies": self.cookies})["run_id"]
        return self.wait_run(rid, poll) if wait else rid

    def case_search(self, url, limit=20, wait=True, poll=3):
        """Case search in your Chrome. Returns the combined JSON."""
        rid = self._req("POST", "/tools/ext/case-search", {"url": url, "limit": limit})["run_id"]
        if not wait:
            return rid
        self.wait_run(rid, poll)
        return self._req("GET", f"/case-runs/{rid}/json")

    def wait_run(self, run_id, poll=3):
        while True:
            run = self._req("GET", f"/automation-runs/{run_id}")
            if run["status"] in DONE:
                return run
            if run["status"] == "awaiting_confirmation":
                print(f"[aether] run {run_id} waits for approval of {run.get('pending')}: call approve(run_id) or deny(run_id)")
            time.sleep(poll)

    def approve(self, run_id, yes=True):
        return self._req("POST", f"/automation-runs/{run_id}/confirm", {"approve": yes})

    def deny(self, run_id):
        return self.approve(run_id, False)

    def stop(self, run_id):
        return self._req("POST", f"/automation-runs/{run_id}/stop")

    def _sid(self):
        if not self.session_id:
            raise AetherError(0, "No cloud session yet; call open(url) first")
        return self.session_id


if __name__ == "__main__":
    import sys
    with Browser() as b:
        print("mode:", b.mode)
        b.open(sys.argv[1] if len(sys.argv) > 1 else "https://quotes.toscrape.com")
        print(b.title, "-", len(b.elements), "elements")
