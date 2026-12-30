"""The final output of a run: one clean folder with every file and every page's text, each with its metadata.

<run>/final/
  files/<link>/<name>          every downloaded file (PDF, CSV, XLSX...), same file as in files/ (hard link, no extra space)
  text/<link>/<page>.txt       the clean text of every saved page by rules (always there)
  text/<link>/<page>.gemini.txt  the same page cleaned by Gemini (only when Gemini returned text)
  metadata/files/<link>/<name>.json
  metadata/text/<link>/<page>.txt.json
  index.csv                    one row per item: open it in Excel to see everything at once
  index.jsonl                  the same, one JSON per line, for code

Metadata fields
  item, kind, file_type, bytes, sha256      the file itself
  source_url                                the address the file or page was fetched from
  found_on                                  the page that linked to the file (files)
  raw_file                                  the raw file it came from (the HTML of a page, or the file in files/)
  cleaned_by                                text: rules or Gemini
  gemini                                    text: Gemini's status for the page: worked / failed (why) / off
  link_id, start_url                        the link this came from (a search result, or a link you gave)
  title                                     the page's own <title>, else the search result's title
  extracted_at, engine, status              when and how it was fetched
  search                                    the search result as the engine returned it (title, link, snippet, date,
                                            scores, raw answer), or null for links given directly
  ranking                                   relevance score, authority 0-7, source tier, E-A-T 0-7 (pages)

Also writes <run>/README.md, which explains every file and folder of the run.
Run:  python metadata.py <run folder>
"""
import csv
import hashlib
import html as htmllib
import json
import os
import re
import shutil
import sys
from datetime import datetime, timezone

README = """# {name}

{what}

| Where | What it is |
|---|---|
| `final/` | **The clean output.** `files/` every downloaded file, `text/` the clean text of every page (`.txt` by rules, always; `.gemini.txt` by Gemini when it worked), `metadata/` one `.json` per item (where it came from, when, the search result), `index.csv` everything in one table |
| `pages/<link>/pNNN.html` | Raw: the page exactly as the browser had it |
| `pages/<link>/pNNN.md` | Rule-cleaned Markdown by Crawl4AI (its pruning filter removes menus, footers, link lists) |
| `pages/<link>/pNNN.gemini.json` | Gemini's structured version of the page (blocks of main text), when Gemini is on |
| `pages/<link>/links_found.json` | Every link on the start page, with its priority score and whether it was skipped |
| `pages/<link>/buttons_found.json` | Every button the Browser explorer clicked and what it did: new page (and where), download, opened something on the page, or nothing |
| `files/<link>/` | Downloaded files, as fetched (the same files are in `final/files/`) |
| `clean/plain/`, `clean/gemini/` | Working copies of both texts, for the Clean text button (`final/text/` has the same texts) |
| `clean/corpus.jsonl` | All page texts with their scores, one JSON per line |
| `input/` | What the run started from: the topic search answer (`search_answer.json`), the results kept (`sources.json`), or your PDF |
| `links.csv` | Every start link and what happened to it (engine, result) |
| `manifest.csv` | Every page and file saved, with its source address, the page it was found on, time, tool and checksum. A CSV file: Excel opens it by default |
| `plan.json` | The settings each link was run with (depth `auto` = decided per link) |
| `ranking.json` | Relevance score, Authority 0-7 and E-A-T 0-7 per page (the Ranking button) |
| `meta.json` | The run itself: when, the command, the input |
| `run.log` | Everything the run did, line by line |
"""


def _sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _title(p):
    try:
        m = re.search(r"<title[^>]*>(.*?)</title>", open(p, encoding="utf-8", errors="replace").read(400000), re.S | re.I)
        return htmllib.unescape(re.sub(r"\s+", " ", m.group(1)).strip())[:300] if m else ""
    except OSError:
        return ""


def _load(p, default):
    try:
        return json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _gemini_error(p):
    """Why Gemini gave no text for a page, from what it returned."""
    if not os.path.isfile(p):
        return "no Gemini answer saved: the run stopped (time limit or stopped by you) before this page was cleaned"
    blocks = _load(p, [])
    err = next((b.get("content") for b in blocks if isinstance(b, dict) and b.get("error")), None) if isinstance(blocks, list) else None
    if not err:
        return "Gemini answered with no text for this page"
    err = err if isinstance(err, str) else json.dumps(err)
    if "429" in err or "quota" in err.lower():
        return "Google said quota exceeded (429): the free-tier limit of Gemini requests was used up"
    return "Gemini returned an error: " + re.sub(r"\s+", " ", err)[:200]


