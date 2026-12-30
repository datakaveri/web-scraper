"""Blocker test: what stands between the pipeline and a site, and which engine gets through.

    python blockers.py https://site.one https://site.two ...

For each site: robots.txt, one plain request (status, bot-protection service from the headers), one browser visit
(Cloudflare check, CAPTCHA, login wall, cookie banner, region block, content that needs JavaScript, content that loads as
you scroll, iframes, downloads behind buttons). Prints a line per site, and the whole report as JSON on the last line.
Nothing is bypassed here: it only looks. A CAPTCHA is reported for a person to solve (Let me sign in).
"""
import json, os, re, sys, time, urllib.robotparser
from urllib.parse import urlsplit

import requests

import page_check

UA = os.environ.get("PIPELINE_UA", "ScrapingPipeline/0.1")
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"
SHIELDS = [  # (name, header or cookie text that gives it away)
    ("Cloudflare", r"cloudflare|cf-ray|__cf_bm|cf_clearance"), ("Akamai", r"akamaighost|akamai|_abck|bm_sz|ak_bmsc"),
    ("DataDome", r"datadome"), ("PerimeterX / HUMAN", r"_px[a-z0-9]*=|perimeterx|px-captcha"), ("Imperva / Incapsula", r"incap_ses|visid_incap|x-iinfo|imperva"),
    ("Sucuri", r"x-sucuri|sucuri"), ("AWS WAF", r"x-amzn-waf|aws-waf-token"), ("Kasada", r"x-kpsdk"), ("F5 / Shape", r"x-[a-z0-9]{8}-[a-z]\b|tsbmd|ts[0-9a-f]{6,}="),
]
REGION_RE = re.compile(r"not available in your (country|region)|not available in your location|geo.?block|"
                       r"this content is not available|unavailable in your (country|region)|access from your (country|region)", re.I)


def item(name, found, detail, fix=""):
    return {"name": name, "found": bool(found), "detail": detail, "fix": fix if found else ""}


def robots(url):
    base = "{0.scheme}://{0.netloc}".format(urlsplit(url))
    rp = urllib.robotparser.RobotFileParser()
    try:
        r = requests.get(base + "/robots.txt", headers={"User-Agent": UA}, timeout=15)
        rp.parse(r.text.splitlines() if r.status_code == 200 else [])
    except requests.RequestException:
        return True, None
    return rp.can_fetch(UA, url), rp.crawl_delay(UA)


