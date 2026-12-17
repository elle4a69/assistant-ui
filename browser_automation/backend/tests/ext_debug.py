import asyncio
from playwright.async_api import async_playwright

EXT = "/tmp/extb/aether-pilot"
URL = "https://en.wikipedia.org/w/index.php?search=high+court+of+australia+case&fulltext=1&ns0=1"


async def main():
    async with async_playwright() as pw:
        ctx = await pw.chromium.launch_persistent_context("/tmp/extprofile3", headless=False, channel="chromium",
                                                         args=[f"--disable-extensions-except={EXT}", f"--load-extension={EXT}", "--no-sandbox"])
        await asyncio.sleep(2)
        sw = ctx.service_workers[0]
        page = await ctx.new_page()
        await page.goto(URL, wait_until="load")
        await asyncio.sleep(2)
        res = await sw.evaluate("""async (u) => {

          const tabs = await chrome.tabs.query({});
          const t = tabs.find(x => (x.url||'').includes('wikipedia'));
          await chrome.scripting.executeScript({ target: { tabId: t.id }, files: ["content.js", "cases.js"] });
          const [r] = await chrome.scripting.executeScript({ target: { tabId: t.id }, func: () => { try { const x = window.__aetherCases.resultLinks(); return {n: x.results.length, a: document.querySelectorAll('a[href]').length, t: document.title, b: document.body.innerText.slice(0,300)}; } catch (e) { return {err: e.message, stack: e.stack}; } } });
          return r;
        }""", "https://en.wikipedia.org")
        print(res)
        await ctx.close()

asyncio.run(main())
