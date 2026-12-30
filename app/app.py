"""Local web UI for the scraping pipeline (run.py). Start it, open the page, enter a topic / URLs / a PDF, pick the
options, press Run, and watch it live. Results (links tried, pages, files) show when it finishes.

    python app.py              then open http://127.0.0.1:8790

Runs run.py as a subprocess with this same Python, so the pipeline's packages must be in this environment
(use envs via run_pipeline.bat). Nothing leaves your machine except the sites the pipeline fetches.
"""
import csv, json, os, re, subprocess, sys, time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.realpath(os.path.join(HERE, "..", "output"))
WEB = os.path.join(HERE, "web")
PORT = int(os.environ.get("PIPELINE_PORT", "8790"))
RUNS = {}            # name -> {"proc", "log_path", "out_dir", "started", "cmd"}


def slug(s, n=48):
    return (re.sub(r"[^\w.-]+", "_", s).strip("_")[:n] or "run")


def build_cmd(b):
    """Turn the form into a run.py command. Always --auto and --name so it runs now and we know the folder."""
    name = slug(b.get("name") or (b.get("topic") or (b.get("urls") or [""])[0] or b.get("pdf") or "run")) + datetime.now().strftime("_%H%M%S")
    args = [sys.executable, "-W", "ignore", os.path.join(HERE, "run.py")]
    mode = b.get("mode")
    if mode == "topic":
        args += ["--topic", b["topic"]]
        if b.get("sites"):
            args += ["--sites", b["sites"]]
        if b.get("since"):
            args += ["--since", b["since"]]
        args += ["--engine", b.get("search_engine", "auto")]
        if b.get("count"):
            args += ["--count", str(int(b["count"]))]
    elif mode == "urls":
        args += [u.strip() for u in b.get("urls", []) if u.strip()]
    elif mode == "pdf":
        args += [b["pdf"]]
    args += ["--auto", "--name", name]
    if b.get("page_engine"):
        args += ["--page-engine", b["page_engine"]]
    if b.get("depth") not in (None, ""):
        args += ["--depth", str(int(b["depth"]))]
    if b.get("want") not in (None, ""):
        args += ["--want", str(int(b["want"]))]
    if b.get("engine_gemini"):
        args += ["--engine-gemini"]
    if b.get("model"):
        args += ["--model", b["model"]]
    if b.get("max_pages"):
        args += ["--max-pages", str(int(b["max_pages"]))]
    if b.get("max_minutes"):
        args += ["--max-minutes", str(float(b["max_minutes"]))]
    if b.get("stealth") is False:                                     # stealth is on by default; only pass when turned off
        args += ["--no-stealth"]
    if b.get("show"):
        args += ["--show", b["show"]]
    if b.get("pw_wait") and b["pw_wait"] != "domcontentloaded":
        args += ["--pw-wait", b["pw_wait"]]
    if str(b.get("scroll", "")).strip() != "":                        # auto-scroll limit per page (default 10 in run.py)
        args += ["--scroll", str(max(0, min(100, int(b["scroll"]))))]
    if b.get("explorer") in ("always", "off"):                         # Browser explorer: auto unless set
        args += ["--explorer", b["explorer"]]
    if b.get("captcha_on"):                                             # a person solves CAPTCHAs in a window
        args += ["--captcha-window"]
    if b.get("priority_on"):                                            # dataset/download-type links first
        args += ["--priority"]
    if b.get("skip_on"):                                                # pages never opened (the list in the settings)
        args += ["--skip"] + ([b["skip"].strip()] if (b.get("skip") or "").strip() else [])
    if b.get("cookies") in ("reject", "accept", "off"):
        args += ["--cookies", b["cookies"]]
    if (b.get("proxy") or "").strip():
        args += ["--proxy", b["proxy"].strip()]
    if (b.get("pw_search") or "").strip():                          # words for each site's own search box (Playwright)
        args += ["--search", b["pw_search"].strip()]
    if b.get("pw_pdf"):                                               # page-to-PDF print is off by default
        args += ["--pw-pdf"]
    if b.get("types"):
        args += ["--types", ",".join(t.strip() for t in re.split(r"[,\s]+", b["types"]) if t.strip())]
    if b.get("max_file_mb"):
        args += ["--max-file-mb", str(float(b["max_file_mb"]))]
    for key, flag in (("pw_actions", "--pw-no-actions"), ("sc_cloudflare", "--sc-no-cloudflare"), ("sc_idle", "--sc-no-idle")):
        if b.get(key) is False:
            args += [flag]
    if b.get("pw_block_media"):
        args += ["--pw-block-media"]
    robots = b.get("robots", "respect")                     # one setting: respect / ignore_disallow / off
    if robots == "off":
        args += ["--no-check-robots"]
    elif robots == "ignore_disallow":
        args += ["--ignore-robots-disallow"]
    elif robots == "pick" and b.get("robots_skip"):                  # respect robots.txt except the rules you unticked
        args += ["--robots-skip", ";".join(b["robots_skip"])]
    if b.get("ask"):
        args += ["--ask"]
    if b.get("browser_first"):
        args += ["--browser-first"]
    if int(b.get("parallel") or 1) > 1:                               # links at the same time (top-right setting)
        args += ["--parallel", str(min(16, int(b["parallel"])))]
    if b.get("ua") == "browser":
        args += ["--ua", "browser"]
    return name, args


