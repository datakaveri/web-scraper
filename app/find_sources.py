"""Step 0: a topic -> a list of links (title, link, snippet) to scrape. Used by run.py --topic.

Engines
  langsearch   LangSearch Web Search API (free, needs LANGSEARCH_API_KEY in keys.env). Search only: its reranker is broken
  jina         Jina Search (s.jina.ai, JINA_API_KEY). The Jina Reranker scores every result of every engine (0-1)
  both         Jina + Tavily on the same topic: each link scored by the Jina Reranker, Tavily's links also by Tavily
  tavily       Tavily Search API (built for AI agents, needs TAVILY_API_KEY; free 1,000 searches a month). Gives its own
               relevance score per result; exact start date; domain filter (include_domains).
               domain filter and date filter are done by the API itself
  ddg          "Metasearch (10 engines)": the ddgs library (free, no key, unofficial). It reads the public results pages
               of Bing, Brave, DuckDuckGo, Google, Mojeek, Startpage, Yahoo, Yandex, Wikipedia, Grokipedia in a random order
               and returns whichever answers. Domain filter as "site:" in the query; date filter only day/week/month/year
               (a date more than a year back: no filter). Engines can rate-limit or bot-check it.
  auto         LangSearch if a key is there, else DuckDuckGo
The raw answer of the engine is saved, so the list can be proven later."""
from __future__ import annotations

import json, os, re
from datetime import date
from urllib.parse import urlsplit

import requests

KEYS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "keys.env")


def key(name):
    try:
        for l in open(KEYS, encoding="utf-8"):
            if l.strip().startswith(name + "="):
                return l.split("=", 1)[1].strip().strip('"') or None
    except OSError:
        pass
    return os.environ.get(name)


def langsearch(topic, count, sites, since):
    body = {"query": topic, "count": min(50, count), "summary": False,
            "freshness": f"{since}..{date.today()}" if since else "noLimit"}
    if sites:
        body["includeDomains"] = sites
    r = requests.post("https://api.langsearch.com/v1/web-search", timeout=60, json=body,
                      headers={"Authorization": f"Bearer {key('LANGSEARCH_API_KEY')}", "Content-Type": "application/json"})
    r.raise_for_status()
    raw = r.json()
    items = ((raw.get("data") or {}).get("webPages") or {}).get("value") or []
    return raw, [{"url": i.get("url"), "title": i.get("name") or "", "snippet": i.get("snippet") or i.get("summary") or "",
                  "published": i.get("datePublished") or i.get("dateLastCrawled") or "", "as_returned": i} for i in items]


def tavily(topic, count, sites, since):
    """Tavily Search API (built for AI agents): its own relevance score 0..1 per result, exact start date, domain filter."""
    body = {"query": topic, "max_results": min(20, count), "search_depth": "basic"}
    if sites:
        body["include_domains"] = sites
    if since:
        body["start_date"] = str(since)
    r = requests.post("https://api.tavily.com/search", timeout=60, json=body,
                      headers={"Authorization": f"Bearer {key('TAVILY_API_KEY')}", "Content-Type": "application/json"})
    r.raise_for_status()
    raw = r.json()
    return raw, [{"url": i.get("url"), "title": i.get("title") or "", "snippet": i.get("content") or "",
                  "engine_score": round(float(i["score"]), 3) if i.get("score") is not None else None,
                  "published": i.get("published_date") or "", "as_returned": i} for i in raw.get("results") or []]


RERANK_MODEL = "jina-reranker-v2-base-multilingual"


def rerank(topic, items):
    """Jina Reranker: a cross-encoder model reads the topic together with each result (title + snippet) and gives a
    relevance score 0..1, for links from any engine. Returns (scores in the same order, None) or (None, why missing).
    (LangSearch's reranker used to do this; it answers 500 'rerank engine error' and is gone from their docs.)"""
    k = key("JINA_API_KEY")
    if not k or not items:
        return None, "no JINA_API_KEY in keys.env" if not k else "no results"
    try:
        r = requests.post("https://api.jina.ai/v1/rerank", timeout=60,
                          headers={"Authorization": f"Bearer {k}", "Content-Type": "application/json"},
                          json={"model": RERANK_MODEL, "query": topic, "top_n": len(items), "return_documents": False,
                                "documents": [f"{i['title']}. {i['snippet']}"[:2000] for i in items]})
        r.raise_for_status()
        scores = [None] * len(items)
        for x in r.json().get("results") or []:
            scores[x["index"]] = round(float(x.get("relevance_score", 0)), 3)
        return (scores, None) if any(s is not None for s in scores) else (None, "Jina sent no scores")
    except Exception as e:
        msg = ""
        try:
            msg = str(r.json().get("detail") or r.json().get("message") or "")[:120]
        except Exception:
            pass
        return None, f"Jina Reranker failed ({msg or type(e).__name__})"


