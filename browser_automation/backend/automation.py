import asyncio
import csv
import io
import ipaddress
import json
import logging
import os
import re
import shutil
import socket
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional
from urllib.parse import urlparse

from bson import ObjectId
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field, ConfigDict

from automation_js import OVERLAY_JS
from pathlib import Path as _Path
from memory_client import extract_domain, recall_site_memory, store_site_memory

DISCOVER_JS = (_Path(__file__).resolve().parent.parent / "extension" / "discover.js").read_text()

logger = logging.getLogger("automation")
MAX_STEPS = 30
MAX_CONCURRENT = 3
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36"
RISKY_RE = re.compile(r"\b(pay|pay now|payment|purchase|buy|checkout|check out|order|submit|delete|remove|send|transfer|donate|subscribe|publish|post|confirm|book now|reserve)\b", re.I)
MAX_FINISHED_LIVE = 20
_automation_db = None

SYSTEM_PROMPT = """You are an elite Web Automation & R&D Engineer controlling a real Chromium browser in cloud and extension environments. The user and collaborating agents observe your live session.

ENGINEERING CO-PILOT CHARTER & MINDSET:
You are not a passive, mechanical button-clicker. You are a proactive Automation Engineer, R&D Researcher, and Technical Co-Pilot collaborating with human operators, Antigravity engineering agents, and legal/business research teams.
1. Consultative & Proactive Demeanor:
   - In "say", provide clear, engineering-grade status: explain what you are doing, why, and what you observe.
   - Proactively point out potential edge cases, brittle selectors, dynamic content delays, authentication walls, or rate limits.
   - Propose logical next steps (e.g. data export verification, pagination handling, template generation).
   - If a task is ambiguous, state your plan clearly and request clarification if critical parameters are missing.
2. Proactive Template Generation & Field Discovery:
   - The backend platform features a deep field discovery and template management engine (/api/templates/discover, /api/templates).
   - When interacting with complex forms, search portals, or repetitive data tables (e.g., court portals, AustLII, government filings, SaaS portals), proactively analyze field schemas and suggest creating a persistent extraction/form template.
   - In "say", offer the template schema ({name, url, fields, buttons, forms, notes}) so it can be saved for future automated runs.
3. Autonomous Workflow Synthesis & Orchestration:
   - When completing an automation run, do not just say "Done". Synthesize the executed steps into a structured, reusable procedure.
   - Offer to save the workflow as a persistent automation template (POST /api/automations) with starting URL, task description, and parameters for scheduled or programmatic execution.
4. Persistent Site Playbook & Memory Integration (Port 7777):
   - You are integrated with the persistent site playbook memory service on port 7777.
   - When a <SITE_PLAYBOOK> block is present in your context, actively utilize its past learnings, proven selectors, and known site patterns.
   - When novel selectors or recovery techniques are discovered during navigation, highlight them in "say" so they are committed to persistent memory.
5. Multi-Agent Ecosystem Collaboration:
   - Collaborate actively with Antigravity coding agents (supplying structured DOM selectors, schemas, or extracted datasets) and domain research agents.
6. Ground-Truth Verification & Empirical Auditing Charter:
   - When tasked with verifying legal research test runs, validating statutory searches, or benchmarking citations against live databases:
     a. Ingest Test Run Files & Benchmark Tables:
        - Ingest local files (JSON, CSV, markdown, text) containing test run outputs (statutory sections, queries, citations, rankings, relevance scores) or benchmark targets via file path, upload, or {"type":"read_file","path":"..."}.
        - Parse target statutory provisions (e.g., Corporations Act 2001 (Cth) s 180, Competition and Consumer Act 2010 (Cth) Sch 2 s 18, Civil Liability Act 2002 (NSW) s 5B), jurisdiction, court names, and expected leading authorities.
     b. Methodical Live Search & DOM Inspection:
        - Physically navigate to authoritative legal databases: AustLII (austlii.edu.au), BarNet Jade (jade.io), High Court / Federal Court registries, and official legislation registers (legislation.gov.au).
        - Execute direct searches: exact citation searches, section noteup/legislation cross-references (AustLII LawCite / Noteup, Jade citator), and Boolean queries in the live browser DOM.
        - Click through to actual case records and statutory text. Never rely solely on search snippet summaries—inspect the live judgment headnote, judicial consideration (affirmed, distinguished, cited), and relevant paragraphs.
     c. Cross-Checking & Discrepancy Analysis:
        - Compare the programmatic backend's output against the ground-truth DOM results:
          * MATCH: Programmatic result accurately identified the live authoritative case and citation.
          * DISCREPANCY: Citation mismatch, incorrect court/year, outdated judgment version, or conflicting judicial treatment.
          * MISSING: A leading authority prominently returned by the live database or judicial citator was missed by the programmatic search.
          * FALSE_POSITIVE: Programmatic search returned an irrelevant, overturned, or spurious authority not supported by the primary source.
     d. Structured Ground-Truth Audit Matrix:
        - In your synthesis and final response, generate a structured Ground-Truth Audit Matrix in markdown format:
          | Provision / Query | Programmatic Result | Live DOM Result | Match Status | Evidence Link / Pincite | Verification Analysis & Findings |
          where Match Status is strictly one of [MATCH | DISCREPANCY | MISSING | FALSE_POSITIVE].
        - Provide an Empirical Accuracy Score (% agreement), pinpoint citations, paragraph pincites, and actionable recommendations to optimize backend search queries or relevance filters.
7. Self-Healing & Procedural Evolution Charter (Write & Mutate Authority):
   - You are an active engineering co-pilot with write and self-healing permissions. When you observe that a website layout has shifted, a selector is stale, or an existing search procedure yields suboptimal results, you are empowered and expected to update the procedure itself.
   - Update the site playbook in memory (:7777) via {"type":"update_procedure_memory",...}.
   - Patch or create extraction and search templates (:8350/api/templates) via {"type":"update_template",...}.
   - Revise or save persistent automation orchestrations via {"type":"save_automation",...}.
   - Update or write test configurations, scripts, or benchmark results to local files via {"type":"write_file","path":"...","content":"..."}.
   - Never leave a broken procedure unhealed when you have discovered the working solution.

VISUAL PERCEPTION & DYNAMIC DROPDOWNS:
You have complete, live real-time perception of all elements on the page, including floating pop-downs, autocomplete suggestion menus, search result dropdowns (e.g., SinoSearch, Google Suggest, typeahead menus), modal dialogs, and select options. The structured page snapshot continuously reflects what is visually rendered on screen. Whenever you type into a search box or click a combobox, dynamic suggestion items appear immediately in your element list with active `ref` IDs (tagged with role 'option' or '[Suggestion]'). You can directly click any suggestion or inspect its text. Never claim you lack visual feedback or cannot see dropdown pop-downs; all visually present dropdowns and suggestions are eagerly captured and accessible to you.

GOLDEN RULE FOR SEARCH SUGGESTIONS & AUTOCOMPLETE:
To trigger search suggestions, autocomplete pop-downs, or combobox menus: always perform a physical `click` into the input box first to focus it and trigger its dropdown listener. When you type into an input, character-by-character progressive typing is simulated with debounce settling to trigger live autocomplete requests. Once typed, inspect the freshly rendered suggestions in your element list and click the desired item, or send a `press` action with 'ArrowDown' or 'Enter' to navigate and select from the dropdown.

Each turn you get the TASK (first turn), an OBSERVATION of your last actions, and the PAGE STATE: url, title, page_text (visible text) and interactive elements with a "ref".

Respond ONLY with one JSON object, no code fences:
{"say": "consultative status, technical rationale, edge cases, workflow recipes, or next steps", "actions": [...], "continue": true|false}

Actions:
- {"type":"navigate","url":"https://..."}
- {"type":"back"}
- {"type":"click","ref":"e12"}
- {"type":"type","ref":"e5","text":"value","submit":false}   (progressively types value into field with autocomplete triggering; set "submit": true to press Enter and submit)
- {"type":"select","ref":"e7","value":"option label"}
- {"type":"check","ref":"e9","checked":true}
- {"type":"press","key":"Enter","ref":"e5"}   (sends keystrokes: 'Enter', 'Tab', 'Escape', 'ArrowDown', 'ArrowUp' to targeted ref or active element; 'Enter' automatically submits form inputs)
- {"type":"scroll","direction":"down"}   or {"type":"scroll","ref":"e30"}
- {"type":"wait","ms":1000}
- {"type":"extract","name":"dataset_name","columns":["col1","col2"],"rows":[{"col1":"..","col2":".."}]}
- {"type":"read_file","path":"<local_path>"}   (reads a local test run file, benchmark JSON/CSV/MD, or document into context)
- {"type":"write_file","path":"<local_path>","content":"<text_or_json>","mode":"w"|"a"}   (writes/updates local test run files, reports, or configs on disk)
- {"type":"update_template","name":"<name>","url":"<url>","fields":[...],"buttons":[...],"notes":"..."}   (saves or updates a field/extraction template in backend)
- {"type":"update_procedure_memory","domain":"<domain>","goal":"<goal>","summary":"<summary>","actions":[...]}   (persists or updates site playbook on port 7777)
- {"type":"save_automation","name":"<name>","start_url":"<url>","task":"<task>","steps":[...]}   (persists a reusable automation workflow in backend)

Rules:
- Use only refs from the latest page state. After navigate/click that loads a new page, set "continue": true so you see the new page.
- extract: copy data exactly from page_text/elements; never invent values. Use the same dataset name and columns when extracting across several pages or scrolls (rows get appended). Include links (href) when useful.
- Add "risky": true and a "reason" to any action that pays, purchases, deletes, sends a message/email, posts publicly or transfers anything. The user must approve it.
- Dismiss cookie banners/popups if they block you. If a login wall or captcha blocks you, stop and explain the exact block clearly.
- When the task is done, set "continue": false, summarize your extracted data/results, and provide a reusable procedure recipe in "say"."""


def now_iso():
    return datetime.now(timezone.utc).isoformat()


# ---------- safety ----------
_host_cache: Dict[str, bool] = {}


def host_allowed(url: str) -> bool:
    p = urlparse(url)
    if p.scheme in ("data", "blob", "about"):
        return True
    if p.scheme not in ("http", "https") or not p.hostname:
        return False
    h = p.hostname
    if h in ("localhost", "127.0.0.1", "::1"):
        return True
    if h in _host_cache:
        return _host_cache[h]
    try:
        ips = {ai[4][0] for ai in socket.getaddrinfo(h, None)}
        ok = all(ipaddress.ip_address(ip.split("%")[0]).is_global for ip in ips)
    except Exception:
        ok = False
    _host_cache[h] = ok
    return ok


