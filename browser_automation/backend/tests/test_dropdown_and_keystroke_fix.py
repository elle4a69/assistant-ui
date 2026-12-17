import asyncio
import re
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import pytest
from playwright.async_api import async_playwright

from server import SYSTEM_PROMPT as SERVER_PROMPT
from automation import SYSTEM_PROMPT as AUTO_PROMPT
from automation_js import OVERLAY_JS

CONTENT_JS_PATH = Path(__file__).resolve().parent.parent.parent / "extension" / "content.js"
DOWNLOAD_CONTENT_JS_PATH = Path(r"E:\Downloads\aether-pilot-extension (1)\aether-pilot\content.js")


def test_system_prompts_clarify_perception_and_keystrokes():
    """Verify both server.py and automation.py explicitly inform the agent about live perception and keystrokes."""
    for prompt_name, prompt in [("server.py", SERVER_PROMPT), ("automation.py", AUTO_PROMPT)]:
        # 1. Visual perception of dropdowns and pop-downs
        assert "VISUAL PERCEPTION & DYNAMIC DROPDOWNS" in prompt, f"Missing perception header in {prompt_name}"
        assert "Never claim you lack visual feedback" in prompt, f"Missing reassurance against lack of visual feedback in {prompt_name}"
        assert "autocomplete suggestion menus" in prompt or "search result dropdowns" in prompt
        assert "GOLDEN RULE FOR SEARCH SUGGESTIONS & AUTOCOMPLETE" in prompt

        # 2. Key stroke / press action documentation
        assert '"type":"press"' in prompt, f"Missing 'press' action in {prompt_name}"
        assert "Enter" in prompt and "ArrowDown" in prompt
        assert "submit" in prompt, f"Missing submit documentation in {prompt_name}"


def test_extension_copies_are_synced():
    """Verify extension content.js in project and downloads folder are synchronized."""
    assert CONTENT_JS_PATH.exists()
    assert DOWNLOAD_CONTENT_JS_PATH.exists()
    assert CONTENT_JS_PATH.read_text(encoding="utf-8") == DOWNLOAD_CONTENT_JS_PATH.read_text(encoding="utf-8")