def jina(topic, count, sites, since):
    """Jina Search (s.jina.ai): web results with title, link, description. No score of its own (the Reranker scores)."""
    q = topic + (" " + " OR ".join(f"site:{x}" for x in sites) if sites else "")
    r = requests.get("https://s.jina.ai/", params={"q": q}, timeout=90,
                     headers={"Authorization": f"Bearer {key('JINA_API_KEY')}", "Accept": "application/json", "X-Respond-With": "no-content"})
    r.raise_for_status()
    raw = r.json()
    data = raw.get("data") or []
    return raw, [{"url": i.get("url"), "title": i.get("title") or "", "snippet": i.get("description") or i.get("content", "")[:400] or "",
                  "published": i.get("date") or "", "as_returned": i} for i in data[:count]]


OFFICIAL = ("gov.in", "nic.in", "gov", "mil", "int", "gov.uk", "gc.ca", "gov.au", "europa.eu", "rbi.org.in", "sebi.gov.in")
ACADEMIC = ("ac.in", "edu", "ac.uk", "edu.in", "res.in")
KNOWN = ("worldbank.org", "imf.org", "oecd.org", "un.org", "undp.org", "adb.org", "wto.org", "unesco.org", "unicef.org",
         "nature.com", "sciencedirect.com", "springer.com", "jstor.org", "nber.org", "arxiv.org", "ssrn.com")
REFERENCE = ("wikipedia.org", "britannica.com", "investopedia.com")
NEWS = ("thehindu.com", "indianexpress.com", "hindustantimes.com", "livemint.com", "business-standard.com", "economictimes.indiatimes.com",
        "timesofindia.indiatimes.com", "ndtv.com", "pib.gov.in", "reuters.com", "apnews.com", "bbc.com", "bbc.co.uk", "theguardian.com",
        "nytimes.com", "ft.com", "bloomberg.com", "economist.com", "aljazeera.com", "scroll.in", "thewire.in", "moneycontrol.com")
FORUM = ("reddit.com", "quora.com", "medium.com", "blogspot.com", "wordpress.com", "substack.com", "facebook.com", "x.com",
         "twitter.com", "youtube.com", "instagram.com", "linkedin.com", "stackexchange.com", "tumblr.com")


def trust(url):
    """Rule-based source check by the site's address only: who runs it, not whether a page is correct."""
    host = urlsplit(url).netloc.lower().split(":")[0]
    end = lambda xs: any(host == x or host.endswith("." + x) for x in xs)
    if end(OFFICIAL):
        lv, why = "official", "government or official body"
    elif end(ACADEMIC):
        lv, why = "academic", "university or research institute"
    elif end(KNOWN):
        lv, why = "known", "well-known international or research organisation"
    elif end(NEWS):
        lv, why = "news", "established news outlet, check it against a second source"
    elif end(REFERENCE):
        lv, why = "reference", "encyclopedia-style site, check the sources it cites"
    elif end(FORUM):
        lv, why = "forum", "forum, blog or social post: anyone can write it"
    else:
        lv, why = "unknown", "not on any list, check who runs it"
    if not url.startswith("https://"):
        why += "; no HTTPS"
    return lv, why


STATES = {"andhra", "ap", "arunachal", "assam", "bihar", "chhattisgarh", "cg", "goa", "gujarat", "haryana", "himachal", "hp",
          "jharkhand", "karnataka", "kerala", "madhyapradesh", "mp", "maharashtra", "manipur", "meghalaya", "mizoram", "nagaland",
          "odisha", "punjab", "rajasthan", "sikkim", "tamilnadu", "tn", "telangana", "tripura", "uttarakhand", "uk", "up",
          "uttarpradesh", "westbengal", "wb", "delhi", "jk", "jammukashmir", "ladakh", "puducherry", "chandigarh", "andaman", "lakshadweep", "dnh"}
