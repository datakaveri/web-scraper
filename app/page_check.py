"""One page check shared by every engine (no packages needed, so each engine env can import it):
what kind of page is this HTML (Cloudflare challenge, login form, search box), and which file links does it have."""
import re
import time
from urllib.parse import urljoin, urlsplit

CHALLENGE_TITLES = ("just a moment", "attention required", "verify you are human", "checking your browser")
SEARCH_RE = re.compile(r"<input[^>]+(type\s*=\s*[\"']?search|name\s*=\s*[\"']?(q|query|search|term|keys)\b|placeholder\s*=\s*[\"'][^\"']*search)", re.I)
LOGOUT_RE = re.compile(r"(log|sign)[-_]?(out|off)\b|/exit\b|/logoff", re.I)   # links never followed: they end the login


def scroll(page, steps):
    """Auto-scroll a Playwright page: pages that load more as you scroll (feeds, results, lists) only have their later items
    in the HTML after this. Scrolls to the bottom, waits, and stops when nothing new loads or after `steps` scrolls."""
    if not steps:
        return 0
    n = 0
    for n in range(1, int(steps) + 1):
        try:
            h = page.evaluate("document.documentElement.scrollHeight")
            page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
            page.wait_for_timeout(900)
            if page.evaluate("document.documentElement.scrollHeight") == h:   # nothing new came in
                break
        except Exception:
            break
    try:
        page.evaluate("window.scrollTo(0, 0)")
    except Exception:
        pass
    return n


def proxy_parts(proxy):
    """'http://user:pass@host:port' -> {'server': 'http://host:port', 'username': .., 'password': ..} for the browsers."""
    if not proxy:
        return None
    u = urlsplit(proxy if "://" in proxy else "http://" + proxy)
    out = {"server": f"{u.scheme}://{u.hostname}" + (f":{u.port}" if u.port else "")}
    if u.username:
        out.update(username=u.username, password=u.password or "")
    return out


PRIORITY_WORDS = "dataset, datasets, data, catalog, catalogue, download, resources, files, reports, publications, documents, models, use cases, statistics, api"
LOW_RE = re.compile(r"faq|contact|about|career|jobs|team|leadership|people|privacy|terms|policy|cookie|disclaimer|sitemap|press|media|"
                    r"news|blog|event|login|sign-?in|register|feedback|help|support|accessibility", re.I)


SKIP_WORDS = ("about, about us, contact, contact us, faq, faqs, sitemap, privacy, privacy policy, terms, terms of service, "
              "terms of use, terms and conditions, disclaimer, cookie policy, accessibility, careers, jobs, press, leadership, "
              "team, our team, feedback, help, logout")


def skip_link(url, text="", skip=()):
    """The skip word that matches this link (its last address part, or its whole text), else ''.
    /contact-us, /privacy-page, /about-iudx and a link reading 'FAQ' are skipped; /data/about-x/report.pdf is not."""
    if not skip:
        return ""
    seg = [x for x in urlsplit(url).path.lower().split("/") if x]
    norm = lambda s: re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()
    last, t = norm(re.sub(r"\.(html?|php|aspx?|jsp)$", "", seg[-1]) if seg else ""), norm(text)
    for w in skip:
        for x in (last, t):
            if x and (x == w or x.startswith(w + " ") or x.replace(" ", "") == w.replace(" ", "")):
                return w
    return ""


def words(s):
    """'datasets, use cases' -> ['datasets', 'use cases'] (lowercase, no blanks)."""
    return [w.strip().lower() for w in (s or "").split(",") if w.strip()]


def link_score(url, text="", prio=()):
    """Higher = crawl sooner. +3 per priority word in the address or the link text, -2 for FAQ/contact/about-type pages."""
    p = urlsplit(url)
    hay = (p.path + " " + p.query).lower().replace("-", " ").replace("_", " ") + " " + (text or "").lower()
    flat = hay.replace(" ", "")
    s = sum(3 for w in prio if w in hay or w.replace(" ", "") in flat)   # "use cases" also matches /usecases
    if LOW_RE.search(p.path) or (text and LOW_RE.fullmatch((text or "").strip())):
        s -= 2
    return s


