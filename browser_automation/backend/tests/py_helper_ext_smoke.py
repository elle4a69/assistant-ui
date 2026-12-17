import asyncio
import sys
import threading
from playwright.async_api import async_playwright

sys.path.insert(0, "/tmp")
API = open("/app/frontend/.env").read().split("REACT_APP_BACKEND_URL=")[1].split()[0]
EXT = "/tmp/extb/aether-pilot"


def drive():
    from aether_browser import Browser
    with Browser(api=API) as b:
        print("mode:", b.mode)
        b.open("https://quotes.toscrape.com/login")
        b.fill({"Username": "alice", "Password": "secret"}, submit="Login")
        b.wait_for("Logout")
        print("logged in:", b.url)
        print("shot:", len(b.screenshot()))
        print("tabs:", len(b.tabs()))


async def main():
    async with async_playwright() as pw:
        ctx = await pw.chromium.launch_persistent_context("/tmp/extprofile_py", headless=False, channel="chromium",
                                                         args=[f"--disable-extensions-except={EXT}", f"--load-extension={EXT}", "--no-sandbox"])
        await asyncio.sleep(12)
        t = threading.Thread(target=drive)
        t.start()
        while t.is_alive():
            await asyncio.sleep(0.5)
        await ctx.close()

asyncio.run(main())
