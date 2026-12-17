import asyncio
import httpx
from playwright.async_api import async_playwright

API = open("/app/frontend/.env").read().split("REACT_APP_BACKEND_URL=")[1].split()[0]
EXT = "/tmp/extb/aether-pilot"


async def main():
    async with async_playwright() as pw:
        ctx = await pw.chromium.launch_persistent_context("/tmp/extprofile4", headless=False, channel="chromium",
                                                         args=[f"--disable-extensions-except={EXT}", f"--load-extension={EXT}", "--no-sandbox"])
        await asyncio.sleep(4)
        async with httpx.AsyncClient(timeout=120) as hc:
            print("status:", (await hc.get(f"{API}/api/tools/ext/status")).json())
            r = (await hc.post(f"{API}/api/tools/ext/open", json={"url": "https://quotes.toscrape.com"})).json()
            tab = r["tab_id"]
            print("open:", tab, r["snapshot"]["title"], len(r["snapshot"]["elements"]))
            ref = [e["ref"] for e in r["snapshot"]["elements"] if "Next" in e["label"]][0]
            a = (await hc.post(f"{API}/api/tools/ext/act", json={"tab_id": tab, "action": {"type": "click", "ref": ref}})).json()
            print("act:", a["ok"], a.get("result"), a["snapshot"]["url"])
            shot = await hc.get(f"{API}/api/tools/ext/screenshot", params={"tab_id": tab})
            print("shot:", shot.status_code, shot.headers.get("content-type"), len(shot.content))
            print("tabs:", len((await hc.get(f"{API}/api/tools/ext/tabs")).json()))
            cs = (await hc.post(f"{API}/api/tools/ext/case-search", json={"url": "https://books.toscrape.com/catalogue/category/books/poetry_23/index.html", "limit": 3})).json()
            print("case-search:", cs)
            for _ in range(30):
                await asyncio.sleep(3)
                d = (await hc.get(f"{API}/api/automation-runs/{cs['run_id']}")).json()
                if d["status"] != "running":
                    break
            j = (await hc.get(f"{API}/api/case-runs/{cs['run_id']}/json")).json()
            print("json:", d["status"], j["collected_results"], [c["heading"] for c in j["cases"]])
        await ctx.close()

asyncio.run(main())
