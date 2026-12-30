"""Crawl4AI's Markdown for pages another engine fetched (Playwright after a login or search, Scrapling after Cloudflare).
The HTML is already in hand, so nothing is fetched again: Crawl4AI cleans it with the same rules it uses on its own
pages (raw: input, no browser needed), so every engine's pages get the same clean Markdown. Optional Gemini too.
Run by run.py in the Crawl4AI env.

    python c4a_markdown.py <jobs.json> <gemini on|off> <model>
jobs.json: [{"html": path, "url": page url, "md": path to write, "llm": path to write (Gemini)}]
"""
import asyncio, json, os, sys

jobs_p, gemini, model = sys.argv[1], sys.argv[2] == "on", sys.argv[3] if len(sys.argv) > 3 else ""
jobs = json.load(open(jobs_p, encoding="utf-8"))
if gemini:
    try:
        key = next(l.split("=", 1)[1].strip().strip('"') for l in open(os.path.join(os.path.dirname(__file__), "..", "keys.env"), encoding="utf-8")
                   if l.startswith("GEMINI_API_KEY=") and l.split("=", 1)[1].strip())
        os.environ["GEMINI_API_KEY"] = key
    except (OSError, StopIteration):
        print("no GEMINI_API_KEY in keys.env, Markdown only", flush=True); gemini = False

from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig  # noqa: E402
from crawl4ai.content_filter_strategy import PruningContentFilter  # noqa: E402
from crawl4ai.markdown_generation_strategy import DefaultMarkdownGenerator  # noqa: E402
PROMPT = ("Return JSON: title, and text = the main content of the page word for word, without menus, ads, cookie "
          "notices, navigation or the footer. Use only text that is on the page; do not add or invent anything.")


async def go():
    extra = {}
    if gemini:
        from crawl4ai import LLMConfig
        from crawl4ai.extraction_strategy import LLMExtractionStrategy
        extra["extraction_strategy"] = LLMExtractionStrategy(
            llm_config=LLMConfig(provider="gemini/" + (model or "gemini-3.5-flash"), api_token=os.environ["GEMINI_API_KEY"]),
            instruction=PROMPT, extraction_type="block", input_format="markdown", apply_chunking=False)
    async with AsyncWebCrawler(config=BrowserConfig(headless=True, verbose=False)) as crawler:
        for j in jobs:
            html = open(j["html"], encoding="utf-8", errors="replace").read()
            cfg = CrawlerRunConfig(cache_mode=CacheMode.BYPASS, base_url=j["url"], verbose=False,
                                   markdown_generator=DefaultMarkdownGenerator(content_filter=PruningContentFilter()), **extra)
            r = await crawler.arun("raw:" + html, config=cfg)
            md = r.markdown
            clean = (md.fit_markdown or md.raw_markdown or "") if r.success and md is not None else ""
            open(j["md"], "w", encoding="utf-8").write(clean)
            if gemini and r.extracted_content and j.get("llm"):
                open(j["llm"], "w", encoding="utf-8").write(r.extracted_content)
            print(f"markdown {os.path.basename(j['md'])}: {len(clean)} chars", flush=True)

asyncio.run(go())