INTL = ("int", "un.org", "worldbank.org", "imf.org", "oecd.org", "undp.org", "adb.org", "wto.org", "unesco.org", "unicef.org", "who.int")
JOURNAL = ("nature.com", "sciencedirect.com", "springer.com", "jstor.org", "wiley.com", "tandfonline.com", "sagepub.com", "ieee.org", "acm.org", "plos.org")
PREPRINT = ("arxiv.org", "ssrn.com", "nber.org", "researchgate.net")
WIRE = ("reuters.com", "apnews.com", "bbc.com", "bbc.co.uk", "ptinews.com", "afp.com")
BLOG = ("medium.com", "blogspot.com", "wordpress.com", "substack.com", "tumblr.com")
THINK = ("prsindia.org", "orfonline.org", "cprindia.org", "ncaer.org", "idfcinstitute.org", "icrier.org", "teriin.org", "cseindia.org",
         "wri.org", "brookings.edu", "carnegieendowment.org", "chathamhouse.org", "rand.org", "pewresearch.org", "ifpri.org")
INDUSTRY = ("ficci.in", "cii.in", "assocham.org", "nasscom.in", "iamai.in")
REGIONAL = ("deccanherald.com", "tribuneindia.com", "telegraphindia.com", "newindianexpress.com", "dtnext.in", "lokmat.com",
            "mathrubhumi.com", "manoramaonline.com", "eenadu.net", "sakshi.com", "dainikbhaskar.com", "amarujala.com", "jagran.com",
            "bhaskar.com", "anandabazar.com", "sandesh.com", "divyabhaskar.co.in", "thehansindia.com", "assamtribune.com")
TRADE = ("autocarindia.com", "etauto.com", "energy.economictimes.indiatimes.com", "mercomindia.com", "downtoearth.org.in",
         "krishijagran.com", "medianama.com", "inc42.com", "yourstory.com", "entrackr.com")
NGO = ("greenpeace.org", "oxfamindia.org", "amnesty.org", "hrw.org", "cry.org", "pratham.org", "teachforindia.org", "wwfindia.org")
PRWIRE = ("prnewswire.com", "businesswire.com", "globenewswire.com", "einpresswire.com", "openpr.com", "pr.com", "prlog.org")
AGGREGATOR = ("news.google.com", "msn.com", "news.yahoo.com", "dailyhunt.in", "inshorts.com", "flipboard.com", "investopedia.com",
              "byjus.com", "jagranjosh.com", "testbook.com", "adda247.com", "drishtiias.com", "insightsonindia.com", "studyiq.com")
SOCIAL = ("x.com", "twitter.com", "facebook.com", "instagram.com", "youtube.com", "linkedin.com", "threads.net", "t.me", "tiktok.com")
QA = ("quora.com", "stackexchange.com", "stackoverflow.com", "superuser.com", "askubuntu.com")
# official accounts: a post from these is the institution speaking (x.com/PIB_India, youtube.com/@PIBIndia). Add more as found.
OFFICIAL_HANDLES = {"pmoindia", "narendramodi", "pib_india", "pibindia", "mib_india", "mohfw_india", "rbi", "reservebankofindia",
                    "sebi_india", "nitiaayog", "mospi_india", "isro", "indiadst", "dpiit_goi", "mygovindia", "digitalindia",
                    "meity", "indianrailways", "railminindia", "moefcc", "mofpi_goi", "agrigoi", "dg_cgwb", "un", "worldbank",
                    "imfnews", "who", "oecd", "undpindia", "unicefindia", "iitbombay", "iitdelhi", "iisc_bangalore", "icarindia"}