def _place(src, dst):
    """The same file in final/: a hard link (no extra disk space), else a copy."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst):
        os.remove(dst)
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def build(run):
    rows = list(csv.DictReader(open(os.path.join(run, "manifest.csv"), encoding="utf-8")))
    src = _load(os.path.join(run, "input", "sources.json"), None) or _load(os.path.join(run, "sources.json"), {})
    meta = _load(os.path.join(run, "meta.json"), {})
    rank = {p["id"]: p for p in _load(os.path.join(run, "ranking.json"), {}).get("pages", [])}
    corpus = {}
    try:
        for l in open(os.path.join(run, "clean", "corpus.jsonl"), encoding="utf-8"):
            x = json.loads(l); corpus[x["id"]] = x
    except (OSError, ValueError):
        pass
    starts, texts = {}, {}
    try:
        for l in csv.DictReader(open(os.path.join(run, "links.csv"), encoding="utf-8")):
            starts[l.get("link_id") or l.get("id")] = l.get("url", "")
            texts[l.get("link_id") or l.get("id")] = l.get("link_text", "")   # older runs: "title | snippet" of the search result
    except OSError:
        pass
    cmd = meta.get("cmd", "")
    model = (re.search(r"--model (\S+)", cmd) or [None, "gemini"])[1]
    topic = meta.get("input", "") if meta.get("mode") == "topic" else ""
    fin = os.path.join(run, "final")
    shutil.rmtree(fin, ignore_errors=True)
    shutil.rmtree(os.path.join(run, "metadata"), ignore_errors=True)      # older layout: metadata now lives in final/
    made = []

    def search_of(link):
        s = src.get(link)
        if not s:
            return None
        return {"engine": s.get("engine"), "topic": s.get("topic") or topic, "sites": s.get("sites", ""), "since": s.get("since", ""),
                "searched_at": s.get("searched_at", ""), "position": s.get("search_rank"),
                "title": s.get("title", ""), "link": s.get("url") or starts.get(link, ""),
                "snippet": s.get("snippet") or (texts.get(link, "").split(" | ", 1) + [""])[1],
                "published": s.get("published", ""), "relevance_jina": s.get("score"), "relevance_engine": s.get("engine_score"),
                "as_returned": s.get("as_returned")}

    def describe(item, kind, path, row, **extra):
        link = row["link_id"]
        s = search_of(link)
        d = {"item": item, "kind": kind, "file_type": os.path.splitext(item)[1].lstrip(".").lower(),
             "bytes": os.path.getsize(path), "sha256": _sha(path),
             "source_url": row["source_url"], "found_on": row.get("found_on") or None, "raw_file": None, "cleaned_by": None, "gemini": None,
             "link_id": link, "start_url": starts.get(link, ""), "title": "", "extracted_at": row.get("fetched_at", ""),
             "engine": row.get("tool", ""), "status": row.get("status", ""), "search": s, "ranking": None}
        d.update(extra)
        d["title"] = d["title"] or (s or {}).get("title", "")
        q = os.path.join(fin, "metadata", item + ".json")
        os.makedirs(os.path.dirname(q), exist_ok=True)
        json.dump(d, open(q, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        made.append(d)

    for r in rows:
        f = (r.get("saved_file") or "").replace("\\", "/")
        if not f or not os.path.isfile(os.path.join(run, f)):
            continue
        if f.startswith("pages/") and f.endswith(".html"):                # a page: its clean text goes to final/text/
            pid = f[len("pages/"):-5]
            c = corpus.get(pid, {})
            gem, plain = (c.get("gemini_text") or "").strip(), (c.get("text") or "").strip()
            rk = rank.get(pid)
            ranking = {k: rk.get(k) for k in ("rank", "rank_score", "rank_why", "authority", "source", "tier", "eat", "eat_parts")} if rk else None
            title = _title(os.path.join(run, f))
            if gem:
                gstat = {"status": "worked", "model": model, "file": f"text/{pid}.gemini.txt"}
            elif "--engine-gemini" in cmd:
                gstat = {"status": "failed", "model": model, "why": _gemini_error(os.path.join(run, f[:-5] + ".gemini.json"))}
            else:
                gstat = {"status": "off", "why": "Gemini was off for this run"}
            item = f"text/{pid}.txt"                                       # rule-based text: always
            p = os.path.join(fin, item); os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, "w", encoding="utf-8").write(plain + "\n")
            describe(item, "page text (rule-based)", p, r, raw_file=f, title=title, ranking=ranking,
                     cleaned_by="rules: Crawl4AI fit_markdown, then Markdown removed", gemini=gstat)
            if gem:                                                        # Gemini's text: only when it worked
                item = f"text/{pid}.gemini.txt"
                p = os.path.join(fin, item)
                open(p, "w", encoding="utf-8").write(gem + "\n")
                describe(item, "page text (Gemini)", p, r, raw_file=f, title=title, ranking=ranking,
                         cleaned_by=f"Gemini ({model}): main text of the page, word for word", gemini=gstat)
        elif f.startswith("files/"):                                       # a downloaded file
            item = f
            _place(os.path.join(run, f), os.path.join(fin, item))
            describe(item, "downloaded file", os.path.join(fin, item), r, raw_file=f)

    if made:
        with open(os.path.join(fin, "index.jsonl"), "w", encoding="utf-8") as fh:
            for d in made:
                fh.write(json.dumps(d, ensure_ascii=False) + "\n")
        cols = ["item", "kind", "title", "source_url", "found_on", "start_url", "extracted_at", "engine", "cleaned_by", "bytes",
                "search_engine", "search_title", "search_snippet", "relevance", "authority", "eat"]
        with open(os.path.join(fin, "index.csv"), "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh); w.writerow(cols)
            for d in made:
                s, k = d["search"] or {}, d["ranking"] or {}
                w.writerow([d["item"], d["kind"], d["title"], d["source_url"], d["found_on"] or "", d["start_url"], d["extracted_at"],
                            d["engine"], d["cleaned_by"] or "", d["bytes"], s.get("engine") or "", s.get("title") or "",
                            (s.get("snippet") or "")[:300], k.get("rank_score", ""), k.get("authority", ""), k.get("eat", "")])
    what = (f"Topic search: **{topic}**" if topic else f"Input: {meta.get('input', '')}") + \
           (f" · started {datetime.fromtimestamp(meta['started']).strftime('%Y-%m-%d %H:%M')}" if meta.get("started") else "") + \
           f" · {sum(d['kind'] == 'page text (rule-based)' for d in made)} page texts, {sum(d['kind'] == 'downloaded file' for d in made)} files in `final/`"
    open(os.path.join(run, "README.md"), "w", encoding="utf-8").write(README.format(name=os.path.basename(os.path.normpath(run)), what=what))
    return len(made)


if __name__ == "__main__":
    print(f"final output: {build(sys.argv[1])} items in {os.path.join(sys.argv[1], 'final')}")
