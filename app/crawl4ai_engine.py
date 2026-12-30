"""Crawl4AI, the main engine: fetch + JavaScript + deep crawl + rule-based Markdown (+ optional Gemini extraction).
Run by run.py in the Crawl4AI environment (envs/crawl4ai), because Crawl4AI is async and lives in its own env.

    python crawl4ai_engine.py <job.json>
job.json: starts (addresses), depth, max_pages, types (file endings), out_dir, first (number of the first page),
          ua, gemini, model, stealth, headless, robots, want (file target), session (saved login, or ""), result (path)

Per page it writes, in out_dir: pNNN.html (raw HTML as the browser saw it), pNNN.md (clean Markdown, rule-based,
no LLM, cannot invent anything) and pNNN.gemini.json (only with Gemini on). Pages that turn out to be a Cloudflare
challenge or a login wall are not saved; they are handed back to run.py, which gives them to the right engine.
File links (by ending) go into the result; run.py saves the files. The Gemini key is read from ../keys.env, never printed.
"""
import asyncio, json, os, re, sys

import page_check

job = json.load(open(sys.argv[1], encoding="utf-8"))
types, out_dir, depth = tuple(job["types"]), job["out_dir"], int(job["depth"])
os.makedirs(out_dir, exist_ok=True)
gemini = bool(job.get("gemini"))
if gemini:
    try:
        key = next(l.split("=", 1)[1].strip().strip('"') for l in open(os.path.join(os.path.dirname(__file__), "..", "keys.env"), encoding="utf-8")
                   if l.startswith("GEMINI_API_KEY=") and l.split("=", 1)[1].strip())
        os.environ["GEMINI_API_KEY"] = key
    except (OSError, StopIteration):
        print("no GEMINI_API_KEY in keys.env, running without Gemini", flush=True); gemini = False

from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig  # noqa: E402
from crawl4ai.content_filter_strategy import PruningContentFilter  # noqa: E402
from crawl4ai.deep_crawling import BFSDeepCrawlStrategy, BestFirstCrawlingStrategy  # noqa: E402
from crawl4ai.deep_crawling.scorers import URLScorer  # noqa: E402
from crawl4ai.deep_crawling.filters import URLFilter  # noqa: E402


class SkipFilter(URLFilter):
    """Skip pages: about, contact, FAQ, sitemap, privacy, terms... never followed."""
    def __init__(self, skip):
        super().__init__(); self.skip = skip

    def apply(self, url):
        ok = not page_check.skip_link(url, "", self.skip)
        self._update_stats(ok)
        return ok


class PriorityScorer(URLScorer):
    """Priority links: dataset/download-type addresses first, FAQ/contact/about last."""
    def __init__(self, prio):
        super().__init__(1.0); self.prio = prio

    def _calculate_score(self, url):
        return float(page_check.link_score(url, "", self.prio))
from crawl4ai.deep_crawling.filters import FilterChain, URLPatternFilter  # noqa: E402
from crawl4ai.markdown_generation_strategy import DefaultMarkdownGenerator  # noqa: E402

LOGOUT_PATTERNS = ["*logout*", "*log-out*", "*log_out*", "*signout*", "*sign-out*", "*sign_out*", "*logoff*"]

PROMPT = ("Return JSON: title, and text = the main content of the page word for word, without menus, ads, cookie "
          "notices, navigation or the footer. Use only text that is on the page; do not add or invent anything.")


