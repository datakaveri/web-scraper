"""Pure text corpus from a finished run: no HTML tags, no Markdown symbols. Works the same whichever engine fetched the page,
because every page already has Crawl4AI's clean Markdown (p001.md) and, with Gemini on, Gemini's main text (p001.gemini.json).

    python corpus.py <run folder>

Writes, inside the run folder:
  clean/plain/<link>/<page>.txt    rule-based: Crawl4AI's Markdown with links, images, headings marks and tables flattened to text
  clean/gemini/<link>/<page>.txt   Gemini: only the main content, menus/ads/footers removed (only when Gemini was on)
  clean/corpus.jsonl               one line per page: url, title, link, engine, rank, rank_score, authority, source, eat, words, both texts
Also makes ranking.json (rank.py) first, so every page in the corpus carries its score.
"""
import csv, html, json, os, re, sys


def md_to_text(md):
    t = md
    t = re.sub(r"```.*?\n(.*?)```", r"\1", t, flags=re.S)                 # code blocks: keep the code
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", t)                            # images
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)                        # links: keep the words
    t = re.sub(r"<[^>]+>", "", t)                                         # any HTML left in the Markdown
    t = re.sub(r"^\s{0,3}#{1,6}\s*", "", t, flags=re.M)                   # heading marks
    t = re.sub(r"^\s*[-*+]\s+", "", t, flags=re.M)                        # bullets
    t = re.sub(r"^\s*>\s?", "", t, flags=re.M)                            # quotes
    t = re.sub(r"^\s*\|?\s*:?-{3,}.*$", "", t, flags=re.M)                # table separator rows
    t = re.sub(r"\s*\|\s*", " | ", t).replace(" | \n", "\n")              # table cells
    t = re.sub(r"(\*\*|__|\*|_|`|~~)(?=\S)(.+?)(?<=\S)\1", r"\2", t)      # bold, italic, code
    t = html.unescape(t)
    t = re.sub(r"^[ |]+|[ |]+$", "", t, flags=re.M)
    t = re.sub(r"[ \t]+", " ", t)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def gemini_text(path):
    try:
        blocks = json.load(open(path, encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    out = []
    for b in blocks if isinstance(blocks, list) else [blocks]:
        if isinstance(b, dict) and not b.get("error"):
            c = b.get("content", b.get("text", ""))
            out += c if isinstance(c, list) else [c]
    return md_to_text("\n\n".join(str(x) for x in out if x))


def build(run):
    rows = list(csv.DictReader(open(os.path.join(run, "manifest.csv"), encoding="utf-8")))
    src = {}
    sp = os.path.join(run, "input", "sources.json")
    if os.path.isfile(sp):
        src = json.load(open(sp, encoding="utf-8"))
    pages = {}                                                            # pages/L001/p001 -> url, engine
    for r in rows:
        f = r["saved_file"].replace("\\", "/")
        if f.startswith("pages/") and f.endswith(".html"):
            pages[f[:-5]] = {"url": r["source_url"], "engine": r["tool"], "link": r["link_id"]}
    rk = {}
    try:                                                                  # trust and relevance per page, from rank.py
        import rank
        rk = {p["id"]: p for p in rank.build(run)["pages"]}
    except Exception as e:
        print(f"ranking: not made, {e}", flush=True)
    cd = os.path.join(run, "clean")
    n_plain = n_gem = 0
    with open(os.path.join(cd if os.makedirs(cd, exist_ok=True) is None else cd, "corpus.jsonl"), "w", encoding="utf-8") as jl:
        for key, p in sorted(pages.items()):
            md_p = os.path.join(run, key + ".md")
            plain = md_to_text(open(md_p, encoding="utf-8", errors="replace").read()) if os.path.isfile(md_p) else ""
            gem = gemini_text(os.path.join(run, key + ".gemini.json"))
            name = os.path.basename(key) + ".txt"
            for kind, text in (("plain", plain), ("gemini", gem)):
                if text:
                    d = os.path.join(cd, kind, p["link"]); os.makedirs(d, exist_ok=True)
                    open(os.path.join(d, name), "w", encoding="utf-8").write(text + "\n")
            n_plain += bool(plain); n_gem += bool(gem)
            s = src.get(p["link"], {})
            title = s.get("title") or next((l for l in plain.splitlines() if l.strip()), "")[:200]
            jl.write(json.dumps({"id": key.split("/", 1)[1], "link": p["link"], "url": p["url"], "engine": p["engine"],
                                 "title": rk.get(key.split("/", 1)[1], {}).get("title") or title,
                                 "rank": rk.get(key.split("/", 1)[1], {}).get("rank"),
                                 "rank_score": rk.get(key.split("/", 1)[1], {}).get("rank_score", s.get("score")),
                                 "authority": rk.get(key.split("/", 1)[1], {}).get("authority"), "source": rk.get(key.split("/", 1)[1], {}).get("source"),
                                 "eat": rk.get(key.split("/", 1)[1], {}).get("eat"),
                                 "words": len(plain.split()), "text": plain, "gemini_text": gem}, ensure_ascii=False) + "\n")
    return len(pages), n_plain, n_gem


if __name__ == "__main__":
    n, a, b = build(sys.argv[1])
    print(f"corpus: {n} pages, {a} plain text, {b} Gemini text, in clean/")
