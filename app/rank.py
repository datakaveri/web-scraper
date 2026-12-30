"""Scoring of every page in a finished run. Three separate scores, nothing mixed together:

    python rank.py <run folder>

  1. Rank       straight from the search (Jina Reranker 0-1, else Tavily's score, else the search position). Never computed from the
                page text. Link-only runs have no rank: shown as "-".
  2. Authority  0-7 by who runs the site (the address only, 15 tiers in find_sources.TIERS):
                  5 Government  4 Academic / Organisation  3 Reference  2 News  1 Blog / forum  0 Uncategorised
  3. E-A-T      0-7, the average of three pillars (Experience is left out, it cannot be measured from a page):
                  Authority  = the Authority score above
                  Expertise  = who wrote it and on what basis: author, issuing body, credentials, references
                  Trust      = HTTPS, contact details, site policies, a date
                Each pillar = 7 x checks passed / checks counted. Which checks count depends on the kind of source
                (PROFILE): "always" counts for and against; "if found" counts only when it is there, so it can only help
                (a government page often names no author and cites no one: it is the source, that is not held against it).

Writes ranking.json in the run folder.
"""
import csv, json, os, re, sys
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

import find_sources
from find_sources import trust as site_type

CAT = {"official": "7 Official", "academic": "6 Scholarly", "known": "5 Expert & orgs", "news": "4 News",
       "reference": "3 Explainers", "forum": "2-0 Blogs, forums, social", "unknown": "1 Unknown"}   # check profile per group (E-A-T table)
CHECKS = {  # key: (pillar, label)
    "author": ("Expertise", "Named author"),
    "body": ("Expertise", "Issuing body or publisher named"),
    "creds": ("Expertise", "Credentials or affiliation"),
    "refs": ("Expertise", "References or sources"),
    "https": ("Trust", "HTTPS"),
    "contact": ("Trust", "Contact details"),
    "policy": ("Trust", "Site policies"),
    "date": ("Trust", "Date"),
}
R, B, NA = "required", "bonus", "n/a"
PROFILE = {  # which checks count for each kind of source: R always counted; B counts only if found (it can only help)
    "official":  {"author": B, "body": R, "creds": B, "refs": B, "https": R, "contact": R, "policy": B, "date": B},
    "academic":  {"author": R, "body": B, "creds": B, "refs": B, "https": R, "contact": B, "policy": B, "date": R},
    "known":     {"author": B, "body": R, "creds": B, "refs": B, "https": R, "contact": R, "policy": B, "date": R},
    "reference": {"author": B, "body": R, "creds": B, "refs": R, "https": R, "contact": B, "policy": R, "date": B},
    "news":      {"author": R, "body": R, "creds": B, "refs": B, "https": R, "contact": R, "policy": R, "date": R},
    "forum":     {"author": R, "body": B, "creds": B, "refs": R, "https": R, "contact": R, "policy": R, "date": R},
    "unknown":   {"author": R, "body": B, "creds": B, "refs": R, "https": R, "contact": R, "policy": R, "date": R},
}
host = lambda u: urlsplit(u).netloc.lower().split(":")[0].removeprefix("www.")
DATE_META = ("article:published_time", "article:modified_time", "datepublished", "datemodified", "date", "dc.date",
             "dc.date.issued", "dcterms.modified", "dcterms.created", "citation_publication_date", "citation_date",
             "citation_online_date", "publish-date", "pubdate", "last-modified", "og:updated_time")
BODY_RE = re.compile(r"\b(ministry of [a-z ,&]+|department of [a-z ,&]+|government of [a-z ]+|govt\.? of [a-z ]+|"
                     r"[a-z ]*(university|institute|council|commission|authority|board|bureau|agency|organi[sz]ation)\b[a-z ]*)", re.I)
CRED_RE = re.compile(r"\b(professor|prof\.|dr\.|ph\.?d|assistant professor|associate professor|research(er| fellow| scholar)|"
                     r"senior fellow|economist|scientist|correspondent|reporter|editor|columnist|analyst|"
                     r"department of|affiliation|corresponding author)\b", re.I)