async def go():
    session = job.get("session") if job.get("session") and os.path.exists(job["session"]) else None
    bcfg = BrowserConfig(headless=job.get("headless", True), enable_stealth=job.get("stealth", True), user_agent=job.get("ua") or None,
                         storage_state=session, verbose=False, proxy_config=page_check.proxy_parts(job.get("proxy")))
    base = dict(cache_mode=CacheMode.BYPASS, check_robots_txt=job.get("robots", True), page_timeout=60000,
                wait_until="load", delay_before_return_html=2.0,             # let JavaScript sites fill in
                **(dict(js_code=f"({page_check.COOKIE_JS})({json.dumps(job['cookies'])})") if job.get("cookies", "necessary") != "off" else {}),
                **(dict(scan_full_page=True, max_scroll_steps=int(job["scroll"]), scroll_delay=0.6) if job.get("scroll") else {}),
                markdown_generator=DefaultMarkdownGenerator(content_filter=PruningContentFilter()), verbose=False)
    if gemini:
        from crawl4ai import LLMConfig
        from crawl4ai.extraction_strategy import LLMExtractionStrategy
        conf = LLMConfig(provider="gemini/" + (job.get("model") or "gemini-3.5-flash"), api_token=os.environ["GEMINI_API_KEY"])
        base["extraction_strategy"] = LLMExtractionStrategy(llm_config=conf, instruction=PROMPT,
                                                            extraction_type="block", input_format="markdown", apply_chunking=False)
    pages, files, failed, handoff, seen = [], set(), [], [], set()
    want, n = int(job.get("want") or 0), int(job.get("first") or 1)
    async with AsyncWebCrawler(config=bcfg) as crawler:
        wait = CrawlerRunConfig(**{**base, "delay_before_return_html": 20.0})   # AWS check: time to pass it and reload
        wait.extraction_strategy = None

        async def aws(url):
            """Opens the page once and waits for AWS's check to finish; the token cookie stays in this browser for every page after."""
            print(f"crawl4ai: AWS browser check on {url}, waiting for it to pass", flush=True)
            r = await crawler.arun(url, config=wait)
            ok = r.success and not page_check.is_aws_check(r.html or "")
            print(f"crawl4ai: AWS check {'passed, token saved' if ok else 'not passed'}", flush=True)
            return ok

        if job.get("aws"):                                                # the quick look saw AWS's check: pass it before crawling
            for s in dict.fromkeys(job["starts"]):
                await aws(s)

        async def results():
            if depth > 0:                                                 # pages arrive one by one (stream)
                for s in job["starts"]:
                    chain = FilterChain([URLPatternFilter(LOGOUT_PATTERNS, reverse=True)]       # never follow logout links
                                        + ([SkipFilter(job["skip"])] if job.get("skip") else []))
                    prio = job.get("priority")
                    strat = (BestFirstCrawlingStrategy(max_depth=depth, max_pages=int(job["max_pages"]), filter_chain=chain, url_scorer=PriorityScorer(prio))
                             if prio else BFSDeepCrawlStrategy(max_depth=depth, max_pages=int(job["max_pages"]), filter_chain=chain))
                    cfg = CrawlerRunConfig(**base, stream=True, deep_crawl_strategy=strat)
                    async for r in await crawler.arun(s, config=cfg):
                        yield r
            else:                                                         # depth 0: just these pages, several at once
                for r in await crawler.arun_many(job["starts"], config=CrawlerRunConfig(**base)):
                    yield r

        async for r in results():
            if not r.success:
                failed.append({"url": r.url, "error": (r.error_message or "")[:200]}); continue
            html = r.html or ""
            if page_check.is_aws_check(html) and await aws(r.url):       # AWS's check page: pass it, then read the page again
                r = await crawler.arun(r.url, config=CrawlerRunConfig(**base))
                html = r.html or ""
            if page_check.is_aws_check(html):
                failed.append({"url": r.url, "error": "AWS browser check not passed"}); continue
            md = r.markdown
            clean = (md.fit_markdown or md.raw_markdown or "") if md is not None else ""
            key, body = page_check.same_page(r.url), hash(re.sub(r"\(https?://[^)]*\)", "", clean))   # text without its links
            if key in seen or (len(clean) > 200 and body in seen):        # the same page again (site.gov and site.gov/)
                print(f"crawl4ai same page again, not saved: {r.url}", flush=True); continue
            seen.update((key, body))
            why = page_check.blocked(html, len(clean))
            if why:                                                       # a refusal page is not content: not saved
                failed.append({"url": r.url, "error": "blocked: " + why}); print(f"crawl4ai blocked {r.url}: {why}", flush=True); continue
            need = page_check.needs(html, r.url, len(clean))
            if need:                                                      # Cloudflare, a login wall or a CAPTCHA: handed on
                handoff.append({"url": r.url, "needs": need}); print(f"crawl4ai hand-off {r.url}: {need}", flush=True); continue
            tag = f"p{n:03d}"; n += 1
            open(os.path.join(out_dir, tag + ".html"), "w", encoding="utf-8").write(html)
            open(os.path.join(out_dir, tag + ".md"), "w", encoding="utf-8").write(clean)
            if gemini and r.extracted_content:
                open(os.path.join(out_dir, tag + ".gemini.json"), "w", encoding="utf-8").write(r.extracted_content)
            found = page_check.file_links(html, r.url, types)
            files |= found
            pages.append({"url": r.url, "status": r.status_code, "tag": tag, "md_chars": len(clean), "search_box": page_check.has_search(html),
                          "gemini": bool(gemini and r.extracted_content), "file_links": sorted(found)})
            print(f"crawl4ai {len(pages)} {r.url} -> {r.status_code}, {len(clean)} md chars, {len(found)} files", flush=True)
            if want and len(files) >= want:
                print(f"file target {want} reached, stopping", flush=True); break
    json.dump({"pages": pages, "files": sorted(files), "failed": failed, "handoff": handoff, "gemini": gemini},
              open(job["result"], "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"done: {len(pages)} pages, {len(files)} file links, {len(failed)} failed, {len(handoff)} handed off", flush=True)

asyncio.run(go())
