import asyncio
import json
import os
import httpx
from playwright.async_api import async_playwright

API = open("/app/frontend/.env").read().split("REACT_APP_BACKEND_URL=")[1].split()[0]
EXT = "/app/extension"
CONTENT = open(f"{EXT}/content.js").read()


async def main():
    async with async_playwright() as pw:
        ctx = await pw.chromium.launch_persistent_context(
            "/tmp/extprofile", headless=False, channel="chromium",
            args=[f"--disable-extensions-except={EXT}", f"--load-extension={EXT}", "--no-sandbox"])
        await asyncio.sleep(2)
        sws = ctx.service_workers
        print("extension service workers:", [w.url for w in sws])
        page = await ctx.new_page()
        await page.goto("https://quotes.toscrape.com/", wait_until="domcontentloaded")
        async with httpx.AsyncClient(timeout=120) as hc:
            rid = (await hc.post(f"{API}/api/ext/runs", json={"task": "Search nothing. Extract quote text and author from this page and the next page.", "start_url": page.url})).json()["run_id"]
            obs = None
            for step in range(6):
                await page.evaluate(CONTENT)
                state = await page.evaluate("() => window.__aetherAgent.scan(15000)")
                res = (await hc.post(f"{API}/api/ext/runs/{rid}/step", json={"observation": obs, "page_state": state})).json()
                print("say:", res["say"], "| extracted:", res["extracted"], "| actions:", [a["type"] for a in res["actions"]])
                results = []
                for a in res["actions"]:
                    if a["type"] == "navigate":
                        await page.goto(a["url"])
                        results.append({"ok": True})
                        continue
                    try:
                        r = await page.evaluate("(a) => window.__aetherAgent.exec(a)", a)
                    except Exception as e:
                        r = {"ok": True, "result": f"navigated ({str(e)[:40]})"}
                    await page.wait_for_load_state("domcontentloaded")
                    print("  ", r)
                    results.append(r)
                if not res["continue"]:
                    break
                obs = results
            await hc.post(f"{API}/api/ext/runs/{rid}/log", json={"logs": [{"text": "test done"}], "status": "done"})
            d = (await hc.get(f"{API}/api/automation-runs/{rid}")).json()
            print("status", d["status"], "source", d["source"], {k: len(v["rows"]) for k, v in d["data"].items()})
        await ctx.close()

asyncio.run(main())
