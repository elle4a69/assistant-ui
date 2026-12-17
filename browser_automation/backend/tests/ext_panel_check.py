# Loads the downloaded extension zip in headful Chromium and checks panel.html renders with prefilled server address
import asyncio, io, os, shutil, zipfile, httpx
from playwright.async_api import async_playwright

API = open("/app/frontend/.env").read().split("REACT_APP_BACKEND_URL=")[1].split()[0]


async def main():
    z = httpx.get(f"{API}/api/extension/download", params={"api": API}, timeout=30).content
    shutil.rmtree("/tmp/extdl", ignore_errors=True)
    zipfile.ZipFile(io.BytesIO(z)).extractall("/tmp/extdl")
    ext = "/tmp/extdl/aether-pilot"
    os.environ.setdefault("DISPLAY", ":99")
    async with async_playwright() as pw:
        ctx = await pw.chromium.launch_persistent_context("/tmp/extprofile2", headless=False, channel="chromium",
                                                          args=[f"--disable-extensions-except={ext}", f"--load-extension={ext}", "--no-sandbox"])
        await asyncio.sleep(2)
        sw = ctx.service_workers or [await ctx.wait_for_event("serviceworker", timeout=10000)]
        eid = sw[0].url.split("/")[2]
        print("ext id", eid)
        p = await ctx.new_page()
        errs = []
        p.on("pageerror", lambda e: errs.append(str(e)))
        await p.goto(f"chrome-extension://{eid}/panel.html")
        await asyncio.sleep(1)
        print("task box:", await p.is_visible("#task"), "run btn:", await p.is_visible("#runBtn"))
        print("api prefilled:", await p.input_value("#apiInput"))
        print("settings hidden:", "hidden" in (await p.get_attribute("#settings", "class")))
        await p.click("#settingsBtn")
        print("settings visible after toggle:", await p.is_visible("#settings"))
        await p.fill("#task", "")
        await p.click("#runBtn")
        print("status after empty run:", await p.inner_text("#status"))
        await p.set_viewport_size({"width": 400, "height": 700})
        await p.screenshot(path="/app/test_reports/ext_panel.png")
        print("errors", errs)
        await ctx.close()

asyncio.run(main())