def start_run(b):
    user, pw = (b.pop("login_user", "") or "").strip(), b.pop("login_pass", "") or ""   # never on the command line or in meta.json
    if b.get("ask"):                                                  # Let me sign in: you sign in in a window, the saved one is not used
        user = pw = ""
    name, args = build_cmd(b)
    out_dir = os.path.join(OUT, name)
    os.makedirs(out_dir, exist_ok=True)
    log_path = os.path.join(out_dir, "run.log")
    logf = open(log_path, "w", encoding="utf-8")
    env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1", LOGIN_USER=user, LOGIN_PASS=pw)
    proc = subprocess.Popen(args, stdout=logf, stderr=subprocess.STDOUT, cwd=HERE, env=env, **({} if os.name == "nt" else {"start_new_session": True}))
    hide = lambda t: re.sub(r"//[^@/\s]*@", "//***@", t)                # a proxy password is never shown or saved
    cmd = hide(" ".join(a if " " not in a else f'"{a}"' for a in args[3:]))
    b = {**b, "proxy": hide(b.get("proxy") or "")}
    RUNS[name] = {"proc": proc, "log_path": log_path, "out_dir": out_dir, "started": time.time(), "cmd": cmd}
    what = b.get("topic") or ", ".join(u.strip() for u in b.get("urls", []) if u.strip()) or b.get("pdf") or ""
    with open(os.path.join(out_dir, "meta.json"), "w", encoding="utf-8") as f:   # kept for the History list
        json.dump({"name": name, "mode": b.get("mode"), "input": what, "engine": b.get("page_engine", "auto"),
                   "depth": b.get("depth"), "started": time.time(), "cmd": cmd, "body": b}, f, ensure_ascii=False, indent=1)
    return name


UPLOADS = os.path.join(HERE, "uploads")
FALLBACK_MODELS = ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.5-pro"]
_models = []


def gemini_models():
    """Gemini models this key can use for text (generateContent). The key is read from keys.env and never sent to the page."""
    if _models:
        return _models
    try:
        key = next(l.split("=", 1)[1].strip().strip('"') for l in open(os.path.join(HERE, "..", "keys.env"), encoding="utf-8")
                   if l.startswith("GEMINI_API_KEY=") and l.split("=", 1)[1].strip())
        import urllib.request
        req = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200",
                                     headers={"x-goog-api-key": key})
        data = json.load(urllib.request.urlopen(req, timeout=15))
        names = [m["name"].split("/", 1)[1] for m in data.get("models", [])
                 if "generateContent" in m.get("supportedGenerationMethods", []) and m["name"].startswith("models/gemini")
                 and not any(x in m["name"] for x in ("tts", "image", "embedding", "live", "audio", "robotics", "banana", "transcribe", "computer", "omni"))]
        _models.extend(sorted(set(names), reverse=True))
    except Exception:
        return FALLBACK_MODELS
    return _models or FALLBACK_MODELS


