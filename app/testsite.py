"""Our own test site, served by app.py under /test/, for the Sign-in check: two login pages, two CAPTCHA pages and a
cookie wall. Everything is local and made up, so you can watch yourself sign in and solve CAPTCHAs in the window the
pipeline opens ("Let me sign in"), one window at a time from the queue.

  /test/login?n=1     login 1: user test1, password pass1 (shown on the page)
  /test/login?n=2     login 2: user test2, password pass2
  /test/captcha?n=1   a distorted text CAPTCHA (a fresh code on every visit)
  /test/captcha?n=2   another one
  /test/cookies       a cookie wall: the article is only added to the page after a button in the banner is clicked
  /test/reset         forgets every sign-in and solved CAPTCHA (the chip calls it, so each check starts from zero)

Each page sets its own cookie (auth1, auth2, cap1, cap2), so two logins on one site are really two logins. The cookie
value carries a token that /test/reset renews: sessions saved by an earlier check no longer count.
"""
import base64, html, random, secrets, string
from urllib.parse import parse_qs

TOKEN = secrets.token_hex(8)
CODES = {}                                   # CAPTCHA n -> the code currently shown
USERS = {"1": ("test1", "pass1"), "2": ("test2", "pass2")}
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I: a person should be able to read it

PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>body{{font:15px/1.5 system-ui,Segoe UI,Arial,sans-serif;max-width:640px;margin:40px auto;padding:0 16px;color:#1a1a17;background:#faf9f6}}
.box{{background:#fff;border:1px solid #e3e0d8;border-radius:10px;padding:20px 22px}}h1{{font-size:20px;margin:0 0 6px}}
input{{display:block;width:100%;box-sizing:border-box;padding:8px 10px;margin:4px 0 12px;border:1px solid #ccc;border-radius:6px;font:inherit}}
button{{padding:8px 16px;border:0;border-radius:6px;background:#0f6b5c;color:#fff;font:inherit;cursor:pointer}}
.hint{{color:#6e6b63;font-size:13px}}.err{{color:#c2410c;font-weight:600}}
#cookie-banner{{position:fixed;inset:auto 0 0 0;background:#fff;border-top:2px solid #0f6b5c;padding:16px;box-shadow:0 -8px 24px rgba(0,0,0,.12)}}
#cookie-banner button{{margin-right:8px}}#cookie-banner button.ghost{{background:#fff;color:#0f6b5c;border:1px solid #0f6b5c}}</style>
</head><body><div class="box">{body}</div></body></html>"""

ARTICLE = ("<p>This is the protected text of the Sign-in check. If it is in the scraped Markdown, the pipeline got "
           "past the {what}.</p><p>Sample data: GDP growth 6.8%, inflation 4.2%, unemployment 3.1%.</p>")


def _cookies(header):
    out = {}
    for part in (header or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k:
            out[k] = v
    return out


def _captcha_svg(code):
    """The code drawn with a random angle, size and colour per character, crossing lines and dots."""
    w, h = 240, 80
    parts = [f'<rect width="{w}" height="{h}" fill="#f3f1ea"/>']
    for _ in range(5):
        parts.append(f'<line x1="{random.randint(0, w)}" y1="{random.randint(0, h)}" x2="{random.randint(0, w)}" '
                     f'y2="{random.randint(0, h)}" stroke="#{random.randint(0x777777, 0xbbbbbb):06x}" stroke-width="{random.choice((1, 2))}"/>')
    for _ in range(120):
        parts.append(f'<circle cx="{random.randint(0, w)}" cy="{random.randint(0, h)}" r="1" fill="#{random.randint(0x888888, 0xcccccc):06x}"/>')
    x = 22
    for ch in code:
        y, rot, size = random.randint(46, 60), random.randint(-28, 28), random.randint(30, 40)
        parts.append(f'<text x="{x}" y="{y}" font-family="Georgia,serif" font-weight="700" font-size="{size}" '
                     f'fill="#{random.randint(0x101010, 0x555555):06x}" transform="rotate({rot} {x + 10} {y - 12})">{ch}</text>')
        x += random.randint(36, 42)
    parts.append(f'<path d="M0 {random.randint(30, 50)} Q {w / 2} {random.randint(0, h)} {w} {random.randint(30, 50)}" '
                 f'stroke="#555" stroke-width="2" fill="none"/>')
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}">{"".join(parts)}</svg>'
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()


def handle(path, query, cookie_header):
    """(status, extra headers, html) for a /test/ address."""
    global TOKEN
    q = {k: v[0] for k, v in parse_qs(query).items()}
    jar = _cookies(cookie_header)
    n = q.get("n", "1") if q.get("n") in ("1", "2") or (path == "/test/captcha" and q.get("n") == "9") else "1"   # 9: CAPTCHA test
    page = lambda title, body: PAGE.format(title=html.escape(title), body=body)

    if path == "/test/reset":
        TOKEN = secrets.token_hex(8); CODES.clear()
        return 200, [("Content-Type", "application/json")], '{"ok": true}'

    if path == "/test/login":
        user, pw = USERS[n]
        if jar.get(f"auth{n}") == TOKEN:
            return 200, [], page(f"Members area {n}", f"<h1>Members area {n}</h1><p class='hint'>Signed in as {user}.</p>"
                                 + ARTICLE.format(what=f"login {n}"))
        err = ""
        if "user" in q:
            if (q.get("user"), q.get("pass")) == (user, pw):
                return 303, [("Location", f"/test/login?n={n}"), ("Set-Cookie", f"auth{n}={TOKEN}; Path=/; HttpOnly; SameSite=Lax")], ""
            err = "<p class='err'>Wrong username or password.</p>"
        return 200, [], page(f"Sign in {n}", f"""<h1>Sign in ({n} of 2)</h1>{err}
<form method="get" action="/test/login"><input type="hidden" name="n" value="{n}">
<label>Username<input name="user" autocomplete="off"></label><label>Password<input type="password" name="pass"></label>
<button type="submit">Sign in</button></form>
<p class="hint">Test login: username <b>{user}</b>, password <b>{pw}</b>. Made up, for this check only.</p>""")

    if path == "/test/captcha":
        if jar.get(f"cap{n}") == TOKEN:
            return 200, [], page(f"Report {n}", f"<h1>Report {n}</h1>" + ARTICLE.format(what=f"CAPTCHA {n}"))
        err = ""
        if "code" in q:
            if CODES.get(n) and q["code"].strip().upper() == CODES[n]:
                return 303, [("Location", f"/test/captcha?n={n}"), ("Set-Cookie", f"cap{n}={TOKEN}; Path=/; HttpOnly; SameSite=Lax")], ""
            err = "<p class='err'>Not quite, here is a new one.</p>"
        CODES[n] = "".join(random.choice(ALPHABET) for _ in range(5))
        return 200, [], page(f"Verify {n}", f"""<h1>Quick check ({n} of 2)</h1><p class="hint">Type the characters you see to open report {n}.</p>{err}
<img id="captcha" alt="captcha" src="{_captcha_svg(CODES[n])}" width="240" height="80">
<form method="get" action="/test/captcha"><input type="hidden" name="n" value="{n}">
<input name="captcha_code" style="display:none"><input name="code" autocomplete="off" placeholder="5 characters" maxlength="8" autofocus>
<button type="submit">Verify</button></form>""")

    if path == "/test/cookies":
        return 200, [], page("Cookie wall", f"""<h1>Cookie wall</h1><p class="hint">The article below is only put on the page after a button in the cookie banner is clicked.</p>
<div id="article"></div>
<div id="cookie-banner" class="cookie-consent"><p>We use cookies to run this site.</p>
<button onclick="ok('accepted all')">Accept all</button><button class="ghost" onclick="ok('necessary only')">Necessary only</button></div>
<script>function ok(how){{document.getElementById('cookie-banner').remove();
document.getElementById('article').innerHTML={ARTICLE.format(what="cookie wall")!r}+'<p class="hint">Banner answer: '+how+'.</p>';}}</script>""")

    return 404, [], page("Not found", "<h1>Not found</h1>")
