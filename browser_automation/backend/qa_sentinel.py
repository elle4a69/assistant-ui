import logging, uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Literal, Optional
from urllib.parse import urlparse
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, ConfigDict
from automation import pool

ARTIFACT_DIR = Path(__file__).resolve().parent / "qa_artifacts"
RUNS: Dict[str, dict] = {}


def now():
    return datetime.now(timezone.utc).isoformat()


class Action(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "type": "click",
                "selector": "button[type='submit']",
                "url": None,
                "text": None,
                "expected": None,
                "key": None,
                "ms": None,
            }
        }
    )
    type: Literal["navigate", "click", "type", "press", "wait", "assert_text", "assert_url"] = Field(
        ...,
        description="Browser action primitive: 'navigate' to load a URL, 'click' to click an element, 'type' to input text, 'press' to send a keyboard key, 'wait' for milliseconds, 'assert_text' to verify visible page text, or 'assert_url' to verify current browser URL.",
        examples=["click"],
    )
    selector: Optional[str] = Field(
        None,
        max_length=500,
        description="CSS or text selector targeting the target DOM element for click, type, or assert_text.",
        examples=["button[type='submit']"],
    )
    url: Optional[str] = Field(
        None,
        max_length=2000,
        description="Target destination URL for 'navigate' action, or partial URL pattern for 'assert_url'.",
        examples=["https://example.com/dashboard"],
    )
    text: Optional[str] = Field(
        None,
        max_length=2000,
        description="Text content to fill into the input element targeted by 'selector' for 'type' actions.",
        examples=["testuser@example.com"],
    )
    expected: Optional[str] = Field(
        None,
        max_length=1000,
        description="Expected string value required for 'assert_text' or 'assert_url' validation checks.",
        examples=["Dashboard Overview"],
    )
    key: Optional[str] = Field(
        None,
        description="Keyboard key to press (e.g., 'Enter', 'Tab', 'Escape', 'ArrowDown'). Defaults to 'Enter'.",
        examples=["Enter"],
    )
    ms: Optional[int] = Field(
        None,
        ge=0,
        le=15000,
        description="Wait duration in milliseconds (0 to 15,000 ms). Defaults to 750 ms if omitted.",
        examples=[1000],
    )


class RunIn(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "name": "User Checkout Flow Verification",
                "start_url": "https://example.com/store",
                "actions": [
                    {"type": "click", "selector": ".product-card:first-child .add-to-cart"},
                    {"type": "wait", "ms": 500},
                    {"type": "click", "selector": "#cart-checkout-btn"},
                    {"type": "assert_text", "selector": "h1.checkout-title", "expected": "Order Checkout"},
                ],
            }
        }
    )
    name: str = Field(
        "Untitled QA workflow",
        min_length=1,
        max_length=120,
        description="Human-readable title describing this synthetic QA test journey.",
        examples=["User Checkout Flow Verification"],
    )
    start_url: str = Field(
        ...,
        description="Initial webpage URL where the synthetic test scenario starts navigation.",
        examples=["https://example.com/store"],
    )
    actions: List[Action] = Field(
        default_factory=list,
        max_length=30,
        description="Sequential list of browser actions and assertions to execute in order.",
        examples=[
            [
                {"type": "click", "selector": "#cart-btn"},
                {"type": "assert_text", "selector": ".cart-total", "expected": "$99.00"},
            ]
        ],
    )


async def act(page, a: Action):
    if a.type == "navigate":
        await page.goto(a.url, wait_until="domcontentloaded", timeout=30000)
    elif a.type == "click":
        await page.locator(a.selector).click(timeout=10000)
    elif a.type == "type":
        await page.locator(a.selector).fill(a.text or "", timeout=10000)
    elif a.type == "press":
        await page.keyboard.press(a.key or "Enter")
    elif a.type == "wait":
        await page.wait_for_timeout(a.ms or 750)
    elif a.type == "assert_text":
        loc = page.locator(a.selector) if a.selector else page.locator("body")
        text = await loc.inner_text(timeout=10000)
        if (a.expected or "") not in text:
            raise AssertionError(f"Expected text not found: {repr(a.expected)} in {repr(text[:200])}")
    elif a.type == "assert_url":
        target = a.expected or a.url or ""
        if target not in page.url:
            raise AssertionError(f"Expected URL to contain {repr(target)}, got {repr(page.url)}")


