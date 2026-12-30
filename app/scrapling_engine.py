"""Scrapling, the Cloudflare engine: one StealthySession passes the challenge once and reuses that clearance for every
page (only the first page is slow). If a login form comes after the challenge, it signs in inside the same browser
(username and password from the settings, passed in the environment, never logged), and if a challenge comes after
the login it is solved again. Starts from a saved login when there is one, and saves the session at the end.
Run by run.py in the Scrapling env (envs/scrapling).

    python scrapling_engine.py <job.json>
job.json: starts, depth, max_pages, types, out_dir, first, headless, cloudflare, idle, session, save_session,
          downloads (file addresses), download_found (also the file links it finds), files_dir, max_bytes, result

Per page: pNNN.html (raw). run.py has Crawl4AI write the Markdown from it, so every engine gives the same clean text.
Files on a Cloudflare site are fetched through this same session (the plain downloader would get the challenge).
"""
import json, os, re, sys, time
from collections import deque
from urllib.parse import urlsplit, unquote

import page_check

job = json.load(open(sys.argv[1], encoding="utf-8"))
types, out_dir, depth, max_pages = tuple(job["types"]), job["out_dir"], int(job["depth"]), int(job["max_pages"])
os.makedirs(out_dir, exist_ok=True)
USER, PASS = os.environ.get("LOGIN_USER", ""), os.environ.get("LOGIN_PASS", "")

from scrapling.fetchers import StealthySession  # noqa: E402

pages, files, failed, handoff, saved_files = [], set(), [], [], []
hosts = {urlsplit(s).netloc for s in job["starts"]}
seen = {page_check.same_page(u) for u in job["starts"]}            # same page under two addresses counts once
queue = deque((s, 0) for s in job["starts"])
state = {"signed_in": False, "tried": False}
n = int(job.get("first") or 1)


def sign_in(s):
    """page_action: runs after the challenge is solved. Signs in when the page is a login wall and a login is set."""
    def act(page):
        try:
            text = len(page.inner_text("body"))
        except Exception:
            text = 0
        if page_check.needs(page.content(), page.url, text) != "login" or not (USER and PASS) or state["tried"]:
            return
        state["tried"] = True
        print("scrapling: login form after the challenge, signing in with the username and password from the settings", flush=True)
        page.locator("input[type=email], input[type=text], input:not([type])").first.fill(USER)
        pw = page.locator("input[type=password]").first
        pw.fill(PASS); pw.press("Enter")
        page.wait_for_load_state("load", timeout=20000); page.wait_for_timeout(1500)
        if page_check.is_challenge(page.content()):                       # Cloudflare again after the login
            print("scrapling: Cloudflare challenge again after the login, solving it", flush=True)
            s._cloudflare_solver(page)
        state["signed_in"] = not page.locator("input[type=password]").count()
        print("scrapling: signed in" if state["signed_in"] else "scrapling: still on the login form after signing in", flush=True)
    return act



def after(s):
    """page_action: sign in if needed, then auto-scroll so pages that load as you scroll are complete."""
    act = sign_in(s)

    def both(page):
        page_check.cookies(page, job.get("cookies", "necessary"))
        act(page)
        page_check.scroll(page, job.get("scroll") or 0)
    return both