CONTENT_FARMS = ()   # known content farms / SEO spam domains: add as found
USER_WIKI = ("wikihow.com", "fandom.com", "wikia.org", "everybodywiki.com")
BLOGS = ("medium.com", "substack.com", "blogspot.com", "wordpress.com", "tumblr.com", "hashnode.dev", "dev.to", "livejournal.com")
FORUMS = ("reddit.com", "4chan.org", "tapatalk.com", "boards.ie", "teamblind.com")
# Authority 0-7: (score, key, name, what counts, broad type for the E-A-T checks).
# Good sources sit in few, broad levels at the top. The bottom is split finely: that is where most of the web is, and
# where a press release, an explainer, a blog, a Q&A answer, a forum post and a social post need telling apart.
TIERS = [
    (7, "gov", "Official", "Government (central, state, local), regulators, statistics offices, courts, parliament; international "
                           "organisations (UN, World Bank, IMF, OECD, WHO); official social media accounts of these", "official"),
    (6, "scholarly", "Scholarly", "Peer-reviewed journals and academic publishers (Nature, Elsevier, Springer, IEEE); universities and "
                                  "research institutes (IITs, NITs, IISc, ICAR, CSIR: ac.in, edu, res.in)", "academic"),
    (5, "reference", "Expert, reference & organisations", "Wikipedia, Britannica; think tanks (PRS, ORF, NCAER); preprints (arXiv, SSRN); "
                                                          "industry bodies (FICCI, CII, NASSCOM), NGOs, PSUs; government or university recognised from the page", "known"),
    (4, "news", "News", "News agencies, public broadcasters, national, regional and trade press: PTI, Reuters, BBC, The Hindu, "
                        "Mint, Deccan Herald, Down To Earth (one outlet: check a second)", "news"),
    (3, "summary", "Press releases & explainers", "PR wires (PR Newswire, Business Wire); explainer, exam-prep and aggregator sites "
                                                  "(Investopedia, Byju's, Drishti IAS, Google News); user-edited wikis (wikiHow, Fandom): repeat others, little checking", "reference"),
    (2, "blog", "Blogs & Q&A", "Blogs and newsletters (Medium, Substack, WordPress); Q&A sites (Stack Overflow, Quora): one writer or "
                               "anyone answering, no editor", "forum"),
    (1, "forum", "Forums, social posts & unknown sites", "Reddit and discussion boards; posts from social accounts not known as official; "
                                                        "sites on no list yet (cannot be judged: check who runs it)", "forum"),
    (0, "none", "No accountability", "Content farms, spam and sites rated unreliable by fact-checkers", "forum"),
]
TIER = {t[1]: t for t in TIERS}
TIER["gov_page"] = (5, "gov_page", "Government / PSU (from the page)", "Address on no list; the page says Government of India, Ministry of, Maharatna...", "official")
TIER["academic_page"] = (5, "academic_page", "Academic (from the page)", "Address on no list; the page says University, Institute of Technology...", "academic")


def tier(url):
    """Authority tier from the address: (score 0-7, key, name, broad type)."""
    sp = urlsplit(url)
    host = sp.netloc.lower().split(":")[0].removeprefix("www.").removeprefix("m.")
    end = lambda xs: any(host == x or host.endswith("." + x) for x in xs)
    if end(SOCIAL):                                          # who posts matters, not the platform
        handle = next((x for x in sp.path.lower().split("/") if x and x not in ("c", "channel", "user", "in", "company")), "").lstrip("@")
        k = "gov" if handle in OFFICIAL_HANDLES else "forum"
    elif end(INTL) or end(OFFICIAL) or end(("nic.in",)):
        k = "gov"
    elif end(JOURNAL) or end(ACADEMIC):
        k = "scholarly"
    elif end(THINK) or end(PREPRINT) or end(("wikipedia.org", "britannica.com")) or end(INDUSTRY) or end(NGO):
        k = "reference"
    elif end(WIRE) or end(NEWS) or end(REGIONAL) or end(TRADE):
        k = "news"
    elif end(PRWIRE) or end(AGGREGATOR) or end(USER_WIKI):
        k = "summary"
    elif end(BLOGS) or (end(QA) and not end(FORUMS)):
        k = "blog"
    elif end(CONTENT_FARMS):
        k = "none"
    else:                                                    # forums, and sites on no list
        k = "forum"
    t = TIER[k]
    return t[0], k, t[2], t[4]


def ddg(topic, count, sites, since):
    from ddgs import DDGS
    q = topic + (" (" + " OR ".join(f"site:{s}" for s in sites) + ")" if sites else "")
    tl = None
    if since:
        days = (date.today() - date.fromisoformat(since)).days
        tl = "d" if days <= 1 else "w" if days <= 7 else "m" if days <= 31 else "y" if days <= 366 else None
    raw = list(DDGS().text(q, max_results=count, timelimit=tl))
    return {"query": q, "timelimit": tl, "results": raw}, [{"url": i.get("href"), "title": i.get("title") or "", "snippet": i.get("body") or "", "as_returned": i} for i in raw]


