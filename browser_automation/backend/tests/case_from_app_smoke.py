import asyncio
from playwright.async_api import async_playwright

APP = open("/app/frontend/.env").read().split("REACT_APP_BACKEND_URL=")[1].split()[0]
EXT = "/tmp/extb/aether-pilot"


async def main():
    async with async_playwright() as pw:
        ctx = await pw.chromium.launch_persistent_context(
            "/tmp/extprofile2", headless=False, channel="chromium", viewport={"width": 1400, "height": 900},
            args=[f"--disable-extensions-except={EXT}", f"--load-extension={EXT}", "--no-sandbox"])
        await asyncio.sleep(2)
        page = await ctx.new_page()
        await page.goto(f"{APP}/cases", wait_until="networkidle")
        await asyncio.sleep(1.5)
        print("ext status:", await page.inner_text('[data-testid="extension-status"]'))
        await page.fill('[data-testid="case-url-input"]', 'https://books.toscrape.com/catalogue/category/books/mystery_3/index.html'); await page.fill('[data-testid="case-count-input"]', '22')
        await page.click('[data-testid="case-run-btn"]')
        for i in range(70):
            await asyncio.sleep(3)
            try:
                st = await page.inner_text('[data-testid="automation-status"]', timeout=2000)
            except Exception:
                st = "?"
            if i % 4 == 0:
                print(i, st, "pages:", [p.url[:50] for p in ctx.pages])
            if any(x in st.lower() for x in ("done", "error", "stopped")):
                break
        print("final:", st)
        print("frame shown:", await page.locator('[data-testid="automation-live-frame"]').count())
        print("datasets:", await page.locator('[data-testid^="automation-dataset-"]').count())
        await page.screenshot(path="/tmp/extb/app.png")
        await ctx.close()

asyncio.run(main())
