"""Links (from a PDF, or website addresses) -> scrape every link -> keep raw output, files, page PDFs and clean text,
with a manifest that traces everything back to its source.

    python run.py sources.pdf                     read the links, write out/<name>/plan.json and stop (you review it)
    python run.py sources.pdf --go                run the reviewed plan
    python run.py sources.pdf --auto              no plan needed: run every link with the default settings now
    python run.py https://site.gov.in [more ...]  website addresses instead of a PDF, runs straight away
    python run.py --topic "words" [--sites gov.in] [--since 2024-01-01]
                                                  no links yet: search finds them (LangSearch, or free DuckDuckGo),
                                                  writes plan.json with title + snippet per link, you review it
    python run.py sources.pdf --ai "topic"        a local AI model (Ollama) fills the plan for this topic, you review it
    options: --go/--auto with --ask = sign in yourself where a site needs a login, --depth N, --want N, --search "words",
             --page-engine playwright/crawl4ai/scrapling, --ignore-robots-disallow (reach a Disallow path; still stops on 401/403)

Engines (the classifier picks one per link from one quick plain request, and pages are handed between them):
  Crawl4AI      normal pages: fast browser crawl (in parallel) and the clean Markdown for every page (+ Gemini if on)
  Playwright    only what needs typing: the login and the search box (with its Next pages), then hands back to Crawl4AI
  Scrapling     Cloudflare challenges (and a login behind one), files on Cloudflare sites; Crawl4AI writes its Markdown
  requests      the quick look and file downloads (streamed, size limit, checked to be the real file type)
One saved login per site (out/_sessions/<site>.json) is shared by all three engines and every later run.
Output: pages/<link>/ raw HTML + Markdown (+ Gemini), files/<link>/ saved files, manifest.csv (what is where), links.csv.
plan.json is read again before each link, so it can be changed while the run goes on.
Sites that block automated visitors (robots.txt, 401/403/429, bot walls) are reported, never worked around.
"""
from __future__ import annotations

import argparse, csv, hashlib, json, os, re, shutil, sys, threading, time, urllib.robotparser
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit, unquote

import pymupdf
import requests
try:                                   # use the Windows certificate store like a browser does (some gov.in sites send
    import truststore; truststore.inject_into_ssl()   # an incomplete certificate chain); certificates are still checked
except ImportError:
    pass
from bs4 import BeautifulSoup

HERE = os.path.dirname(os.path.abspath(__file__))
C4A_PY = os.path.join(HERE, "..", "envs", "crawl4ai", "Scripts", "python.exe") if os.name == "nt" else os.path.join(HERE, "..", "envs", "crawl4ai", "bin", "python")          # Crawl4AI engine runs in its own env
SCR_PY = os.path.join(HERE, "..", "envs", "scrapling", "Scripts", "python.exe") if os.name == "nt" else os.path.join(HERE, "..", "envs", "scrapling", "bin", "python")          # Scrapling engine runs in its own env
UA = os.environ.get("PIPELINE_UA", "ScrapingPipeline/0.1")
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"
SESSIONS = os.path.join(HERE, "..", "output", "_sessions")      # one saved login per site, shared by every engine and every run
sys.path.insert(0, HERE)
import page_check  # noqa: E402
FILE_EXT = (".pdf", ".csv", ".xlsx", ".xls", ".doc", ".docx", ".zip", ".json", ".xml", ".ppt", ".pptx", ".odt", ".ods",
            ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".mp4", ".mov", ".webm", ".mkv", ".mp3", ".wav", ".7z", ".rar", ".gz", ".txt")