POPUP_JS = r"""() => {
  // a popup over the page (welcome tip, newsletter, notice): press its close control. Cookie banners are handled apart.
  const CLOSE = /^\s*(close|×|✕|x|skip|skip tour|no,? thanks|not now|maybe later|got it|dismiss|ok|okay|continue to (site|website)|cancel)\s*$/i;
  let n = 0;
  for (const m of document.querySelectorAll('[role=dialog],[aria-modal=true],.modal.show,.ant-modal-wrap,[class*=popup],[class*=Popup],[class*=lightbox]')) {
    const r = m.getBoundingClientRect(); if (!r.width || !r.height || getComputedStyle(m).display === 'none') continue;
    if (/cookie|consent|gdpr/i.test(m.className + ' ' + (m.id || ''))) continue;
    const btn = [...m.querySelectorAll('button,[role=button],a,[aria-label],span,i')].find(b =>
      /close|dismiss/i.test(b.getAttribute('aria-label') || '') || /(^|\s|-)close(\s|$|-)/i.test(typeof b.className === 'string' ? b.className : '') || CLOSE.test(b.innerText || ''));
    if (btn) { btn.click(); n++; }
  } return n; }"""


def close_popups(page):
    """Close popups over the page (a welcome tip, newsletter box, notice) so clicks reach the page. Returns how many."""
    try:
        n = page.evaluate(POPUP_JS)
        if not n and page.locator("[role=dialog]:visible, [aria-modal=true]:visible, .ant-modal-wrap:visible").count():
            page.keyboard.press("Escape"); n = 1
        if n:
            page.wait_for_timeout(600)
        return n
    except Exception:
        return 0


def is_logout(url):
    return bool(LOGOUT_RE.search(url or ""))


PASSWORD_RE = re.compile(r"<input[^>]+type\s*=\s*[\"']?password", re.I)
LINK_RE = re.compile(r"""\b(?:href|src|data-src|data)\s*=\s*["']([^"'#]+)""", re.I)    # a, img, video, source, audio, embed, object


def title(html):
    m = re.search(r"<title[^>]*>(.*?)</title>", html[:60000], re.I | re.S)
    return " ".join((m[1] if m else "").split()).lower()


def is_aws_check(html):
    """AWS WAF's browser check (http 202, empty page + challenge.js): a real browser passes it by itself in a few seconds,
    gets the aws-waf-token cookie and reloads. Not a CAPTCHA, not Cloudflare."""
    return "AwsWafIntegration" in html or ".token.awswaf.com/" in html


def same_page(url):
    """One key for addresses that are the same page: site.gov, site.gov/, site.gov/#main, HTTP://Site.gov/ -> one."""
    u = urlsplit(url.strip())
    return f"{u.netloc.lower()}{u.path.rstrip('/') or ''}" + (f"?{u.query}" if u.query else "")


def pass_aws(page, seconds=30):
    """Playwright page on AWS's check: wait until the browser has passed it and the real page is loaded. True if it was one."""
    try:
        if not is_aws_check(page.content()):
            return False
    except Exception:                                                     # the check is already reloading the page
        pass
    end, good = time.monotonic() + seconds, 0
    while time.monotonic() < end:
        page.wait_for_timeout(1000)
        try:
            ok = not is_aws_check(page.content()) and len(page.inner_text("body")) > 200
        except Exception:                                                 # mid-reload: try again
            ok = False
        good = good + 1 if ok else 0
        if good >= 2:                                                     # the real page, and it stayed (no more reloads)
            try:
                page.wait_for_load_state("networkidle", timeout=8000)
            except Exception:
                pass
            return True
    return True


def is_challenge(html):
    return any(c in title(html) for c in CHALLENGE_TITLES) or "cf_chl_opt" in html or 'id="challenge-form"' in html


# Cloudflare Turnstile is left out on purpose: it is Cloudflare's check, Scrapling solves it (TURNSTILE_RE), never a person
TURNSTILE_RE = re.compile(r"cf-turnstile|challenges\.cloudflare\.com/turnstile", re.I)
CAPTCHA_RE = re.compile(r"g-recaptcha|google\.com/recaptcha|recaptcha/api|h-captcha|hcaptcha\.com|"
                        r"captcha-delivery\.com|geo\.captcha|funcaptcha|arkoselabs|"
                        r"<img[^>]+(?:id|src|alt|class|name)\s*=\s*[\"'][^\"']*captcha|<input[^>]+name\s*=\s*[\"'][^\"']*captcha", re.I)


def has_turnstile(html):
    return bool(TURNSTILE_RE.search(html))


def has_captcha(html):
    """A CAPTCHA on the page (reCAPTCHA, hCaptcha, Turnstile, DataDome, Arkose, or an image + text box). It is never solved
    by the pipeline: with 'Let me sign in' on, a window opens and a person solves it, the session is saved."""
    return bool(CAPTCHA_RE.search(html))


