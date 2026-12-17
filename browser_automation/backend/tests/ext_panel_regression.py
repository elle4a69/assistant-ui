# Side-panel regression: panel.html loads runner.js (AetherRunner) with no console errors
import asyncio
from playwright.async_api import async_playwright

EXT = "/tmp/extb/aether-pilot"


async def main():
    async with async_playwright() as pw:
        ctx = await pw.chromium.launch_persistent_context("/tmp/extprofile_p", headless=False, channel="chromium",
                                                          args=[f"--disable-extensions-except={EXT}", f"--load-extension={EXT}", "--no-sandbox"])
        await asyncio.sleep(2)
        sw = ctx.service_workers or [await ctx.wait_for_event("serviceworker", timeout=10000)]
        print("sw url", sw[0].url)
        print("sw AetherRunner:", await sw[0].evaluate("typeof AetherRunner"))
        eid = sw[0].url.split("/")[2]
        p = await ctx.new_page()
        errs = []
        p.on("pageerror", lambda e: errs.append(str(e)))
        p.on("console", lambda m: m.type == "error" and errs.append(m.text))
        await p.goto(f"chrome-extension://{eid}/panel.html")
        await asyncio.sleep(1)
        print("scripts:", await p.evaluate("[...document.scripts].map(s=>s.src.split('/').pop())"))
        print("panel AetherRunner:", await p.evaluate("typeof AetherRunner + ' ' + Object.keys(AetherRunner).join(',')"))
        print("api:", await p.input_value("#apiInput"))
        await p.fill("#task", "Extract the page title")
        await p.click("#runBtn")
        await asyncio.sleep(1)
        print("feed:", await p.inner_text("#feed"))
        print("errors:", errs)
        await ctx.close()

asyncio.run(main())