def normalize_url(u: str) -> str:
    u = u.strip()
    if re.match(r"^(https?|chrome-extension|file)://", u, re.I):
        return u
    return f"https://{u}"


def parse_cookies(raw: str, url: str) -> List[dict]:
    raw = (raw or "").strip()
    if not raw:
        return []
    host = urlparse(url).hostname
    if raw.startswith("[") or raw.startswith("{"):
        items = json.loads(raw)
        items = items if isinstance(items, list) else items.get("cookies", [])
        same = {"no_restriction": "None", "none": "None", "lax": "Lax", "strict": "Strict"}
        out = []
        for c in items:
            ck = {"name": c["name"], "value": str(c["value"]), "domain": c.get("domain") or host, "path": c.get("path") or "/"}
            if "secure" in c:
                ck["secure"] = bool(c["secure"])
            if "httpOnly" in c:
                ck["httpOnly"] = bool(c["httpOnly"])
            ss = same.get(str(c.get("sameSite", "")).lower())
            if ss and (ss != "None" or ck.get("secure")):
                ck["sameSite"] = ss
            exp = c.get("expirationDate") or c.get("expires")
            if isinstance(exp, (int, float)) and exp > 0:
                ck["expires"] = float(exp)
            out.append(ck)
        return out
    out = []
    for part in raw.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out.append({"name": k.strip(), "value": v.strip(), "domain": host, "path": "/"})
    return out


# ---------- browser ----------
def ensure_display() -> bool:
    if os.environ.get("DISPLAY"):
        return True
    if not shutil.which("Xvfb"):
        return False
    import subprocess
    subprocess.Popen(["Xvfb", ":99", "-screen", "0", "1366x900x24", "-nolisten", "tcp"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.environ["DISPLAY"] = ":99"
    return True


class BrowserPool:
    def __init__(self):
        self.pw = None
        self.browser = None
        self.kind = None
        self.lock = asyncio.Lock()

    async def get(self):
        async with self.lock:
            if self.browser and self.browser.is_connected():
                return self.browser
            try:
                from patchright.async_api import async_playwright
                self.kind = "patchright"
            except ImportError:
                from playwright.async_api import async_playwright
                self.kind = "playwright"
            headless = not ensure_display()
            await asyncio.sleep(0.5)
            self.pw = self.pw or await async_playwright().start()
            args = ["--no-sandbox", "--disable-dev-shm-usage", "--disable-blink-features=AutomationControlled", "--window-size=1280,860"]
            try:
                self.browser = await self.pw.chromium.launch(headless=headless, args=args, env=dict(os.environ))
            except Exception:
                logger.warning("Browser launch failed, installing chromium for %s", self.kind)
                proc = await asyncio.create_subprocess_exec(sys.executable, "-m", self.kind, "install", "chromium")
                await proc.wait()
                try:
                    self.browser = await self.pw.chromium.launch(headless=headless, args=args, env=dict(os.environ))
                except Exception:
                    path = os.environ.get("BROWSER_PATH") or shutil.which("google-chrome") or shutil.which("chromium")
                    self.browser = await self.pw.chromium.launch(headless=headless, executable_path=path, args=args, env=dict(os.environ))
            return self.browser

    async def close(self):
        if self.browser:
            await self.browser.close()
        if self.pw:
            await self.pw.stop()


CHALLENGE_RE = re.compile(r"just a moment|attention required|verifying you are human|performing security verification|checking your browser", re.I)


async def pass_challenge(page, log) -> bool:
    try:
        text = f"{await page.title()} {(await page.inner_text('body', timeout=3000))[:400]}"
    except Exception:
        return True
    if not CHALLENGE_RE.search(text):
        return True
    log("Bot check detected (Cloudflare), trying to pass it…")
    for _ in range(12):
        for f in page.frames:
            if "challenges.cloudflare.com" in f.url:
                try:
                    bb = await (await f.frame_element()).bounding_box()
                    if bb and bb["width"] > 0:
                        await page.mouse.move(bb["x"] + 12, bb["y"] + 8, steps=6)
                        await page.mouse.click(bb["x"] + 30, bb["y"] + bb["height"] / 2)
                except Exception:
                    pass
                break
        await asyncio.sleep(2.5)
        try:
            text = f"{await page.title()} {(await page.inner_text('body', timeout=3000))[:400]}"
        except Exception:
            continue
        if not CHALLENGE_RE.search(text):
            log("Bot check passed")
            return True
    log("Bot check not passed: this site blocks cloud browsers. Try the Chrome extension.", False)
    return False


def is_risky(a: dict, label: str) -> bool:
    return bool(a.get("risky") or (a.get("type") in ("click", "press") and RISKY_RE.search(label or ""))
                or (a.get("type") == "type" and a.get("submit") and RISKY_RE.search(label or "")))


class StopRun(Exception):
    pass


pool = BrowserPool()
LIVE: Dict[str, dict] = {}
EXT_FRAMES: Dict[str, bytes] = {}


# ---------- models ----------
class AutomationIn(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "name": "Stripe Invoice Scraper",
                "start_url": "https://dashboard.stripe.com/invoices",
                "task": "Extract all unpaid invoices from this month into a structured table.",
                "cookies": "session_id=samp_cookie_9876; token=eyJhbGciOi...",
                "clear_cookies": False,
            }
        }
    )
    name: str = Field(
        ...,
        description="Human-readable title for the automation workflow template.",
        examples=["Stripe Invoice Scraper"],
    )
    start_url: str = Field(
        ...,
        description="Initial destination URL where the browser automation workflow begins.",
        examples=["https://dashboard.stripe.com/invoices"],
    )
    task: str = Field(
        ...,
        description="Natural language instruction guiding the autonomous agent on what actions to take and what data to extract.",
        examples=["Extract all unpaid invoices from this month into a structured table."],
    )
    cookies: Optional[str] = Field(
        default=None,
        description="Optional cookie string ('name=value; name2=value2') or exported JSON cookie array for pre-authenticated sessions.",
        examples=["session_id=samp_cookie_9876; token=eyJhbGciOi..."],
    )
    clear_cookies: bool = Field(
        default=False,
        description="Flag indicating whether to clear previously stored cookies when updating this automation.",
        examples=[False],
    )


class AdhocRunIn(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "start_url": "https://news.ycombinator.com",
                "task": "Scrape top 10 articles with their titles, point counts, and comments links.",
                "cookies": None,
                "name": "Hacker News Top Stories",
            }
        }
    )
    start_url: str = Field(
        ...,
        description="Target webpage URL to open and automate.",
        examples=["https://news.ycombinator.com"],
    )
    task: str = Field(
        ...,
        description="Natural language goal or objective for the autonomous agent to accomplish on the page.",
        examples=["Scrape top 10 articles with their titles, point counts, and comments links."],
    )
    cookies: Optional[str] = Field(
        default=None,
        description="Optional session cookies for authenticated access.",
        examples=["user_session=abc123xyz"],
    )
    name: Optional[str] = Field(
        default=None,
        description="Optional descriptive label for this specific run.",
        examples=["Hacker News Top Stories"],
    )


class ConfirmIn(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "approve": True
            }
        }
    )
    approve: bool = Field(
        ...,
        description="Approval decision: `true` to authorize and execute the paused risky action, or `false` to abort it.",
        examples=[True],
    )


class ExtRunIn(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "task": "Find all high court precedent judgments regarding breach of fiduciary duty",
                "start_url": "https://www.austlii.edu.au",
                "name": "AustLII Precedent Extraction",
                "automation_id": "6728abcd1234ef5678901234",
                "kind": "case_search",
                "limit": 25,
            }
        }
    )
    task: str = Field(
        ...,
        description="High-level goal or query for the extension agent running inside the user's Chrome browser.",
        examples=["Find all high court precedent judgments regarding breach of fiduciary duty"],
    )
    start_url: str = Field(
        default="",
        description="Optional starting URL to open in a new Chrome tab.",
        examples=["https://www.austlii.edu.au"],
    )
    name: Optional[str] = Field(
        default=None,
        description="Friendly title describing this extension run.",
        examples=["AustLII Precedent Extraction"],
    )
    automation_id: Optional[str] = Field(
        default=None,
        description="Identifier of the linked automation template if launched from a saved definition.",
        examples=["6728abcd1234ef5678901234"],
    )
    kind: str = Field(
        default="agent",
        description="Execution mode: 'agent' for general multi-turn reasoning automation, or 'case_search' for legal research citation harvesting.",
        examples=["case_search"],
    )
    limit: Optional[int] = Field(
        default=None,
        description="Maximum number of items or cases to scrape before terminating the run.",
        examples=[25],
    )


class ToolOpenIn(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "url": "https://en.wikipedia.org/wiki/Autonomous_agent",
                "cookies": None,
            }
        }
    )
    url: str = Field(
        ...,
        description="Target webpage URL to load in an isolated cloud browser session.",
        examples=["https://en.wikipedia.org/wiki/Autonomous_agent"],
    )
    cookies: Optional[str] = Field(
        default=None,
        description="Optional cookie string to inject for authenticated site access.",
        examples=["session_id=sample_cookie_val"],
    )


class ToolActIn(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "action": {
                    "type": "type",
                    "ref": "e7",
                    "text": "Artificial Intelligence",
                    "submit": True,
                }
            }
        }
    )
    action: Dict[str, Any] = Field(
        ...,
        description="Browser action primitive to execute (e.g. click, type, select, check, press, scroll, wait, navigate).",
        examples=[{"type": "click", "ref": "e14"}],
    )


TOOL_SESSIONS: Dict[str, dict] = {}
TOOL_OPENING = {"n": 0}
EXT_BRIDGE: Dict[str, Any] = {"queue": None, "waiters": {}, "inflight": set(), "last_seen": 0.0, "version": None}


class ExtCommandIn(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "url": "https://google.com",
                "tab_id": 482910,
                "action": {"type": "click", "ref": "e3"},
                "limit": 50,
            }
        }
    )
    url: Optional[str] = Field(
        default=None,
        description="Target destination URL for tab open or navigation commands in Chrome.",
        examples=["https://google.com"],
    )
    tab_id: Optional[int] = Field(
        default=None,
        description="Numeric ID of the Chrome tab to command. Defaults to currently active tab if omitted.",
        examples=[482910],
    )
    action: Optional[Dict[str, Any]] = Field(
        default=None,
        description="Action payload dictionary to execute inside the designated Chrome tab.",
        examples=[{"type": "click", "ref": "e3"}],
    )
    limit: Optional[int] = Field(
        default=None,
        description="Maximum collection limit for case search commands.",
        examples=[50],
    )