# Cookie and consent banners: click so the page can be read. 'reject' (default) prefers Reject / Necessary only and falls
# back to Accept when there is no other button; 'accept' clicks Accept all. Runs in the page (all three engines).
COOKIE_JS = r"""(mode) => {
  const words = {necessary: /^(only (necessary|essential)|necessary only|essential only|use necessary cookies only|allow (only )?(necessary|essential)( cookies)?( only)?|accept (only )?(necessary|essential|required)( cookies)?( only)?|confirm my choices|save (my )?(choices|preferences|settings))$/i,
                 reject: /^(reject( all)?( cookies)?|decline( all)?|deny( all)?|refuse( all)?|continue without accepting|no,? thanks)$/i,
                 accept: /^(accept( all)?( cookies)?|allow( all)?( cookies)?|i agree|agree|got it|ok(ay)?|i understand|i accept|consent)$/i};
  const clickable = [...document.querySelectorAll('button, a[role=button], [role=button], input[type=button], input[type=submit], a')]
    .filter(b => b.offsetParent !== null && (b.innerText || b.value || '').trim().length < 60);
  const inBanner = b => /cookie|consent|gdpr|privacy|cmp|onetrust|didomi|truste|qc-cmp|cc-window|cky/i.test(
      (b.closest('[id],[class]') ? (b.closest('[id*=ookie],[class*=ookie],[id*=onsent],[class*=onsent],[id*=cmp],[class*=cmp],[id*=gdpr],[class*=gdpr],[id*=onetrust],[class*=didomi],[aria-label*=ookie],[aria-label*=onsent]') ? 'cookie' : '') : ''));
  const label = b => (b.innerText || b.value || b.getAttribute('aria-label') || '').trim().replace(/\s+/g, ' ');
  // necessary (default): necessary only, else reject, else accept all · reject: never accepts · accept: accept all
  const order = {necessary: ['necessary', 'reject', 'accept'], reject: ['necessary', 'reject'], accept: ['accept']}[mode] || ['necessary', 'reject', 'accept'];
  for (const m of order) {
    const b = clickable.find(x => inBanner(x) && words[m].test(label(x))) || clickable.find(x => m !== 'accept' && words[m].test(label(x)));
    if (b) { b.click(); return m + ': ' + label(b); }
  }
  return '';
}"""


def cookies(page, mode="necessary"):
    """Clicks the cookie banner on a Playwright page. Returns what was clicked, or '' (no banner, or mode 'off')."""
    if mode == "off":
        return ""
    try:
        got = page.evaluate(COOKIE_JS, mode)
        if got:
            page.wait_for_timeout(700)
        return got
    except Exception:
        return ""


def has_login(html):
    return bool(PASSWORD_RE.search(html))


def has_search(html):
    return bool(SEARCH_RE.search(html))


# A refusal page (short page, so a long article that mentions 'access denied' is not one): the site answered, but with no content
BLOCK_COUNTRY_RE = re.compile(r"(block(ed)?|restrict(ed)?|deny|denied) access from your (country|region|location)|"
                              r"not (available|accessible) (in|from) your (country|region|location|area)|geo-?(blocked|restricted)|"
                              r"unavailable for legal reasons|outside (of )?the (united states|u\.s\.|us)\b", re.I)
BLOCK_DENIED_RE = re.compile(r"the request could not be satisfied|you don.t have permission to access|access denied|"
                             r"sorry, you have been blocked|request (was )?(blocked|rejected)|error 1020|web page blocked|"
                             r"\b403 forbidden\b|your (ip|ip address|request) (has been|was|is) (blocked|denied)", re.I)


def blocked(html, text_chars=0):
    """'' for a normal page, else why it is a refusal page: 'site refuses visitors from your country' or 'access denied by the site'."""
    if text_chars > 2000 or not html:
        return ""
    head = title(html) + " " + re.sub(r"<[^>]+>", " ", html[:20000])
    if BLOCK_COUNTRY_RE.search(head):
        return "site refuses visitors from your country (a proxy in its country gets past this)"
    if BLOCK_DENIED_RE.search(head):
        return "access denied by the site (its firewall refused this visit)"
    return ""


def needs(html, url="", text_chars=0):
    """'cloudflare', 'login' or '' (a normal page). A password box only counts as a login wall when the page is about
    signing in (short page, or login/sign-in in the address); a small login box in the header of a full page does not."""
    if is_challenge(html):
        return "cloudflare"
    if has_captcha(html) and (text_chars < 3000 or re.search(r"captcha|verify|challenge|blocked", url + title(html), re.I)):
        return "captcha"                                                      # a CAPTCHA wall, not a small form further down

    if has_login(html) and (text_chars < 1500 or re.search(r"log-?in|sign-?in|sign-?up|register|auth|account", url, re.I)):
        return "login"
    return ""


def file_links(html, base, types):
    """Every link or embedded source whose address ends with one of the wanted endings (documents, data, images, video...)."""
    out = set()
    for h in LINK_RE.findall(html):
        u = urljoin(base, h.strip())
        if u.startswith(("http://", "https://")) and urlsplit(u).path.lower().endswith(types):
            out.add(u)
    return out
