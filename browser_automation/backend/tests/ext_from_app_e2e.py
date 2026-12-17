# E2E: Run From App via extension (quotes extract, approval deny on httpbin, stop, panel regression)
import asyncio
import sys
from playwright.async_api import async_playwright

APP = open("/app/frontend/.env").read().split("REACT_APP_BACKEND_URL=")[1].split()[0]
EXT = "/tmp/extb/aether-pilot"
WHICH = sys.argv[1] if len(sys.argv) > 1 else "all"


async def status(page):
    try:
        return await page.inner_text('[data-testid="automation-status"]', timeout=2000)
    except Exception:
        return "?"


async def wait_final(page, n=50, watch_confirm=False):
    st = "?"
    for i in range(n):
        await asyncio.sleep(3)
        st = await status(page)
        if watch_confirm and await page.locator('[data-testid="automation-confirm"]').count():
            return "CONFIRM"
        if any(x in st.lower() for x in ("done", "error", "stopped")):
            break
    return st


async def main():
    async with async_playwright() as pw:
        ctx = await pw.chromium.launch_persistent_context(
            "/tmp/extprofile_t", headless=False, channel="chromium", viewport={"width": 1400, "height": 900},
            args=[f"--disable-extensions-except={EXT}", f"--load-extension={EXT}", "--no-sandbox"])
        await asyncio.sleep(2)
        page = await ctx.new_page()
        errs = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        await page.goto(f"{APP}/automations", wait_until="networkidle")
        await asyncio.sleep(1.5)
        print("ext status:", await page.inner_text('[data-testid="extension-status"]'))

        if WHICH in ("all", "quotes"):
            n0 = len(ctx.pages)
            await page.click('[data-testid="automation-example-1"]')
            await page.click('[data-testid="automation-run-ext-btn"]')
            await asyncio.sleep(5)
            print("new window pages:", len(ctx.pages) - n0, [p.url[:60] for p in ctx.pages])
            seen_frame = False
            for i in range(40):
                await asyncio.sleep(3)
                st = await status(page)
                seen_frame = seen_frame or await page.locator('[data-testid="automation-live-frame"]').count() > 0
                if any(x in st.lower() for x in ("done", "error", "stopped")):
                    break
            print("QUOTES final:", st, "frame seen:", seen_frame,
                  "datasets:", await page.locator('[data-testid^="automation-dataset-"]').count(),
                  "stop btn:", await page.locator('[data-testid="automation-stop-btn"]').count())
            await page.screenshot(path="/tmp/extb/quotes.png", quality=40, type="jpeg")

        if WHICH in ("all", "deny"):
            await page.fill('[data-testid="automation-name-input"]', "TEST_pizza_deny")
            await page.fill('[data-testid="automation-url-input"]', "https://httpbin.org/forms/post")
            await page.fill('[data-testid="automation-task-input"]', "Fill the pizza form with demo data and submit the order")
            await page.click('[data-testid="automation-run-ext-btn"]')
            r = await wait_final(page, 50, watch_confirm=True)
            print("DENY phase:", r, "|", await status(page))
            if r == "CONFIRM":
                print("confirm text:", await page.inner_text('[data-testid="automation-confirm"]'))
                await page.screenshot(path="/tmp/extb/confirm.png", quality=40, type="jpeg")
                await page.click('[data-testid="automation-deny-btn"]')
                await asyncio.sleep(3)
                print("confirm card after deny:", await page.locator('[data-testid="automation-confirm"]').count())
                # might ask again; deny repeatedly
                for _ in range(4):
                    r2 = await wait_final(page, 30, watch_confirm=True)
                    if r2 != "CONFIRM":
                        break
                    print("asked again -> deny")
                    await page.click('[data-testid="automation-deny-btn"]')
                    await asyncio.sleep(3)
                print("DENY final:", await status(page))
                print("feed:", (await page.inner_text('[data-testid="automation-feed"]'))[-800:])
                print("ext window urls:", [p.url for p in ctx.pages])
            await page.screenshot(path="/tmp/extb/deny.png", quality=40, type="jpeg")

        if WHICH in ("all", "stop"):
            await page.click('[data-testid="automation-example-0"]')
            await page.click('[data-testid="automation-run-ext-btn"]')
            await asyncio.sleep(10)
            print("STOP before:", await status(page))
            await page.click('[data-testid="automation-stop-btn"]')
            st = await wait_final(page, 30)
            print("STOP final:", st, "stop btn:", await page.locator('[data-testid="automation-stop-btn"]').count())

        print("page errors:", errs)
        await ctx.close()

asyncio.run(main())