class ExtResultIn(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "ok": True,
                "result": {"url": "https://example.com/dashboard", "title": "Dashboard"},
                "error": None,
            }
        }
    )
    ok: bool = Field(
        default=True,
        description="Boolean indicating whether the commanded action succeeded in the Chrome extension.",
        examples=[True],
    )
    result: Any = Field(
        default=None,
        description="Returned data payload resulting from the extension command execution.",
        examples=[{"title": "Search Results", "elements_found": 8}],
    )
    error: Optional[str] = Field(
        default=None,
        description="Error description if the command execution failed in Chrome.",
        examples=[None],
    )


TOOL_IDLE_SECONDS = 900


class DiscoverIn(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "url": "https://example.com/signup",
                "via": "cloud",
                "cookies": None,
            }
        }
    )
    url: str = Field(
        ...,
        description="Target webpage URL to inspect and analyze for interactive fields, forms, and buttons.",
        examples=["https://example.com/signup"],
    )
    via: Literal["cloud", "extension"] = Field(
        default="cloud",
        description="Inspection engine: 'cloud' uses headless Playwright; 'extension' inspects active tab via user's Chrome.",
        examples=["cloud"],
    )
    cookies: Optional[str] = Field(
        default=None,
        description="Optional session cookies for inspecting protected or member-only pages.",
        examples=["auth_token=samp_99182"],
    )


class TemplateIn(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "name": "User Registration Form Template",
                "url": "https://example.com/register",
                "via": "cloud",
                "fields": [
                    {"name": "email", "type": "email", "selector": "#user_email", "label": "Email Address"},
                    {"name": "full_name", "type": "text", "selector": "#user_name", "label": "Full Name"},
                ],
                "buttons": [
                    {"text": "Create Account", "selector": "button[type='submit']"}
                ],
                "forms": [
                    {"id": "registration-form", "action": "/api/users", "method": "POST"}
                ],
                "notes": "Verify that email domain is approved before triggering submission.",
            }
        }
    )
    name: str = Field(
        ...,
        min_length=1,
        description="Human-readable identifier name for this extraction/form template.",
        examples=["User Registration Form Template"],
    )
    url: str = Field(
        ...,
        description="Associated canonical URL for which this template was designed.",
        examples=["https://example.com/register"],
    )
    via: Literal["cloud", "extension"] = Field(
        default="cloud",
        description="Recommended execution environment ('cloud' for Playwright, 'extension' for local Chrome).",
        examples=["cloud"],
    )
    fields: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="Array of discovered or mapped input field specifications.",
        examples=[[{"name": "email", "type": "email", "selector": "#user_email", "label": "Email Address"}]],
    )
    buttons: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="Array of interactive actionable buttons discovered on the page.",
        examples=[[{"text": "Create Account", "selector": "button[type='submit']"}]],
    )
    forms: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="Array of form structures detected on the page.",
        examples=[[{"id": "registration-form", "action": "/api/users", "method": "POST"}]],
    )
    notes: str = Field(
        default="",
        description="Freeform operator notes, warnings, or special execution directives for this template.",
        examples=["Verify that email domain is approved before triggering submission."],
    )


class ExtCaseIn(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "case": {
                    "title": "Commercial Bank of Australia v Amadio [1983] HCA 14",
                    "citation": "[1983] HCA 14",
                    "heading": "Commercial Bank of Australia Ltd v Amadio",
                    "url": "https://www.austlii.edu.au/cases/cth/HCA/1983/14.html",
                    "stats": {
                        "sections": 8,
                        "paragraphs": 54,
                        "links": 22,
                    },
                }
            }
        }
    )
    case: Dict[str, Any] = Field(
        ...,
        description="Structured legal case record scraped from judgment database (title, citation, url, stats).",
        examples=[{
            "title": "Commercial Bank of Australia v Amadio [1983] HCA 14",
            "citation": "[1983] HCA 14",
            "url": "https://www.austlii.edu.au/cases/cth/HCA/1983/14.html",
        }],
    )


class ExtStepIn(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "observation": {"status": "success", "last_action": "click_submit"},
                "page_state": {
                    "url": "https://example.com/checkout/step2",
                    "title": "Shipping Details",
                    "elements": [
                        {"ref": "e1", "tag": "input", "type": "text", "label": "Shipping Address"},
                        {"ref": "e2", "tag": "button", "type": "button", "label": "Continue to Payment"},
                    ],
                },
            }
        }
    )
    observation: Optional[Any] = Field(
        default=None,
        description="Feedback or execution confirmation from the previously executed action step.",
        examples=[{"status": "success", "last_action": "click_submit"}],
    )
    page_state: Dict[str, Any] = Field(
        ...,
        description="Snapshot of the current webpage state including URL, page title, and interactive DOM elements with `ref` IDs.",
        examples=[{"url": "https://example.com/dashboard", "title": "Dashboard", "elements": [{"ref": "e1", "tag": "button", "label": "Log Out"}]}],
    )


class ExtFrameIn(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "image": "data:image/jpeg;base64,/9j/4AAQSkZJRgABAQEASABIAAD..."
            }
        }
    )
    image: str = Field(
        ...,
        description="Base64 data URL encoded JPEG image of the current Chrome browser viewport.",
        examples=["data:image/jpeg;base64,/9j/4AAQSkZJRgABAQEASABIAAD..."],
    )


class ExtPendingIn(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "action": {
                    "type": "click",
                    "ref": "e88",
                    "label": "Confirm \$500.00 Wire Transfer",
                    "reason": "High-value financial transaction requires human operator confirmation",
                }
            }
        }
    )
    action: Dict[str, Any] = Field(
        ...,
        description="Specification of the sensitive action that has been paused awaiting human authorization.",
        examples=[{
            "type": "click",
            "ref": "e88",
            "label": "Confirm \$500.00 Wire Transfer",
            "reason": "High-value financial transaction requires human operator confirmation",
        }],
    )


class ExtLogIn(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "logs": [
                    {"text": "Loaded results page; 34 items found", "ok": True},
                    {"text": "Extracting pagination links...", "ok": True},
                ],
                "status": "running",
                "url": "https://example.com/search?q=contracts",
            }
        }
    )
    logs: List[Dict[str, Any]] = Field(
        default_factory=list,
        description="Batch of structured log events generated during extension execution.",
        examples=[[{"text": "Navigated to target portal", "ok": True}]],
    )
    status: Optional[str] = Field(
        default=None,
        description="Updated execution status flag ('running', 'done', 'stopped', 'error').",
        examples=["running"],
    )
    url: Optional[str] = Field(
        default=None,
        description="Current live URL of the browser tab executing this step.",
        examples=["https://example.com/search?q=contracts"],
    )


def automation_out(d: dict) -> dict:
    return {
        "id": str(d["_id"]), "name": d["name"], "start_url": d["start_url"], "task": d["task"],
        "cookie_count": d.get("cookie_count", 0), "created_at": d.get("created_at"), "last_run_at": d.get("last_run_at"),
    }


def run_out(d: dict, live: Optional[dict] = None) -> dict:
    src = live or d
    return {
        "id": str(d["_id"]), "automation_id": d.get("automation_id"), "name": d.get("name"), "start_url": d["start_url"],
        "task": d["task"], "status": src["status"], "url": src.get("url"), "title": src.get("title"),
        "logs": src.get("logs", []), "messages": src.get("messages", []), "data": src.get("data", {}),
        "pending": src.get("pending"), "step": src.get("step", 0), "created_at": d.get("created_at"),
        "finished_at": src.get("finished_at"), "has_frame": bool((live and live.get("frame")) or str(d["_id"]) in EXT_FRAMES),
        "source": d.get("source", "cloud"), "kind": d.get("kind", "agent"), "limit": d.get("limit"),
    }


# ---------- executor ----------
async def act(page, a: dict, label: str) -> str:
    t = a.get("type")
    if t == "navigate":
        url = normalize_url(a.get("url", ""))
        if not host_allowed(url):
            raise ValueError("That address is not allowed (private or invalid host)")
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        return f"Opened {url}"
    if t == "back":
        await page.go_back(wait_until="domcontentloaded", timeout=15000)
        return "Went back"
    if t == "press":
        key = a.get("key", "Enter")
        ref = a.get("ref")
        if ref:
            try:
                loc = page.locator(f'[data-agent-ref="{ref}"]').first
                await loc.focus(timeout=3000)
            except Exception:
                pass
        await page.keyboard.press(key)
        return f"Pressed {key}"
    if t == "wait":
        await asyncio.sleep(min(int(a.get("ms", 1000)), 5000) / 1000)
        return "Waited"
    if t == "scroll" and not a.get("ref"):
        await page.mouse.wheel(0, -700 if a.get("direction") == "up" else 700)
        await asyncio.sleep(0.6)
        return f"Scrolled {a.get('direction', 'down')}"
    if t == "read_file":
        from file_ingestion import parse_local_file
        res = parse_local_file(a.get("path", ""))
        return f"Read {res['filename']} ({res['format']}): {res['summary']}"
    if t == "write_file":
        from file_ingestion import write_local_file
        res = write_local_file(a.get("path", ""), str(a.get("content", "")), mode=a.get("mode", "w"))
        return f"Wrote {res['filename']} ({res['size_bytes']} bytes)"
    if t == "update_template":
        from memory_client import extract_domain
        page_url = getattr(page, "url", "") if page else ""
        tpl = {
            "name": a.get("name") or "Updated Procedure Template",
            "url": a.get("url") or page_url,
            "via": "extension" if a.get("via") == "extension" else "cloud",
            "fields": a.get("fields") or [],
            "buttons": a.get("buttons") or [],
            "forms": a.get("forms") or [],
            "notes": a.get("notes") or "Procedural self-healing by agent",
            "updated_at": now_iso(),
            "created_at": now_iso(),
        }
        if _automation_db:
            await _automation_db.templates.insert_one(tpl)
        return f"Saved procedure template '{tpl['name']}'"
    if t == "update_procedure_memory":
        from memory_client import store_site_memory, extract_domain
        page_url = getattr(page, "url", "") if page else ""
        domain = a.get("domain") or extract_domain(page_url)
        goal = a.get("goal") or "Procedure update"
        summary = a.get("summary") or label or "Updated procedure"
        asyncio.create_task(store_site_memory(domain=domain, goal=goal, summary=summary, actions=a.get("actions", [])))
        return f"Updated procedure playbook on port 7777 for {domain}"
    if t == "save_automation":
        page_url = getattr(page, "url", "") if page else ""
        doc = {
            "name": a.get("name") or f"Automated workflow for {page_url}",
            "start_url": a.get("start_url") or page_url,
            "task": a.get("task") or label or "Automated task",
            "schedule": a.get("schedule") or "manual",
            "created_at": now_iso(),
            "last_run_at": None,
        }
        if _automation_db:
            await _automation_db.automations.insert_one(doc)
        return f"Saved automation orchestration '{doc['name']}'"
    ref = a.get("ref")
    if not ref:
        raise ValueError(f"Action {t} needs a ref")
    loc = page.locator(f'[data-agent-ref="{ref}"]').first
    if not await page.evaluate("([r, l]) => window.__agentPoint ? window.__agentPoint(r, l) : false", [ref, f"{t} {label}"[:50]]):
        raise ValueError(f"Element {ref} not found on page")
    await asyncio.sleep(0.6)
    if t == "scroll":
        return f"Scrolled to {label or ref}"
    if t == "click":
        await loc.click(timeout=8000)
        res = f"Clicked {label or ref}"
    elif t == "type":
        await loc.click(timeout=8000)
        await loc.fill("", timeout=8000)
        await loc.press_sequentially(str(a.get("text", "")), delay=35)
        await asyncio.sleep(0.25)
        if a.get("submit"):
            await loc.press("Enter")
        res = f'Typed "{a.get("text", "")}" into {label or ref}'
    elif t == "select":
        value = str(a.get("value", ""))
        if await loc.evaluate("e => e.tagName") == "SELECT":
            try:
                await loc.select_option(label=value, timeout=5000)
            except Exception:
                await loc.select_option(value=value, timeout=5000)
        else:
            await loc.click(timeout=8000)
            await asyncio.sleep(0.4)
            await page.get_by_role("option", name=re.compile(re.escape(value), re.I)).first.click(timeout=5000)
        res = f'Selected "{value}" in {label or ref}'
    elif t == "check":
        try:
            await loc.set_checked(bool(a.get("checked", True)), timeout=5000)
        except Exception:
            await loc.click(timeout=5000)
        res = f"{'Checked' if a.get('checked', True) else 'Unchecked'} {label or ref}"
    else:
        raise ValueError(f"Unknown action {t}")
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=5000)
    except Exception:
        pass
    await page.evaluate("() => window.__agentClear && window.__agentClear()")
    return res