def test_content_js_dropdown_and_press_end_to_end():
    """Verify content.js scanning of dynamic pop-downs and press keystroke execution in a real DOM."""
    async def _run():
        content_js = CONTENT_JS_PATH.read_text(encoding="utf-8")

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()

            # HTML page with form, input, autocomplete list, sinosrch results, and role=listbox
            html = """
            <!DOCTYPE html>
            <html>
            <head>
                <style>
                    .hidden { display: none; }
                    .autocomplete-suggestions { position: absolute; top: 40px; left: 10px; background: #fff; z-index: 9999; }
                    .sinosrch-results { position: fixed; top: 100px; left: 10px; background: #fff; z-index: 10000; }
                </style>
            </head>
            <body>
                <form id="search-form" onsubmit="event.preventDefault(); window.formSubmitted = true;">
                    <input id="search-input" name="q" type="text" placeholder="Search legislation or cases..." autocomplete="off" />
                    <button type="submit" id="submit-btn">Search</button>
                </form>

                <!-- Autocomplete pop-down with suggestions -->
                <div id="autocomplete-box" class="autocomplete-suggestions">
                    <div class="autocomplete-suggestion">Road Safety Act 1986 (Vic)</div>
                    <div class="autocomplete-suggestion">Road Rules 2017 (NSW)</div>
                    <div class="autocomplete-item">Crimes Act 1958 (Vic)</div>
                </div>

                <!-- SinoSearch style results container -->
                <ul class="sinosrch-results">
                    <li class="sinosrch-item">High Court of Australia - Mabo v Queensland (No 2)</li>
                    <li class="sinosrch-item">Federal Court - ASIC v Rich [2009] NSWSC 1229</li>
                </ul>

                <!-- Standard ARIA listbox with options -->
                <div role="listbox" aria-label="Jurisdictions">
                    <div role="option" id="opt-all">All Australian Jurisdictions</div>
                    <div role="option" id="opt-cth">Commonwealth (Cth)</div>
                </div>

                <script>
                    window.formSubmitted = false;
                    window.typedChars = [];
                    window.lastKeyDown = null;

                    const input = document.getElementById('search-input');
                    input.addEventListener('keydown', (e) => {
                        window.lastKeyDown = { key: e.key, code: e.code, keyCode: e.keyCode, which: e.which };
                    });
                    input.addEventListener('input', (e) => {
                        window.typedChars.push(input.value);
                    });
                </script>
            </body>
            </html>
            """
            await page.set_content(html)
            await page.evaluate(content_js)

            # 1. Test scanning captures dynamic pop-downs and labels them as suggestions
            scan_result = await page.evaluate("() => window.__aetherAgent.scan()")
            elements = scan_result["elements"]
            labels = [e["label"] for e in elements]

            # Verify autocomplete suggestions are present
            assert any("Road Safety Act 1986 (Vic)" in l for l in labels), f"Missing autocomplete suggestion. Got: {labels}"
            assert any("Mabo v Queensland" in l for l in labels), f"Missing sinosrch suggestion. Got: {labels}"
            assert any("All Australian Jurisdictions" in l for l in labels), f"Missing ARIA option. Got: {labels}"

            # Verify suggestions are marked with role or suggestion flag
            sugg_elems = [e for e in elements if e.get("is_suggestion")]
            assert len(sugg_elems) >= 5, f"Expected at least 5 suggestions, got {len(sugg_elems)}"

            # Find ref for the search input
            input_ref = next(e["ref"] for e in elements if e["tag"] == "input" and "Search" in e["label"])

            # 2. Test progressive typing into input box
            type_res = await page.evaluate(
                f"""async () => {{
                    return await window.__aetherAgent.exec({{
                        type: "type",
                        ref: "{input_ref}",
                        text: "Corporations Act"
                    }});
                }}"""
            )
            assert type_res["ok"] is True
            current_val = await page.evaluate("() => document.getElementById('search-input').value")
            assert current_val == "Corporations Act"

            # Verify progressive typing fired input events
            typed_history = await page.evaluate("() => window.typedChars")
            assert len(typed_history) >= len("Corporations Act")

            # 3. Test 'press' action with Enter on the input box
            press_res = await page.evaluate(
                f"""async () => {{
                    return await window.__aetherAgent.exec({{
                        type: "press",
                        key: "Enter",
                        ref: "{input_ref}"
                    }});
                }}"""
            )
            assert press_res["ok"] is True

            # Verify keyboard event properties: key, code, keyCode=13, which=13
            last_kd = await page.evaluate("() => window.lastKeyDown")
            assert last_kd is not None
            assert last_kd["key"] == "Enter"
            assert last_kd["keyCode"] == 13
            assert last_kd["which"] == 13

            # Verify form was submitted by Enter key
            submitted = await page.evaluate("() => window.formSubmitted")
            assert submitted is True

            # 4. Test 'type' action with submit: true
            await page.evaluate("() => { window.formSubmitted = false; }")
            type_submit_res = await page.evaluate(
                f"""async () => {{
                    return await window.__aetherAgent.exec({{
                        type: "type",
                        ref: "{input_ref}",
                        text: "Civil Liability",
                        submit: true
                    }});
                }}"""
            )
            assert type_submit_res["ok"] is True
            submitted_after_type = await page.evaluate("() => window.formSubmitted")
            assert submitted_after_type is True

            # 5. Test clicking a suggestion pop-down item
            sugg_ref = next(e["ref"] for e in elements if "Mabo v Queensland" in e["label"])
            click_res = await page.evaluate(
                f"""async () => {{
                    return await window.__aetherAgent.exec({{
                        type: "click",
                        ref: "{sugg_ref}"
                    }});
                }}"""
            )
            assert click_res["ok"] is True

            await browser.close()

    asyncio.run(_run())


def test_automation_js_overlay_scan():
    """Verify backend automation_js.py OVERLAY_JS accurately scans dropdowns and suggestions."""
    async def _run():
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page = await browser.new_page()

            html = """
            <div class="dropdown-menu show">
                <a class="dropdown-item">Corporate Law</a>
                <a class="dropdown-item">Taxation Law</a>
            </div>
            <ul class="suggestions">
                <li>Search Suggestion 1</li>
            </ul>
            """
            await page.set_content(html)
            await page.evaluate(OVERLAY_JS)
            scan = await page.evaluate("() => window.__agentScan(5000)")

            labels = [e["label"] for e in scan["elements"]]
            assert any("Corporate Law" in l for l in labels)
            assert any("Search Suggestion 1" in l for l in labels)

            await browser.close()

    asyncio.run(_run())