REFS_HEAD = re.compile(r"^\s*(references|bibliography|works cited|sources|footnotes|notes|citations|further reading)\s*$", re.I)
CONTACT_RE = re.compile(r"\b(contact( us)?|feedback|help ?desk|reach us|write to us|grievances?|rti|nodal officer|customer (care|support))\b", re.I)
POLICY_RE = re.compile(r"\b(privacy|terms|disclaimer|website polic|copyright polic|hyperlink polic|accessibility|cookie polic|editorial polic)", re.I)
TEXT_DATE = re.compile(r"\b(?:published|updated|last updated|last reviewed|last modified|page last updated|posted|"
                       r"released|issued|received|accepted|date)\s*(?:on)?\s*:?\s*"
                       r"([0-9]{1,2}(?:st|nd|rd|th)?[ /.-][A-Za-z0-9]{2,9},?[ /.-][0-9]{2,4}|[A-Z][a-z]{2,8} [0-9]{1,2},? [0-9]{4}|[0-9]{4}-[0-9]{2}-[0-9]{2})", re.I)


def _jsonld(s):
    out = []
    for t in s.find_all("script", type="application/ld+json"):
        try:
            d = json.loads(t.string or "")
        except (ValueError, TypeError):
            continue
        for x in (d if isinstance(d, list) else d.get("@graph", [d]) if isinstance(d, dict) else []):
            if isinstance(x, dict):
                out.append(x)
    return out


def _name(v):
    if isinstance(v, list):
        v = v[0] if v else ""
    if isinstance(v, dict):
        v = v.get("name", "")
    return str(v or "").strip()