_ole, _zip = [b"\xd0\xcf\x11\xe0"], [b"PK\x03\x04"]
MAGIC = {".pdf": [b"%PDF"], ".zip": _zip, ".docx": _zip, ".xlsx": _zip, ".pptx": _zip, ".odt": _zip, ".ods": _zip,       # first bytes of a real file
         ".xls": _ole + _zip, ".doc": _ole, ".ppt": _ole, ".png": [b"\x89PNG"], ".jpg": [b"\xff\xd8"], ".jpeg": [b"\xff\xd8"],
         ".gif": [b"GIF8"], ".webp": [b"RIFF"], ".mp4": [lambda h: h[4:8] == b"ftyp"], ".mov": [lambda h: h[4:8] in (b"ftyp", b"moov", b"wide", b"mdat")],
         ".webm": [b"\x1aE\xdf\xa3"], ".mkv": [b"\x1aE\xdf\xa3"], ".7z": [b"7z\xbc\xaf"], ".rar": [b"Rar!"], ".gz": [b"\x1f\x8b"],
         ".mp3": [b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"], ".wav": [b"RIFF"]}
SEARCH_BOX = ("input[type=search]", "input[name=q]", "input[name=term]", "input[name*=search i]", "input[name*=query i]",
              "input[placeholder*=search i]", "input[aria-label*=search i]")
LOGIN_BTN = re.compile(r"^\s*(log ?in|sign ?in|login\s*/\s*register|sign in\s*/\s*register|sign in\s*/\s*sign up)\s*$", re.I)
NEXT_RE = re.compile(r"^\s*(next|next page|next ›|›|»|>|older)\s*$", re.I)
MORE_RE = re.compile(r"^\s*(load more|show more|view more|see more|more results|load more results)\s*$", re.I)
BOT_WALL = ("just a moment", "attention required", "verify you are human", "checking your browser", "access denied")
DEFAULTS = {"follow": "files", "depth": "auto", "want_files": 0, "max_pages": 160, "max_result_pages": 5,
            "max_file_mb": 200, "max_minutes_per_link": 10,
            "file_types": [".pdf", ".doc", ".docx", ".ppt", ".pptx", ".odt", ".rtf", ".txt", ".csv", ".xls", ".xlsx", ".ods", ".json", ".xml"]}
now = lambda: datetime.now(timezone.utc).isoformat(timespec="seconds")


# ------------------------------------------------------------------------------------------------ links and plan
def pdf_links(path):
    out, seen = [], set()
    with pymupdf.open(path) as doc:
        for pno, page in enumerate(doc, start=1):
            for l in page.get_links():
                u = l.get("uri")
                if not u or not u.lower().startswith(("http://", "https://")):
                    continue
                u = u.split("#")[0].strip()
                if u in seen:
                    continue
                seen.add(u)
                text = page.get_textbox(l["from"]).strip() if l.get("from") else ""
                out.append({"id": f"L{len(out) + 1:03d}", "pdf_page": pno, "url": u, "link_text": " ".join(text.split())[:200]})
    return out


def url_links(urls):
    return [{"id": f"L{i:03d}", "pdf_page": "", "url": u, "link_text": "(given on the command line)"} for i, u in enumerate(urls, start=1)]


def guess_kind(url):
    return "file" if urlsplit(url).path.lower().endswith(FILE_EXT) else "page"


def make_plan(links, overrides=None):
    o = {k: v for k, v in (overrides or {}).items() if v not in (None, "")}
    return {"_help": {"enabled": "false = skip this link",
                      "search": "words to type into the site's own search box, the results (and their Next pages) are used",
                      "search_box": "optional CSS selector of the search box if it is not found by itself",
                      "follow": "files = download file links found, none = only save the pages",
                      "depth": "auto = a site home page 2, any other page 0 (5 with a file target); 0 = only this page, 1 = also pages it links to on the same site, 2 = one more level",
                      "want_files": "how many files you need, the page limit is doubled (20, 40, 80 ... max_pages) until reached",
                      "file_types": "file endings to save: documents .pdf .doc .docx, data .csv .xls .xlsx .json, images .png .jpg, video .mp4, ...",
                      "max_file_mb": "bigger files are skipped and reported", "max_minutes_per_link": "time limit for one link"},
            "defaults": dict(DEFAULTS),
            "links": [{**l, "kind": guess_kind(l["url"]), "enabled": True, "search": o.get("search", ""), "search_box": "",
                       **{k: o[k] for k in ("depth", "want_files") if k in o}} for l in links]}


def ai_plan(plan, topic, model):
    """A local AI model (Ollama) suggests per link: keep it?, search words, depth. One question per link, because
    small models answer one object reliably but not long lists. You still review the plan."""
    answers = []
    for l in plan["links"]:
        prompt = (f"Topic: {topic}\nLink: {l['url']}\nLink text: {l['link_text']}\n"
                  "Is this link useful for the topic? Answer JSON only: "
                  '{"enabled": true or false, "search": "words to type into the search box of this site, or empty if the page itself is enough", '
                  '"depth": 0 or 1 (1 = also open the pages it links to), "why": "a few words"}')
        try:
            r = requests.post("http://127.0.0.1:11434/api/chat", timeout=300, json={
                "model": model, "stream": False, "format": "json", "options": {"num_ctx": 4096, "temperature": 0},
                "messages": [{"role": "user", "content": prompt + " /no_think"}]})
            txt = r.json()["message"]["content"]; d = json.loads(txt)
        except Exception as e:
            print(f"AI answer missing for {l['id']} ({type(e).__name__}), is Ollama running with model {model}? Left as default.")
            continue
        answers.append({"id": l["id"], "answer": txt})
        l["enabled"] = bool(d.get("enabled", True)); l["search"] = str(d.get("search") or "")
        l["depth"] = 1 if d.get("depth") in (1, "1") else 0; l["ai_why"] = str(d.get("why") or "")[:120]
    plan["ai"] = {"model": model, "topic": topic, "made": now(), "answers": answers}
    return plan


# ------------------------------------------------------------------------------------------------ helpers
class Robots:
    def __init__(self, ignore_disallow=False, check=True, browser_first=False, skip_rules=()):
        self.skip_rules = set(skip_rules)                   # {(host, path)}: Disallow lines the user chose not to follow
        self.browser_first = browser_first                  # robots.txt 401/403 to a plain request is not final then
        self.cache = {}
        self.extra = {}                                     # host -> extra seconds added after a 429
        self.ignore_disallow = ignore_disallow              # only the advisory Disallow is ignored; 401/403 blocks are not
        self.check = check                                  # False = do not read robots.txt at all

    def get(self, url):
        base = "{0.scheme}://{0.netloc}".format(urlsplit(url))
        if base not in self.cache:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = requests.get(base + "/robots.txt", headers={"User-Agent": UA}, timeout=20)
                host = urlsplit(base).netloc
                lines = [l for l in r.text.splitlines() if not (l.split("#")[0].strip().lower().startswith("disallow:")
                         and (host, l.split("#")[0].split(":", 1)[1].strip()) in self.skip_rules)]
                rp.parse(lines if r.status_code == 200 else [])
                status = r.status_code
            except requests.RequestException as e:
                rp.parse([]); status = f"error {type(e).__name__}"
            self.cache[base] = (rp, status, time.monotonic() - 999)
        return self.cache[base]

    def allowed(self, url):
        if not self.check:
            return True, "robots.txt not checked (turned off)"
        rp, status, _ = self.get(url)
        if status in (401, 403) and self.browser_first:     # unreadable to plain requests: the browser engine reads it itself
            return True, f"robots.txt answered {status} to a plain request; browser-first: Crawl4AI checks it itself"
        if status in (401, 403):
            return False, f"robots.txt answered {status}: the site blocks automated visitors"
        ok = rp.can_fetch(UA, url)
        if not ok and self.ignore_disallow:                 # advisory Disallow only; 401/403 blocks above still stop
            return True, "robots.txt disallows this page, but --ignore-robots-disallow is on"
        return ok, "allowed by robots.txt" if ok else "robots.txt disallows this page"

    def wait(self, url):
        base = "{0.scheme}://{0.netloc}".format(urlsplit(url))
        rp, status, last = self.get(url)
        delay = (rp.crawl_delay(UA) or 1.0) + self.extra.get(base, 0.0)
        gap = time.monotonic() - last
        if gap < delay:
            time.sleep(delay - gap)
        self.cache[base] = (rp, status, time.monotonic())

    def slow_down(self, url):
        """After a 429: add to this site's delay and wait it out, so a retry goes slower (up to 30 s extra)."""
        base = "{0.scheme}://{0.netloc}".format(urlsplit(url))
        self.extra[base] = min((self.extra.get(base, 0.0) or 2.0) * 2, 30.0)
        time.sleep(self.extra[base])
        return self.extra[base]


def jload(p):
    try:
        return json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        return None


def safe(name, n=80):
    name = re.sub(r"[^\w.\-]+", "_", unquote(name)).strip("_")
    return name[:n] or "file"


def sha256(b):
    return hashlib.sha256(b).hexdigest()



class TooBig(Exception):
    pass


def check_file(url, body, ctype):
    """Is this really the file its name says? Returns why not, or ''."""
    ext = os.path.splitext(urlsplit(url).path)[1].lower()
    head = body[:16]
    if not body:
        return "empty file"
    if ext not in (".html", ".htm", ".xml", ".svg") and body.lstrip()[:15].lower().startswith((b"<!doctype", b"<html")):
        return f"not a real {ext[1:]} file (server sent a web page)"
    magic = MAGIC.get(ext)
    if magic and not any(head.startswith(m) if isinstance(m, bytes) else m(head) for m in magic):
        return f"not a real {ext[1:]} file (its first bytes do not match)"
    return ""


ENGINE_NAME = {"crawl4ai": "Crawl4AI", "playwright": "Playwright", "scrapling": "Scrapling", "explore": "Browser explorer"}
# move inside a browser-drawn site without reloading it (a reload loses a sign-in that lives only in the tab)
NAV_JS = r"""(u) => { const x = new URL(u); history.pushState({}, '', x.pathname + x.search + x.hash);
  window.dispatchEvent(new PopStateEvent('popstate', {state: {}})); }"""
DL_BTN = re.compile(r"^\W*(\w+ )?(download|download all|download data|download dataset|download files?|download zip|download csv|export|export data)\W*$", re.I)
# What can be clicked on a page, found without AI from the page itself:
#   1. what the page marks as clickable: <button>, role=button/menuitem/tab/link, onclick, tabindex, app routes
#      (routerlink, ng-click), toggles (data-toggle, aria-haspopup, aria-expanded), <summary>, <a> with no address
#   2. what the page styles as clickable: the hand cursor (cursor: pointer), the outermost such element only
# Links with an address (<a href>) are followed as links, not clicked. Never clicked: anything that changes data or the
# account (delete, submit, buy, like, bookmark, logout...), the skip words, Download/Next (handled on their own).
CLICKABLE = r"""(args) => {
  const [where, skipWords] = args;
  const DANGER = /\b(delete|remove|log ?out|sign ?out|unsubscribe|subscribe|submit|send|post|pay|buy|checkout|order|confirm|save|reset|deactivate|like|unlike|bookmark|follow|vote|share|report|upload|create|add|edit|request|apply|cancel|close|accept|reject|copy|print|download|export|next|previous|prev|back|login|log in|sign in|sign up|register)\b/i;
  const VIEW = /^(sort|sort by|filter|filters|clear( all)?|reset( filters)?|grid|list|table|cards?|show|view|view all|\d+ ?(per page|\/ ?page)|per page|bookmarked|liked|favou?rites|asc|desc|a-z|z-a|new to old|old to new|newest|oldest|latest|popular|expand all|collapse all|dark( mode)?|light( mode)?|theme|language|english|hindi|zoom|print|share|a\+|a-|a)\b/i;
  const SEMANTIC = 'button,[role=button],[role=menuitem],[role=tab],[role=link],[onclick],[tabindex]:not([tabindex="-1"]),[routerlink],[ng-reflect-router-link],[ng-click],[data-toggle],[data-bs-toggle],[aria-haspopup],[aria-expanded],summary,a:not([href])';
  const inMenu = e => !!e.closest('header,nav,[role=navigation],[role=menubar]');
  const norm = t => (t || '').toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
  const out = [], seen = new Set();
  for (const e of document.querySelectorAll('body *')) {
    if (e.closest('a[href]') || e.closest('footer,[role=contentinfo],[role=dialog]')) continue;
    if ((where === 'menu') !== inMenu(e)) continue;
    const r = e.getBoundingClientRect(); if (!r.width || !r.height) continue;
    const sem = e.matches(SEMANTIC);
    const ptr = !sem && getComputedStyle(e).cursor === 'pointer' && !(e.parentElement && getComputedStyle(e.parentElement).cursor === 'pointer');
    if (!sem && !ptr) continue;
    const t = (e.innerText || e.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ');
    if (t.length < 2 || t.length > 700 || /^\d+$/.test(t)) continue;
    const short = t.length < 50 ? t : '';
    if (short && DANGER.test(short)) continue;
    if (short && VIEW.test(short)) continue;
    if (short && /^(first|last|next|previous|prev)( page)?$|^page \d+$|^go to page/i.test(short)) continue;   // pagination: its own step                     // sort, filter, grid/list, per page: same page, other view
    const n = norm(short); if (n && skipWords.some(w => n === w || n.startsWith(w + ' '))) continue;
    const inner = e.querySelector('a[href]');
    if (inner && (inner.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 30) === t.slice(0, 30)) continue;   // it is a link
    const k = t.slice(0, 60); if (seen.has(k)) continue; seen.add(k); out.push(k);
  } return out; }"""
CLICK_KEY = r"""(args) => { const [where, k] = args;
  const SEMANTIC = 'button,[role=button],[role=menuitem],[role=tab],[role=link],[onclick],[tabindex]:not([tabindex="-1"]),[routerlink],[ng-reflect-router-link],[ng-click],[data-toggle],[data-bs-toggle],[aria-haspopup],[aria-expanded],summary,a:not([href])';
  const inMenu = e => !!e.closest('header,nav,[role=navigation],[role=menubar]');
  for (const e of document.querySelectorAll('body *')) {       // the same element the finder chose: clickable, same text
    if (e.closest('a[href]') || (where === 'menu') !== inMenu(e)) continue;
    const r = e.getBoundingClientRect(); if (!r.width || !r.height) continue;
    const sem = e.matches(SEMANTIC);
    const ptr = !sem && getComputedStyle(e).cursor === 'pointer' && !(e.parentElement && getComputedStyle(e.parentElement).cursor === 'pointer');
    if (!sem && !ptr) continue;
    if ((e.innerText || e.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ').slice(0, 60) === k) {
      document.querySelectorAll('[data-pw-click]').forEach(x => x.removeAttribute('data-pw-click'));
      e.setAttribute('data-pw-click', '1'); e.scrollIntoView({block: 'center'}); return true; }
  } return false; }"""
# the first words of a popup that is open now ('' if none): "Login", "Subscribe"...
POPUP_TEXT = r"""() => { for (const m of document.querySelectorAll('[role=dialog],[aria-modal=true],.modal.show,.ant-modal-wrap,.ant-drawer-open')) {
    const r = m.getBoundingClientRect(); if (r.width && r.height && getComputedStyle(m).display !== 'none')
      return (m.innerText || '').trim().split(/\r?\n/)[0].slice(0, 40) || 'a popup'; } return ''; }"""
# what the page looks like right now: visible text length, number of visible elements, open/closed states
SHAPE_JS = r"""() => { let n = 0; for (const e of document.querySelectorAll('body *')) { const r = e.getBoundingClientRect(); if (r.width && r.height) n++; }
  const open = [...document.querySelectorAll('[aria-expanded],details,[open]')].map(e => (e.getAttribute('aria-expanded') || '') + (e.open ? 'o' : '')).join('');
  const t = document.body.innerText; let h = 0; for (let i = 0; i < t.length; i++) h = (h * 31 + t.charCodeAt(i)) | 0;
  return [h, n, open].join('|'); }"""
VISIBLE_LINKS = r"""() => [...document.querySelectorAll('a[href]')].filter(a => { const r = a.getBoundingClientRect(); return r.width && r.height; })
  .map(a => ({href: a.href, text: (a.innerText || '').trim().replace(/\s+/g, ' ').slice(0, 60)}))"""

def click_key(page, where, k):
    """Find the element (CLICK_KEY marks it) and click it like a person: a real mouse click. If something covers it
    or it does not take a mouse click, a plain click() on the element instead."""
    if not page.evaluate(CLICK_KEY, [where, k]):
        return False
    loc = page.locator("[data-pw-click]").first
    try:
        loc.click(timeout=3000)
    except Exception:
        try:
            loc.evaluate("e => e.click()")
        except Exception:
            return False
    return True



class Run:
    def __init__(self, out, ask, ai_model="", engine="auto", gemini=False, ignore_disallow=False,
                 stealth=True, headless=True, check_robots=True, ua_mode="pipeline", browser_first=False, scroll=10, proxy="",
                 cookies="necessary", priority=False, skip=None, explorer="auto"):
        self.out, self.ask, self.ai_model = out, ask, ai_model
        self.engine, self.gemini, self.stealth = engine, gemini, stealth
        self.headless = headless
        self.show = set()                                          # engines that show a browser window (per engine)
        self.pwo = {"wait": "domcontentloaded", "pdf": False, "actions": True, "block_media": False}
        self.sc = {"cloudflare": True, "idle": True}
        self.ua = BROWSER_UA if ua_mode == "browser" else UA        # what every request of this run sends
        self.browser_first = browser_first                 # skip the quick look, open pages with the stealth browser first
        self.scroll = int(scroll)                                   # auto-scroll: at most this many scrolls per page, 0 = off
        self.cookie_mode = cookies                                  # cookie banners: necessary (else accept), reject, accept, off
        self.priority = page_check.words(page_check.PRIORITY_WORDS) if priority else []   # dataset/download-type links first
        self.skip = skip or []                                      # pages never opened: about, contact, FAQ, privacy, terms...
        self.explorer = explorer                                    # Browser explorer: auto (sites drawn in the browser), always, off
        self.human = threading.Lock()                               # one window for a person at a time (login or CAPTCHA)
        self.queue_n = 0                                            # links waiting for that window
        self.proxy = proxy                                          # every request, page and browser of this run goes through it
        self.captcha_window = False                                 # CAPTCHA pages: a window for a person (on) or skipped (off)
        self.aws_hosts = set()                                      # sites behind AWS's browser check (seen by the quick look)
        if proxy:
            os.environ["HTTPS_PROXY"] = os.environ["HTTP_PROXY"] = proxy   # requests (quick look, robots.txt, files) use these
        self.robots = Robots(ignore_disallow, check_robots, browser_first)
        self.manifest = open(os.path.join(out, "manifest.csv"), "a", newline="", encoding="utf-8")
        self.mw = csv.writer(self.manifest)
        if self.manifest.tell() == 0:
            self.mw.writerow(["link_id", "pdf_page", "source_url", "found_on", "saved_file", "kind", "tool", "fetched_at", "sha256", "status"])
        self.report, self.links = [], []
        self.tl = threading.local()                                 # per worker thread: its Playwright browser and current link
        self.wlock = threading.Lock()                               # manifest writes from several links at once
        self.work = os.path.join(out, ".work"); os.makedirs(self.work, exist_ok=True)
        os.makedirs(SESSIONS, exist_ok=True)
        self.seen_files, self.next_tag = {}, {}
        self.creds = bool(os.environ.get("LOGIN_USER") and os.environ.get("LOGIN_PASS")) and not ask   # one login for every site

    pw = property(lambda self: getattr(self.tl, "pw", None), lambda self, v: setattr(self.tl, "pw", v))
    browser = property(lambda self: getattr(self.tl, "browser", None), lambda self, v: setattr(self.tl, "browser", v))

    def log(self, *a):
        tag = getattr(self.tl, "link", "")                          # links at the same time: each line says which link
        msg = " ".join(str(x) for x in a)
        if tag and not msg.startswith(tag + " "):
            msg = f"{tag}: {msg.lstrip()}"
        print(f"[{datetime.now():%H:%M:%S}]", msg, flush=True)

    def record(self, link, url, found_on, path, kind, tool, data=b"", status="ok"):
        with self.wlock:
            self._record(link, url, found_on, path, kind, tool, data, status)

    def _record(self, link, url, found_on, path, kind, tool, data, status):
        self.mw.writerow([link["id"], link["pdf_page"], url, found_on, os.path.relpath(path, self.out) if path else "", kind, tool,
                          now(), sha256(data) if data else "", status])
        self.manifest.flush()

    def dir(self, what, link):
        p = os.path.join(self.out, what, link["id"]); os.makedirs(p, exist_ok=True)
        return p

    # ---------------------------------------------------------------------------------------- sessions (logins)
    @staticmethod
    def session_file(url):
        return os.path.join(SESSIONS, safe(urlsplit(url).netloc) + ".json")

    def cookies_for(self, url):
        """Cookies of a saved login (any engine saved it), for the plain downloader and the quick look."""
        st = jload(self.session_file(url)) or {}
        host = urlsplit(url).netloc
        return {c["name"]: c["value"] for c in st.get("cookies", []) if host.endswith(c.get("domain", "").lstrip("."))}

    def is_app(self, url):
        """A site drawn in the browser (Angular, React, Vue on static hosting): a made-up address answers with the same
        page as the start page, and its links are often buttons. iudx.io is one."""
        try:
            h = {"User-Agent": self.ua}
            a = requests.get(url, headers=h, timeout=15).text
            b = requests.get(url.rstrip("/") + f"/zz-no-such-page-{int(time.time())}", headers=h, timeout=15).text
            same = abs(len(a) - len(b)) <= 0.03 * max(len(a), 1)
            return same and bool(re.search(r"<app-root|id=[\"'](root|app|__next|__nuxt)[\"']|ng-version|data-reactroot", a))
        except Exception:
            return False

    def ensure_signed_in(self, page, url):
        """Some sites keep the sign-in only in the open tab (iudx.io): every new tab starts signed out, even with the saved
        session. Pressing Login again then signs in at once (single sign-on, no password); a password form instead is
        filled with the saved login. Returns True when it pressed Login."""
        if self.ask or not (os.path.exists(self.session_file(url)) or self.creds_for(url)):
            return False
        btn = page.locator("a, button, [role=button]").filter(has_text=LOGIN_BTN)
        vis = [btn.nth(i) for i in range(min(btn.count(), 10)) if btn.nth(i).is_visible()]
        if not vis:
            return False
        host = urlsplit(url).netloc
        try:
            vis[0].click(timeout=5000); page.wait_for_timeout(3000)
            if page.locator("input[type=password]").count() and self.creds_for(url):
                self.auto_login(page, url)
            page.wait_for_url(lambda u: urlsplit(u).netloc == host, timeout=20000)
            try:
                page.wait_for_load_state("networkidle", timeout=5000)
            except Exception:
                pass
            page.wait_for_timeout(1500)
            still = page.locator("a, button, [role=button]").filter(has_text=LOGIN_BTN)
            ok = not any(still.nth(i).is_visible() for i in range(min(still.count(), 10)))
            self.log("  signed in again in this browser (single sign-on, no password needed)" if ok else "  pressed Login, still signed out")
            return ok
        except Exception as e:
            self.log(f"  could not sign in again in this browser ({type(e).__name__})"); return False

    def explore(self, link, starts, depth, d, t_end, want):
        """Browser explorer, for sites drawn in the browser. In one signed-in browser: opens each page, saves it, follows
        its links, clicks the cards that are not links (a dataset list) to learn where they lead, turns the listing pages,
        and presses Download / Export buttons (a zip: the files inside that match the file types are kept). Same site only,
        robots.txt and the skip list apply."""
        res = {"pages": [], "files": [], "failed": [], "handoff": [], "next": [], "saved": 0}
        types, host = tuple(d["file_types"]), urlsplit(starts[0]).netloc
        max_pages, rpages = int(d["max_pages"]), int(d["max_result_pages"])
        queue, seen, files, clicked_dl = [(u, 0) for u in starts], set(u.rstrip("/") for u in starts), set(), set()
        self.log(f"  Browser explorer: site drawn in the browser, clicking through it (depth {depth}, up to {max_pages} pages)")
        ctx = self.context(starts[0]); page = ctx.new_page()

        def add(u, lv):
            u = u.split("#")[0]
            if (u.startswith("http") and urlsplit(u).netloc == host and u.rstrip("/") not in seen and lv <= depth
                    and not urlsplit(u).path.lower().endswith(FILE_EXT) and not page_check.is_logout(u)
                    and not page_check.skip_link(u, "", self.skip)):
                seen.add(u.rstrip("/")); queue.append((u, lv))

        def settle():
            try:
                page.wait_for_load_state("networkidle", timeout=5000)
            except Exception:
                pass
            last, same = -1, 0                                        # moving inside the app has no page load to wait for:
            for _ in range(25):                                       # wait until the drawn text stops changing (max 7.5 s)
                page.wait_for_timeout(300)
                n = page.evaluate("() => (document.body.innerText || '').length")
                same = same + 1 if n == last else 0
                last = n
                if same >= 4 and n > 200:
                    break
            if page_check.close_popups(page):                         # a welcome tip or notice over the page
                popups[0] += 1

        inside, menus_done, buttons, popups = [False], [False], [], [0]                          # the app is open and signed in: move inside it

        def menus(here, lv):
            """Every menu in the header, one at a time: open it, take the links it shows, click its items that are not
            links to learn where they lead, close it. Skip words and data-changing buttons are left alone."""
            toggles = page.evaluate(CLICKABLE, ["menu", self.skip])[:20]
            n0 = len(queue)
            t_menu = time.monotonic() + 150                           # menus: at most 2.5 minutes, and within the run's limit
            for t in toggles:
                if time.monotonic() > min(t_end, t_menu):
                    break
                try:
                    if page.url != here:
                        goto(here)
                    before_items = set(page.evaluate(CLICKABLE, ["page", self.skip]))   # what was there before the menu opened
                    if not click_key(page, "menu", t):
                        continue
                    page.wait_for_timeout(700)
                    if page.url != here:                              # the toggle was itself a page
                        buttons.append({"page": here, "button": t, "result": "new page", "to": page.url, "where": "menu"})
                        add(page.url, lv + 1); continue
                    buttons.append({"page": here, "button": t, "result": "opened a menu", "where": "menu"})
                    for a in page.evaluate(VISIBLE_LINKS):
                        if not page_check.skip_link(a["href"], a["text"], self.skip):
                            add(a["href"], lv + 1)
                    items = [k for k in page.evaluate(CLICKABLE, ["page", self.skip]) if len(k) < 50 and k not in before_items][:15]   # only what the menu showed
                    for k in items:                                   # menu items that are buttons
                        if time.monotonic() > min(t_end, t_menu):
                            break
                        try:
                            if page.url != here:
                                goto(here)
                            click_key(page, "menu", t); page.wait_for_timeout(500)
                            if click_key(page, "page", k):
                                page.wait_for_timeout(1500)
                                if page.url != here:
                                    buttons.append({"page": here, "button": f"{t} > {k}", "result": "new page", "to": page.url, "where": "menu"})
                                    add(page.url, lv + 1)
                        except Exception:
                            continue
                    page.keyboard.press("Escape")
                except Exception:
                    continue
            if toggles:
                self.log(f"    opened {len(toggles)} menus one by one: {len(queue) - n0} new pages")

        def goto(u, rp=0):
            if inside[0] and urlsplit(page.url).netloc == host:
                self.robots.wait(u); page.evaluate(NAV_JS, u); settle()
            else:
                self.open_page(page, u); settle()
                if self.ensure_signed_in(page, u) and page.url.rstrip("/") != u.rstrip("/"):
                    page.evaluate(NAV_JS, u); settle()             # single sign-on lands on the home page: go back to u
                inside[0] = True
            for _ in range(rp):                                       # back to the same listing page
                if not next_page():
                    break
                settle()

        def back(here, rp=0):
            """Back to the list after a card: the browser's Back (instant in apps, keeps the listing page), else load it."""
            try:
                page.go_back(wait_until="commit", timeout=5000)
                for _ in range(15):
                    if page.url == here:
                        break
                    page.wait_for_timeout(200)
            except Exception:
                pass
            if page.url != here:
                goto(here, rp)
            else:
                settle()

        def next_page():
            try:                                                      # a Next that cannot be clicked: no next page
                return self.next_results(page)
            except Exception:
                return False

        def downloads():
            loc = page.get_by_role("button", name=DL_BTN).or_(page.get_by_role("link", name=DL_BTN))
            for i in range(min(loc.count(), 4)):
                b = loc.nth(i)
                if not b.is_visible() or (page.url, i) in clicked_dl:
                    continue
                clicked_dl.add((page.url, i))
                href = b.get_attribute("href") or ""
                if href and not href.startswith(("javascript", "#")) and b.get_attribute("download") is None                         and not urlsplit(urljoin(page.url, href)).path.lower().endswith(FILE_EXT + tuple(types) + (".zip",)):
                    continue                                          # a link to a page called "Download": followed as a link
                try:
                    with page.expect_download(timeout=12000) as dl:
                        b.click(timeout=5000)
                    buttons.append({"page": page.url, "button": (b.inner_text() or "Download").strip()[:60], "result": "download", "file": dl.value.suggested_filename})
                    self.keep_download(link, dl.value, page.url, types, res)
                except Exception:
                    buttons.append({"page": page.url, "button": "Download", "result": "download: no file came"})
                    self.log(f"  Download button on {urlsplit(page.url).path}: no file came (the site has none for it, or it needs a form)")

        try:
            while queue and len(res["pages"]) < max_pages and time.monotonic() < t_end:
                if self.priority:                                     # dataset/download-type pages first
                    queue.sort(key=lambda x: (-page_check.link_score(x[0], "", self.priority), x[1]))   # best score first, then shallower
                u, lv = queue.pop(0)
                ok, why = self.robots.allowed(u)
                if not ok:
                    res["failed"].append({"url": u, "error": "robots.txt: " + why}); continue
                try:
                    goto(u)
                except Exception as e:
                    res["failed"].append({"url": u, "error": f"{type(e).__name__}: {str(e)[:120]}"}); continue
                html_, chars = page.content(), len(page.inner_text("body") or "")
                why = page_check.blocked(html_, chars)
                if why:                                               # a refusal page is not content: not saved
                    res["failed"].append({"url": page.url, "error": "blocked: " + why}); continue
                need = page_check.needs(html_, page.url, chars)
                if need in ("login", "captcha", "cloudflare"):
                    res["handoff"].append({"url": page.url, "needs": need}); continue
                here = page.url
                if not menus_done[0]:                                 # the site's menus: open each one, take what it shows
                    menus_done[0] = True
                    menus(here, lv)
                try:                                                  # one page failing never stops the explorer
                    for rp in range(rpages):                              # a listing and its next pages
                        f, links_ = self.save_pw_page(link, page, types, res["pages"]); files |= f
                        self.log(f"  explorer {len(res['pages'])} {urlsplit(page.url).path}{' (page ' + str(rp + 1) + ')' if rp else ''}: {len(f)} file links")
                        for x in links_:
                            add(x, lv + 1)
                        downloads()
                        keys = []
                        if lv < depth:
                            keys = sorted(page.evaluate(CLICKABLE, ["page", self.skip]), key=len, reverse=True)[:40]   # cards (long text) first
                            new, tried, t_page = 0, 0, time.monotonic() + 120       # at most 2 minutes of clicking per page
                            for k in keys:
                                if time.monotonic() > min(t_end, t_page):
                                    break                                 # out of time for this page
                                tried += 1
                                try:
                                    if page.url != here:
                                        back(here, rp)
                                    for _ in range(15):                   # the list is drawn again after coming back (max 3 s)
                                        if k in page.evaluate(CLICKABLE, ["page", self.skip]):
                                            break
                                        page.wait_for_timeout(200)
                                    before = page.evaluate(SHAPE_JS)
                                    if not click_key(page, "page", k):
                                        buttons.append({"page": here, "button": k, "result": "could not click (not found again)"}); continue
                                    for _ in range(15):                   # wait for the app to move to the card's page (max 3 s)
                                        page.wait_for_timeout(200)
                                        if page.url != here:
                                            break
                                    settle()
                                    if page.url != here:
                                        n0 = len(queue)
                                        if urlsplit(page.url).netloc == host:
                                            add(page.url, lv + 1); new += len(queue) > n0
                                        buttons.append({"page": here, "button": k, "result": "new page", "to": page.url})
                                    else:
                                        pop = page.evaluate(POPUP_TEXT)                     # a popup opened (Login, a form, a notice)?
                                        changed = page.evaluate(SHAPE_JS) != before
                                        buttons.append({"page": here, "button": k, "result": f"opened a popup: {pop}" if pop else
                                                        "opened something on this page" if changed else "nothing visible"})
                                        if pop:
                                            page_check.close_popups(page)
                                except Exception as e:
                                    buttons.append({"page": here, "button": k, "result": f"error ({type(e).__name__})"}); continue
                            if keys:
                                self.log(f"    found {len(keys)} buttons and cards, clicked {tried}: {new} led to new pages"
                                         + ("" if tried == len(keys) else " (stopped: 2-minute limit per page, or the run's time limit)"))
                            if page.url != here:
                                goto(here, rp)
                        listing = lv < depth and bool(keys)
                        if not listing or rp == rpages - 1 or len(res["pages"]) >= max_pages or not next_page():
                            break
                        settle()
                except Exception as e:
                    self.log(f"  explorer: {urlsplit(here).path} failed ({type(e).__name__}), going on with the next page")
        except Exception as e:
            self.log("  explorer ERROR", type(e).__name__, str(e)[:150])
        finally:
            ctx.close()
        res["files"] = sorted(files)
        if popups[0]:
            self.log(f"  closed {popups[0]} popup{'s' if popups[0] > 1 else ''} over the page (welcome tip, notice) before clicking")
        if buttons:                                                   # every button clicked and what it did
            json.dump(buttons, open(os.path.join(self.dir("pages", link), "buttons_found.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            count = {}
            for b in buttons:
                count[b["result"].split(":")[0]] = count.get(b["result"].split(":")[0], 0) + 1
            self.log(f"  buttons clicked: {len(buttons)} (" + ", ".join(f"{v} {k}" for k, v in count.items()) + ") -> buttons_found.json")
            for b in buttons[:40]:
                to = urlsplit(b["to"]).path if b.get("to") else b.get("file", "")
                self.log(f"    [{b['result'][:28]:28}] {b['button'][:40]:40} {to}")
        self.markdown(link, res["pages"])
        self.record_pages(link, res, "explorer", starts[0])
        return res

    def keep_download(self, link, dl, found_on, types, res):
        """A file a Download button gave. A zip whose type is not wanted: the wanted files inside it are kept."""
        import mimetypes, zipfile, io
        name = dl.suggested_filename or "download"
        body = open(dl.path(), "rb").read()
        url = dl.url if dl.url.startswith("http") else found_on + "#" + name
        ext = os.path.splitext(name)[1].lower()
        if ext == ".zip" and ".zip" not in types:
            try:
                z = zipfile.ZipFile(io.BytesIO(body))
            except zipfile.BadZipFile:
                self.log(f"  download {name}: not a real zip"); return
            inside = [m for m in z.namelist() if m.lower().endswith(types) and not m.endswith("/")]
            self.log(f"  download {name} ({len(body) // 1024} KB, zip): {len(inside)} of {len(z.namelist())} files inside match the file types")
            for m in inside:
                b = z.read(m)
                if self.keep_file(link, urljoin(url.split("?")[0] + "/", m.replace(" ", "%20")), found_on, b, mimetypes.guess_type(m)[0] or "", "explorer (download button, from zip)"):
                    res["saved"] += 1
            return
        if not name.lower().endswith(types):
            self.log(f"  download {name}: {ext or 'no ending'} is not in the file types, not kept"); return
        u = url.split("?")[0]
        if not u.lower().endswith(ext):
            u = found_on.rstrip("/") + "/" + name.replace(" ", "%20")
        if self.keep_file(link, u, found_on, body, mimetypes.guess_type(name)[0] or "", "explorer (download button)"):
            res["saved"] += 1

    def login_first(self, url):
        """A saved login for this site and no saved session yet: click the page's Login / Sign in button and sign in
        before crawling, so the pages behind the login are crawled too (iudx.io shows more once signed in)."""
        if self.ask or not self.creds_for(url):
            return False
        host, ctx = urlsplit(url).netloc, self.context(url)            # loads the saved session, if there is one
        had = os.path.exists(self.session_file(url))
        try:
            page = ctx.new_page(); self.open_page(page, url); page.wait_for_timeout(2500)
            page_check.cookies(page, self.cookie_mode)
            if not page.locator("input[type=password]").count():
                btn = page.locator("a, button, [role=button]").filter(has_text=LOGIN_BTN)
                vis = [btn.nth(i) for i in range(min(btn.count(), 10)) if btn.nth(i).is_visible()]
                if not vis:
                    if not had:
                        self.log("  sign in first: saved login found, but no Login / Sign in button on the page")
                    return False                                    # no Login button: still signed in (or none to press)
                if had:
                    self.log("  sign in first: the saved session has expired (Login button showing), signing in again")
                self.log("  sign in first: saved login for this site, clicking Login")
                vis[0].click(timeout=5000)
                page.wait_for_selector("input[type=password]", timeout=20000)
            got = self.auto_login(page, url)
            if got[0] != "ok":
                self.log(f"  sign in first: did not work ({got[1]}), crawling without it"); return False
            try:                                                    # single sign-on: wait to come back to the site
                page.wait_for_url(lambda u: urlsplit(u).netloc == host, timeout=20000); page.wait_for_timeout(2500)
            except Exception:
                pass
            ctx.storage_state(path=self.session_file(url))
            return True
        except Exception as e:
            self.log(f"  sign in first: did not work ({type(e).__name__}), crawling without it"); return False
        finally:
            ctx.close()

    def first_look(self, url, link, limit=12):
        """Open the start page, expand its menus and list every link on it (links_found.json + the log): priority ones
        marked, skipped ones marked. With Priority links on, menu items that are buttons, not links (iudx.io Assets >
        Datasets), are clicked once to learn their address. Returns the priority addresses, best first."""
        host, base, found = urlsplit(url).netloc, url.rstrip("/"), {}
        OPEN_JS = """() => { for (const b of document.querySelectorAll('[aria-haspopup],[aria-expanded="false"],nav button,header button'))
                             { try { b.dispatchEvent(new MouseEvent('mouseover', {bubbles: true})); b.click(); } catch (e) {} } }"""
        ITEMS_JS = """() => [...document.querySelectorAll('a[href],button,[role=menuitem],[role=button],[role=link],[routerlink],li')]
            .filter(e => (e.offsetParent !== null || (e.href && e.closest('header,nav,[role=navigation],[role=menu]'))) && (e.innerText || e.textContent || '').trim() && (e.innerText || e.textContent || '').trim().length < 40)
            .map(e => ({text: (e.innerText || e.textContent).trim().replace(/\\s+/g, ' '), href: e.href || ''}))"""
        ctx = None
        try:
            ctx = self.context(url); page = ctx.new_page()

            sso = [False]

            def load(first=False):
                if first:
                    page.goto(url, wait_until="domcontentloaded", timeout=30000)
                    if page_check.pass_aws(page):
                        self.log("  first look: AWS browser check passed")
                    try:
                        page.wait_for_load_state("networkidle", timeout=10000)
                    except Exception:
                        pass
                    page.wait_for_timeout(1500)
                    page_check.cookies(page, self.cookie_mode)
                    sso[0] = self.ensure_signed_in(page, url)
                    if sso[0] and page.url.rstrip("/") != base:
                        page.evaluate(NAV_JS, url); page.wait_for_timeout(1500)
                elif sso[0]:                                       # signed in only in this tab: do not reload
                    page.evaluate(NAV_JS, url); page.wait_for_timeout(1500)
                else:
                    page.goto(url, wait_until="domcontentloaded", timeout=30000); page.wait_for_timeout(2000)
                try:
                    before[:] = page.evaluate(ITEMS_JS)            # the links before menus are opened (a menu click may leave)
                    page.evaluate(OPEN_JS); page.wait_for_timeout(600)
                except Exception:
                    pass

            def read_items():
                try:
                    return before + page.evaluate(ITEMS_JS)
                except Exception:                                  # a menu click or a late reload left the page
                    return list(before)
            before = []
            load(True)
            items = read_items()
            for it in items:                                       # links, also those that only exist while a menu is open
                h = (it["href"] or "").split("#")[0]
                if h.startswith("http") and urlsplit(h).netloc == host and h.rstrip("/") != base:
                    found.setdefault(h, (it["text"], "link"))
            if self.priority:                                      # buttons: click once, note where they go
                texts = list(dict.fromkeys(it["text"] for it in items if not it["href"]
                                           and page_check.link_score("x:/", it["text"], self.priority) > 0
                                           and not page_check.skip_link("x:/", it["text"], self.skip)))
                for t in texts[:limit]:
                    try:
                        if page.url.rstrip("/") != base:
                            load()
                        else:
                            page.evaluate(OPEN_JS); page.wait_for_timeout(300)
                        page.get_by_text(t, exact=True).first.click(timeout=3000); page.wait_for_timeout(1500)
                        h = page.url.split("#")[0]
                        if urlsplit(h).netloc == host and h.rstrip("/") != base:
                            found.setdefault(h, (t, "menu button"))
                    except Exception:
                        continue
        except Exception as e:
            self.log(f"  first look: could not read the start page ({type(e).__name__}: {str(e)[:120]})")
        finally:
            if ctx:
                ctx.close()
        rows = [{"url": h, "text": t[:60], "how": how, "skipped": page_check.skip_link(h, t, self.skip),
                 "priority": page_check.link_score(h, t, self.priority) if self.priority else 0} for h, (t, how) in found.items()]
        rows.sort(key=lambda r: (bool(r["skipped"]), -r["priority"]))
        json.dump(rows, open(os.path.join(self.dir("pages", link), "links_found.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        n_p, n_s = sum(1 for r in rows if r["priority"] > 0 and not r["skipped"]), sum(1 for r in rows if r["skipped"])
        self.log(f"  links on the start page: {len(rows)} ({n_p} priority, {n_s} skipped)  [* priority, - skipped]")
        for r in rows[:40]:
            mark = "-" if r["skipped"] else "*" if r["priority"] > 0 else " "
            note = f"skipped: {r['skipped']}" if r["skipped"] else r["how"] if r["how"] != "link" else ""
            self.log(f"    {mark} {urlsplit(r['url']).path or '/':40} {r['text'][:30]:30} {note}")
        if len(rows) > 40:
            self.log(f"    ... {len(rows) - 40} more in links_found.json")
        return [r["url"] for r in rows if r["priority"] > 0 and not r["skipped"]]

    def context(self, url):
        if not self.pw:
            from playwright.sync_api import sync_playwright
            self.pw = sync_playwright().start()
            self.browser = self.pw.chromium.launch(headless="playwright" not in self.show, proxy=page_check.proxy_parts(self.proxy))
        st = self.session_file(url)
        ctx = self.browser.new_context(user_agent=self.ua, accept_downloads=True, storage_state=st if os.path.exists(st) else None)
        if self.pwo["block_media"]:                                 # faster: skip images, fonts and video
            ctx.route("**/*", lambda r: r.abort() if r.request.resource_type in ("image", "font", "media") else r.continue_())
        return ctx

    def creds_for(self, url):
        """The login for this site: its own saved one (Site logins, encrypted) first, else the one from the run settings."""
        if self.ask:
            return None
        try:
            import vault
            got = vault.get(url)
        except Exception:
            got = None
        if got:
            return got
        return (os.environ["LOGIN_USER"], os.environ["LOGIN_PASS"]) if self.creds else None

    def auto_login(self, page, url):
        """Username and password from the Playwright settings (passed in the environment, never logged): fill, submit, keep the session."""
        user, pw_ = self.creds_for(url)
        self.log("  login form: Playwright signs in with the saved login for this site")
        try:
            pw_box = page.locator("input[type=password]").first
            page.locator("input[type=email], input[type=text], input:not([type])").first.fill(user)
            pw_box.fill(pw_); pw_box.press("Enter")
            page.wait_for_load_state("load", timeout=20000); page.wait_for_timeout(1500)
        except Exception as e:
            return "login failed", f"could not fill the login form ({type(e).__name__})", ""
        if page.locator("input[type=password]").count():
            return "login failed", "still on the login form after signing in: wrong username or password?", ""
        page.context.storage_state(path=self.session_file(url))
        self.log(f"  signed in, session saved, landed on {page.url}")
        return "ok", "signed in with the saved login", page.url

    def window_login(self, url, what="login"):
        """A person's turn: the window for a login or a CAPTCHA. Links running at the same time wait in a queue, one window at
        a time, so nobody gets three windows at once. The CAPTCHA is solved by the person, never by the pipeline."""
        with self.wlock:
            self.queue_n += 1; ahead = self.queue_n - 1
        if ahead:
            self.log(f"  >>> {what} on {urlsplit(url).netloc}: waiting in the queue, {ahead} window{'s' if ahead > 1 else ''} before this one")
        with self.human:
            try:
                return self._window(url, what)
            except Exception as e:                                  # the window failing never fails the pages already saved
                self.log(f"  {what} window on {url} failed: {type(e).__name__}")
                return "login failed" if what == "login" else "captcha", f"the {what} window could not open the page ({type(e).__name__})", ""
            finally:
                with self.wlock:
                    self.queue_n -= 1

    def _window(self, url, what):
        """Opens a visible window, you sign in or solve the CAPTCHA yourself (and click a Cloudflare check if one shows), the session is saved."""
        if not self.pw:
            self.context(url).close()
        b = self.pw.chromium.launch(headless=False)
        sf = self.session_file(url)                                 # start from this site's saved session: a second login or
        ctx = b.new_context(storage_state=sf if os.path.isfile(sf) else None)   # CAPTCHA on the site keeps the first one
        p = ctx.new_page(); p.goto(url)
        self.log(f"  >>> {'solve the CAPTCHA' if what == 'captcha' else 'sign in'} on {urlsplit(url).netloc} in the window that opened;"
                 " it closes by itself when you are done and the run goes on")
        page_check.cookies(p, self.cookie_mode)
        t_end, on_form, landing, clear = time.monotonic() + 300, True, url, 0   # 5 minutes at most, an unattended run does not hang
        while time.monotonic() < t_end:
            if p.is_closed() or not b.is_connected():               # you closed the window
                break
            try:
                html_ = p.content()
                on_form = p.locator("input[type=password]").count() > 0 or page_check.is_challenge(html_) or \
                    (what == "captcha" and page_check.needs(html_, p.url, len(p.inner_text("body"))) == "captcha")
            except Exception:                                       # the page is loading (you pressed Sign in / Verify): look again
                try:
                    p.wait_for_timeout(700)
                except Exception:
                    break
                continue
            clear = 0 if on_form else clear + 1
            if clear >= 2:                                          # done, and still done a moment later: save, close, carry on
                ctx.storage_state(path=self.session_file(url)); landing = p.url; break
            try:
                p.wait_for_timeout(1000)
            except Exception:
                break
        try:
            b.close()
        except Exception:
            pass
        if clear < 2:
            on_form = True
            self.log(f"  {what} skipped: the window was closed (or 5 minutes passed) before it was done")
            return f"{what} skipped", f"the {what} window was closed before it was done", ""
        self.log("  CAPTCHA solved by you, session saved" if what == "captcha" else "  signed in by you, session saved")
        return "ok", "you solved the CAPTCHA in the window" if what == "captcha" else "you signed in in the window", landing

    def get_session(self, url):
        """A login wall: sign in once per site. Returns (result, why, page to continue from)."""
        if self.ask:                                                # Let me sign in: always you
            return self.window_login(url)
        ctx = self.context(url); page = ctx.new_page()
        try:
            self.open_page(page, url)
            if page_check.is_challenge(page.content()):
                return "cloudflare", "Cloudflare check in front of the login form", ""
            if not page.locator("input[type=password]").count():
                return "ok", "already signed in (saved session)", page.url
            got = self.auto_login(page, url) if self.creds_for(url) else None
        except Exception as e:
            got = ("login failed", f"{type(e).__name__}: {str(e)[:120]}", "")
        finally:
            ctx.close()
        if got and got[0] == "ok":
            return got
        self.log("  no saved login for this site" if not got else f"  the saved login did not work ({got[1]})"
                 + ": a window opens for you to sign in")
        return self.window_login(url)

    def close_browser(self):
        if self.browser:
            try:
                self.browser.close(); self.pw.stop()
            except Exception:
                pass
            self.browser = self.pw = None

    def close(self):
        self.close_browser()
        self.manifest.close()
        shutil.rmtree(self.work, ignore_errors=True)

    # ---------------------------------------------------------------------------------------- files
    def fetch_file(self, url, d):
        """Streams with requests (size limit), with the cookies of a saved login for that site."""
        limit = int(d["max_file_mb"]) * 1024 * 1024
        kw = dict(headers={"User-Agent": self.ua}, cookies=self.cookies_for(url), stream=True)
        try:
            r = requests.get(url, timeout=(10, 60), **kw)
        except (requests.exceptions.ConnectTimeout, requests.exceptions.ConnectionError):
            time.sleep(3)                                                   # slow or flaky server: one more try, more patience
            r = requests.get(url, timeout=(30, 120), **kw)
        if r.status_code == 429:
            r.close(); self.robots.slow_down(url)
            r = requests.get(url, timeout=60, **kw)
        with r:
            if int(r.headers.get("content-length") or 0) > limit:
                raise TooBig(int(r.headers["content-length"]))
            buf = bytearray()
            for chunk in r.iter_content(256 * 1024):
                buf += chunk
                if len(buf) > limit:
                    raise TooBig(len(buf))
            return bytes(buf), r.status_code, r.headers.get("content-type", "")

    def keep_file(self, link, url, found_on, body, ctype, tool):
        """Checks a fetched file is real and new, saves it in files/<link>/ and writes it in the manifest."""
        bad = check_file(url, body, ctype)
        if bad:
            self.record(link, url, found_on, "", "file", tool, status=bad); self.log(f"  not saved, {bad}: {url}"); return None
        h = sha256(body)
        if h in self.seen_files:                                           # same file under another link
            self.record(link, url, found_on, self.seen_files[h], "file (same as earlier)", tool, body, "duplicate"); return None
        name = safe(os.path.basename(urlsplit(url).path) or "download")
        if "pdf" in ctype and not name.lower().endswith(".pdf"):
            name += ".pdf"
        p = os.path.join(self.dir("files", link), name)
        i = 1
        while os.path.exists(p):                                           # same name, different file
            root, ext = os.path.splitext(name); p = os.path.join(self.dir("files", link), f"{root}_{i}{ext}"); i += 1
        open(p, "wb").write(body)
        self.seen_files[h] = p
        self.record(link, url, found_on, p, "file", tool, body)
        self.log(f"  file  {os.path.basename(p)} ({len(body) // 1024} KB)")
        return p

    def download(self, link, url, found_on, d):
        ok, why = self.robots.allowed(url)
        if not ok:
            self.record(link, url, found_on, "", "file", "", status="blocked: " + why); return None
        self.robots.wait(url)
        try:
            body, status, ctype = self.fetch_file(url, d)
        except TooBig as e:
            self.record(link, url, found_on, "", "file", "requests", status=f"skipped: over {d['max_file_mb']} MB ({e.args[0] // 1048576} MB)")
            self.log(f"  skipped, bigger than {d['max_file_mb']} MB: {url}"); return None
        except Exception as e:
            why = "server not responding (dead or very slow host, tried twice)" if isinstance(e, (requests.exceptions.ConnectTimeout, requests.exceptions.ConnectionError)) else f"error {type(e).__name__}"
            self.record(link, url, found_on, "", "file", "requests", status=why); return None
        if status != 200:
            self.record(link, url, found_on, "", "file", "requests", status=f"http {status}"); return None
        return self.keep_file(link, url, found_on, body, ctype, "requests")

    # ---------------------------------------------------------------------------------------- engines
    def job(self, link, starts, depth, d, want, **extra):
        first = self.next_tag.get(link["id"], 1)
        j = {"starts": starts, "depth": depth, "max_pages": int(d["max_pages"]) if (want or depth) else max(1, len(starts)),
             "types": list(d["file_types"]), "out_dir": self.dir("pages", link), "first": first, "want": want,
             "result": os.path.join(self.work, f"{link['id']}_{first}.json"), "scroll": self.scroll, "cookies": self.cookie_mode, "proxy": self.proxy, "priority": self.priority, "skip": self.skip, **extra}
        jp = os.path.join(self.work, f"{link['id']}_{first}.job.json")
        json.dump(j, open(jp, "w", encoding="utf-8"))
        return j, jp

    def run_engine(self, py, script, jp, j, t_end, env=None):
        import subprocess
        minutes = max(1, (t_end - time.monotonic()) / 60)
        stop = ""
        try:
            subprocess.run([py, "-W", "ignore", os.path.join(HERE, script), jp], capture_output=True, text=True, timeout=60 * minutes,
                           cwd=HERE, env=env)
        except subprocess.TimeoutExpired:
            stop = "time limit"
        res = jload(j["result"]) or {"pages": [], "files": [], "failed": [], "handoff": []}
        res["stop"] = stop
        self.next_tag[os.path.basename(j["out_dir"])] = j["first"] + len(res["pages"])
        return res

    def crawl4ai(self, link, starts, depth, d, t_end, want):
        self.log(f"  Crawl4AI engine: depth {depth}, up to {int(d['max_pages']) if (want or depth) else len(starts)} pages, Gemini {'on' if self.gemini else 'off'}"
                 + (", with the saved login" if os.path.exists(self.session_file(starts[0])) else ""))
        j, jp = self.job(link, starts, depth, d, want, ua=self.ua, gemini=self.gemini, model=self.ai_model, stealth=self.stealth,
                         headless="crawl4ai" not in self.show, robots=self.robots.check, session=self.session_file(starts[0]),
                         aws=urlsplit(starts[0]).netloc in self.aws_hosts)
        res = self.run_engine(C4A_PY, "crawl4ai_engine.py", jp, j, t_end)
        self.record_pages(link, res, "crawl4ai", starts[0])
        return res

    def scrapling(self, link, starts, depth, d, t_end, want):
        self.log(f"  Scrapling engine (Cloudflare): depth {depth}, up to {int(d['max_pages']) if (want or depth) else len(starts)} pages"
                 + (", with the saved login" if os.path.exists(self.session_file(starts[0])) else ""))
        env = {k: v for k, v in os.environ.items() if k not in ("LOGIN_USER", "LOGIN_PASS")}
        cr = self.creds_for(starts[0])
        if cr:                                                       # only this site's login goes to the Scrapling process
            env["LOGIN_USER"], env["LOGIN_PASS"] = cr
        j, jp = self.job(link, starts, depth, d, want, headless="scrapling" not in self.show, cloudflare=self.sc["cloudflare"],
                         idle=self.sc["idle"], session=self.session_file(starts[0]), save_session=self.session_file(starts[0]),
                         download_found=link.get("follow", d["follow"]) == "files", files_dir=self.work,
                         max_bytes=int(d["max_file_mb"]) * 1048576,
                         deadline=time.time() + (t_end - time.monotonic()) - 45)       # stops itself before the time limit, keeps its pages
        res = self.run_engine(SCR_PY, "scrapling_engine.py", jp, j, t_end, env)
        self.markdown(link, res["pages"])
        self.record_pages(link, res, "scrapling", starts[0])
        for f in res.get("downloads", []):                                  # files fetched inside the Cloudflare session
            if not f.get("path"):
                self.record(link, f["url"], starts[0], "", "file", "scrapling", status=f.get("status", "failed")); continue
            body = open(f["path"], "rb").read(); os.remove(f["path"])
            if not self.robots.allowed(f["url"])[0]:
                self.record(link, f["url"], starts[0], "", "file", "scrapling", status="blocked: robots.txt"); continue
            if f.get("http") != 200:
                self.record(link, f["url"], starts[0], "", "file", "scrapling", status=f"http {f.get('http')}"); continue
            res.setdefault("saved", 0)
            res["saved"] += bool(self.keep_file(link, f["url"], starts[0], body, f.get("ctype", ""), "scrapling (Cloudflare session)"))
        return res

    def markdown(self, link, pages):
        """Crawl4AI writes the Markdown (and Gemini) for pages Playwright or Scrapling fetched: same clean text everywhere."""
        if not pages:
            return
        pd_ = self.dir("pages", link)
        jobs = [{"html": os.path.join(pd_, p["tag"] + ".html"), "url": p["url"], "md": os.path.join(pd_, p["tag"] + ".md"),
                 "llm": os.path.join(pd_, p["tag"] + ".gemini.json")} for p in pages]
        jp = os.path.join(self.work, f"{link['id']}_md_{pages[0]['tag']}.json"); json.dump(jobs, open(jp, "w", encoding="utf-8"))
        import subprocess
        subprocess.run([C4A_PY, "-W", "ignore", os.path.join(HERE, "c4a_markdown.py"), jp, "on" if self.gemini else "off", self.ai_model],
                       capture_output=True, text=True, timeout=600, cwd=HERE)
        self.log(f"  Markdown by Crawl4AI for {len(pages)} page{'s' if len(pages) > 1 else ''}")

    def record_pages(self, link, res, tool, found_on):
        pd_ = self.dir("pages", link)
        for p in res["pages"]:
            for ending, kind, who in ((".html", f"page html (raw, {tool})", tool), (".md", "clean markdown (crawl4ai, rule-based)", "crawl4ai"),
                                      (".gemini.json", "structured (gemini)", "crawl4ai + gemini")):
                fp = os.path.join(pd_, p["tag"] + ending)
                if os.path.exists(fp):
                    self.record(link, p["url"], found_on, fp, kind, who, open(fp, "rb").read())
        for f in res.get("failed", []):
            self.record(link, f["url"], found_on, "", "page", tool, status="failed: " + f.get("error", "")[:120])
        for h in res.get("handoff", []):
            self.record(link, h["url"], found_on, "", "page", tool, status=f"handed off: {h['needs']}")

    # ---------------------------------------------------------------------------------------- Playwright: search, login
    def expand(self, page, max_clicks=5):
        """Clicks 'Load more' / 'Show more' style buttons (they add content to the same page) until gone, max 5."""
        n = 0
        for _ in range(max_clicks):
            loc = page.get_by_role("button", name=MORE_RE)
            if not loc.count():
                loc = page.get_by_role("link", name=MORE_RE)
            btn = next((loc.nth(i) for i in range(min(loc.count(), 5)) if loc.nth(i).is_visible() and loc.nth(i).is_enabled()), None)
            if btn is None or (btn.get_attribute("href") or "#").split("#")[0] not in ("", "javascript:void(0)", "javascript:;"):
                break                                                           # a real link to another page is not a load-more button
            before = page.content()
            try:
                btn.click(timeout=5000)
                page.wait_for_function("b => document.documentElement.outerHTML !== b", arg=before, timeout=10000)
                page.wait_for_timeout(500); n += 1
            except Exception:
                break
        if n:
            self.log(f"  clicked a load-more button {n} times")
        return n

    def save_pw_page(self, link, page, types, pages):
        """A page Playwright is on: Load more, raw HTML (and a PDF print if turned on). Markdown comes from Crawl4AI later."""
        if self.pwo["actions"]:
            self.expand(page)
            if page_check.scroll(page, self.scroll) > 1:
                self.log(f"  auto-scrolled the page (limit {self.scroll})")
        html = page.content()
        why = page_check.blocked(html, len(page.inner_text("body") or ""))
        if why:                                                     # a refusal page is not content: not saved
            self.record(link, page.url, link["url"], "", "page", "playwright", status="blocked: " + why)
            self.log(f"  page not saved, {why}: {page.url}"); return set(), []
        tag = f"p{self.next_tag.get(link['id'], 1):03d}"; self.next_tag[link["id"]] = self.next_tag.get(link["id"], 1) + 1
        open(os.path.join(self.dir("pages", link), tag + ".html"), "w", encoding="utf-8").write(html)
        if self.pwo["pdf"]:
            pp = os.path.join(self.dir("pdf", link), f"{tag}.pdf")
            try:
                page.pdf(path=pp, format="A4", print_background=True)
                self.record(link, page.url, link["url"], pp, "page pdf", "playwright", open(pp, "rb").read())
            except Exception as e:
                self.log("  pdf print failed", type(e).__name__)
        found = page_check.file_links(html, page.url, types)
        pages.append({"url": page.url, "tag": tag, "file_links": sorted(found)})
        soup = BeautifulSoup(html, "lxml")
        return found, [u for u in (urljoin(page.url, a["href"]).split("#")[0] for a in soup.select("a[href]")) if not page_check.is_logout(u)]   # logout links end the login

    def open_page(self, page, url):
        self.robots.wait(url)
        r = page.goto(url, wait_until=self.pwo["wait"], timeout=60000)
        if page_check.pass_aws(page):                               # AWS's check: the browser passes it, then the real page
            self.log("  AWS browser check passed"); r = None
        try:
            page.wait_for_load_state("networkidle", timeout=10000)
        except Exception:
            pass
        got = page_check.cookies(page, self.cookie_mode)
        if got:
            self.log(f"  cookie banner: clicked {got}")
        return r.status if r else None

    def search_box(self, page, sel=""):
        for s_ in ([sel] if sel else []) + list(SEARCH_BOX):
            loc = page.locator(s_)
            if loc.count() and loc.first.is_visible():
                return loc.first
        return None

    def do_search(self, link, page):
        box = self.search_box(page, link.get("search_box", ""))
        if box is None:
            return False
        before = page.content()
        box.fill(link["search"]); box.press("Enter")
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass
        try:
            page.wait_for_function("b => document.documentElement.outerHTML !== b", arg=before, timeout=15000)
        except Exception:
            pass
        page.wait_for_timeout(800)
        self.log(f"  searched for '{link['search']}', now at {page.url}")
        return True

    def next_results(self, page):
        """Clicks the Next link of a results list. Returns False when there is none (or robots.txt forbids it)."""
        loc = page.locator("a[rel=next], button[rel=next], [class*=next-page-btn], [aria-label*='next page' i], "
                           "[title*='next page' i], a[class*=pagination-next], li.next > a, .pager-next a")
        if not loc.count():
            loc = page.get_by_role("link", name=NEXT_RE)
            if not loc.count():
                loc = page.get_by_role("button", name=NEXT_RE)
        btn = next((loc.nth(i) for i in range(min(loc.count(), 10)) if loc.nth(i).is_visible() and loc.nth(i).is_enabled()), None)
        if btn is None:
            return False
        href = btn.get_attribute("href")
        if href and not href.startswith(("javascript", "#")) and not self.robots.allowed(urljoin(page.url, href))[0]:
            return False
        before = page.content()
        self.robots.wait(page.url)
        btn.click()
        try:
            page.wait_for_function("b => document.documentElement.outerHTML !== b", arg=before, timeout=15000)
            page.wait_for_load_state("networkidle", timeout=10000)
        except Exception:
            pass
        return True

    def playwright(self, link, url, depth, d, t_end, want):
        """Playwright does only what needs clicking and typing: the login, or the search with its Next pages. The pages
        behind it go back to Crawl4AI (with the saved login), which is faster and writes the clean Markdown."""
        res = {"pages": [], "files": [], "failed": [], "handoff": [], "next": []}
        if not link.get("search"):                                         # a login wall: sign in, Crawl4AI goes on
            kind, why, landing = self.get_session(url)
            if kind == "ok":
                self.log(f"  hand-off: Playwright signed in ({why}), Crawl4AI continues from {landing} with the session")
                res["next"].append(("crawl4ai", [landing], depth))
            elif kind == "cloudflare":
                self.log("  hand-off: Cloudflare check in front of the login -> Scrapling solves it and signs in")
                res["next"].append(("scrapling", [url], depth))
            else:
                res["login"] = (kind, why)
            return res
        types = tuple(d["file_types"])
        self.log("  Playwright: search")
        ctx = self.context(url); page = ctx.new_page()
        try:
            self.open_page(page, url)
            if page_check.needs(page.content(), page.url, 0) == "login":
                kind, why, _ = self.get_session(url)
                if kind != "ok":
                    res["login"] = (kind, why); return res
                ctx.close(); ctx = self.context(url); page = ctx.new_page(); self.open_page(page, url)
            if page_check.is_challenge(page.content()):
                res["login"] = ("bot wall", "Cloudflare check on a search page: Playwright cannot type a search behind it"); return res
            if not self.do_search(link, page):
                res["login"] = ("search box not found", "set search_box in plan.json"); return res
            ok, why = self.robots.allowed(page.url)                     # the results page has its own address (YouTube: /results)
            if not ok:
                res["login"] = ("blocked", f"search results at {page.url}: {why}"); self.log(f"  results page not saved: {why}"); return res
            if self.robots.ignore_disallow and self.robots.check and not urllib.robotparser.RobotFileParser.can_fetch(self.robots.get(page.url)[0], UA, page.url):
                self.log("  note: robots.txt disallows this results page; saved because 'ignore Disallow' is on")
            files, links_ = set(), []
            for rp_i in range(1, int(d["max_result_pages"]) + 1):           # results and their Next pages
                f, l = self.save_pw_page(link, page, types, res["pages"]); files |= f; links_ += l
                if rp_i == int(d["max_result_pages"]) or time.monotonic() > t_end or not self.next_results(page):
                    break
                self.log(f"  results page {rp_i + 1}")
            res["files"] = sorted(files)
            host = urlsplit(url).netloc
            same = [u for u in dict.fromkeys(links_) if urlsplit(u).netloc == host and not urlsplit(u).path.lower().endswith(FILE_EXT)
                    and not page_check.skip_link(u, "", self.skip)]
            if self.priority:
                same.sort(key=lambda u: -page_check.link_score(u, "", self.priority))
            if depth >= 1 and same:                                         # result pages: Crawl4AI opens them (fast, in parallel)
                self.log(f"  hand-off: {len(same)} result links -> Crawl4AI")
                res["next"].append(("crawl4ai", same[:int(d["max_pages"])], depth - 1))
        except Exception as e:
            res["login"] = ("error", f"{type(e).__name__}: {str(e)[:150]}"); self.log("  ERROR", type(e).__name__, str(e)[:150])
        finally:
            ctx.close()
        self.markdown(link, res["pages"])
        self.record_pages(link, res, "playwright", url)
        return res

    # ---------------------------------------------------------------------------------------- one link
    def probe(self, url):
        """The quick look: one plain request, only the first 300 KB read. Decides the engine and finds dead links fast."""
        self.robots.wait(url)
        kw = dict(headers={"User-Agent": self.ua}, cookies=self.cookies_for(url), timeout=(6, 15), stream=True)
        r = requests.get(url, **kw)
        if r.status_code == 429:                                            # too fast: slow down and try once more
            r.close(); extra = self.robots.slow_down(url); self.log(f"  got 429, slowing down (+{extra:.0f}s) and retrying")
            r = requests.get(url, **kw)
        with r:
            body = r.raw.read(300_000, decode_content=True)
        if r.headers.get("x-amzn-waf-action") == "challenge":           # AWS's browser check: Crawl4AI passes it before crawling
            self.aws_hosts.add(urlsplit(r.url).netloc)
        return {"status": r.status_code, "ctype": r.headers.get("content-type", "").lower(), "server": r.headers.get("server", "").lower(),
                "html": body.decode(r.encoding or "utf-8", "replace"), "body": body, "url": r.url}

    def classify(self, link, pr):
        """Auto mode: what the quick look saw decides the engine. Returns (engine, reason)."""
        if link.get("search"):
            return "playwright", "there are words to type into the site's search box"
        if pr is None:
            return "crawl4ai", "the quick look got no answer, so the stealth browser opens the page"
        html, st = pr["html"], pr["status"]
        if page_check.is_challenge(html) or ("cloudflare" in pr["server"] and st in (403, 503)):
            return "scrapling", f"Cloudflare challenge page (http {st})"
        text = len(BeautifulSoup(html, "lxml").get_text(" ", strip=True)) if "<" in html else 0
        if page_check.needs(html, pr["url"], text) == "login":
            return "playwright", "the page has a login form (password box)" + \
                (", Playwright checks the saved login first" if os.path.exists(self.session_file(pr["url"])) else "")
        if urlsplit(pr["url"]).netloc in self.aws_hosts:
            return "crawl4ai", "AWS browser check (http 202), Crawl4AI's browser passes it first, then crawls"
        if st in (401, 403):
            return "crawl4ai", f"http {st} to the quick look, so the stealth browser tries it"
        return "crawl4ai", f"normal page (http {st}" + (f", server {pr['server']}" if pr["server"] else "") + ")"

    @staticmethod
    def depth_for(link, d):
        """Depth not set: 0 (only the page), or, with a file target, deep (5 levels) until the target or max pages is reached."""
        v = link.get("depth", d["depth"])
        dep = -1 if v in (None, "", "auto", -1, "-1") else int(v)            # auto: decided below
        if dep >= 0:
            return dep
        if int(link.get("want_files", d["want_files"]) or 0):
            return 5
        return 2 if urlsplit(link["url"]).path in ("", "/") else 0      # a site's home page: its pages too, not just the menu

    def link(self, link, d):
        url = link["url"]
        t_end = time.monotonic() + 60 * float(link.get("max_minutes_per_link", d["max_minutes_per_link"]))
        add = lambda eng, res, det: self.report.append([link["id"], url, eng, res, det])
        ok, why = self.robots.allowed(url)
        if not ok:
            add("", "blocked", why); self.log("  BLOCKED", why); return
        if link["kind"] == "file":
            p = self.download(link, url, "(in the input)", d)
            add("downloader", "file downloaded" if p else "file not saved", "" if p else "see Links tried"); return
        pr = None                                   # the quick look always runs: it is what tells login and Cloudflare apart
        try:
            pr = self.probe(url)
        except requests.exceptions.SSLError as e:
            why = "certificate expired or not yet valid" if "validity period" in str(e) or "expired" in str(e) else "certificate not trusted" if "verify" in str(e).lower() else "SSL error"
            add("", "certificate problem", why + ", a browser would warn too, not ignored"); return
        except requests.RequestException as e:
            dns = "NameResolution" in str(e) or "getaddrinfo" in str(e)
            if dns or not self.browser_first:
                add("", "dead link", "site not reachable (DNS: name not found)" if dns else type(e).__name__); return
            self.log(f"  quick look got no answer ({type(e).__name__}), browser first is on, so the browser opens it")
        if pr:
            if pr["status"] == 200 and "html" not in pr["ctype"] and urlsplit(pr["url"]).path.lower().endswith(tuple(d["file_types"])) or "application/pdf" in pr["ctype"]:
                p = self.download(link, url, "(in the input)", d)               # a page link that is really a file
                add("downloader", "file downloaded" if p else "file not saved", "the address is a file, not a page"); return
        eng, why = self.classify(link, pr) if self.engine == "auto" else (self.engine, "chosen in the settings")
        self.log(f"  classifier: {eng} because {why}")
        if pr and pr["status"] in (404, 410):                            # nothing there: say so, do not save an error page as "ok"
            add("", f"http {pr['status']}", "page not found: the address is wrong, or the site removed it"); return
        if pr and pr["status"] in (401, 403, 429) and eng == "crawl4ai" and self.engine == "auto" and not self.browser_first and "stealth" not in why:
            add("", f"http {pr['status']}", "site refused automated visit, not worked around"); return
        depth, want = self.depth_for(link, d), int(link.get("want_files", d["want_files"]) or 0)
        jobs, done, chain = [(eng, [url], depth)], set(), []
        if eng in ("crawl4ai", "scrapling") and self.login_first(url):
            self.log("  signed in first: the crawl uses that session")
        if depth >= 1 and eng in ("crawl4ai", "scrapling"):
            first = self.first_look(url, link)[:int(d["max_pages"])]
            if first:                                                   # priority pages first, then the normal crawl
                self.log(f"  priority links: {len(first)} pages first: " + ", ".join(urlsplit(h).path or "/" for h in first[:8]))
                jobs.insert(0, (eng, first, depth - 1))
            if self.explorer == "always":
                self.log("  Browser explorer: on for every site (settings) -> it clicks the buttons and menus")
                jobs = [("explore", first + [url], depth)]
            elif self.explorer == "auto" and self.engine == "auto" and self.is_app(url):   # links are buttons here
                self.log("  classifier: the site is drawn in the browser (same page for every address) -> Browser explorer")
                jobs = [("explore", first + [url], depth)]
        n_pages, files, saved, stop, login = 0, set(), 0, "", None
        refused = ""                                                # why the site refused, when no page came
        if pr and page_check.blocked(pr["html"], 0):
            self.log(f"  quick look: {page_check.blocked(pr['html'], 0)}; the browser tries anyway")
        cf_hosts, login_tried = ({urlsplit(url).netloc} if eng == "scrapling" else set()), set()
        try:
            while jobs:
                if time.monotonic() > t_end:
                    stop = "time limit"; break
                e, starts, dep = jobs.pop(0)
                starts = [s for s in starts if (e, s) not in done]
                if not starts:
                    continue
                done.update((e, s) for s in starts)
                if not chain or chain[-1] != ENGINE_NAME[e]:
                    chain.append(ENGINE_NAME[e])
                res = getattr(self, e)(link, starts, dep, d, t_end, want) if e != "playwright" else self.playwright(link, starts[0], dep, d, t_end, want)
                n_pages += len(res["pages"]); files |= set(res.get("files", [])); saved += res.get("saved", 0)
                stop = stop or res.get("stop", "")
                jobs += res.get("next", [])
                login = res.get("login") or login
                refused = refused or next((f["error"][9:] for f in res.get("failed", []) if f.get("error", "").startswith("blocked: ")), "")
                if e == "crawl4ai" and not res["pages"] and not res.get("handoff") and self.engine == "auto" and ("scrapling", starts[0]) not in done:
                    self.log("  classifier: Crawl4AI got no page -> retry with Scrapling"); jobs.append(("scrapling", starts, dep))
                for h in res.get("handoff", []):
                    host, start_page = urlsplit(h["url"]).netloc, n_pages == 0
                    dd = dep if start_page else 0
                    if h["needs"] == "captcha":
                        if not self.captcha_window:                   # off (default): skipped, the run does not wait for a person
                            login = login or ("captcha", "page has a CAPTCHA, skipped (CAPTCHA window is off in Engine settings)")
                            self.log(f"  CAPTCHA on {h['url']}: skipped (CAPTCHA window off)"); continue
                        if host in login_tried:
                            continue
                        login_tried.add(host)                         # CAPTCHA window on: a person solves it
                        kind, why, landing = self.window_login(h["url"], "captcha")
                        if kind == "ok":
                            self.log(f"  hand-off: CAPTCHA on {h['url']} solved by you -> Crawl4AI continues with the session")
                            chain.append("you (CAPTCHA)"); jobs.append(("crawl4ai", [landing or h["url"]], dd))
                        else:
                            login = (kind, why)
                        continue
                    if h["needs"] == "cloudflare":
                        cf_hosts.add(host); self.log(f"  hand-off: Cloudflare challenge on {h['url']} -> Scrapling")
                        jobs.append(("scrapling", [h["url"]], dd)); continue
                    if host in login_tried:                                   # signed in already, still a login wall
                        continue
                    login_tried.add(host)
                    if host in cf_hosts and self.creds_for(h["url"]) and e != "scrapling":   # Cloudflare in front: Scrapling signs in itself
                        self.log(f"  hand-off: login form on a Cloudflare site -> Scrapling signs in"); jobs.append(("scrapling", [h["url"]], dd)); continue
                    kind, why, landing = self.get_session(h["url"]) if not (host in cf_hosts and not self.ask) else ("login", "needs a login", "")
                    if kind == "ok":
                        nxt = "scrapling" if host in cf_hosts else "crawl4ai"
                        self.log(f"  hand-off: login form on {h['url']} -> Playwright signed in ({why}), {ENGINE_NAME[nxt]} continues with the session")
                        chain.append("Playwright"); jobs.append((nxt, [landing or h["url"]], dd))
                    elif kind == "cloudflare":
                        cf_hosts.add(host); self.log("  hand-off: Cloudflare check in front of the login -> Scrapling"); jobs.append(("scrapling", [h["url"]], dd))
                    else:
                        login = (kind, why); self.log(f"  {kind}: {why}")
            if link.get("follow", d["follow"]) == "files":
                for f in sorted(files):
                    if time.monotonic() > t_end:
                        stop = "time limit"; break
                    if want and saved >= want:
                        break
                    if urlsplit(f).netloc in cf_hosts:                          # fetched inside the Cloudflare session already
                        continue
                    saved += bool(self.download(link, f, url, d))
        except Exception as e:
            add(" > ".join(chain), "error", f"{type(e).__name__}: {str(e)[:150]}"); self.log("  ERROR", type(e).__name__, str(e)[:150]); return
        if login and not n_pages:
            add(" > ".join(chain), login[0], login[1]); return
        if refused and not n_pages:
            add(" > ".join(chain), "blocked", refused); self.log("  BLOCKED", refused); return
        note = f"{n_pages} pages, {len(files)} file links, {saved} files saved" + (f", stopped: {stop}" if stop else "") + \
            (f", wanted {want}" if want and saved < want else "") + (f", {login[0]}: {login[1]}" if login else "")
        add(" > ".join(chain), "ok" if n_pages else "no page", note)
        self.log("  " + note)


# ------------------------------------------------------------------------------------------------ main
def save_report(out, run):
    """links.csv: every start address and what happened to it. With manifest.csv (every page and file) that is the whole record."""
    res = {r[0]: r for r in run.report}
    with open(os.path.join(out, "links.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["link_id", "pdf_page", "url", "link_text", "engine", "result", "detail"])
        for l in run.links:
            r = res.get(l["id"])
            w.writerow([l["id"], l.get("pdf_page", ""), l["url"], l.get("link_text", ""), r[2] if r else "", r[3] if r else "", r[4] if r else ""])


def build_final(out):
    """After every run, one link at a time or several: the text corpus (clean/) and the clean output (final/)."""
    try:                                                                # pure text corpus: clean/plain, clean/gemini, clean/corpus.jsonl
        import corpus
        n, a_, b_ = corpus.build(out)
        print(f"corpus: {n} pages, {a_} plain text, {b_} Gemini text, in clean/", flush=True)
        import metadata
        print(f"final output: {metadata.build(out)} items (files + page texts, each with metadata) in final/, README.md explains every file", flush=True)
    except Exception as e:
        print(f"corpus: not made, {e}", flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="*", help="a PDF with links, or one or more website addresses (not needed with --topic)")
    ap.add_argument("--topic", help="step 0: find the sources yourself by searching this topic (LangSearch, or the free metasearch)")
    ap.add_argument("--count", type=int, default=10, help="how many search results to take (--topic)")
    ap.add_argument("--sites", help="only these domains, comma separated, e.g. gov.in,nic.in (--topic)")
    ap.add_argument("--since", help="only pages from this date on, YYYY-MM-DD (--topic)")
    ap.add_argument("--engine", choices=["auto", "langsearch", "tavily", "jina", "both", "ddg"], default="auto",
                    help="auto = LangSearch if LANGSEARCH_API_KEY is in keys.env, else Tavily if TAVILY_API_KEY, "
                         "else ddg = free metasearch (ddgs library, 10 engines, unofficial); jina = Jina Search; both = Jina and Tavily together (Jina Reranker scores all)")
    ap.add_argument("--go", action="store_true", help="run the plan")
    ap.add_argument("--auto", action="store_true", help="no review: make the plan with defaults and run it now")
    ap.add_argument("--ask", action="store_true", help="stop and let you sign in where a login is needed")
    ap.add_argument("--ignore-robots-disallow", action="store_true",
                    help="ignore robots.txt Disallow paths (advisory only); still keeps the crawl-delay and 429 back-off, still stops on 401/403")
    ap.add_argument("--ai", metavar="TOPIC", help="let a local AI model (Ollama) fill the plan for this topic")
    ap.add_argument("--model", default="qwen3:4b-instruct-2507-q4_K_M", help="Ollama model for --ai and --ai-clean")
    ap.add_argument("--types", help="file endings to save, comma list, e.g. .pdf,.csv,.xlsx,.png,.mp4 (default from plan.json)")
    ap.add_argument("--max-file-mb", type=float, help="skip files bigger than this (default 100)")
    ap.add_argument("--page-engine", choices=["auto", "playwright", "crawl4ai", "scrapling"], default="auto",
                    help="auto = the classifier picks per site (Crawl4AI, Playwright for search/login, Scrapling for Cloudflare)")
    ap.add_argument("--engine-gemini", action="store_true", help="with --engine crawl4ai: also run Gemini extraction on each page")
    ap.add_argument("--depth", type=int); ap.add_argument("--want", type=int); ap.add_argument("--search")
    ap.add_argument("--max-pages", type=int, help="page ceiling when crawling (default 160)")
    ap.add_argument("--max-minutes", type=float, help="time limit per link in minutes (default 15)")
    ap.add_argument("--stealth", dest="stealth", action="store_true", default=None, help="Crawl4AI/Scrapling look like a normal browser (default on)")
    ap.add_argument("--no-stealth", dest="stealth", action="store_false", help="turn stealth off")
    ap.add_argument("--show-browser", dest="headless", action="store_false", default=True, help="show the browser window for every engine")
    ap.add_argument("--show", default="", help="engines that show a window, comma list: crawl4ai,playwright,scrapling")
    ap.add_argument("--pw-wait", choices=["domcontentloaded", "load", "networkidle"], default="domcontentloaded", help="Playwright: when a page counts as loaded")
    ap.add_argument("--pw-pdf", action="store_true", help="Playwright: also print each page it opens to PDF (off by default)")
    ap.add_argument("--pw-no-pdf", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--pw-no-actions", action="store_true", help="Playwright: do not click Load more / scroll")
    ap.add_argument("--scroll", type=int, default=10, help="auto-scroll each page at most this many times, for pages that load "
                    "more as you scroll; stops early when nothing new loads (default 10, 0 = off)")
    ap.add_argument("--cookies", choices=("necessary", "reject", "accept", "off"), default="necessary",
                    help="cookie banners: necessary = Necessary only, else Reject, else Accept all (default); reject = never accepts; accept = Accept all; off = leave them")
    ap.add_argument("--explorer", choices=("auto", "always", "off"), default="auto",
                    help="Browser explorer (clicks buttons, cards, menus, Download): auto = for sites drawn in the browser, "
                         "always = every site, off = never")
    ap.add_argument("--captcha-window", action="store_true",
                    help="a page with a CAPTCHA opens a window for you to solve it (default: the page is skipped)")
    ap.add_argument("--priority", action="store_true",
                    help="crawl dataset / download / reports / catalog-type links first (menu buttons are clicked to find them)")
    ap.add_argument("--skip", nargs="?", const=page_check.SKIP_WORDS, metavar="WORDS",
                    help="never open these pages (comma-separated, matched on the last part of the address or the link text); "
                         "no WORDS = about, contact, FAQ, sitemap, privacy, terms, careers, login...")
    ap.add_argument("--proxy", help="send everything through this proxy, e.g. http://user:pass@host:port or socks5://host:port")
    ap.add_argument("--pw-block-media", action="store_true", help="Playwright: skip images, fonts and video (faster)")
    ap.add_argument("--sc-no-cloudflare", action="store_true", help="Scrapling: do not solve the Cloudflare check")
    ap.add_argument("--sc-no-idle", action="store_true", help="Scrapling: do not wait for the network to go quiet")
    ap.add_argument("--no-check-robots", dest="check_robots", action="store_false", default=True, help="do not read robots.txt (still stops on 401/403 pages)")
    ap.add_argument("--robots-skip", default="", help="Disallow rules not to follow, ';' separated host/path pairs, e.g. www.x.in/about;www.x.in/media")
    ap.add_argument("--parallel", type=int, default=1, help="links worked on at the same time (links on one site still go one by one)")
    ap.add_argument("--browser-first", action="store_true", help="Crawl4AI stealth browser opens each page first, no plain request (like the trial tool)")
    ap.add_argument("--ua", choices=["pipeline", "browser"], default="pipeline", help="pipeline = honest ScrapingPipeline UA (or PIPELINE_UA); browser = a normal Chrome UA")
    ap.add_argument("--name", help="name of the output folder")
    ap.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "output"))
    a = ap.parse_args()
    is_pdf = len(a.inputs) == 1 and a.inputs[0].lower().endswith(".pdf") and os.path.exists(a.inputs[0])
    if not a.topic and (not a.inputs or (not is_pdf and not all(x.lower().startswith(("http://", "https://")) for x in a.inputs))):
        sys.exit("Give a PDF file that exists, website addresses starting with http:// or https://, or --topic \"...\"")
    name = a.name or (safe(a.topic, 50) if a.topic else os.path.splitext(os.path.basename(a.inputs[0]))[0] if is_pdf
                      else safe(urlsplit(a.inputs[0]).netloc) + f"_{datetime.now():%Y%m%d_%H%M}")
    out = os.path.join(a.out, safe(name))
    os.makedirs(os.path.join(out, "input"), exist_ok=True)
    plan_p = os.path.join(out, "plan.json")
    overrides = {"depth": a.depth, "want_files": a.want, "search": a.search}
    run_now = a.go or a.auto or (not is_pdf and not a.topic)   # website addresses: no extra context, run with defaults

    if not os.path.exists(plan_p) or (not a.go and (a.ai or a.auto)):
        if a.topic:                                            # step 0: search engine finds the sources
            from find_sources import find
            engine, found = find(a.topic, a.count, (a.sites or "").split(","), a.since, a.engine,
                                 save_to=os.path.join(out, "input", "search_answer.json"))
            print(f"{engine}: {len(found)} results for '{a.topic}'" + (f" on {a.sites}" if a.sites else ""))
            rr = found[0]["rerank"] if found else {}
            print("rerank: results sorted by relevance score" if rr.get("used") else f"rerank: not used, {rr.get('why', '')}; search order kept")
            json.dump({f"L{r['rank']:03d}": {**{k: r.get(k) for k in ("url", "title", "snippet", "published", "score", "score_why", "engine_score", "engine_score_why", "found_by", "search_rank", "trust", "trust_why", "as_returned")},
                                                "engine": engine, "topic": a.topic, "sites": a.sites or "", "since": a.since or "", "searched_at": now()} for r in found},
                      open(os.path.join(out, "input", "sources.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            links = [{"id": f"L{r['rank']:03d}", "pdf_page": "", "url": r["url"],
                      "link_text": f"{r['title']} | {r['snippet']}"[:300]} for r in found]
            if not links:
                sys.exit("no results, try other words or fewer filters")
        else:
            links = pdf_links(a.inputs[0]) if is_pdf else url_links(a.inputs)
        if is_pdf:
            shutil.copy(a.inputs[0], os.path.join(out, "input", os.path.basename(a.inputs[0])))
        with open(os.path.join(out, "links.csv"), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, ["id", "pdf_page", "url", "link_text"]); w.writeheader(); w.writerows(links)
        plan = make_plan(links, overrides)
        if a.ai:
            print(f"asking {a.model} to fill the plan for: {a.ai}")
            plan = ai_plan(plan, a.ai, a.model)
        json.dump(plan, open(plan_p, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
        for l in plan["links"]:
            extra = (" search='" + l["search"] + "'" if l.get("search") else "") + (" OFF" if not l["enabled"] else "") + \
                    (f"  [AI: {l['ai_why']}]" if l.get("ai_why") else "")
            print(f"{l['id']}  {guess_kind(l['url']):5} {l['url']}  ({l['link_text'][:45]}){extra}")
        print(f"\n{len(links)} links, plan: {plan_p}")
        if a.ai or not run_now:
            print("Review the plan, then run again with --go"); return
    elif not run_now:
        print("plan.json already exists, run with --go to use it (delete it to start over):", plan_p); return

    run = Run(out, a.ask, a.model if a.model else "", a.page_engine, a.engine_gemini, a.ignore_robots_disallow,
              a.stealth if a.stealth is not None else True, a.headless, a.check_robots, a.ua, a.browser_first, a.scroll, a.proxy or "", a.cookies,
              a.priority, page_check.words(a.skip) if a.skip else None, a.explorer)
    run.captcha_window = a.captcha_window
    if a.proxy:
        print("proxy: every request goes through", re.sub(r"//[^@/]*@", "//***@", a.proxy), flush=True)
    run.show = {x.strip() for x in a.show.split(",") if x.strip()} | (set() if a.headless else {"crawl4ai", "playwright", "scrapling"})
    run.pwo.update(wait=a.pw_wait, pdf=a.pw_pdf and not a.pw_no_pdf, actions=not a.pw_no_actions, block_media=a.pw_block_media)
    run.sc.update(cloudflare=not a.sc_no_cloudflare, idle=not a.sc_no_idle)
    run.robots.skip_rules = {tuple(r.split("/", 1)) for r in a.robots_skip.split(";") if "/" in r}
    run.robots.skip_rules = {(h, "/" + p) for h, p in run.robots.skip_rules}
    done = set()

    def opts():
        plan = json.load(open(plan_p, encoding="utf-8"))
        dd = {**DEFAULTS, **plan.get("defaults", {})}
        if a.max_pages: dd["max_pages"] = a.max_pages
        if a.max_minutes: dd["max_minutes_per_link"] = a.max_minutes
        if a.types: dd["file_types"] = [("." + t.strip().lstrip(".")) for t in a.types.split(",") if t.strip()]
        if a.max_file_mb: dd["max_file_mb"] = a.max_file_mb
        dd["file_types"] = [t.lower() for t in dd["file_types"]]
        return plan, dd

    if a.parallel > 1:                                                  # several links at once, one site's links in order
        from concurrent.futures import ThreadPoolExecutor
        plan, dd = opts()
        groups = {}
        for l in plan["links"]:
            if l.get("enabled", True):
                groups.setdefault(urlsplit(l["url"]).netloc, []).append(l)
        run.links.extend(l for g in groups.values() for l in g)
        rlock = threading.Lock()

        def work(g):
            try:
                for l in g:
                    run.tl.link = l["id"]
                    run.log(f"{l['id']} {l['url']}" + (f"  (search: {l['search']})" if l.get("search") else ""))
                    run.link(l, dd)
                    with rlock:
                        save_report(out, run)
            finally:
                run.close_browser()
        print(f"{min(a.parallel, len(groups))} links at the same time", flush=True)
        try:
            with ThreadPoolExecutor(max_workers=a.parallel) as ex:
                list(ex.map(work, groups.values()))
        finally:
            run.close()
        save_report(out, run)
        build_final(out)
        print("\n=== links ===")
        for r in sorted(run.report):
            print(f"{r[0]}  {r[2]:28} {r[3]:16} {r[4][:70]}  {r[1]}")
        print("\noutput:", out)
        return
    try:
        while True:
            plan = json.load(open(plan_p, encoding="utf-8"))           # read again each time: edits while running count
            todo = [l for l in plan["links"] if l.get("enabled", True) and l["id"] not in done]
            if not todo:
                break
            l = todo[0]; done.add(l["id"])
            if l not in run.links:
                run.links.append(l)
            run.log(f"{l['id']} {l['url']}" + (f"  (search: {l['search']})" if l.get("search") else ""))
            dd = {**DEFAULTS, **plan.get("defaults", {})}
            if a.max_pages: dd["max_pages"] = a.max_pages
            if a.max_minutes: dd["max_minutes_per_link"] = a.max_minutes
            if a.types: dd["file_types"] = [("." + t.strip().lstrip(".")) for t in a.types.split(",") if t.strip()]
            if a.max_file_mb: dd["max_file_mb"] = a.max_file_mb
            dd["file_types"] = [t.lower() for t in dd["file_types"]]
            run.link(l, dd)
            save_report(out, run)                                       # after every link, so finished links show as done
    finally:
        run.close()
    save_report(out, run)
    build_final(out)
    print("\n=== links ===")
    for r in run.report:
        print(f"{r[0]}  {r[2]:28} {r[3]:16} {r[4][:70]}  {r[1]}")
    print("\noutput:", out)


if __name__ == "__main__":
    main()
