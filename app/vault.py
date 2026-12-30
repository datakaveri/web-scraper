"""Per-site usernames and passwords, encrypted on disk.

Windows: DPAPI (the same protection Windows uses for saved browser passwords). Only this Windows user on this PC can
decrypt the file; copied to another PC or user it is unreadable. Linux / macOS: the system keychain through the
`keyring` package (Secret Service / Keychain). Without either, nothing is stored: plain text is never written.

The whole vault (site names too) is one encrypted blob. Passwords are never logged, never sent to the browser page and
never written into run folders; run.py reads one site's login at the moment it signs in to that site.
"""
import base64, json, os, sys
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
PATH = os.path.join(HERE, "..", "logins.vault")
ENTROPY = b"scraping-pipeline-logins-v1"          # extra key material: other programs using DPAPI for this user cannot open it


def _host(s):
    s = s.strip().lower()
    h = urlsplit(s if "://" in s else "https://" + s).hostname or ""
    return h.removeprefix("www.")


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def _blob(b):
        buf = ctypes.create_string_buffer(b, len(b))
        return _Blob(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    def _call(fn, data):
        src, _keep = _blob(data)
        ent, _keep2 = _blob(ENTROPY)
        out = _Blob()
        if not fn(ctypes.byref(src), None, ctypes.byref(ent), None, None, 0x1, ctypes.byref(out)):   # 0x1 = no UI
            raise OSError("Windows could not encrypt or decrypt the login vault")
        try:
            return ctypes.string_at(out.pbData, out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(out.pbData)

    def _protect(b):
        return _call(lambda s, d, e, r, p, f, o: ctypes.windll.crypt32.CryptProtectData(s, d, e, r, p, f, o), b)

    def _unprotect(b):
        return _call(lambda s, d, e, r, p, f, o: ctypes.windll.crypt32.CryptUnprotectData(s, None, e, r, p, f, o), b)

    def _load():
        if not os.path.isfile(PATH):
            return {}
        return json.loads(_unprotect(base64.b64decode(open(PATH, "rb").read())))

    def _save(d):
        tmp = PATH + ".tmp"
        with open(tmp, "wb") as f:
            f.write(base64.b64encode(_protect(json.dumps(d).encode())))
        os.replace(tmp, PATH)
else:
    def _kr():
        try:
            import keyring
            return keyring
        except ImportError:
            raise OSError("no safe place to store passwords: install the keyring package (pip install keyring)")

    def _load():
        v = _kr().get_password("scraping-pipeline", "logins")
        return json.loads(v) if v else {}

    def _save(d):
        _kr().set_password("scraping-pipeline", "logins", json.dumps(d))


def sites():
    """Site names and usernames only, never passwords (this is what the page sees)."""
    try:
        return [{"site": h, "user": v["user"]} for h, v in sorted(_load().items())]
    except Exception:
        return []


def put(site, user, password):
    h = _host(site)
    if not h or not user or not password:
        raise ValueError("site, username and password are all needed")
    d = _load(); d[h] = {"user": user, "pass": password}; _save(d)
    return h


def remove(site):
    d = _load(); d.pop(_host(site), None); _save(d)


def get(url):
    """(user, password) for this address: its own site, or a parent site (login for example.org also on www.example.org)."""
    try:
        d = _load()
    except Exception:
        return None
    h = _host(url)
    x = h
    while x:                                                       # the site itself, or a parent: example.org also on www.example.org
        if x in d:
            return d[x]["user"], d[x]["pass"]
        x = x.partition(".")[2] if x.count(".") > 1 else ""
    same = [k for k in d if _base(k) == _base(h)]                  # a sibling: saved for login.example.org, used on portal.example.org
    if len(same) == 1:
        return d[same[0]]["user"], d[same[0]]["pass"]
    return None


SECOND = {"gov", "nic", "ac", "co", "org", "net", "edu", "res", "com", "ernet"}   # gov.in, co.uk, ac.in ...


def _base(h):
    """The registered name: niti.gov.in -> niti.gov.in, portal.niti.gov.in -> niti.gov.in, a.b.example.org -> example.org."""
    p = h.split(".")
    n = 3 if len(p) >= 3 and p[-2] in SECOND and len(p[-1]) == 2 else 2
    return ".".join(p[-n:])


DEFAULTS = [("the-internet.herokuapp.com", "tomsmith", "SuperSecretPassword!")]   # the public test login of Engine check


def seed():
    """Adds the default test login once. Removed later, it stays removed (the marker file remembers)."""
    mark = os.path.join(HERE, "..", "logins.seeded")
    if os.path.exists(mark):
        return
    try:
        have = {s["site"] for s in sites()}
        for site, user, pw in DEFAULTS:
            if site not in have:
                put(site, user, pw)
        open(mark, "w").write("default test logins added once")
    except Exception:
        pass


if __name__ == "__main__":
    if sys.argv[1:2] == ["list"]:
        for s in sites():
            print(s["site"], s["user"])
