# Case Search full E2E via the Chrome extension (headful, DISPLAY=:99). Usage: python case_search_e2e.py [full|stop|ui]
import asyncio
import json
import sys
import requests
from playwright.async_api import async_playwright

APP = open("/app/frontend/.env").read().split("REACT_APP_BACKEND_URL=")[1].split()[0].rstrip("/")
EXT = "/tmp/extb/aether-pilot"
START = "https://books.toscrape.com/catalogue/category/books/mystery_3/index.html"


async def open_app(pw, profile):
    ctx = await pw.chromium.launch_persistent_context(
        profile, headless=False, channel="chromium", viewport={"width": 1400, "height": 900},
        args=[f"--disable-extensions-except={EXT}", f"--load-extension={EXT}", "--no-sandbox"])
    await asyncio.sleep(2)
    page = await ctx.new_page()
    page.on("console", lambda m: m.type == "error" and print("CONSOLE ERR:", m.text[:200]))
    await page.goto(f"{APP}/cases", wait_until="networkidle")
    await asyncio.sleep(1.5)
    return ctx, page


async def start(page, ctx, count):
    print("ext status:", await page.inner_text('[data-testid="extension-status"]'))
    btn = page.locator('[data-testid="case-run-btn"]')
    print("btn disabled before url:", await btn.is_disabled(), "hint:", await page.locator('[data-testid="case-ext-hint"]').count())
    await page.fill('[data-testid="case-url-input"]', START)
    await page.fill('[data-testid="case-count-input"]', str(count))
    print("btn disabled after url:", await btn.is_disabled())
    n0 = len(ctx.pages)
    await btn.click()
    await asyncio.sleep(4)
    print("new window opened:", len(ctx.pages) > n0, [p.url[:70] for p in ctx.pages])


async def status(page):
    try:
        return (await page.inner_text('[data-testid="automation-status"]', timeout=2000)).lower()
    except Exception:
        return "?"


def check_json(body, expect):
    keys = ["source_url", "requested_results", "collected_results", "status", "generated_at", "cases"]
    print("top keys ok:", all(k in body for k in keys), {k: body.get(k) for k in keys[:4]})
    cases = body["cases"]
    print("n cases:", len(cases), "ranks ok:", [c["rank"] for c in cases] == list(range(1, len(cases) + 1)))
    urls = [c["url"] for c in cases]
    print("unique urls:", len(set(urls)) == len(urls))
    ck = ["rank", "url", "title", "heading", "citation", "citations", "fields", "metadata", "sections", "links", "stats", "result_title", "result_snippet"]
    bad_sec, bad_md, missing = 0, 0, set()
    for c in cases:
        missing |= {k for k in ck if k not in c}
        for l in c["links"]:
            s = l["section"]
            if s >= len(c["sections"]) or l not in c["sections"][s]["links"]:
                bad_sec += 1
        for s in c["sections"]:
            for p in s["paragraphs"]:
                for l in p["links"]:
                    if l["text"] and f"]({l['href']})" not in p["markdown"]:
                        bad_md += 1
    print("missing case keys:", missing or "none")
    print("links with mismatched section index:", bad_sec, "/", sum(len(c["links"]) for c in cases))
    print("paragraph links missing from markdown:", bad_md)
    c0 = cases[0]
    print("sample case:", c0["heading"], "| sections:", [s["title"] for s in c0["sections"]][:8], "| fields:", list(c0["fields"].items())[:4])
    print("sample link:", c0["links"][:2])
    md = [p["markdown"] for s in c0["sections"] for p in s["paragraphs"] if "](" in p["markdown"]]
    print("sample markdown:", md[:2])
    print("first section/links section idx:", c0["sections"][0]["title"], [l["section"] for l in c0["links"]][:10])


async def full(pw):
    ctx, page = await open_app(pw, "/tmp/extprof_case_full")
    await start(page, ctx, 22)
    prog_seen, frame_seen = set(), False
    for i in range(80):
        await asyncio.sleep(3)
        st = await status(page)
        try:
            prog_seen.add(await page.inner_text('[data-testid="case-progress"]', timeout=1000))
        except Exception:
            pass
        frame_seen = frame_seen or await page.locator('[data-testid="automation-live-frame"]').count() > 0
        if any(x in st for x in ("done", "error", "stopped")):
            break
    print("final status:", st)
    print("progress seen:", sorted(prog_seen, key=lambda x: int(x.split()[0]))[:3], "...", sorted(prog_seen, key=lambda x: int(x.split()[0]))[-1:])
    print("frame shown during run:", frame_seen)
    feed = await page.inner_text('[data-testid="automation-feed"]')
    print("feed has page1/page2:", "Results page 1" in feed, "Results page 2" in feed)
    print("feed tail:", feed.splitlines()[:4], feed.splitlines()[-3:])
    print("dataset cases table:", await page.locator('[data-testid="automation-dataset-cases"]').count())
    print("table head:", await page.locator('[data-testid="automation-dataset-cases"] thead').inner_text())
    href = await page.get_attribute('[data-testid="case-json-download"]', "href")
    async with page.expect_download() as dl:
        await page.click('[data-testid="case-json-download"]')
    d = await dl.value
    await d.save_as("/tmp/extb/cases_ui.json")
    body = json.load(open("/tmp/extb/cases_ui.json"))
    print("download filename:", d.suggested_filename, "href:", href)
    check_json(body, 22)
    print("history entries:", await page.locator('[data-testid^="case-history-"]').count())
    await page.screenshot(path="/tmp/extb/case_full.png")
    await ctx.close()


async def stop(pw):
    ctx, page = await open_app(pw, "/tmp/extprof_case_stop")
    await start(page, ctx, 22)
    for i in range(40):
        await asyncio.sleep(1.5)
        try:
            t = await page.inner_text('[data-testid="case-progress"]', timeout=1000)
            if int(t.split()[0]) >= 3:
                break
        except Exception:
            pass
    print("before stop:", t)
    await page.click('[data-testid="automation-stop-btn"]')
    await asyncio.sleep(10)
    st = await status(page)
    t1 = await page.inner_text('[data-testid="case-progress"]')
    await asyncio.sleep(12)
    t2 = await page.inner_text('[data-testid="case-progress"]')
    print("after stop status:", st, "| progress:", t1, "->", t2, "| stop btn:", await page.locator('[data-testid="automation-stop-btn"]').count())
    rid = (await page.get_attribute('[data-testid="case-json-download"]', "href")).split("/case-runs/")[1].split("/")[0]
    body = requests.get(f"{APP}/api/case-runs/{rid}/json").json()
    print("json status:", body["status"], "collected:", body["collected_results"])
    await page.screenshot(path="/tmp/extb/case_stop.png")
    await ctx.close()


async def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "full"
    async with async_playwright() as pw:
        if mode in ("full", "all"):
            await full(pw)
        if mode in ("stop", "all"):
            await stop(pw)

asyncio.run(main())