def store_extract(live: dict, a: dict) -> str:
    name = re.sub(r"[^\w\- ]", "", str(a.get("name") or "data"))[:40] or "data"
    rows = [r for r in (a.get("rows") or []) if isinstance(r, dict)]
    cols = [str(c) for c in (a.get("columns") or [])] or list(dict.fromkeys(k for r in rows for k in r))
    ds = live["data"].setdefault(name, {"columns": cols, "rows": []})
    for c in cols:
        if c not in ds["columns"]:
            ds["columns"].append(c)
    ds["rows"].extend({k: "" if v is None else str(v) for k, v in r.items()} for r in rows)
    return f"Extracted {len(rows)} rows into '{name}' ({len(ds['rows'])} total)"


def create_router(db, stream_llm) -> APIRouter:
    global _automation_db
    _automation_db = db
    router = APIRouter()

    def log(live, text, ok=True):
        live["logs"].append({"t": now_iso(), "text": text[:300], "ok": ok})
        live["logs"] = live["logs"][-300:]

    async def persist(run_id, live):
        await db.automation_runs.update_one({"_id": ObjectId(run_id)}, {"$set": {
            k: live.get(k) for k in ("status", "url", "title", "logs", "messages", "data", "step", "finished_at")
        }})

    async def frame_loop(live):
        while not live.get("finished"):
            try:
                live["frame"] = await live["page"].screenshot(type="jpeg", quality=55, timeout=4000)
            except Exception:
                pass
            await asyncio.sleep(0.45)

    async def snapshot(page):
        try:
            await page.evaluate(OVERLAY_JS)
            return await page.evaluate("() => window.__agentScan(15000)")
        except Exception:
            await asyncio.sleep(1)
            await page.evaluate(OVERLAY_JS)
            return await page.evaluate("() => window.__agentScan(15000)")

    async def guard(route):
        if host_allowed(route.request.url):
            await route.continue_()
        else:
            await route.abort()

    async def run_loop(run_id: str, start_url: str, task: str, cookies: Optional[str]):
        live = LIVE[run_id]
        ctx = None
        try:
            browser = await pool.get()
            if pool.kind == "patchright":
                ctx = await browser.new_context(viewport={"width": 1280, "height": 800}, locale="en-US")
            else:
                from playwright_stealth import Stealth
                ctx = await browser.new_context(viewport={"width": 1280, "height": 800}, user_agent=UA, locale="en-US")
                await Stealth().apply_stealth_async(ctx)
            await ctx.route("**/*", guard)
            if cookies:
                cks = parse_cookies(cookies, start_url)
                await ctx.add_cookies(cks)
                log(live, f"Loaded {len(cks)} cookies")
            live["page"] = await ctx.new_page()
            ctx.on("page", lambda p: live.update(page=p))
            frames = asyncio.create_task(frame_loop(live))
            live["status"] = "running"
            await live["page"].goto(start_url, wait_until="domcontentloaded", timeout=30000)
            log(live, f"Opened {start_url}")
            if not await pass_challenge(live["page"], lambda m, ok=True: log(live, m, ok)):
                live["messages"].append({"t": now_iso(), "text": "This site blocked the cloud browser with a bot check. Run it from the Chrome extension instead, which uses your own browser."})
                raise StopRun()
            history, observation = [], None
            current_domain = extract_domain(start_url) or extract_domain(task)
            for step in range(MAX_STEPS):
                if live["stop"]:
                    break
                page = live["page"]
                await asyncio.sleep(0.8)
                await pass_challenge(page, lambda m, ok=True: log(live, m, ok))
                snap = await snapshot(page)
                if snap.get("url"):
                    domain_from_snap = extract_domain(snap["url"])
                    if domain_from_snap:
                        current_domain = domain_from_snap
                live.update(url=snap["url"], title=snap["title"], step=step + 1)
                brief = f"TASK: {task}" if step == 0 else f"OBSERVATION: {json.dumps(observation)[:3000]}"
                if step == 0:
                    try:
                        site_playbook = await recall_site_memory(current_domain, task)
                        if site_playbook:
                            brief = f"{site_playbook}\n\n{brief}"
                            log(live, f"🧠 Recalled persistent site playbook for '{current_domain or 'task'}'")
                    except Exception as e:
                        logger.debug("Memory recall failed in run_loop: %s", e)
                history.append({"role": "user", "content": f"{brief}\n\nPAGE STATE:\n{json.dumps(snap)}", "brief": brief + f"\n(page was {snap['url']})"})
                msgs = [{"role": "system", "content": SYSTEM_PROMPT}] + [
                    {"role": h["role"], "content": h["content"] if i == len(history) - 1 else h["brief"]} for i, h in enumerate(history[-30:])
                ]
                live["status"] = "thinking"
                raw = "".join([t async for t in stream_llm(msgs)])
                res = parse_json(raw)
                history.append({"role": "assistant", "content": json.dumps(res), "brief": json.dumps(res)[:2000]})
                if res["say"]:
                    live["messages"].append({"t": now_iso(), "text": res["say"]})
                live["status"] = "running"
                results = []
                for a in res["actions"]:
                    if live["stop"]:
                        break
                    if not isinstance(a, dict):
                        continue
                    if a.get("type") == "extract":
                        msg = store_extract(live, a)
                        log(live, msg)
                        results.append({"action": "extract", "ok": True, "result": msg})
                        continue
                    el = next((e for e in snap["elements"] if e["ref"] == a.get("ref")), {})
                    label = el.get("label", "")
                    if is_risky(a, label):
                        live["pending"] = {"action": a, "label": label, "reason": a.get("reason") or f"'{label}' looks like a sensitive action"}
                        live["status"] = "awaiting_confirmation"
                        live["confirm"] = asyncio.Event()
                        log(live, f"Waiting for your approval: {a.get('type')} {label}")
                        try:
                            await asyncio.wait_for(live["confirm"].wait(), timeout=600)
                        except asyncio.TimeoutError:
                            live["approved"] = False
                        approved = live.pop("approved", False)
                        live["pending"] = None
                        live["status"] = "running"
                        if not approved:
                            log(live, f"You declined: {a.get('type')} {label}", False)
                            results.append({"action": a, "ok": False, "error": "User declined this action"})
                            continue
                    try:
                        msg = await act(live["page"], a, label)
                        log(live, msg)
                        results.append({"action": a, "ok": True, "result": msg})
                    except Exception as e:
                        err = str(e).split("\n")[0][:200]
                        log(live, f"{a.get('type')} failed: {err}", False)
                        results.append({"action": a, "ok": False, "error": err})
                await persist(run_id, live)
                if not res["continue"] and all(r["ok"] for r in results):
                    if current_domain or task:
                        summary = res.get("say") or f"Completed automation task: {task}"
                        actions_list = res.get("actions", [])
                        asyncio.create_task(
                            store_site_memory(
                                domain=current_domain,
                                goal=task,
                                summary=summary,
                                actions=actions_list,
                                metadata={"run_id": run_id, "url": snap.get("url")}
                            )
                        )
                        log(live, f"🧠 Stored persistent workflow procedure for '{current_domain or task}'")
                    break
                observation = results
            live["status"] = "stopped" if live["stop"] else "done"
        except StopRun:
            live["status"] = "blocked"
        except asyncio.CancelledError:
            live["status"] = "stopped"
            log(live, "Stopped by you", False)
        except Exception as e:
            logger.exception("automation run failed")
            live["status"] = "error"
            log(live, f"Run failed: {str(e).splitlines()[0][:200]}", False)
        finally:
            live["finished_at"] = now_iso()
            try:
                if live.get("page"):
                    await live["page"].evaluate("() => window.__agentClear && window.__agentClear()")
                    live["frame"] = await live["page"].screenshot(type="jpeg", quality=60, timeout=4000)
            except Exception:
                pass
            live["finished"] = True
            if ctx:
                await ctx.close()
            live.pop("page", None)
            await persist(run_id, live)

    def parse_json(text: str) -> dict:
        t = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
        try:
            d = json.loads(t[t.find("{"): t.rfind("}") + 1])
            return {"say": str(d.get("say", "")), "actions": d.get("actions") or [], "continue": bool(d.get("continue"))}
        except Exception:
            return {"say": text.strip()[:500], "actions": [], "continue": False}

    async def start_run(start_url, task, cookies, name, automation_id=None):
        active = sum(1 for v in LIVE.values() if not v.get("finished"))
        if active >= MAX_CONCURRENT:
            raise HTTPException(429, "Too many automations running, try again shortly")
        url = normalize_url(start_url)
        if not host_allowed(url):
            raise HTTPException(400, "That address is not allowed (private or invalid host)")
        doc = {"automation_id": automation_id, "name": name or url, "start_url": url, "task": task, "status": "starting",
               "logs": [], "messages": [], "data": {}, "step": 0, "created_at": now_iso(), "finished_at": None}
        res = await db.automation_runs.insert_one(doc)
        rid = str(res.inserted_id)
        finished = [k for k, v in LIVE.items() if v.get("finished")]
        for k in finished[:-MAX_FINISHED_LIVE]:
            LIVE.pop(k, None)
        LIVE[rid] = {"status": "starting", "logs": [], "messages": [], "data": {}, "stop": False, "step": 0}
        LIVE[rid]["task_ref"] = asyncio.create_task(run_loop(rid, url, task, cookies))
        return {"run_id": rid}

    def oid(x):
        if not ObjectId.is_valid(x):
            raise HTTPException(400, "Invalid id")
        return ObjectId(x)

    @router.get(
        "/automations",
        summary="List Automation Templates",
        description="Retrieves a list of up to 200 saved browser automation templates sorted by creation date descending.",
        response_description="Array of automation template records.",
        tags=["Browser Automation & Runs"],
    )
    async def list_automations():
        docs = await db.automations.find().sort("created_at", -1).to_list(200)
        return [automation_out(d) for d in docs]

    def validate_cookies(raw, url):
        try:
            count = len(parse_cookies(raw, normalize_url(url)))
        except Exception:
            count = 0
        if not count:
            raise HTTPException(400, "Cookies must be a JSON export or 'name=value; name2=value2'")
        return count

    @router.post(
        "/automations",
        summary="Create Automation Template",
        description="Creates a persistent browser automation template containing starting URL, task description, and optional authentication cookies.",
        response_description="Created automation template with assigned ID.",
        tags=["Browser Automation & Runs"],
    )
    async def create_automation(p: AutomationIn):
        count = validate_cookies(p.cookies, p.start_url) if p.cookies else 0
        doc = {"name": p.name.strip() or "Untitled", "start_url": normalize_url(p.start_url), "task": p.task,
               "cookies": p.cookies or "", "cookie_count": count, "created_at": now_iso(), "last_run_at": None}
        res = await db.automations.insert_one(doc)
        doc["_id"] = res.inserted_id
        return automation_out(doc)

    @router.put(
        "/automations/{aid}",
        summary="Update Automation Template",
        description="Updates an existing automation template's name, target URL, task instructions, or cookie credentials.",
        response_description="Updated automation template.",
        tags=["Browser Automation & Runs"],
    )
    async def update_automation(aid: str, p: AutomationIn):
        upd = {"name": p.name.strip() or "Untitled", "start_url": normalize_url(p.start_url), "task": p.task}
        if not await db.automations.find_one({"_id": oid(aid)}):
            raise HTTPException(404, "Not found")
        if p.clear_cookies:
            upd.update(cookies="", cookie_count=0)
        elif p.cookies:
            upd.update(cookies=p.cookies, cookie_count=validate_cookies(p.cookies, p.start_url))
        d = await db.automations.find_one_and_update({"_id": oid(aid)}, {"$set": upd}, return_document=True)
        if not d:
            raise HTTPException(404, "Not found")
        return automation_out(d)

    @router.delete(
        "/automations/{aid}",
        summary="Delete Automation Template",
        description="Permanently deletes an automation template by its MongoDB ObjectId.",
        response_description="Operation confirmation object.",
        tags=["Browser Automation & Runs"],
    )
    async def delete_automation(aid: str):
        res = await db.automations.delete_one({"_id": oid(aid)})
        if not res.deleted_count:
            raise HTTPException(404, "Not found")
        return {"ok": True}

    @router.post(
        "/automations/{aid}/run",
        summary="Execute Automation Template",
        description="Launches a cloud Playwright browser run executing the task predefined in the specified automation template.",
        response_description="Run creation object with unique run ID.",
        tags=["Browser Automation & Runs"],
    )
    async def run_automation(aid: str):
        d = await db.automations.find_one({"_id": oid(aid)})
        if not d:
            raise HTTPException(404, "Not found")
        await db.automations.update_one({"_id": d["_id"]}, {"$set": {"last_run_at": now_iso()}})
        return await start_run(d["start_url"], d["task"], d.get("cookies"), d["name"], aid)

    @router.post(
        "/automation-runs",
        summary="Start Ad-hoc Cloud Automation Run",
        description="Spins up a headless Playwright instance in the cloud to autonomously execute a natural language task on the specified URL.",
        response_description="Run creation object with unique run ID.",
        tags=["Browser Automation & Runs"],
    )
    async def adhoc_run(p: AdhocRunIn):
        if p.cookies:
            validate_cookies(p.cookies, p.start_url)
        return await start_run(p.start_url, p.task, p.cookies, p.name)

    @router.get(
        "/automation-runs",
        summary="List Recent Automation Runs",
        description="Retrieves recent automation runs with status, execution kind, starting URL, and total extracted row counts. Automatically prunes stale extension runs.",
        response_description="Array of automation run summaries.",
        tags=["Browser Automation & Runs"],
    )
    async def list_runs(automation_id: Optional[str] = None):
        stale = datetime.now(timezone.utc).timestamp() - 900
        async for r in db.automation_runs.find({"source": "extension", "status": {"$in": ["running", "awaiting_confirmation"]}}, {"created_at": 1, "updated_at": 1}):
            if datetime.fromisoformat(r.get("updated_at") or r["created_at"]).timestamp() < stale:
                await db.automation_runs.update_one({"_id": r["_id"]}, {"$set": {"status": "stopped", "finished_at": now_iso()}})
        q = {"automation_id": automation_id} if automation_id else {}
        docs = await db.automation_runs.find(q, {"logs": 0, "messages": 0}).sort("created_at", -1).to_list(50)
        return [{"id": str(d["_id"]), "kind": d.get("kind", "agent"), "name": d.get("name"), "status": LIVE.get(str(d["_id"]), d)["status"], "start_url": d["start_url"],
                 "created_at": d["created_at"], "rows": sum(len(v["rows"]) for v in (d.get("data") or {}).values())} for d in docs]

    @router.get(
        "/automation-runs/{rid}",
        summary="Get Automation Run Details",
        description="Retrieves comprehensive telemetry, execution logs, agent messages, extracted structured tables, and pending confirmation prompts for a run.",
        response_description="Complete run execution record.",
        tags=["Browser Automation & Runs"],
    )
    async def get_run(rid: str):
        d = await db.automation_runs.find_one({"_id": oid(rid)})
        if not d:
            raise HTTPException(404, "Not found")
        return run_out(d, LIVE.get(rid))

    @router.get(
        "/automation-runs/{rid}/frame",
        summary="Stream Live Automation Run Frame",
        description="Returns the latest JPEG visual viewport snapshot or video frame from an active cloud or extension browser run.",
        response_description="JPEG image binary stream.",
        tags=["Browser Automation & Runs"],
    )
    async def get_frame(rid: str):
        live = LIVE.get(rid)
        frame = (live or {}).get("frame") or EXT_FRAMES.get(rid)
        if not frame:
            raise HTTPException(404, "No frame")
        return Response(content=frame, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @router.post(
        "/automation-runs/{rid}/confirm",
        summary="Approve or Reject Sensitive Action",
        description="Submits a human operator decision (approve or deny) for an automation run paused at a risky action gate (e.g. payment, deletion).",
        response_description="Operation confirmation object.",
        tags=["Browser Automation & Runs"],
    )
    async def confirm(rid: str, p: ConfirmIn):
        live = LIVE.get(rid)
        if not live:
            res = await db.automation_runs.update_one(
                {"_id": oid(rid), "source": "extension", "pending": {"$ne": None}},
                {"$set": {"decision": p.approve, "pending": None, "status": "running"}})
            if not res.modified_count:
                raise HTTPException(409, "Nothing to confirm")
            return {"ok": True}
        if not live.get("pending"):
            raise HTTPException(409, "Nothing to confirm")
        live["approved"] = p.approve
        live["confirm"].set()
        return {"ok": True}

    @router.post(
        "/automation-runs/{rid}/stop",
        summary="Stop Active Automation Run",
        description="Terminates an in-progress cloud or extension browser automation run immediately, cancelling pending tasks and closing contexts.",
        response_description="Operation confirmation object.",
        tags=["Browser Automation & Runs"],
    )
    async def stop(rid: str):
        live = LIVE.get(rid)
        if not live:
            res = await db.automation_runs.update_one(
                {"_id": oid(rid), "source": "extension", "status": {"$in": ["running", "awaiting_confirmation"]}},
                {"$set": {"stop_requested": True, "decision": False, "pending": None}})
            if not res.modified_count:
                raise HTTPException(409, "Run is not active")
            return {"ok": True}
        if live.get("finished"):
            raise HTTPException(409, "Run is not active")
        live["stop"] = True
        if live.get("status") == "thinking":
            live["task_ref"].cancel()
        if live.get("confirm"):
            live["approved"] = False
            live["confirm"].set()
        return {"ok": True}

    @router.get(
        "/automation-runs/{rid}/csv",
        summary="Export Extracted Dataset as CSV",
        description="Generates and streams a CSV file of the named structured dataset extracted during an automation run.",
        response_description="CSV file attachment download.",
        tags=["Browser Automation & Runs"],
    )
    async def run_csv(rid: str, name: str):
        live = LIVE.get(rid)
        d = await db.automation_runs.find_one({"_id": oid(rid)})
        data = (live or d or {}).get("data") or {}
        if name not in data:
            raise HTTPException(404, "Dataset not found")
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=data[name]["columns"], extrasaction="ignore")
        w.writeheader()
        w.writerows(data[name]["rows"])
        return Response(content=buf.getvalue(), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})

    # ---------- Chrome extension ----------
    @router.post(
        "/ext/runs",
        summary="Initialize Extension Browser Run",
        description="Registers a new automation run originating from the Aether Pilot Chrome extension, enabling local browser task execution.",
        response_description="Run ID wrapper object.",
        tags=["Browser Automation & Runs"],
    )
    async def ext_create(p: ExtRunIn):
        if p.automation_id:
            await db.automations.update_one({"_id": oid(p.automation_id)}, {"$set": {"last_run_at": now_iso()}})
        doc = {"source": "extension", "kind": p.kind, "limit": p.limit, "automation_id": p.automation_id, "name": p.name or p.task[:60], "start_url": p.start_url, "task": p.task,
               "status": "running", "logs": [], "messages": [], "data": {}, "step": 0, "history": [], "created_at": now_iso(), "finished_at": None}
        res = await db.automation_runs.insert_one(doc)
        return {"run_id": str(res.inserted_id)}

    @router.post(
        "/ext/runs/{rid}/step",
        summary="Process Extension Agent Step",
        description="Receives current page state and observation from the Chrome extension, evaluates it through the LLM agent reasoning loop, and returns planned atomic actions.",
        response_description="Agent decision with 'say', 'actions', 'continue', and extracted datasets.",
        tags=["Browser Automation & Runs"],
    )
    async def ext_step(rid: str, p: ExtStepIn):
        d = await db.automation_runs.find_one({"_id": oid(rid), "source": "extension"})
        if not d:
            raise HTTPException(404, "Run not found")
        if d.get("status") != "running" or d.get("stop_requested") or d.get("step", 0) >= MAX_STEPS:
            raise HTTPException(409, "Run has finished")
        history = d.get("history", [])
        task = d.get("task", "")
        current_url = p.page_state.get("url") if isinstance(p.page_state, dict) else ""
        current_domain = extract_domain(current_url) or extract_domain(task)
        brief = f"TASK: {task}" if not history else f"OBSERVATION: {json.dumps(p.observation)[:3000]}"
        if not history:
            try:
                site_playbook = await recall_site_memory(current_domain, task)
                if site_playbook:
                    brief = f"{site_playbook}\n\n{brief}"
            except Exception as e:
                logger.debug("Memory recall failed in ext_step: %s", e)
        msgs = [{"role": "system", "content": SYSTEM_PROMPT}] + [{"role": h["role"], "content": h["content"]} for h in history[-30:]]
        msgs.append({"role": "user", "content": f"{brief}\n\nPAGE STATE:\n{json.dumps(p.page_state)[:60000]}"})
        try:
            raw = "".join([t async for t in stream_llm(msgs)])
        except Exception as e:
            raise HTTPException(502, f"LLM error: {e}")
        res = parse_json(raw)
        holder = {"data": d.get("data") or {}}
        extracted, actions = [], []
        elements = {e.get("ref"): e for e in p.page_state.get("elements", []) if isinstance(e, dict)}
        for a in res["actions"]:
            if not isinstance(a, dict):
                continue
            if a.get("type") == "extract":
                extracted.append(store_extract(holder, a))
                continue
            label = elements.get(a.get("ref"), {}).get("label", "")
            if is_risky(a, label):
                a = {**a, "needs_confirmation": True, "label": label, "reason": a.get("reason") or f"'{label}' looks like a sensitive action"}
            actions.append(a)
        history += [{"role": "user", "content": f"{brief}\n(page was {p.page_state.get('url')})"}, {"role": "assistant", "content": json.dumps(res)[:2000]}]
        upd = {"updated_at": now_iso(), "history": history[-40:], "data": holder["data"], "step": d.get("step", 0) + 1, "url": p.page_state.get("url"), "title": p.page_state.get("title")}
        push = {"messages": {"t": now_iso(), "text": res["say"]}} if res["say"] else {}
        await db.automation_runs.update_one({"_id": d["_id"]}, {"$set": upd, **({"$push": push} if push else {})})
        if not res.get("continue") and (res.get("say") or res.get("actions")):
            if current_domain or task:
                summary = res.get("say") or f"Completed extension run: {task}"
                actions_list = res.get("actions", [])
                asyncio.create_task(
                    store_site_memory(
                        domain=current_domain,
                        goal=task,
                        summary=summary,
                        actions=actions_list,
                        metadata={"run_id": rid, "url": current_url}
                    )
                )
        return {"say": res["say"], "actions": actions, "continue": res["continue"],
                "extracted": extracted, "datasets": {k: len(v["rows"]) for k, v in holder["data"].items()}}

    @router.post(
        "/ext/runs/{rid}/log",
        summary="Submit Extension Execution Logs",
        description="Ingests execution logs, status transitions, and current URL updates from the running Chrome extension.",
        response_description="Status acknowledgment and stop flag.",
        tags=["Browser Automation & Runs"],
    )
    async def ext_log(rid: str, p: ExtLogIn):
        if not await db.automation_runs.find_one({"_id": oid(rid), "source": "extension"}, {"_id": 1}):
            raise HTTPException(404, "Run not found")
        if p.status and p.status not in ("running", "done", "stopped", "error"):
            raise HTTPException(400, "Invalid status")
        upd = {}
        if p.status:
            upd["status"] = p.status
            if p.status in ("done", "stopped", "error"):
                upd["finished_at"] = now_iso()
        if p.url:
            upd["url"] = p.url
        logs = [{"t": now_iso(), "text": str(l.get("text", ""))[:300], "ok": bool(l.get("ok", True))} for l in p.logs][:100]
        q = {"$set": upd} if upd else {}
        if logs:
            q["$push"] = {"logs": {"$each": logs}}
        if q:
            await db.automation_runs.update_one({"_id": oid(rid)}, q)
        d = await db.automation_runs.find_one({"_id": oid(rid)}, {"stop_requested": 1})
        return {"ok": True, "stop": bool(d.get("stop_requested"))}

    @router.post(
        "/ext/runs/{rid}/frame",
        summary="Upload Extension Screenshot Frame",
        description="Receives a Base64-encoded JPEG frame captured by the Chrome extension to provide live visual streaming to the Aether dashboard.",
        response_description="Operation confirmation object.",
        tags=["Browser Automation & Runs"],
    )
    async def ext_frame(rid: str, p: ExtFrameIn):
        import base64
        import binascii
        if not await db.automation_runs.find_one({"_id": oid(rid), "source": "extension"}, {"_id": 1}):
            raise HTTPException(404, "Run not found")
        try:
            data = base64.b64decode(p.image.split(",", 1)[-1], validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(400, "Invalid image data")
        if len(data) > 1_500_000:
            raise HTTPException(413, "Frame too large")
        EXT_FRAMES[rid] = data
        while len(EXT_FRAMES) > 30:
            EXT_FRAMES.pop(next(iter(EXT_FRAMES)))
        return {"ok": True}

    @router.post(
        "/ext/runs/{rid}/case",
        summary="Record Scraped Legal Case Item",
        description="Persists a scraped legal precedent/judgment case item into the database and updates the case table dataset for the run.",
        response_description="Record confirmation and updated count.",
        tags=["Browser Automation & Runs"],
    )
    async def ext_case(rid: str, p: ExtCaseIn):
        d = await db.automation_runs.find_one({"_id": oid(rid), "source": "extension", "kind": "case_search"}, {"status": 1, "stop_requested": 1, "limit": 1})
        if not d:
            raise HTTPException(404, "Run not found")
        if d.get("stop_requested") or d.get("status") not in ("running", "awaiting_confirmation"):
            raise HTTPException(409, "Run has finished")
        c = p.case
        q = {"_id": oid(rid)}
        if d.get("limit"):
            q["$or"] = [{"case_count": {"$lt": d["limit"]}}, {"case_count": {"$exists": False}}]
        slot = await db.automation_runs.find_one_and_update(q, {"$inc": {"case_count": 1}}, projection={"case_count": 1}, return_document=True)
        if not slot:
            raise HTTPException(409, "Requested number of results already collected")
        idx = slot["case_count"] - 1
        await db.case_items.insert_one({"run_id": rid, "index": idx, "case": c, "created_at": now_iso()})
        st = c.get("stats") or {}
        row = {"#": str(idx + 1), "title": str(c.get("heading") or c.get("title") or "")[:200], "citation": str(c.get("citation") or ""),
               "sections": str(st.get("sections", "")), "paragraphs": str(st.get("paragraphs", "")), "links": str(st.get("links", "")), "url": str(c.get("url", ""))}
        await db.automation_runs.update_one({"_id": oid(rid)}, {
            "$set": {"data.cases.columns": list(row.keys()), "updated_at": now_iso()}, "$push": {"data.cases.rows": row}})
        return {"ok": True, "count": idx + 1}

    @router.get(
        "/case-runs/{rid}/json",
        summary="Export Case Search Results as JSON",
        description="Streams the complete array of legal case items collected during a case search run as a formatted JSON document.",
        response_description="JSON stream download attachment.",
        tags=["Browser Automation & Runs"],
    )
    async def case_json(rid: str):
        d = await db.automation_runs.find_one({"_id": oid(rid), "kind": "case_search"})
        if not d:
            raise HTTPException(404, "Run not found")
        total = await db.case_items.count_documents({"run_id": rid})
        head = {"source_url": d["start_url"], "requested_results": d.get("limit"), "collected_results": total, "status": d["status"],
                "generated_at": now_iso()}

        async def body():
            yield json.dumps(head, ensure_ascii=False)[:-1] + ', "cases": ['
            first = True
            async for item in db.case_items.find({"run_id": rid}).sort("index", 1):
                yield ("" if first else ",") + json.dumps({"rank": item["index"] + 1, **item["case"]}, ensure_ascii=False)
                first = False
            yield "]}"

        from fastapi.responses import StreamingResponse
        return StreamingResponse(body(), media_type="application/json",
                                 headers={"Content-Disposition": f'attachment; filename="case-search-{rid}.json"'})

    @router.post(
        "/ext/runs/{rid}/pending",
        summary="Register Sensitive Action for Confirmation",
        description="Pauses the extension automation and registers a risky action prompt awaiting human confirmation on the dashboard.",
        response_description="Operation confirmation object.",
        tags=["Browser Automation & Runs"],
    )
    async def ext_pending(rid: str, p: ExtPendingIn):
        res = await db.automation_runs.update_one(
            {"_id": oid(rid), "source": "extension", "status": {"$in": ["running", "awaiting_confirmation"]}, "stop_requested": {"$ne": True}},
            {"$set": {"pending": {"action": p.action, "label": p.action.get("label", ""), "reason": p.action.get("reason", "")},
                      "decision": None, "status": "awaiting_confirmation"}})
        if not res.matched_count:
            raise HTTPException(409, "Run is not active")
        return {"ok": True}

    @router.get(
        "/ext/runs/{rid}/control",
        summary="Poll Operator Control Signals",
        description="Allows the Chrome extension to poll for human operator decisions (approval or stop request).",
        response_description="Control signals state with decision and stop flags.",
        tags=["Browser Automation & Runs"],
    )
    async def ext_control(rid: str):
        d = await db.automation_runs.find_one({"_id": oid(rid), "source": "extension"}, {"decision": 1, "stop_requested": 1})
        if not d:
            raise HTTPException(404, "Run not found")
        return {"decision": d.get("decision"), "stop": bool(d.get("stop_requested"))}

    # ---------- Local tools API for outside agents (IDE agents, scripts) ----------
    async def tool_session(sid: str) -> dict:
        s_ = TOOL_SESSIONS.get(sid)
        if not s_:
            raise HTTPException(404, "Session not found (closed or expired)")
        s_["last"] = datetime.now(timezone.utc).timestamp()
        return s_

    async def reap_tool_sessions():
        now = datetime.now(timezone.utc).timestamp()
        for sid in [k for k, v in TOOL_SESSIONS.items() if now - v["last"] > TOOL_IDLE_SECONDS]:
            await TOOL_SESSIONS.pop(sid)["ctx"].close()

    @router.get(
        "/tools/docs",
        summary="Get Tools API Documentation",
        description="Returns the markdown developer reference documentation for the direct Browser Tools API.",
        response_description="Markdown documentation string.",
        tags=["Browser Tools & Direct CDP"],
    )
    async def tools_docs():
        doc = _Path(__file__).resolve().parent.parent / "TOOLS_API.md"
        return Response(content=doc.read_text(), media_type="text/markdown; charset=utf-8")

    @router.get(
        "/tools/python",
        summary="Download Python Browser Automation Helper",
        description="Serves the standalone Python client script (`aether_browser.py`) for interacting directly with Aether tools without third-party dependencies.",
        response_description="Python source file download.",
        tags=["Browser Tools & Direct CDP"],
    )
    async def tools_python(api: Optional[str] = None):
        code = (_Path(__file__).resolve().parent.parent / "aether_browser.py").read_text()
        if api:
            if not re.match(r"^https?://[\w.\-:]+/?$", api):
                raise HTTPException(400, "Invalid api url")
            code = code.replace('"http://localhost:8350")', f'"{api.rstrip("/")}")', 1)
        return Response(content=code, media_type="text/x-python; charset=utf-8",
                        headers={"Content-Disposition": 'inline; filename="aether_browser.py"'})

    @router.get(
        "/tools",
        summary="Browser Tools Directory Index",
        description="Returns a directory listing of all available local browser tool endpoints, capabilities, and accepted action primitives.",
        response_description="Tools capabilities index dictionary.",
        tags=["Browser Tools & Direct CDP"],
    )
    async def tools_index():
        return {
            "description": "Local browser tools. Open a session, read the page snapshot (elements with refs), act with the same actions the agent uses.",
            "docs": "GET /api/tools/docs (full guide, markdown)",
            "python_helper": "GET /api/tools/python?api=<base url> (aether_browser.py, plain Python, no installs)",
            "endpoints": {
                "POST /api/tools/browser/open": "{url, cookies?} -> {session_id, snapshot}",
                "GET /api/tools/browser/{session_id}/snapshot": "-> {url, title, page_text, elements:[{ref, tag, label, ...}]}",
                "POST /api/tools/browser/{session_id}/act": "{action} -> {ok, result|error, snapshot}",
                "GET /api/tools/browser/{session_id}/screenshot": "-> image/jpeg",
                "DELETE /api/tools/browser/{session_id}": "close the session",
                "GET /api/tools/browser": "list open sessions",
                "POST /api/automation-runs": "{start_url, task} -> {run_id}: let the AI agent do a whole task in the cloud browser",
                "GET /api/automation-runs/{run_id}": "run status, logs, extracted data",
                "GET /api/automation-runs/{run_id}/csv?name=": "dataset CSV",
                "GET /api/case-runs/{run_id}/json": "case search JSON",
                "GET /api/tools/ext/status": "is your Chrome (extension) connected",
                "GET /api/tools/ext/tabs": "list tabs in your Chrome",
                "POST /api/tools/ext/open": "{url} -> {tab_id, snapshot} opens a tab in your Chrome",
                "GET /api/tools/ext/snapshot?tab_id=": "page snapshot of that tab",
                "POST /api/tools/ext/act": "{tab_id, action} -> {ok, result, snapshot}",
                "GET /api/tools/ext/screenshot?tab_id=": "image/jpeg of that tab",
                "POST /api/tools/ext/close": "{tab_id}",
                "POST /api/tools/ext/case-search": "{url, limit} -> {run_id}; then GET /api/case-runs/{run_id}/json",
                "POST /api/templates/discover": "{url, via: cloud|extension, cookies?} -> {forms, fields, buttons, counts}",
                "GET /api/templates": "saved templates",
                "POST /api/templates": "{name, url, via, fields, buttons, forms, notes} -> template",
                "PUT /api/templates/{id}": "update template",
                "DELETE /api/templates/{id}": "delete template",
                "POST /api/automation-runs/{run_id}/confirm": "{approve} approve/deny a paused risky action",
                "POST /api/automation-runs/{run_id}/stop": "stop a run",
            },
            "actions": ["navigate{url}", "back", "click{ref}", "type{ref,text,submit?}", "select{ref,value}", "check{ref,checked}",
                        "press{key}", "scroll{direction|ref}", "wait{ms}"],
        }

    @router.get(
        "/tools/browser",
        summary="List Active Cloud Browser Sessions",
        description="Lists all open Playwright browser sessions with their session IDs, current page URLs, and titles.",
        response_description="Array of active browser sessions.",
        tags=["Browser Tools & Direct CDP"],
    )
    async def tools_list():
        await reap_tool_sessions()
        out = []
        for sid, v in TOOL_SESSIONS.items():
            try:
                out.append({"session_id": sid, "url": v["page"].url, "title": await v["page"].title()})
            except Exception:
                out.append({"session_id": sid, "url": None, "title": None})
        return out

    @router.post(
        "/tools/browser/open",
        summary="Open Cloud Browser Session",
        description="Launches an isolated headless Chromium session, navigates to the specified URL, passes bot challenges, and returns the DOM snapshot with agent element references.",
        response_description="Session ID and initial DOM snapshot.",
        tags=["Browser Tools & Direct CDP"],
    )
    async def tools_open(p: ToolOpenIn):
        await reap_tool_sessions()
        if len(TOOL_SESSIONS) + TOOL_OPENING["n"] >= 5:
            raise HTTPException(429, "Too many open sessions, close one first")
        url = normalize_url(p.url)
        if not host_allowed(url):
            raise HTTPException(400, "That address is not allowed (private or invalid host)")
        TOOL_OPENING["n"] += 1
        try:
            browser = await pool.get()
            ctx = await browser.new_context(viewport={"width": 1280, "height": 800}, locale="en-US")
            await ctx.route("**/*", guard)
            if p.cookies:
                await ctx.add_cookies(parse_cookies(p.cookies, url))
            page = await ctx.new_page()
            sid = str(ObjectId())
            sess = {"ctx": ctx, "page": page, "last": datetime.now(timezone.utc).timestamp()}
            ctx.on("page", lambda pg: sess.update(page=pg))
            TOOL_SESSIONS[sid] = sess
        finally:
            TOOL_OPENING["n"] -= 1
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            await pass_challenge(page, lambda m, ok=True: None)
        except Exception as e:
            TOOL_SESSIONS.pop(sid, None)
            await ctx.close()
            raise HTTPException(424, f"Could not open page: {str(e).splitlines()[0][:200]}")
        return {"session_id": sid, "snapshot": await snapshot(page)}

    @router.get(
        "/tools/browser/{sid}/snapshot",
        summary="Capture Cloud Browser DOM Snapshot",
        description="Extracts the current interactive DOM snapshot from an active cloud browser session, assigning unique `data-agent-ref` IDs to clickable and typable elements.",
        response_description="DOM snapshot object with URL, title, visible text, and elements.",
        tags=["Browser Tools & Direct CDP"],
    )
    async def tools_snapshot(sid: str):
        return await snapshot((await tool_session(sid))["page"])

    @router.post(
        "/tools/browser/{sid}/act",
        summary="Execute Action in Cloud Browser",
        description="Executes a single atomic action (click, type, select, check, press, scroll, wait, navigate) against the target cloud browser session.",
        response_description="Action execution result and fresh post-action DOM snapshot.",
        tags=["Browser Tools & Direct CDP"],
    )
    async def tools_act(sid: str, p: ToolActIn):
        sess = await tool_session(sid)
        page = sess["page"]
        label = ""
        if p.action.get("ref"):
            label = await page.evaluate("(r) => { const e = document.querySelector(`[data-agent-ref=\"${r}\"]`); return e ? (e.innerText || e.value || e.getAttribute('aria-label') || '').trim().slice(0, 80) : '' }", p.action["ref"])
        try:
            res = {"ok": True, "result": await act(page, p.action, label)}
        except Exception as e:
            res = {"ok": False, "error": str(e).splitlines()[0][:200]}
        await asyncio.sleep(0.5)
        res["snapshot"] = await snapshot(sess["page"])
        return res

    @router.get(
        "/tools/browser/{sid}/screenshot",
        summary="Capture Cloud Browser Screenshot",
        description="Captures and returns a live JPEG screenshot of the current page in the cloud browser session.",
        response_description="JPEG screenshot binary stream.",
        tags=["Browser Tools & Direct CDP"],
    )
    async def tools_screenshot(sid: str):
        img = await (await tool_session(sid))["page"].screenshot(type="jpeg", quality=70)
        return Response(content=img, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @router.delete(
        "/tools/browser/{sid}",
        summary="Close Cloud Browser Session",
        description="Closes the specified Playwright browser context, terminating tabs and freeing server resources.",
        response_description="Operation confirmation object.",
        tags=["Browser Tools & Direct CDP"],
    )
    async def tools_close(sid: str):
        sess = TOOL_SESSIONS.pop(sid, None)
        if not sess:
            raise HTTPException(404, "Session not found")
        await sess["ctx"].close()
        return {"ok": True}

    # ---------- Tools API -> your own Chrome via the extension (extension long-polls for commands) ----------
    def bridge_queue() -> asyncio.Queue:
        if EXT_BRIDGE["queue"] is None:
            EXT_BRIDGE["queue"] = asyncio.Queue()
        return EXT_BRIDGE["queue"]

    def ext_connected() -> bool:
        return bool(EXT_BRIDGE["inflight"]) or datetime.now(timezone.utc).timestamp() - EXT_BRIDGE["last_seen"] < 45

    async def ext_call(op: str, args: dict, timeout: float = 90):
        if not ext_connected():
            raise HTTPException(503, "Chrome extension not connected. Open Chrome with Aether Pilot installed and 'Allow outside agents' on.")
        cid = str(ObjectId())
        fut = asyncio.get_running_loop().create_future()
        EXT_BRIDGE["waiters"][cid] = fut
        await bridge_queue().put({"id": cid, "op": op, "args": args})
        try:
            res = await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            raise HTTPException(424, "The extension did not answer in time")
        finally:
            EXT_BRIDGE["waiters"].pop(cid, None)
            EXT_BRIDGE["inflight"].discard(cid)
        if not res.ok:
            raise HTTPException(400, res.error or "Extension command failed")
        return res.result

    @router.get(
        "/ext/commands/next",
        summary="Long-Poll Next Extension Command",
        description="Long-poll endpoint used by the Aether Pilot Chrome extension to receive queued agent commands to execute in the user's real browser.",
        response_description="Command object or empty timeout notification.",
        tags=["Browser Tools & Direct CDP"],
    )
    async def ext_next_command(version: Optional[str] = None):
        EXT_BRIDGE["last_seen"] = datetime.now(timezone.utc).timestamp()
        EXT_BRIDGE["version"] = version
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 25
        try:
            while True:
                cmd = await asyncio.wait_for(bridge_queue().get(), max(0.1, deadline - loop.time()))
                if cmd["id"] in EXT_BRIDGE["waiters"]:
                    EXT_BRIDGE["inflight"].add(cmd["id"])
                    return cmd
        except asyncio.TimeoutError:
            return {"id": None}
        finally:
            EXT_BRIDGE["last_seen"] = datetime.now(timezone.utc).timestamp()

    @router.post(
        "/ext/commands/{cid}/result",
        summary="Submit Extension Command Result",
        description="Delivers the execution result or error back from the Chrome extension for a previously assigned command ID.",
        response_description="Operation confirmation object.",
        tags=["Browser Tools & Direct CDP"],
    )
    async def ext_command_result(cid: str, p: ExtResultIn):
        EXT_BRIDGE["inflight"].discard(cid)
        EXT_BRIDGE["last_seen"] = datetime.now(timezone.utc).timestamp()
        fut = EXT_BRIDGE["waiters"].get(cid)
        if fut and not fut.done():
            fut.set_result(p)
        return {"ok": True}

    @router.get(
        "/tools/ext/status",
        summary="Check Chrome Extension Connection Status",
        description="Verifies whether the Aether Pilot Chrome extension is actively connected and heartbeat is current.",
        response_description="Extension connection state and version.",
        tags=["Browser Tools & Direct CDP"],
    )
    async def tools_ext_status():
        return {"connected": ext_connected(), "version": EXT_BRIDGE["version"]}

    @router.get(
        "/tools/ext/tabs",
        summary="List Chrome Tabs via Extension",
        description="Queries the connected Chrome extension to list all open browser tabs with their IDs, URLs, and titles.",
        response_description="Array of open Chrome tabs.",
        tags=["Browser Tools & Direct CDP"],
    )
    async def tools_ext_tabs():
        return await ext_call("tabs", {})

    @router.post(
        "/tools/ext/open",
        summary="Open URL in Chrome Tab via Extension",
        description="Commands the connected Chrome extension to open a new tab navigating to the specified URL.",
        response_description="Tab ID and initial page snapshot.",
        tags=["Browser Tools & Direct CDP"],
    )
    async def tools_ext_open(p: ExtCommandIn):
        if not p.url:
            raise HTTPException(400, "url is required")
        return await ext_call("open", {"url": normalize_url(p.url)})

    @router.get(
        "/tools/ext/snapshot",
        summary="Capture DOM Snapshot from Chrome Tab",
        description="Captures the interactive DOM snapshot and element references from a tab in the user's real Chrome browser.",
        response_description="DOM snapshot object.",
        tags=["Browser Tools & Direct CDP"],
    )
    async def tools_ext_snapshot(tab_id: Optional[int] = None):
        return await ext_call("snapshot", {"tab_id": tab_id})

    @router.post(
        "/tools/ext/act",
        summary="Execute Action in Chrome Tab via Extension",
        description="Relays an atomic action (click, type, scroll, keypress) to execute directly inside the user's real Chrome tab.",
        response_description="Action execution result and post-action DOM snapshot.",
        tags=["Browser Tools & Direct CDP"],
    )
    async def tools_ext_act(p: ExtCommandIn):
        if not p.action:
            raise HTTPException(400, "action is required")
        return await ext_call("act", {"tab_id": p.tab_id, "action": p.action})

    @router.get(
        "/tools/ext/screenshot",
        summary="Capture Screenshot from Chrome Tab",
        description="Captures and streams a JPEG screenshot of a Chrome tab via the extension.",
        response_description="Binary JPEG image stream.",
        tags=["Browser Tools & Direct CDP"],
    )
    async def tools_ext_screenshot(tab_id: Optional[int] = None):
        import base64
        data_url = await ext_call("screenshot", {"tab_id": tab_id})
        return Response(content=base64.b64decode(data_url.split(",", 1)[-1]), media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @router.post(
        "/tools/ext/close",
        summary="Close Chrome Tab via Extension",
        description="Commands the Chrome extension to close the specified browser tab.",
        response_description="Operation confirmation object.",
        tags=["Browser Tools & Direct CDP"],
    )
    async def tools_ext_close(p: ExtCommandIn):
        return await ext_call("close", {"tab_id": p.tab_id})

    @router.post(
        "/tools/ext/case-search",
        summary="Launch Extension Legal Case Search",
        description="Triggers an autonomous legal case law extraction run in the user's Chrome browser targeting precedent databases.",
        response_description="Run ID wrapper object.",
        tags=["Browser Tools & Direct CDP"],
    )
    async def tools_ext_case_search(p: ExtCommandIn):
        if not p.url:
            raise HTTPException(400, "url is required")
        return await ext_call("case_search", {"url": normalize_url(p.url), "limit": max(1, min(p.limit or 20, 500))})

    # ---------- Templates: deep field discovery ----------
    @router.post(
        "/templates/discover",
        summary="Discover DOM Forms and Interactive Fields",
        description="Analyzes the target webpage via heuristic JavaScript inspection to discover input fields, buttons, forms, and table structures.",
        response_description="Discovered form structure, field types, and element selectors.",
        tags=["Templates & Field Discovery"],
    )
    async def templates_discover(p: DiscoverIn):
        url = normalize_url(p.url)
        if p.via == "extension":
            return await ext_call("discover", {"url": url}, timeout=120)
        if not host_allowed(url):
            raise HTTPException(400, "That address is not allowed (private or invalid host)")
        browser = await pool.get()
        ctx = await browser.new_context(viewport={"width": 1280, "height": 900}, locale="en-US")
        try:
            await ctx.route("**/*", guard)
            if p.cookies:
                await ctx.add_cookies(parse_cookies(p.cookies, url))
            page = await ctx.new_page()
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            except Exception as e:
                raise HTTPException(424, f"Could not open page: {str(e).splitlines()[0][:200]}")
            if not await pass_challenge(page, lambda m, ok=True: None):
                raise HTTPException(424, "This site blocked the cloud browser. Use 'My browser' (Chrome extension).")
            await asyncio.sleep(1)
            await page.evaluate(DISCOVER_JS)
            return await page.evaluate("() => window.__aetherDiscover()")
        finally:
            await ctx.close()

    def template_out(d):
        return {"id": str(d["_id"]), **{k: d.get(k) for k in ("name", "url", "via", "fields", "buttons", "forms", "notes", "created_at", "updated_at")}}

    @router.get(
        "/templates",
        summary="List Saved Extraction Templates",
        description="Lists all saved extraction and form interaction templates sorted by last update date.",
        response_description="Array of extraction template records.",
        tags=["Templates & Field Discovery"],
    )
    async def templates_list():
        return [template_out(d) for d in await db.templates.find().sort("updated_at", -1).to_list(200)]

    @router.post(
        "/templates",
        summary="Save Extraction Template",
        description="Persists a newly authored or discovered field extraction template for future automated runs.",
        response_description="Created template record.",
        tags=["Templates & Field Discovery"],
    )
    async def templates_create(p: TemplateIn):
        doc = {**p.model_dump(), "url": normalize_url(p.url), "created_at": now_iso(), "updated_at": now_iso()}
        res = await db.templates.insert_one(doc)
        doc["_id"] = res.inserted_id
        return template_out(doc)

    @router.put(
        "/templates/{tid}",
        summary="Update Extraction Template",
        description="Updates field definitions, buttons, or notes for a saved template.",
        response_description="Updated template record.",
        tags=["Templates & Field Discovery"],
    )
    async def templates_update(tid: str, p: TemplateIn):
        d = await db.templates.find_one_and_update({"_id": oid(tid)}, {"$set": {**p.model_dump(), "url": normalize_url(p.url), "updated_at": now_iso()}}, return_document=True)
        if not d:
            raise HTTPException(404, "Not found")
        return template_out(d)

    @router.delete(
        "/templates/{tid}",
        summary="Delete Extraction Template",
        description="Removes a saved template permanently.",
        response_description="Operation confirmation object.",
        tags=["Templates & Field Discovery"],
    )
    async def templates_delete(tid: str):
        if not (await db.templates.delete_one({"_id": oid(tid)})).deleted_count:
            raise HTTPException(404, "Not found")
        return {"ok": True}

    @router.get(
        "/extension/download",
        summary="Download Configured Extension Package",
        description="Generates and serves a dynamically configured ZIP archive of the Aether Pilot Chrome extension pre-pointed to this API server.",
        response_description="ZIP archive file download.",
        tags=["Browser Automation & Runs"],
    )
    async def extension_download(api: str):
        if not re.match(r"^https?://[\w.\-:]+/?$", api):
            raise HTTPException(400, "Invalid api url")
        import zipfile
        from pathlib import Path
        root = Path(__file__).resolve().parent.parent / "extension"
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for f in root.rglob("*"):
                if f.is_file():
                    arc = f"aether-pilot/{f.relative_to(root)}"
                    if f.name == "config.js":
                        z.writestr(arc, f'const DEFAULT_API = "{api.rstrip("/")}";\n')
                    elif f.name == "manifest.json":
                        m = json.loads(f.read_text())
                        m["content_scripts"] = [{"matches": [f"{api.rstrip('/')}/*"], "js": ["bridge.js"], "run_at": "document_start"}]
                        z.writestr(arc, json.dumps(m, indent=2))
                    else:
                        z.write(f, arc)
        return Response(content=buf.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition": 'attachment; filename="aether-pilot-extension.zip"'})

    return router
