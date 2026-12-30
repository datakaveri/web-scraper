"""Sign in yourself before a run: opens a browser window on the address, you sign in (and click through a Cloudflare
check if one shows), then close the window. The session is saved in out/_sessions/<site>.json and every engine of
every later run uses it (Playwright, Crawl4AI and Scrapling). The pipeline never sees or types your password here.

    python signin.py https://site/login
"""
import os, re, sys, time
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
SESSIONS = os.path.join(HERE, "..", "output", "_sessions")


def session_path(url):
    return os.path.join(SESSIONS, re.sub(r"[^\w.\-]+", "_", urlsplit(url).netloc) + ".json")


def main(url):
    from playwright.sync_api import sync_playwright
    os.makedirs(SESSIONS, exist_ok=True)
    path = session_path(url)
    with sync_playwright() as p:
        b = p.chromium.launch(headless=False)
        ctx = b.new_context(storage_state=path if os.path.exists(path) else None)
        page = ctx.new_page(); page.goto(url)
        print(f"sign in to {urlsplit(url).netloc} in the window, then close it", flush=True)
        t_end, saved = time.monotonic() + 600, False
        while not page.is_closed() and time.monotonic() < t_end:
            try:
                if not page.locator("input[type=password]").count():  # off the sign-in form: keep the session
                    ctx.storage_state(path=path); saved = True
                page.wait_for_timeout(1500)
            except Exception:
                break
        try:
            b.close()
        except Exception:
            pass
    print("session saved: " + path if saved else "window closed on the sign-in form, nothing saved", flush=True)


if __name__ == "__main__":
    main(sys.argv[1])