def test(url, pw):
    out, t0 = [], time.time()
    ok, delay = robots(url)
    out.append(item("robots.txt", not ok, "disallows this page" if not ok else f"allowed" + (f", crawl-delay {delay}s" if delay else ""),
                    "Respected by default; 'Ignore robots.txt Disallow' in the settings if you have a reason"))

    status, plain_html, hdr = None, "", ""
    try:
        r = requests.get(url, headers={"User-Agent": UA}, timeout=20)
        status, plain_html = r.status_code, r.text
        hdr = " ".join(f"{k}: {v}" for k, v in r.headers.items()).lower()
    except requests.RequestException as e:
        out.append(item("Plain request", True, f"failed: {type(e).__name__}", "Site down, or blocks plain requests: the browser engines may still work"))
    shields = [n for n, rx in SHIELDS if re.search(rx, hdr)]
    out.append(item("Bot protection service", shields, ", ".join(shields) if shields else "none seen in the headers",
                    "Crawl4AI's stealth browser first; Scrapling for Cloudflare checks; some (DataDome, Akamai, PerimeterX) may still block"))
    out.append(item("Access denied (401/403)", status in (401, 403), f"plain request: http {status}" if status else "no answer",
                    "Often only plain requests are refused: the browser engines may still get the page"))
    ra = re.search(r"retry-after: ([^ ]+)", hdr)
    out.append(item("Rate limit (429)", status == 429, f"http 429, retry after {ra.group(1)}" if status == 429 and ra else f"http {status}",
                    "Slower: fewer links at once; the pipeline already waits and backs off on 429"))

    page_found = {}
    ctx = pw.new_context(user_agent=BROWSER_UA)                          # like the browser engines
    p = ctx.new_page()
    try:
        resp = p.goto(url, wait_until="load", timeout=45000)
        try:
            p.wait_for_load_state("networkidle", timeout=8000)
        except Exception:
            pass
        html = p.content()
        body = p.inner_text("body") if p.locator("body").count() else ""
        need = page_check.needs(html, p.url, len(body))
        page_found = {"status": resp.status if resp else None, "need": need}
        bs = page_found["status"] or 0
        out.append(item("Browser refused", bs >= 400 and need not in ("cloudflare", "captcha"), f"browser visit: http {bs}, {len(body):,} chars of text",
                        "Crawl4AI's stealth browser and 'Browser first' often get through; else Scrapling"))
        ts = page_check.has_turnstile(html)
        out.append(item("Cloudflare check page", need == "cloudflare" or ts, "challenge page shown" if need == "cloudflare" else
                        "Cloudflare Turnstile on the page" if ts else "not shown",
                        "Scrapling solves the Cloudflare check (the classifier sends it there)"))
        out.append(item("CAPTCHA", need == "captcha" or page_check.has_captcha(html),
                        "CAPTCHA blocks the page" if need == "captcha" else "a CAPTCHA widget is on the page (a form further down)" if page_check.has_captcha(html) else "none",
                        "Turn on Let me sign in: a window opens, you solve it, the session is saved"))
        out.append(item("Login wall", need == "login", "login form instead of the content" if need == "login" else "none",
                        "Add the site in Site logins, or Let me sign in"))
        region = REGION_RE.search(body[:20000])
        out.append(item("Region block", region or page_found["status"] == 451, region.group(0) if region else ("http 451" if page_found["status"] == 451 else "none"),
                        "Use the Proxy setting with an address in an allowed country"))
        clicked = page_check.cookies(p, "necessary")
        out.append(item("Cookie banner", clicked, f"clicked {clicked}" if clicked else "none found",
                        "Handled: the pipeline clicks it (setting: Cookie banners)"))
        p.wait_for_timeout(300)
        body = p.inner_text("body") if p.locator("body").count() else body
        plain_text = re.sub(r"\s+", " ", re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", plain_html, flags=re.S | re.I)).strip()
        js = len(body) > 500 and len(plain_text) < 0.3 * len(body)
        out.append(item("Needs JavaScript", js, f"plain HTML {len(plain_text):,} chars of text, browser {len(body):,}",
                        "Handled: Crawl4AI, Playwright and Scrapling all run the page's JavaScript"))
        h0, t0_ = p.evaluate("document.documentElement.scrollHeight"), len(body)
        steps = page_check.scroll(p, 5)
        t1 = len(p.inner_text("body"))
        grew = t1 > t0_ * 1.15 and t1 - t0_ > 400
        out.append(item("Loads more as you scroll", grew, f"text {t0_:,} -> {t1:,} chars after {steps} scrolls",
                        "Handled: Auto-scroll setting (raise the limit for long feeds)"))
        frames = [f.url for f in p.frames[1:] if f.url.startswith("http") and urlsplit(f.url).netloc != urlsplit(p.url).netloc]
        out.append(item("Content in iframes", frames, f"{len(frames)} from other sites" + (f": {urlsplit(frames[0]).netloc}" if frames else ""),
                        "Iframe content is not part of this page: add the iframe's address as its own link"))
        btns = p.evaluate("""() => [...document.querySelectorAll('button, a')].filter(b => /download|export|get (the )?(file|report|data)/i.test(b.innerText || '')
            && !/\\.(pdf|csv|xlsx?|docx?|zip|json|xml|pptx?)(\\?|$)/i.test(b.getAttribute('href') || '')).length""")
        out.append(item("Downloads behind buttons", btns, f"{btns} download button{'s' if btns != 1 else ''} without a file link",
                        "These files only come with a click: not fetched yet, tell me if you need them"))
    except Exception as e:
        out.append(item("Browser visit", True, f"failed: {type(e).__name__}: {str(e)[:120]}", "Site did not load in a browser: down, blocked, or very slow"))
    finally:
        ctx.close()

    found = {i["name"] for i in out if i["found"]}
    handled = {"Cookie banner", "Needs JavaScript", "Loads more as you scroll"}
    if "Browser visit" in found:
        engine, verdict = "-", "not reachable"
    elif "CAPTCHA" in found and page_found.get("need") == "captcha":
        engine, verdict = "you, then Crawl4AI", "needs a person: CAPTCHA"
    elif "Login wall" in found:
        engine, verdict = "Playwright, then Crawl4AI", "needs a login"
    elif "Cloudflare check page" in found:
        engine, verdict = "Scrapling", "Cloudflare check: Scrapling"
    elif "Browser refused" in found:
        engine, verdict = "Crawl4AI stealth / Scrapling", "refuses plain browsers"
    elif "Region block" in found:
        engine, verdict = "with a proxy", "region blocked"
    elif "robots.txt" in found:
        engine, verdict = "Crawl4AI (if allowed)", "robots.txt says no"
    else:
        engine, verdict = "Crawl4AI", "open" if not (found - handled - {"Bot protection service", "Content in iframes", "Downloads behind buttons"}) else "open, with notes"
    return {"url": url, "verdict": verdict, "engine": engine, "seconds": round(time.time() - t0, 1), "checks": out}


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright
    res = []
    with sync_playwright() as s:
        b = s.chromium.launch(headless=True)
        for u in sys.argv[1:]:
            r = test(u, b); res.append(r)
            print(f"{r['verdict']:32} {r['engine']:26} {u}", flush=True)
        b.close()
    print(json.dumps({"sites": res}, ensure_ascii=False))
