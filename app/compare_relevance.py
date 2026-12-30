"""Search compare: Jina vs Tavily on the same topics, each engine's own relevance score, and cross-rating.

For each topic both engines search (10 results each). Then:
  - the Jina Reranker scores EVERY link, its own and Tavily's (it scores each title + snippet against the topic, 0-1).
  - Tavily gives its own score 0-1 for the links it found (it returns them sorted by that score). Tavily has no API to
    score links someone else found, so it cannot rate Jina's links.
Shown per topic: every link, who found it (and at which position), Jina score, Tavily score.
Summary: average Jina score of each engine's list (cross-rating: same scorer, both lists), and on Tavily's links
how much the two scores agree (Spearman, -1..1; 1 = same order).

Needs JINA_API_KEY and TAVILY_API_KEY in keys.env.
Run:  python compare_relevance.py "topic 1" "topic 2" ...       (prints a summary; the last line is the whole result as JSON)
Out:  output/_relevance_compare/<date_time>.json and .csv
"""
import csv
import json
import math
import os
import re
import sys
from datetime import datetime

import requests

import find_sources
from find_sources import key

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = (os.path.join(HERE, "..", "output", "_relevance_compare") if os.path.isdir(os.path.join(HERE, "..", "output"))
       else os.path.join(HERE, "out", "_relevance_compare"))
MODEL = os.environ.get("JUDGE_MODEL", "gemini-3.5-flash-lite")


def spearman(a, b):
    n = len(a)
    if n < 3:
        return None
    rank = lambda xs: {i: r for r, i in enumerate(sorted(range(n), key=lambda i: -xs[i]))}
    ra, rb = rank(a), rank(b)
    return round(1 - 6 * sum((ra[i] - rb[i]) ** 2 for i in range(n)) / (n * (n * n - 1)), 3)


def norm(u):
    return re.sub(r"^https?://(www\.)?", "", (u or "").split("#")[0]).rstrip("/").lower()


def compare(topic, count=10):
    _, ls_items = find_sources.jina(topic, count, [], None)
    _, tv_items = find_sources.tavily(topic, count, [], None)
    links, by = [], {}
    for eng, items in (("jina", ls_items), ("tavily", tv_items)):
        for pos, i in enumerate(x for x in items if x.get("url")):
            k = norm(i["url"])
            if k not in by:
                by[k] = {"url": i["url"], "title": i["title"], "snippet": i["snippet"], "found_by": {}, "tavily": None}
                links.append(by[k])
            by[k]["found_by"][eng] = pos + 1
            if eng == "tavily":
                by[k]["tavily"] = i.get("engine_score")
    ls, why = find_sources.rerank(topic, links)
    note = "" if ls else f"Jina Reranker did not answer: {why}. No Jina scores this time, try again later."
    for l, sc in zip(links, ls or [None] * len(links)):
        l["jina"] = sc
    avg = lambda xs: round(sum(xs) / len(xs), 3) if xs else None
    own = lambda e: [l for l in links if e in l["found_by"]]
    tv = [l for l in own("tavily") if l["jina"] is not None and l["tavily"] is not None]
    return {"topic": topic, "note": note, "both": sum(1 for l in links if len(l["found_by"]) == 2),
            "jina_list": {"found": len(own("jina")), "jina_avg": avg([l["jina"] for l in own("jina") if l["jina"] is not None])},
            "tavily_list": {"found": len(own("tavily")), "jina_avg": avg([l["jina"] for l in own("tavily") if l["jina"] is not None]),
                            "tavily_avg": avg([l["tavily"] for l in own("tavily") if l["tavily"] is not None])},
            "agreement_on_tavily_links": spearman([l["jina"] for l in tv], [l["tavily"] for l in tv]) if tv else None,
            "links": sorted(links, key=lambda l: (min(l["found_by"].values()), "jina" not in l["found_by"]))}


def run(topics):
    missing = [k for k in ("JINA_API_KEY", "TAVILY_API_KEY") if not key(k)]
    if missing:
        return {"error": "add to keys.env: " + ", ".join(missing)}
    res = []
    for t in topics:
        try:
            res.append(compare(t))
        except Exception as e:
            res.append({"topic": t, "error": f"{type(e).__name__}: {str(e)[:200]}"})
    out = {"made": datetime.now().strftime("%Y-%m-%d %H:%M"), "topics": res}
    os.makedirs(OUT, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    json.dump(out, open(os.path.join(OUT, stamp + ".json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    with open(os.path.join(OUT, stamp + ".csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f); w.writerow(["topic", "url", "title", "jina_position", "tavily_position", "jina_score", "tavily_score"])
        for r in res:
            for l in r.get("links", []):
                w.writerow([r["topic"], l["url"], l["title"], l["found_by"].get("jina", ""), l["found_by"].get("tavily", ""),
                            "" if l["jina"] is None else l["jina"], "" if l["tavily"] is None else l["tavily"]])
    out["saved"] = os.path.join(OUT, stamp + ".json")
    return out


def latest():
    try:
        fs = sorted(f for f in os.listdir(OUT) if f.endswith(".json"))
        return json.load(open(os.path.join(OUT, fs[-1]), encoding="utf-8")) if fs else None
    except OSError:
        return None


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    topics = sys.argv[1:] or ["electric mobility policy India", "groundwater level data Rajasthan", "crop yield statistics Maharashtra"]
    o = run(topics)
    if "error" in o:
        print(o["error"])
    else:
        for r in o["topics"]:
            if "error" in r:
                print(f"== {r['topic']}: {r['error']}"); continue
            print(f"== {r['topic']}  (found by both: {r['both']}) {r['note']}")
            print(f"   Jina's list: Jina avg {r['jina_list']['jina_avg']}")
            print(f"   Tavily's list:     Jina avg {r['tavily_list']['jina_avg']}, Tavily avg {r['tavily_list']['tavily_avg']}, agreement {r['agreement_on_tavily_links']}")
    print(json.dumps(o, ensure_ascii=False))
