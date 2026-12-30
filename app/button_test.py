"""Button test: only the Browser explorer's button clicking, on several sites, one after another.

For each site: open it, open the header menus one by one, click every button and card (depth 1, up to 6 pages,
3 minutes), and report what the clicks did. No Markdown, no Gemini, no ranking: just the clicking.
Run:  python button_test.py [url ...]          (no urls: the built-in list)
Out:  output/_button_test/<date_time>/<site>/buttons_found.json, pages, and report.json + report.md for all sites
"""
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime
from urllib.parse import urlsplit

import page_check
import run as R

SITES = [
    ("https://iudx.io/", "data portal drawn in the browser (Angular), login"),
    ("https://www.data.gov.in/", "national open data portal"),
    ("https://ndap.niti.gov.in/", "NITI data portal drawn in the browser"),
    ("https://www.mospi.gov.in/", "government site (Drupal), menus"),
    ("https://www.rbi.org.in/", "government site (classic pages)"),
    ("https://www.scrapingcourse.com/button-click", "practice page: Load more button"),
    ("https://quotes.toscrape.com/js/", "practice page: drawn by JavaScript, Next"),
]


def main(urls):
    stamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    base = os.path.join(R.HERE, "..", "output", "_button_test", stamp) if os.path.isdir(os.path.join(R.HERE, "..", "output")) \
        else os.path.join(R.HERE, "out", "_button_test", stamp)
    os.makedirs(base, exist_ok=True)
    d = {**R.DEFAULTS, "max_pages": 6, "max_result_pages": 2}
    d["file_types"] = [t.lower() for t in d["file_types"]]
    report = []
    for url, what in urls:
        name = urlsplit(url).netloc.replace("www.", "") + urlsplit(url).path.rstrip("/").replace("/", "_")
        out = os.path.join(base, name); os.makedirs(out, exist_ok=True)
        r = R.Run(out, False, skip=page_check.words(page_check.SKIP_WORDS))
        r.markdown = lambda *a, **k: None                              # clicking only
        logs = []
        r.log = lambda *a: logs.append(" ".join(str(x) for x in a))
        link = {"id": "L001", "pdf_page": "", "url": url, "kind": "page"}
        t0 = time.time()
        print(f"== {url}  ({what})", flush=True)
        err = ""
        try:
            res = r.explore(link, [url], 1, d, time.monotonic() + int(os.environ.get("BT_SECONDS", "180")), 0)
        except Exception as e:
            res, err = {"pages": [], "saved": 0}, f"{type(e).__name__}: {str(e)[:150]}"
        finally:
            try:
                r.close_browser()
            except Exception:
                pass
        bf = os.path.join(out, "pages", "L001", "buttons_found.json")
        buttons = json.load(open(bf, encoding="utf-8")) if os.path.isfile(bf) else []
        count = Counter("download: no file" if b["result"].startswith("download: no") else
                        "opened a popup" if b["result"].startswith("opened a popup") else b["result"].split(" (")[0].split(":")[0] for b in buttons)
        row = {"site": url, "what": what, "seconds": round(time.time() - t0), "pages_saved": len(res["pages"]),
               "buttons_clicked": len(buttons), "results": dict(count), "downloads_kept": res.get("saved", 0),
               "new_pages": sorted({b["to"] for b in buttons if b.get("to")})[:15], "error": err,
               "log_tail": [l for l in logs if "ERROR" in l or "failed" in l][:5]}
        report.append(row)
        print(f"   {row['seconds']} s, {row['pages_saved']} pages, {row['buttons_clicked']} buttons: {dict(count)}"
              f"{', downloads ' + str(row['downloads_kept']) if row['downloads_kept'] else ''}{', ERROR ' + err if err else ''}", flush=True)
        json.dump(logs, open(os.path.join(out, "log.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    json.dump(report, open(os.path.join(base, "report.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    keys = ["new page", "download", "download: no file", "opened a menu", "opened a popup", "opened something on this page", "nothing visible", "could not click", "error"]
    md = ["| Site | Kind | Time | Pages | Clicked | " + " | ".join(keys) + " |", "|" + "---|" * (5 + len(keys))]
    for x in report:
        md.append(f"| {x['site']} | {x['what']} | {x['seconds']} s | {x['pages_saved']} | {x['buttons_clicked']} | "
                  + " | ".join(str(x["results"].get(k, 0)) for k in keys) + " |")
    open(os.path.join(base, "report.md"), "w", encoding="utf-8").write("\n".join(md) + "\n")
    print("\n".join(md)); print("saved", base)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main([(u, "given") for u in sys.argv[1:]] or SITES)
