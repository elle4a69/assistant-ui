import asyncio
import json
import sys
from playwright.async_api import async_playwright

URL = sys.argv[1]
JS = open("/app/extension/content.js").read() + "\n" + open("/app/extension/cases.js").read()


async def main():
    async with async_playwright() as pw:
        b = await pw.chromium.launch()
        p = await b.new_page()
        await p.goto(URL, wait_until="domcontentloaded")
        for _ in range(20):
            if "bot" not in (await p.title()).lower():
                break
            await asyncio.sleep(1)
        await asyncio.sleep(1)
        print("page:", await p.title())
        await p.evaluate(JS)
        r = await p.evaluate("() => window.__aetherCases.resultLinks()")
        print("results:", len(r["results"]), "next:", r["next"])
        for x in r["results"][:4]:
            print("  ", x["href"], "|", x["text"][:70])
        if r["results"]:
            await p.goto(r["results"][0]["href"], wait_until="domcontentloaded")
            await p.evaluate(JS)
            c = await p.evaluate("() => window.__aetherCases.extractCase()")
            print("title:", c["title"], "| citation:", c["citation"], "| stats:", c["stats"])
            print("fields:", list(c["fields"].items())[:6])
            print("sections:", [s["title"][:40] for s in c["sections"]][:25])
            s1 = next((s for s in c["sections"] if s["paragraphs"]), None)
            print("sample para:", json.dumps(s1["paragraphs"][0])[:400] if s1 else None)
            print("sample link:", c["links"][:2])
        await b.close()

asyncio.run(main())