def page_checks(html, url):
    """Every E-A-T signal that can be read from the page, each True/False with what was found."""
    s = BeautifulSoup(html, "lxml")
    meta = {(m.get("name") or m.get("property") or m.get("itemprop") or "").lower(): m.get("content", "") for m in s.find_all("meta")}
    ld = _jsonld(s)
    links = [(a.get("href") or "", a.get_text(" ", strip=True)) for a in s.find_all("a")]
    me = host(url)
    out_hosts = {host(h) for h, _ in links if h.startswith("http") and host(h) and host(h) != me and not host(h).endswith("." + me)}
    text = s.get_text(" ", strip=True)[:80000]
    foot = " ".join(x.get_text(" ", strip=True) for x in s.select("footer, #footer, .footer, [role=contentinfo]"))[:5000]
    title = (s.title.get_text(" ", strip=True) if s.title else "")

    # Expertise
    author = (meta.get("author") or meta.get("article:author") or meta.get("citation_author") or meta.get("dc.creator")
              or next((_name(x.get("author")) for x in ld if x.get("author")), ""))
    if not author:
        el = s.select_one('[rel=author], [itemprop=author], .author, .byline, .author-name, .writer')
        author = el.get_text(" ", strip=True) if el else ""
    if not author:
        m = re.search(r"\b(?:By|Written by|Author:|Authors?:)\s+([A-Z][a-z]+(?: [A-Z][a-z.]+){1,3})", text)
        author = m.group(1) if m else ""
    body = meta.get("og:site_name") or meta.get("citation_publisher") or meta.get("dc.publisher") or \
        next((_name(x.get("publisher")) for x in ld if x.get("publisher")), "")
    if not body:
        m = re.search(r"(?:©|copyright)\s*(?:\d{4}\s*)?[-–,]?\s*(?:\d{4}\s*)?([A-Z][^.|©]{3,80})", foot or text[-3000:], re.I)
        body = m.group(1).strip() if m else ""
        if re.search(r"polic|privacy|terms|disclaimer|sitemap|feedback|help", body, re.I):
            body = ""                                                    # footer link text, not a name
    if not body:
        m = BODY_RE.search(title + " " + foot)
        body = m.group(0).strip() if m else ""
    cred = meta.get("citation_author_institution") or ""
    if not cred:
        m = CRED_RE.search(text[:20000])
        cred = m.group(0) if m else ""
    ref_head = next((h.get_text(" ", strip=True) for h in s.find_all(["h2", "h3", "h4", "strong"]) if REFS_HEAD.match(h.get_text(" ", strip=True))), "")
    doi = sum(1 for h, _ in links if "doi.org/" in h) + len(re.findall(r"\bdoi:\s*10\.\d{4,}", text, re.I))
    cite_meta = sum(1 for m in s.find_all("meta", attrs={"name": "citation_reference"}))
    foot_links = sum(1 for h, _ in links if re.match(r"#(fn|cite|ref|note)", h))
    refs = ref_head or doi or cite_meta or foot_links >= 2 or len(out_hosts) >= 3
    refs_why = ("'" + ref_head + "' section" if ref_head else f"{doi} DOI link{'s' if doi != 1 else ''}" if doi else
                f"{cite_meta} cited works" if cite_meta else f"{foot_links} footnotes" if foot_links >= 2 else
                f"links to {len(out_hosts)} other site{'s' if len(out_hosts) != 1 else ''}")

    # Trust
    contact = next((t for h, t in links if CONTACT_RE.search(t)), "") or \
        ("email address" if any(h.startswith("mailto:") for h, _ in links) or re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", foot) else "") or \
        ("phone number" if any(h.startswith("tel:") for h, _ in links) else "")
    policy = next((t for h, t in links if POLICY_RE.search(t)), "")
    date = next((meta[k] for k in DATE_META if meta.get(k)), "") or \
        next((str(x.get(k)) for x in ld for k in ("datePublished", "dateModified") if x.get(k)), "") or \
        ((s.find("time") or {}).get("datetime", "") if s.find("time") else "")
    if not date:
        m = TEXT_DATE.search(text)
        date = m.group(1) if m else ""
    if not date:
        m = re.search(r"/(20[0-3]\d)/(0?[1-9]|1[0-2])/", url)
        date = f"{m.group(1)}-{m.group(2)} (in the address)" if m else ""
    if not date:
        m = re.search(r"(?:©|copyright)\s*(?:20[0-3]\d\s*[-–]\s*)?(20[0-3]\d)", foot or text[-3000:], re.I)
        date = f"© {m.group(1)} (copyright year only)" if m else ""

    return title, {
        "author": (bool(author), str(author)[:80] or "no named author"),
        "body": (bool(body), str(body)[:80] or "no issuing body or publisher found"),
        "creds": (bool(cred), str(cred)[:60] or "no credentials or affiliation"),
        "refs": (bool(refs), refs_why if refs else "no references, footnotes or links to other sites"),
        "https": (url.startswith("https://"), "HTTPS" if url.startswith("https://") else "no HTTPS"),
        "contact": (bool(contact), str(contact)[:60] or "no contact link, email or phone"),
        "policy": (bool(policy), str(policy)[:60] or "no privacy, terms or website policy page"),
        "date": (bool(date), str(date)[:50] or "no date found"),
    }


# When the address is on no list: who the page says runs it. Only the title, the site name and the footer are read
# (where a site names itself), never the article text (an article about a ministry is not a ministry's page).
PAGE_KIND = [
    ("official", re.compile(r"government of india|govt\.? of india|government of [a-z]+ ?[a-z]*|ministry of [a-z]+|"
                            r"department of [a-z ]+,? government|national informatics centre|\bnic\b.{0,40}hosted|"
                            r"satyamev jayate|digital india|public sector (undertaking|enterprise)|statutory body|maharatna|navratna|miniratna|"
                            r"\.gov\.in\b|\.nic\.in\b", re.I)),
    ("academic", re.compile(r"\buniversity\b|\binstitute of (technology|science|management)\b|\bcollege\b|"
                            r"\bdeemed to be university\b|\bugc\b|\baicte\b|\.ac\.in\b|\.edu\b", re.I)),
]


def page_kind(html):
    """('official' | 'academic', what was found) from the page's own title, site name and footer, or (None, '')."""
    soup = BeautifulSoup(html, "lxml")
    meta = " ".join(m.get("content", "") for m in soup.find_all("meta") if (m.get("property") or m.get("name") or "").lower()
                    in ("og:site_name", "application-name", "author", "copyright", "dc.publisher"))
    foot = " ".join(x.get_text(" ", strip=True) for x in soup.select("footer, #footer, .footer, [role=contentinfo]"))[:6000]
    head = " ".join(x.get_text(" ", strip=True) for x in soup.select("header, #header, .header, [role=banner]"))[:3000]
    top = (soup.body.get_text(" ", strip=True) if soup.body else "")[:400]   # where a site names itself, before the article
    where = {"title": soup.title.get_text(" ", strip=True) if soup.title else "", "site name": meta, "header": head,
             "top of the page": top, "footer": foot}
    for kind, rx in PAGE_KIND:
        for part, text in where.items():
            m = rx.search(text)
            if m:
                return kind, f"the page's {part} says '{m.group(0).strip()[:50]}'"
    return None, ""


def pillar(checks, prof, name):
    """0-7: share of the counted checks that passed. Required always count, bonus only when found, n/a never.
    Returns (score, passed, counted)."""
    got = n = 0
    for k, (p, _) in CHECKS.items():
        if p != name or prof[k] == NA:
            continue
        ok = checks[k][0]
        if prof[k] == R or ok:
            n += 1; got += ok
    return (round(7 * got / n, 1) if n else 7.0), got, n


def build(run):
    rows = list(csv.DictReader(open(os.path.join(run, "manifest.csv"), encoding="utf-8")))
    src = {}
    for sp in (os.path.join(run, "input", "sources.json"), os.path.join(run, "sources.json")):
        if os.path.isfile(sp):
            src = json.load(open(sp, encoding="utf-8")); break
    topic = ""
    try:
        m = json.load(open(os.path.join(run, "meta.json"), encoding="utf-8"))
        topic = m.get("input", "") if m.get("mode") == "topic" else ""
    except (OSError, ValueError):
        pass
    link_url = {}
    try:
        for l in csv.DictReader(open(os.path.join(run, "links.csv"), encoding="utf-8")):
            link_url[l.get("link_id") or l.get("id")] = l.get("url") or l.get("start_url") or ""
    except OSError:
        pass
    n_found = max([s.get("search_rank") or 0 for s in src.values()] + [1])

    pages = []
    for r in rows:
        f = r["saved_file"].replace("\\", "/")
        if not (f.startswith("pages/") and f.endswith(".html")):
            continue
        url, link = r["source_url"], r["link_id"]
        try:
            html = open(os.path.join(run, f), encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        lv, lv_why = site_type(url)
        auth, tk, tname, _ = find_sources.tier(url)
        lv_why = f"{tname}: {lv_why}"
        from_page = False
        if lv == "unknown":                                              # not on a list: what does the page say it is?
            kind, ev = page_kind(html)
            if kind:
                tk = "gov_page" if kind == "official" else "academic_page"
                auth, tname = find_sources.TIER[tk][0], find_sources.TIER[tk][2]
                lv, lv_why, from_page = kind, f"address on no list; {ev}", True
        title, c = page_checks(html, url)
        if lv == "official" and not c["body"][0]:                         # a government address names its issuing body itself
            c["body"] = (True, f"government address ({host(url)})")
        s = src.get(link, {})
        start = url.rstrip("/") == (link_url.get(link) or url).rstrip("/")

        # 1. Rank: only what the search itself gave.
        rank_score = None
        rank_why = ("no topic search: link given directly" if not topic else
                    "deeper page, not ranked by the search" if not start else
                    "search returned no rank score (results in search order)")
        if start and s.get("score") is not None:
            rank_score, rank_why = round(s["score"], 2), f"Jina Reranker {s['score']:.2f}" + (
                f" (Tavily's own score {s['engine_score']:.2f})" if s.get("engine_score") is not None else "")
        elif start and s.get("engine_score") is not None:
            rank_score, rank_why = round(s["engine_score"], 2), f"Tavily score {s['engine_score']:.2f}"
        elif start and s.get("search_rank"):
            rank_score = round(1 - (s["search_rank"] - 1) / max(n_found, 2), 2)
            rank_why = f"search position {s['search_rank']} of {n_found}"

        # 2. Authority 0-7: who runs the site (tier above). Found only on the page: its own lower tier.

        # 3. E-A-T: Authority + Expertise + Trust, checks counted by the kind of source.
        prof = PROFILE[lv]
        (exp, e_got, e_n), (tru, t_got, t_n) = pillar(c, prof, "Expertise"), pillar(c, prof, "Trust")
        eat = round((auth + exp + tru) / 3, 1)

        pages.append({
            "id": f[len("pages/"):-5], "link": link, "url": url, "host": host(url), "engine": r["tool"],
            "title": (s.get("title") if start else "") or title.strip()[:160], "start": start,
            "rank_score": rank_score, "rank_why": rank_why,
            "authority": auth, "source": tname, "source_key": lv, "tier": tk,
            "source_why": lv_why, "from_page": from_page,
            "eat": eat, "eat_parts": {"authority": auth, "expertise": exp, "trust": tru},
            "eat_calc": {"expertise": [e_got, e_n], "trust": [t_got, t_n]},
            "checks": {k: {"ok": v[0], "why": v[1], "counts": prof[k]} for k, v in c.items()},
            "search_rank": s.get("search_rank"),
        })

    pages.sort(key=lambda p: (p["rank_score"] is None, -(p["rank_score"] or 0), -p["authority"], -p["eat"]))
    seen = set()                                                          # the same address saved twice: keep the first
    pages = [p for p in pages if not (p["url"].rstrip("/") in seen or seen.add(p["url"].rstrip("/")))]
    for i, p in enumerate(pages, 1):
        p["rank"] = i

    ladder = None                                                         # only for a topic search: the best source found
    if topic and pages:
        best = max(pages, key=lambda p: p["authority"])
        ladder = {"level": best["authority"], "why": f"best source found: {best['source']} ({best['host']})"}
    elif topic:
        ladder = {"level": 0, "why": "nothing saved"}

    info = {
        "categories": [{"score": sc, "name": n, "what": w, "sites": []} for sc, _, n, w, _ in find_sources.TIERS],
        "from_page": "Address on no list: the page's title, site name and footer are read. 'Government of India', 'Ministry of', "
                     "NIC hosting, Satyamev Jayate, Maharatna/Navratna -> Government; University, Institute of Technology, College -> Academic. "
                     "A page can claim anything, so this scores lower than a matching address (Government and Academic: 5).",
        "checks": {k: {"pillar": p, "label": l} for k, (p, l) in CHECKS.items()},
        "profiles": {CAT[k]: PROFILE[k] for k in ("official", "academic", "known", "news", "reference", "forum", "unknown")},
    }
    out = {"topic": topic, "ladder": ladder, "pages": pages, "info": info}
    json.dump(out, open(os.path.join(run, "ranking.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return out


if __name__ == "__main__":
    o = build(sys.argv[1])
    lad = o["ladder"]
    print(f"ranking: {len(o['pages'])} pages" + (f", best source {lad['level']}/7 ({lad['why']})" if lad else " (link-only, no topic ladder)"))
    for p in o["pages"][:15]:
        rs = "-" if p["rank_score"] is None else f"{p['rank_score']:.2f}"
        e = p["eat_parts"]
        print(f"{p['rank']:>3}. rank {rs:>4}  authority {p['authority']}/7 {p['source'][:24]:24} E-A-T {p['eat']}/7 "
              f"(E {e['expertise']} T {e['trust']})  {p['url'][:60]}")