with StealthySession(headless=job.get("headless", True), solve_cloudflare=job.get("cloudflare", True), network_idle=job.get("idle", True),
                     **({"proxy": page_check.proxy_parts(job["proxy"])} if job.get("proxy") else {})) as s:
    if job.get("session") and os.path.exists(job["session"]):
        s.load_state(job["session"]); print("scrapling: using the saved login", flush=True)
    deadline, want = float(job.get("deadline") or 0), int(job.get("want") or 0)
    while queue and len(pages) < max_pages:
        if deadline and time.time() > deadline:
            print("scrapling: near the time limit, stopping with the pages so far", flush=True); break
        if want and len(files) >= want:                                   # found the files wanted
            print(f"scrapling: found {len(files)} file links, wanted {want}, stopping", flush=True); break
        if job.get("priority"):                                           # priority links: best score first (ties: oldest first)
            best = max(range(len(queue)), key=lambda i: (page_check.link_score(queue[i][0], queue[i][2] if len(queue[i]) > 2 else "", job["priority"]), -i))
            queue.rotate(-best); item = queue.popleft(); queue.rotate(best)
        else:
            item = queue.popleft()
        url, lv = item[0], item[1]
        try:
            r = s.fetch(url, page_action=after(s))
        except Exception as e:
            failed.append({"url": url, "error": f"{type(e).__name__}: {e}"[:200]}); continue
        html = str(r.html_content)
        text = len(str(r.get_all_text(strip=True)))
        why = page_check.blocked(html, text)
        if why:                                                           # a refusal page is not content: not saved
            failed.append({"url": url, "error": "blocked: " + why}); print(f"scrapling blocked {url}: {why}", flush=True); continue
        need = page_check.needs(html, str(r.url), text) if html.strip() else "cloudflare"
        if need == "cloudflare":                                          # still on the challenge page
            failed.append({"url": url, "error": f"still blocked by the challenge (status {getattr(r, 'status', '?')})"}); continue
        if need in ("login", "captcha"):                                  # no login set or it did not work; a CAPTCHA: a person solves it
            handoff.append({"url": str(r.url), "needs": need}); continue
        tag = f"p{n:03d}"; n += 1
        open(os.path.join(out_dir, tag + ".html"), "w", encoding="utf-8").write(html)
        found = page_check.file_links(html, str(r.url), types)
        files |= found
        pages.append({"url": str(r.url), "status": r.status, "tag": tag, "md_chars": text, "search_box": page_check.has_search(html), "file_links": sorted(found)})
        print(f"scrapling {len(pages)} {r.url} -> {r.status}, {len(found)} files", flush=True)
        if lv < depth:
            for a in r.css("a[href]"):
                h = r.urljoin(a.attrib.get("href") or "").split("#")[0]
                if h.startswith("http") and page_check.same_page(h) not in seen and urlsplit(h).netloc in hosts and not urlsplit(h).path.lower().endswith(types) and not page_check.is_logout(h) and not page_check.skip_link(h, a.text or "", job.get("skip")) and len(seen) < max_pages * 3:
                    seen.add(page_check.same_page(h)); queue.append((h, lv + 1, (a.text or "")[:80]))
    todo = list(job.get("downloads") or []) + (sorted(files) if job.get("download_found") else [])
    if todo:                                                               # files through the same session (Cloudflare clearance)
        os.makedirs(job["files_dir"], exist_ok=True)
        for u in dict.fromkeys(todo):
            try:
                resp = s.context.request.get(u, timeout=180000)
                body = resp.body()
                if len(body) > int(job.get("max_bytes") or 10**9):
                    saved_files.append({"url": u, "status": f"skipped: over the size limit ({len(body) // 1048576} MB)"}); continue
                p = os.path.join(job["files_dir"], "_" + re.sub(r"[^\w.\-]+", "_", unquote(os.path.basename(urlsplit(u).path)) or "download")[:80])
                open(p, "wb").write(body)
                saved_files.append({"url": u, "path": p, "http": resp.status, "ctype": resp.headers.get("content-type", "")})
            except Exception as e:
                saved_files.append({"url": u, "status": f"error {type(e).__name__}"})
    if job.get("save_session") and (state["signed_in"] or pages):
        try:
            s.save_state(job["save_session"])
        except Exception:
            pass

json.dump({"pages": pages, "files": sorted(files), "failed": failed, "handoff": handoff, "signed_in": state["signed_in"], "downloads": saved_files},
          open(job["result"], "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(f"done: {len(pages)} pages, {len(files)} file links, {len(failed)} failed, {len(handoff)} handed off", flush=True)