def meta_of(out_dir):
    try:
        with open(os.path.join(out_dir, "meta.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):                                  # runs from before History existed, or from the command line
        return {"name": os.path.basename(out_dir), "mode": "", "input": os.path.basename(out_dir), "engine": "",
                "started": os.path.getmtime(out_dir), "cmd": ""}


def robots_rules(urls):
    """The Disallow rules of each site's robots.txt, so you can pick which ones to follow."""
    import urllib.request
    from urllib.parse import urlsplit
    out, seen = [], set()
    for u in urls:
        sp = urlsplit(u.strip())
        if sp.scheme not in ("http", "https") or sp.netloc in seen:
            continue
        seen.add(sp.netloc)
        row = {"host": sp.netloc, "rules": [], "status": ""}
        try:
            req = urllib.request.Request(f"{sp.scheme}://{sp.netloc}/robots.txt", headers={"User-Agent": "Mozilla/5.0"})
            text = urllib.request.urlopen(req, timeout=15).read(200_000).decode("utf-8", "replace")
            agent_all = False
            for line in text.splitlines():
                k, _, v = line.split("#")[0].partition(":")
                k, v = k.strip().lower(), v.strip()
                if k == "user-agent":
                    agent_all = v == "*"
                elif k == "disallow" and agent_all and v and v not in row["rules"]:
                    row["rules"].append(v)
            row["status"] = "ok"
        except Exception as e:
            row["status"] = f"not readable ({getattr(e, 'code', type(e).__name__)})"
        out.append(row)
    return out


def history():
    """Every run folder in out/, newest first, with a one-line summary."""
    rows = []
    for n in os.listdir(OUT) if os.path.isdir(OUT) else []:
        d = os.path.join(OUT, n)
        if not os.path.isdir(d) or n.startswith("_"):                 # _sessions: saved logins, not a run
            continue
        m = meta_of(d)
        rep = read_report(d)
        r = RUNS.get(n)
        res = [x.get("result", "").lower() for x in rep["report"]]
        rows.append({"name": n, "input": m.get("input", n), "mode": m.get("mode", ""), "engine": m.get("engine", ""),
                     "started": m.get("started", os.path.getmtime(d)), "running": bool(r and r["proc"].poll() is None),
                     "links": len(res), "ok": sum(("ok" in x or "downloaded" in x) for x in res),
                     "bad": sum(any(k in x for k in ("blocked", "dead", "refused", "http 4", "certificate", "bot wall")) for x in res),
                     "files": rep["files"], "from_ui": bool(m.get("cmd")),
                     "failed": [{"id": x.get("link_id", ""), "url": x.get("url", ""), "result": x.get("result", ""), "detail": x.get("detail", "")}
                                for x in rep["report"] if not any(k in x.get("result", "").lower() for k in ("ok", "downloaded"))],
                     "seconds": max(0, round((os.path.getmtime(os.path.join(d, "run.log")) if os.path.isfile(os.path.join(d, "run.log")) else m.get("started", 0)) - m.get("started", 0)))})
    return sorted(rows, key=lambda x: x["started"], reverse=True)


def read_report(out_dir):
    """links.csv: one row per start address with its engine chain and result (older runs: report.csv)."""
    rows = []
    for name in ("links.csv", "report.csv"):
        p = os.path.join(out_dir, name)
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                rows = [{**r, "link_id": r.get("link_id") or r.get("id", "")} for r in csv.DictReader(f)]
            if name == "report.csv" or any(r.get("result") for r in rows):
                rows = [r for r in rows if r.get("result")]
                break
            rows = []
    man = os.path.join(out_dir, "manifest.csv")
    files = 0
    kindset = {}
    if os.path.isfile(man):
        with open(man, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                kindset[r["kind"]] = kindset.get(r["kind"], 0) + 1
                if r["kind"] == "file":
                    files += 1
    return {"report": rows, "questions": [], "files": files, "kinds": kindset}


TEXT_EXT = (".md", ".txt", ".csv", ".json", ".log", ".jsonl")
TYPES = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".html": "text/plain; charset=utf-8",
         ".csv": "text/plain; charset=utf-8", ".md": "text/plain; charset=utf-8", ".txt": "text/plain; charset=utf-8",
         ".json": "application/json; charset=utf-8", ".xlsx": "application/octet-stream", ".xls": "application/octet-stream"}


def list_files(out_dir):
    """Everything the run produced, grouped by kind, with the link id it belongs to."""
    groups = {"clean": [], "downloads": [], "pdf": [], "raw": []}
    # folder -> group: pages/ holds raw HTML (raw) and Markdown/Gemini (clean); files/ the saved files. Older runs had clean/raw/downloads.
    for folder in ("pages", "files", "pdf", "clean", "raw", "downloads"):
        for root, _, names in os.walk(os.path.join(out_dir, folder)):
            for n in sorted(names):
                p = os.path.join(root, n)
                rel = os.path.relpath(p, out_dir).replace("\\", "/")
                parts = rel.split("/")
                g = ({"files": "downloads"}.get(folder, folder) if folder != "pages" else
                     "raw" if n.lower().endswith((".html", ".htm")) else "clean")
                groups[g].append({"path": rel, "name": n, "link": parts[1] if len(parts) > 2 else "",
                                  "size": os.path.getsize(p), "text": n.lower().endswith(TEXT_EXT)})
    return groups


def safe_path(out_dir, rel):
    p = os.path.realpath(os.path.join(out_dir, rel))
    return p if p.startswith(os.path.realpath(out_dir) + os.sep) and os.path.isfile(p) else None


def run_dir(name):
    r = RUNS.get(name)
    if r:
        return r["out_dir"]
    p = os.path.join(OUT, slug(name, 200))                       # runs from an earlier server start
    return p if os.path.isdir(p) else None


def status(name):
    r = RUNS.get(name)
    d = run_dir(name)
    if not d:
        return {"error": "unknown run"}
    lp = os.path.join(d, "run.log")
    log = open(lp, encoding="utf-8", errors="replace").read() if os.path.isfile(lp) else ""
    if r:                                                          # started by this server
        running, cmd, secs = r["proc"].poll() is None, r["cmd"], round(time.time() - r["started"])
    else:                                                          # from History (earlier start or command line)
        m = meta_of(d)
        end = os.path.getmtime(lp) if os.path.isfile(lp) else m.get("started", 0)
        running, cmd, secs = False, m.get("cmd", ""), max(0, round(end - m.get("started", end)))
    out = {"name": name, "running": running, "log": log[-20000:], "cmd": cmd, "seconds": secs, "body": meta_of(d).get("body"),
           "stopped": bool(r and r.get("stopped"))}
    out.update(read_report(d))
    sp = os.path.join(d, "input", "sources.json")                    # topic search: relevance score and source check per link
    try:
        out["sources"] = json.load(open(sp, encoding="utf-8")) if os.path.isfile(sp) else {}
    except Exception:
        out["sources"] = {}
    out["health"] = {} if running else health_of(d)                   # checked once the run has finished
    return out


SOFT_BLOCK = ("access denied", "captcha", "enable javascript", "verify you are human", "are you a robot",
              "request blocked", "403 forbidden", "unusual traffic", "checking your browser")
MOJIBAKE = re.compile(r"à¤|à¥|Ã¢|â€|Ã[\x80-\xbf]")


def plain(md):
    """Visible text of a Markdown file: links, images and markup removed."""
    md = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", md)
    md = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", md)
    return re.sub(r"[#*_>`|\-]+", " ", md)


def health_of(out_dir):
    """Automatic checks per link, from the files a run saved:
    empty page · soft block (200 OK but the text says blocked) · broken text (encoding) · fake file (not what its name says)."""
    flags = {}
    groups = list_files(out_dir)
    texts = {}
    for f in groups["clean"]:
        if f["name"].endswith((".md", ".txt")) and f["link"]:
            try:
                with open(os.path.join(out_dir, f["path"]), encoding="utf-8", errors="replace") as h:
                    texts.setdefault(f["link"], []).append(h.read(300_000))
            except OSError:
                pass
    for lid, docs in texts.items():
        txt = " ".join(" ".join(plain(d).split()) for d in docs)
        low = txt.lower()
        out = []
        if len(txt) < 200:
            out.append("empty page")
        if len(txt) < 3000 and any(p in low for p in SOFT_BLOCK):
            out.append("soft block?")
        if len(MOJIBAKE.findall(txt)) > 3 or txt.count("�") > 5:
            out.append("broken text (encoding)")
        if out:
            flags[lid] = out
    for f in groups["downloads"]:
        ext = os.path.splitext(f["name"])[1].lower()
        try:
            with open(os.path.join(out_dir, f["path"]), "rb") as h:
                head = h.read(512)
        except OSError:
            continue
        bad = check_file("x" + ext, head, "") if head else ""            # same check run.py makes before saving
        if bad or f["size"] == 0:
            msg = f"fake file: {f['name']}" if f["size"] else f"empty file: {f['name']}"
            flags.setdefault(f["link"], []).append(msg)
    return flags


def link_log(out_dir, lid):
    """The run.log lines that belong to one link (from 'L00x url' to the next link)."""
    p, out, on = os.path.join(out_dir, "run.log"), [], False
    if not os.path.isfile(p):
        return out
    for line in open(p, encoding="utf-8", errors="replace"):
        t = re.sub(r"^\[\d\d:\d\d:\d\d\]\s?", "", line.rstrip())
        if re.match(r"^L\d{3} https?://", t):
            on = t.startswith(lid + " ")
        elif on:
            out.append(t.strip())
    return out


ENGINE_NAME = {"crawl4ai": "Crawl4AI", "playwright": "Playwright", "scrapling": "Scrapling"}
try:
    from run import check_file                                     # the file-type check (first bytes) run.py uses
except Exception:
    check_file = lambda url, body, ctype: ""


def reason(rep, log, health, tried):
    """A few plain sentences: what happened to this link and why, for a person reading the result."""
    res, det, txt = (rep.get("result") or "").lower(), rep.get("detail") or "", "\n".join(log)
    out = []
    m = re.search(r"classifier: (\w+) because (.*)", txt)
    if m:
        out.append(f"First a quick check of the page decided the engine: {m[2]}, so it chose {ENGINE_NAME.get(m[1], m[1])}.")
    for h in re.findall(r"hand-off: (.*)", txt):
        out.append("Hand-off: " + h.replace("->", "→") + ".")
    if "Crawl4AI got no page" in txt:
        out.append("Crawl4AI opened the page but returned nothing, so the pipeline tried again with Scrapling, which is also a full browser and works on normal sites too.")
    dm = re.search(r"depth (\d+), up to (\d+) pages", txt)
    pm = re.search(r"(\d+) pages?, (\d+) file links?, (\d+) files?", det)
    if res == "login skipped":
        out.append("This is a login page. A window opened for you to sign in, and it was closed without signing in, so nothing behind the login was scraped. Not an error.")
    elif res == "login failed":
        out.append(f"The username and password from the Playwright settings were typed in, but the login did not work: {det}.")
    elif res == "login":
        out.append("This is a login page and nobody signed in. Turn on 'Let me sign in' (engine settings, Playwright) to sign in yourself in a window.")
    elif res == "bot wall":
        out.append("The site showed a bot check (challenge page) instead of content. The pipeline does not force its way past these on its own.")
    elif res == "refused" or "http 4" in res:
        out.append(f"The site refused the request ({det or res}). Usually it blocks scrapers or the page needs access rights.")
    elif res == "dead link":
        out.append(f"The site could not be reached ({det}). The address may be wrong or the site down.")
    elif "certificate" in res:
        out.append(f"The site's security certificate is broken ({det}). A normal browser would warn too, so the pipeline stopped.")
    elif res == "error" and "TargetClosed" in det and "sign in" in txt:
        out.append("The sign-in window was closed without signing in, so this login page was skipped. Not a real error (newer runs show it as 'login skipped').")
    elif res == "error":
        out.append(f"Something broke while working on this link: {det}.")
    elif res == "no page":
        out.append("No usable page came back: the browser got an empty page or almost no text.")
    if pm:
        pages, fl, fs = map(int, pm.groups())
        d = int(dm[1]) if dm else 0
        out.append(f"Depth {d}: " + ("only the address itself was opened." if d == 0 else
                   f"the address plus pages it links to on the same site, {d} level{'s' if d > 1 else ''} deep (up to {dm[2]} pages).")
                   + f" Pages visited: {pages}.")
        if fl == 0:
            out.append("No file links (PDF, Excel, Word...) were found on the visited pages.")
        else:
            out.append(f"{fl} file link{'s' if fl > 1 else ''} found, {fs} saved." +
                       ("" if fs >= fl else " The rest were duplicates, too big, not real files, or failed to download; see Links tried."))
    if "time limit" in det:
        out.append("It stopped because the time limit per link ran out; raise Time limit to let it finish.")
    if "429" in txt:
        out.append("The site said 'too many requests' (429) at some point, so the pipeline slowed down and retried.")
    for h in health:
        if h == "empty page" and "cloudflare" in txt.lower():
            out.append("Cloudflare challenge passed: the page behind it only says 'you got through', so it has very little text. That is the expected result.")
        elif h == "empty page":
            out.append("Warning: the saved page has very little text. It may need JavaScript, a login, or it showed a block message instead of content.")
        elif h.startswith(("fake file", "empty file")):
            out.append(f"Warning: {h}. The file's content is not what its name says (often an error page saved as .pdf).")
        elif h == "soft block?":
            out.append("Warning: the page loaded but its text says access is blocked or denied.")
        elif h.startswith("broken text"):
            out.append("Warning: the text has garbled characters (wrong encoding).")
    if not out:
        out.append(det or "Still working on this link.")
    return out


def link_detail(name, lid):
    """One link of a run: its report row, its output files, and every URL it fetched or tried (from the manifest)."""
    d = run_dir(name)
    if not d:
        return {"error": "unknown run"}
    rep = next((r for r in read_report(d)["report"] if r.get("link_id") == lid), {})
    files = {g: [f for f in items if f["link"] == lid] for g, items in list_files(d).items()}
    tried, man = [], os.path.join(d, "manifest.csv")
    if os.path.isfile(man):
        with open(man, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r["link_id"] == lid:
                    tried.append({"url": r["source_url"], "kind": r["kind"], "tool": r["tool"], "status": r["status"],
                                  "file": r["saved_file"].replace("\\", "/")})
    if not rep.get("url"):
        m = re.search(r"^(?:\[[\d:]+\] )?" + lid + r" (https?://\S+)", open(os.path.join(d, "run.log"), encoding="utf-8", errors="replace").read(), re.M)             if os.path.isfile(os.path.join(d, "run.log")) else None
        rep = {**rep, "url": m[1] if m else ""}
    return {"id": lid, "url": rep.get("url", ""), "result": rep.get("result", ""), "detail": rep.get("detail", ""),
            "files": files, "tried": tried, "health": health_of(d).get(lid, []),
            "reason": reason(rep, link_log(d, lid), health_of(d).get(lid, []), tried)}


def delete_run(name):
    d = run_dir(name)
    r = RUNS.get(name)
    if not d or (r and r["proc"].poll() is None):
        return False                                               # unknown, or still running
    if os.path.realpath(os.path.dirname(d)) != os.path.realpath(OUT):
        return False                                               # only folders directly inside out/
    import shutil
    if os.path.isjunction(d) or os.path.islink(d):                  # an older run linked in from another folder
        shutil.rmtree(os.path.realpath(d), ignore_errors=True)       # its data, then the link
        os.rmdir(d) if os.path.isjunction(d) else os.unlink(d)
    else:
        shutil.rmtree(d, ignore_errors=True)
    RUNS.pop(name, None)
    return True


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, obj, ctype="application/json"):
        body = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")                 # the browser always gets the latest page code
        self.end_headers()
        self.wfile.write(body)

    def file(self, path, ctype):
        try:
            with open(path, "rb") as f:
                self.send(200, f.read(), ctype)
        except OSError:
            self.send(404, {"error": "not found"})

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path.startswith("/test/"):                               # our own test site for the Sign-in check (testsite.py)
            import testsite
            code, hdrs, page = testsite.handle(u.path, u.query, self.headers.get("Cookie"))
            body = page.encode()
            self.send_response(code)
            for k, v in hdrs:
                self.send_header(k, v)
            if not any(k == "Content-Type" for k, _ in hdrs):
                self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return self.wfile.write(body)
        if u.path in ("/", "/index.html"):
            return self.file(os.path.join(WEB, "index.html"), "text/html; charset=utf-8")
        if u.path == "/style.css":
            return self.file(os.path.join(WEB, "style.css"), "text/css")
        if u.path.lower() == "/rs.png":                              # the logo, top-right corner
            return self.file(os.path.join(WEB, "RS.png"), "image/png")
        if u.path == "/app.js":
            return self.file(os.path.join(WEB, "app.js"), "application/javascript")
        if u.path == "/api/status":
            return self.send(200, status(q.get("name", [""])[0]))
        if u.path == "/api/files":
            d = run_dir(q.get("name", [""])[0])
            return self.send(200, list_files(d) if d else {"error": "unknown run"})
        if u.path == "/api/file":                                    # preview or download one output file
            d = run_dir(q.get("name", [""])[0])
            p = safe_path(d, q.get("path", [""])[0]) if d else None
            if not p:
                return self.send(404, {"error": "not found"})
            ext = os.path.splitext(p)[1].lower()
            if q.get("render") and ext == ".html":
                with open(p, encoding="utf-8", errors="replace") as f:
                    html = f.read()
                base = q.get("base", [""])[0]
                if base:                                             # links and images point at the real site, links open a new tab
                    html = re.sub(r"<base\b[^>]*>", "", html, flags=re.I)
                    tag = f'<base href="{base.replace(chr(34), "%22")}" target="_blank"><meta name="referrer" content="no-referrer">'
                    html = re.sub(r"(<head[^>]*>)", lambda m: m.group(1) + tag, html, count=1, flags=re.I) if re.search(r"<head[^>]*>", html, re.I) else tag + html
                return self.send(200, html.encode("utf-8"), "text/html; charset=utf-8")
            if q.get("preview") and ext in TEXT_EXT + (".html",):
                with open(p, encoding="utf-8", errors="replace") as f:
                    return self.send(200, f.read(200_000).encode("utf-8"), "text/plain; charset=utf-8")
            return self.file(p, TYPES.get(ext, "application/octet-stream"))
        if u.path == "/api/clean":                                   # the pure text corpus of a run, both versions per page
            d = run_dir(q.get("name", [""])[0])
            cp = os.path.join(d, "clean", "corpus.jsonl") if d else ""
            if d and not os.path.isfile(cp):
                try:
                    import corpus; corpus.build(d)                    # older runs: made on first open
                except Exception as e:
                    return self.send(200, {"pages": [], "error": str(e)})
            rows = [json.loads(l) for l in open(cp, encoding="utf-8")] if os.path.isfile(cp) else []
            try:
                gem_on = "--engine-gemini" in json.load(open(os.path.join(d, "meta.json"), encoding="utf-8")).get("cmd", "")
            except (OSError, ValueError):
                gem_on = None
            return self.send(200, {"pages": rows, "gemini_on": gem_on})
        if u.path == "/api/compare_search":                          # the last search compare, if any
            import compare_relevance
            return self.send(200, compare_relevance.latest() or {})
        if u.path == "/api/ranking":                                 # every page with its score and what makes it up
            d = run_dir(q.get("name", [""])[0])
            if not d:
                return self.send(404, {"error": "unknown run"})
            try:
                import rank
                return self.send(200, rank.build(d))                  # quick (reads saved pages), always current
            except Exception as e:
                return self.send(200, {"pages": [], "error": str(e)})
        if u.path == "/api/logins":                                   # site names and usernames only, never a password
            import vault
            return self.send(200, {"sites": vault.sites(), "store": "Windows encryption (DPAPI)" if os.name == "nt" else "system keychain"})
        if u.path == "/api/runs":
            return self.send(200, {"runs": sorted(RUNS.keys(), reverse=True)})
        if u.path == "/api/link":
            return self.send(200, link_detail(q.get("name", [""])[0], q.get("id", [""])[0]))
        if u.path == "/api/models":
            return self.send(200, {"models": gemini_models()})
        if u.path == "/api/session":                                  # is a login saved for this site?
            from signin import session_path
            p = session_path(q.get("url", [""])[0])
            return self.send(200, {"saved": os.path.isfile(p), "when": os.path.getmtime(p) if os.path.isfile(p) else 0})
        if u.path == "/api/memory":                                   # for the "links at the same time" setting
            import psutil
            m = psutil.virtual_memory()
            return self.send(200, {"total_mb": m.total >> 20, "available_mb": m.available >> 20})
        if u.path == "/api/history":
            return self.send(200, {"runs": history()})
        if u.path == "/api/open":                                    # open the output folder in Windows Explorer
            d = run_dir(q.get("name", [""])[0])
            if d:
                try:
                    os.startfile(d) if os.name == "nt" else subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", d])
                except Exception:
                    pass
            return self.send(200, {"ok": True})
        return self.send(404, {"error": "not found"})

    def same_site(self):
        """Only this UI may change things: the Host must be this server (stops DNS rebinding), and a browser Origin, when
        sent, must be this server too (stops another website from posting to 127.0.0.1 in the background)."""
        ok = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}
        if self.headers.get("Host", "") not in ok:
            return False
        o = self.headers.get("Origin")
        return o is None or o.split("://", 1)[-1] in ok

    def do_POST(self):
        u = urlparse(self.path)
        if not self.same_site():
            return self.send(403, {"error": "only the pipeline page can do this"})
        n = int(self.headers.get("Content-Length", 0))
        if u.path == "/api/upload":                                   # a PDF of links, sent as raw bytes
            data = self.rfile.read(n)
            if not data.startswith(b"%PDF"):
                return self.send(400, {"error": "that file is not a PDF"})
            os.makedirs(UPLOADS, exist_ok=True)
            name = slug(os.path.splitext(parse_qs(u.query).get("filename", ["links"])[0])[0], 60) + datetime.now().strftime("_%H%M%S") + ".pdf"
            path = os.path.join(UPLOADS, name)
            with open(path, "wb") as f:
                f.write(data)
            return self.send(200, {"path": path, "name": name})
        body = json.loads(self.rfile.read(n) or "{}")
        if u.path == "/api/logins":                                   # save one site's login (encrypted, see vault.py)
            import vault
            try:
                site = vault.put(body.get("site", ""), (body.get("user") or "").strip(), body.get("password") or "")
            except Exception as e:
                return self.send(400, {"error": str(e)})
            return self.send(200, {"saved": site, "sites": vault.sites()})
        if u.path == "/api/logins/delete":
            import vault
            vault.remove(body.get("site", ""))
            return self.send(200, {"sites": vault.sites()})
        if u.path == "/api/compare_search":                           # LangSearch vs Tavily on the same topics (compare_relevance.py)
            topics = [t.strip() for t in body.get("topics", []) if t.strip()][:5]
            if not topics:
                return self.send(400, {"error": "give one or more topics"})
            r = subprocess.run([sys.executable, os.path.join(HERE, "compare_relevance.py"), *topics], capture_output=True, text=True,
                               timeout=900, cwd=HERE, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
            try:
                return self.send(200, json.loads(r.stdout.strip().splitlines()[-1]))
            except Exception:
                return self.send(500, {"error": (r.stderr or r.stdout)[-400:]})
        if u.path == "/api/blockers":                                 # blocker test: what stands between us and these sites
            urls = [x.strip() for x in body.get("urls", []) if x.strip().startswith(("http://", "https://"))][:10]
            if not urls:
                return self.send(400, {"error": "give one or more web addresses"})
            r = subprocess.run([sys.executable, os.path.join(HERE, "blockers.py"), *urls], capture_output=True, text=True,
                               timeout=600, cwd=HERE, env=dict(os.environ, PYTHONIOENCODING="utf-8"))
            try:
                return self.send(200, json.loads(r.stdout.strip().splitlines()[-1]))
            except Exception:
                return self.send(500, {"error": (r.stderr or r.stdout)[-400:]})
        if u.path == "/api/robots":                                   # Disallow rules per site, to pick from
            return self.send(200, {"sites": robots_rules(body.get("urls", [])[:30])})
        if u.path == "/api/run":
            if not body.get("mode"):
                return self.send(400, {"error": "choose an input"})
            if body["mode"] == "topic" and not body.get("topic"):
                return self.send(400, {"error": "enter a topic"})
            if body["mode"] == "urls" and not any((x or "").strip() for x in body.get("urls", [])):
                return self.send(400, {"error": "enter at least one URL"})
            if body["mode"] == "pdf" and not os.path.isfile(body.get("pdf", "")):
                return self.send(400, {"error": "PDF file not found"})
            try:
                return self.send(200, {"name": start_run(body)})
            except Exception as e:
                return self.send(500, {"error": f"{type(e).__name__}: {e}"})
        if u.path == "/api/signin":                                   # opens a browser window to sign in, the session is saved
            url = (body.get("url") or "").strip()
            if not url.startswith(("http://", "https://")):
                return self.send(400, {"error": "enter the address of the site first"})
            subprocess.Popen([sys.executable, os.path.join(HERE, "signin.py"), url], cwd=HERE)
            return self.send(200, {"ok": True})
        if u.path == "/api/delete":
            return self.send(200, {"ok": delete_run(body.get("name", ""))})
        if u.path == "/api/stop":
            r = RUNS.get(body.get("name"))
            if r and r["proc"].poll() is None:
                r["stopped"] = True
                if os.name == "nt":                                       # the whole tree: run.py, engines, their browsers
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(r["proc"].pid)], capture_output=True)
                else:
                    import signal
                    try:
                        os.killpg(r["proc"].pid, signal.SIGKILL)      # started in its own group, see start_run
                    except Exception:
                        r["proc"].kill()
            return self.send(200, {"ok": True})
        return self.send(404, {"error": "not found"})


if __name__ == "__main__":
    try:
        import vault
        vault.seed()                                                  # the Engine check's public test login, once
    except Exception:
        pass
    print(f"Pipeline UI on http://127.0.0.1:{PORT}  (Ctrl+C to stop)")
    try:
        import webbrowser
        webbrowser.open(f"http://127.0.0.1:{PORT}")
    except Exception:
        pass
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