def norm_domain(s):
    """What a person types -> a bare domain: 'https://WWW.Data.gov.in/x' -> 'data.gov.in', '.gov.in' -> 'gov.in'."""
    s = (s or "").strip().lower()
    s = re.sub(r"^[a-z]+://", "", s).split("/")[0].split("?")[0].split(":")[0]
    return s.strip(".").removeprefix("www.").removeprefix("*.")


FILE_EXT = (".pdf", ".doc", ".docx", ".xls", ".xlsx", ".csv", ".ods", ".odt", ".ppt", ".pptx", ".json", ".xml", ".zip", ".txt", ".rtf")


def find(topic, count=10, sites=None, since=None, engine="auto", save_to=None):
    """engine: auto | langsearch | tavily | jina | both | ddg. Every result gets both scores where possible:
    score = Jina Reranker (it can score any result, from any engine), engine_score = Tavily's own score (only for
    results Tavily found: Tavily cannot score others). score_why says why a score is missing. both = Jina + Tavily."""
    sites = list(dict.fromkeys(filter(None, (norm_domain(s) for s in (sites or [])))))
    if engine == "auto":
        engine = "langsearch" if key("LANGSEARCH_API_KEY") else "tavily" if key("TAVILY_API_KEY") else "ddg"
    if engine == "both":                                     # Jina and Tavily on the same topic, merged
        raw_l, it_l = jina(topic, count, sites, since)
        raw_t, it_t = tavily(topic, count, sites, since)
        raw, items = {"jina": raw_l, "tavily": raw_t}, []
        for eng, its in (("jina", it_l), ("tavily", it_t)):
            for pos, i in enumerate(its, 1):
                items.append({**i, "found_by": {eng: pos}})
    else:
        raw, items = {"langsearch": langsearch, "tavily": tavily, "jina": jina}.get(engine, ddg)(topic, count, sites, since)
        name = engine if engine in ("langsearch", "tavily", "jina") else "metasearch"
        items = [{**i, "found_by": {name: n}} for n, i in enumerate(items, 1)]
    seen, out = {}, []
    for i in items:
        u = re.sub("[​-‏⁠﻿]", "", (i["url"] or "")).split("#")[0].strip()   # invisible characters
        if not u.startswith(("http://", "https://")):
            continue
        if u in seen:                                        # found by both: one row, both positions, Tavily's score kept
            o = seen[u]; o["found_by"].update(i["found_by"])
            if i.get("engine_score") is not None:
                o["engine_score"] = i["engine_score"]
            continue
        lv, why = trust(u)
        o = {"rank": len(out) + 1, **i, "url": u, "search_rank": len(out) + 1, "trust": lv, "trust_why": why}
        seen[u] = o; out.append(o)
    scores, rr_err = rerank(topic, out)
    for n, i in enumerate(out):
        i["score"] = scores[n] if scores else None
        i["score_why"] = "" if scores else (rr_err or "Jina Reranker gave no score")
        if i.get("engine_score") is None:
            i["engine_score_why"] = ("Tavily was not used" if engine not in ("tavily", "both") else
                                     "not found by Tavily: Tavily cannot score links it did not find")
    rel = lambda i: i["score"] if i.get("score") is not None else i.get("engine_score")
    if engine == "both" and not scores:                      # no common score: take turns by position (fair to both)
        out.sort(key=lambda i: (min(i["found_by"].values()), "tavily" not in i["found_by"]))
        for n, i in enumerate(out, 1):
            i["rank"] = n
    elif any(rel(i) is not None for i in out):               # best first: Jina score, else Tavily's own score
        out.sort(key=lambda i: -(rel(i) if rel(i) is not None else -1))
        for n, i in enumerate(out, 1):
            i["rank"] = n
    rr = {"used": bool(scores), "why": rr_err or ""}
    for i in out:
        i["rerank"] = rr
    if save_to:
        json.dump({"engine": engine, "topic": topic, "sites": sites, "since": since, "date": str(date.today()),
                   "raw_answer": raw}, open(save_to, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return engine, out


if __name__ == "__main__":
    import sys
    e, res = find(sys.argv[1], 8, sys.argv[2].split(",") if len(sys.argv) > 2 else None)
    print(e)
    for r in res:
        print(r["rank"], r["title"][:60], r["url"])