def create_router(_db):
    router = APIRouter(prefix="/qa", tags=["QA Sentinel"])

    @router.get(
        "/runs",
        summary="List QA Test Runs",
        description="Retrieves a list of recent synthetic browser QA test runs, sorted chronologically descending (up to 30 runs). Provides status, pass/fail counters, and execution timestamps.",
        response_description="Array of test run summary objects.",
    )
    async def list_runs():
        """List the 30 most recent synthetic browser QA test runs."""
        return sorted(RUNS.values(), key=lambda r: r["started_at"], reverse=True)[:30]

    @router.get(
        "/runs/{run_id}",
        summary="Get QA Test Run Details",
        description="Retrieves full telemetry, step outcomes, browser errors, and screenshot artifact paths for a specific QA run identified by `run_id`.",
        response_description="Detailed run record including all step-by-step executions and failure causes.",
    )
    async def get_run(run_id: str):
        """Retrieve full details and step-by-step audit logs of a specific QA test run."""
        if run_id not in RUNS:
            raise HTTPException(404, "QA run not found")
        return RUNS[run_id]

    @router.get(
        "/artifacts/{filename}",
        summary="Retrieve QA Step Screenshot Artifact",
        description="Streams the binary PNG screenshot captured at a specific step during a QA test execution for visual verification and debugging.",
        response_description="Binary PNG image stream.",
    )
    async def artifact(filename: str):
        """Serve a captured step screenshot artifact PNG file."""
        path = (ARTIFACT_DIR / filename).resolve()
        if path.parent != ARTIFACT_DIR.resolve() or not path.exists():
            raise HTTPException(404, "Artifact not found")
        return FileResponse(path, media_type="image/png")

    @router.post(
        "/runs",
        summary="Execute Synthetic QA Test Run",
        description="Spins up an isolated headless Playwright browser context, navigates to `start_url`, and executes each sequential action and assertion. Automatically logs console errors, unhandled exceptions, and failed HTTP requests, capturing step screenshots as visual artifacts.",
        response_description="Complete execution result including pass/fail status, step logs, and artifact URLs.",
    )
    async def run(payload: RunIn):
        """Execute a full synthetic QA test suite against a live web application."""
        raw_url = payload.start_url if "://" in payload.start_url else "https://" + payload.start_url
        parsed = urlparse(raw_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise HTTPException(422, "start_url must be an http(s) URL")

        run_id = uuid.uuid4().hex[:12]
        result = {
            "id": run_id,
            "name": payload.name,
            "start_url": payload.start_url,
            "status": "running",
            "started_at": now(),
            "finished_at": None,
            "passed": 0,
            "failed": 0,
            "events": [],
            "steps": [],
        }
        RUNS[run_id] = result
        ARTIFACT_DIR.mkdir(exist_ok=True)
        context = None

        try:
            browser = await pool.get()
            context = await browser.new_context(viewport={"width": 1440, "height": 1000})
            page = await context.new_page()
            events = []

            def event(kind, message, **extra):
                events.append({"at": now(), "kind": kind, "message": str(message)[:1000], **extra})

            page.on("console", lambda m: event("console", m.text, level=m.type) if m.type in ("error", "warning") else None)
            page.on("pageerror", lambda e: event("pageerror", e))
            page.on("requestfailed", lambda r: event("requestfailed", r.url, failure=r.failure))
            page.on("response", lambda r: event("http_error", r.url, status=r.status) if r.status >= 400 else None)

            action_list = [Action(type="navigate", url=payload.start_url)] + payload.actions
            for index, action in enumerate(action_list):
                before = len(events)
                raw = action.model_dump()
                step = {
                    "index": index,
                    "action": raw,
                    "label": raw.get("selector") or raw.get("url") or raw.get("expected") or raw.get("key") or "",
                    "started_at": now(),
                    "passed": False,
                    "url_after": None,
                    "evidence": [],
                    "screenshot": None,
                    "error": None,
                }
                try:
                    await act(page, action)
                    await page.wait_for_timeout(350)
                    step["evidence"] = events[before:]
                    step["url_after"] = page.url
                    if [e for e in step["evidence"] if e["kind"] in ("console", "pageerror", "requestfailed", "http_error") and e.get("level") != "warning"]:
                        raise RuntimeError("Browser runtime error occurred after this action")
                    step["passed"] = True
                    result["passed"] += 1
                except Exception as exc:
                    step["error"] = str(exc)
                    step["evidence"] = events[before:]
                    step["url_after"] = page.url
                    result["failed"] += 1
                finally:
                    filename = f"{run_id}-{index}.png"
                    try:
                        await page.screenshot(path=str(ARTIFACT_DIR / filename))
                        step["screenshot"] = f"/api/qa/artifacts/{filename}"
                    except Exception:
                        pass
                    step["finished_at"] = now()
                    result["steps"].append(step)

                if not step["passed"]:
                    result["status"] = "failed"
                    break
            else:
                result["status"] = "passed"
        except Exception as exc:
            result["status"] = "error"
            result["failed"] += 1
            result["events"].append({"at": now(), "kind": "runner", "message": str(exc)})
        finally:
            if context:
                await context.close()
            result["finished_at"] = now()

        return result

    return router
