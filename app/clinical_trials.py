"""Clinical trials from ClinicalTrials.gov through its official API: no browser, so much faster than opening the pages.

    python clinical_trials.py NCT04280705 https://clinicaltrials.gov/study/NCT00000102
    python clinical_trials.py --file my_list.txt                       one NCT number or study address per line
    python clinical_trials.py --condition "type 2 diabetes" --status RECRUITING --max 200
    python clinical_trials.py --condition asthma --term "inhaler children" --docs

Output: output/trials_<date_time>/ (or --out FOLDER)
    trials.csv          one row per trial, opens in Excel
    text/<NCT>.txt      every field of the trial as readable text
    json/<NCT>.json     the full record, exactly as the API returned it
    docs/<NCT>/*.pdf    protocol, statistical plan, consent form (only with --docs, only when the trial has them)
A long run stopped? Run the same command again with the same --out FOLDER: PDFs already saved are not downloaded again.
API documentation: https://clinicaltrials.gov/data-api/api
"""
import argparse, csv, json, os, re, sys, time
from datetime import datetime

import requests
try:
    import truststore; truststore.inject_into_ssl()
except ImportError:
    pass

API = "https://clinicaltrials.gov/api/v2/studies"
DOCS = "https://cdn.clinicaltrials.gov/large-docs"
UA = os.environ.get("PIPELINE_UA", "ScrapingPipeline/0.1")
PAUSE = 1.0                                             # seconds between requests; please keep it at 1 or more
STATUS = ("RECRUITING", "NOT_YET_RECRUITING", "ENROLLING_BY_INVITATION", "ACTIVE_NOT_RECRUITING", "COMPLETED",
          "SUSPENDED", "TERMINATED", "WITHDRAWN", "UNKNOWN")
COLUMNS = ["nct_id", "title", "status", "phase", "study_type", "conditions", "interventions", "sponsor", "enrollment", "start_date",
           "completion_date", "sex", "minimum_age", "maximum_age", "countries", "has_results", "documents", "url", "summary"]
http = requests.Session(); http.headers["User-Agent"] = UA


def get(url, **kw):
    """One polite request; a busy server (429, 5xx) or a dropped connection is tried again, slower each time."""
    for attempt in range(5):
        time.sleep(PAUSE)
        try:
            r = http.get(url, timeout=60, **kw)
        except requests.RequestException as e:
            err = type(e).__name__
        else:
            if r.status_code < 400:
                return r
            if r.status_code != 429 and r.status_code < 500:
                raise RuntimeError(f"HTTP {r.status_code}: {r.text[:200].strip()}")
            err = f"HTTP {r.status_code}"
        print(f"  {err}, trying again", flush=True); time.sleep(5 * 2 ** attempt)
    raise RuntimeError(f"no answer after 5 tries ({err}): {url}")


def by_id(ids):
    for i in range(0, len(ids), 100):
        yield from get(API, params={"filter.ids": ",".join(ids[i:i + 100]), "pageSize": 100}).json().get("studies", [])


def by_search(a):
    q = {"query.cond": a.condition, "query.term": a.term, "filter.overallStatus": ",".join(a.status or []), "countTotal": "true"}
    q = {k: v for k, v in q.items() if v}
    n = 0
    while n < a.max:
        d = get(API, params={**q, "pageSize": min(100, a.max - n)}).json()
        if "totalCount" in d:
            print(f"{d['totalCount']} trials match, taking up to {a.max}", flush=True)
        for s in d.get("studies", []):
            n += 1; yield s
        if not d.get("nextPageToken"):
            return
        q["pageToken"] = d["nextPageToken"]


def as_text(x, depth=0):
    """Any part of the record as indented text: nothing is left out, nothing is added."""
    pad = "  " * depth
    if isinstance(x, dict):
        for k, v in x.items():
            name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", k).replace(" Module", ""); name = name[:1].upper() + name[1:]
            if isinstance(v, (dict, list)):
                yield f"{pad}{name}:"; yield from as_text(v, depth + 1)
            else:
                yield f"{pad}{name}: {v}"
    else:
        for v in x:
            if isinstance(v, (dict, list)):
                yield from as_text(v, depth); yield ""
            else:
                yield f"{pad}- {v}"


def row(s):
    p = s["protocolSection"]
    m = lambda name: p.get(name, {})
    ident, st, des, el = m("identificationModule"), m("statusModule"), m("designModule"), m("eligibilityModule")
    return {"nct_id": ident["nctId"], "title": ident.get("briefTitle", ""), "status": st.get("overallStatus", ""),
            "phase": "; ".join(des.get("phases", [])), "study_type": des.get("studyType", ""),
            "conditions": "; ".join(m("conditionsModule").get("conditions", [])),
            "interventions": "; ".join(i.get("name", "") for i in m("armsInterventionsModule").get("interventions", [])),
            "sponsor": m("sponsorCollaboratorsModule").get("leadSponsor", {}).get("name", ""),
            "enrollment": des.get("enrollmentInfo", {}).get("count", ""), "start_date": st.get("startDateStruct", {}).get("date", ""),
            "completion_date": st.get("completionDateStruct", {}).get("date", ""), "sex": el.get("sex", ""),
            "minimum_age": el.get("minimumAge", ""), "maximum_age": el.get("maximumAge", ""),
            "countries": "; ".join(sorted({c["country"] for c in m("contactsLocationsModule").get("locations", []) if c.get("country")})),
            "has_results": s.get("hasResults", False), "documents": len(documents(s)),
            "url": f"https://clinicaltrials.gov/study/{ident['nctId']}", "summary": m("descriptionModule").get("briefSummary", "")}


def documents(s):
    return [d["filename"] for d in s.get("documentSection", {}).get("largeDocumentModule", {}).get("largeDocs", []) if d.get("filename")]


def save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".part", "wb") as f:                # a stopped run never leaves half a file under the real name
        f.write(data if isinstance(data, bytes) else data.encode("utf-8"))
    os.replace(path + ".part", path)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ids", nargs="*", help="NCT numbers or clinicaltrials.gov study addresses")
    ap.add_argument("--file", help="text file with NCT numbers or study addresses")
    ap.add_argument("--condition", help="disease or condition to search for")
    ap.add_argument("--term", help="other words to search for")
    ap.add_argument("--status", nargs="+", choices=STATUS, metavar="STATUS", help="only these: " + ", ".join(STATUS))
    ap.add_argument("--max", type=int, default=100, help="most trials to take from a search (default 100)")
    ap.add_argument("--docs", action="store_true", help="also download the PDFs attached to each trial")
    ap.add_argument("--out", help="output folder")
    a = ap.parse_args()
    given = " ".join(a.ids) + (" " + open(a.file, encoding="utf-8-sig").read() if a.file else "")
    ids = list(dict.fromkeys(x.upper() for x in re.findall(r"NCT\d{8}", given, re.I)))
    search = bool(a.condition or a.term or a.status)
    if bool(ids) == search:
        sys.exit("Give NCT numbers (or --file), or a search with --condition / --term / --status, not both. See --help")
    out = a.out or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "output", f"trials_{datetime.now():%Y%m%d_%H%M%S}")
    os.makedirs(out, exist_ok=True)
    rows, failed = [], []
    with open(os.path.join(out, "trials.csv"), "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, COLUMNS); w.writeheader()
        for s in (by_search(a) if search else by_id(ids)):
            r = row(s); n = r["nct_id"]
            save(os.path.join(out, "json", n + ".json"), json.dumps(s, ensure_ascii=False, indent=1))
            save(os.path.join(out, "text", n + ".txt"), f"{r['title']}\n{r['url']}\n\n" + "\n".join(as_text(s)) + "\n")
            for name in documents(s) if a.docs else []:
                pdf = os.path.join(out, "docs", n, os.path.basename(name))
                if os.path.exists(pdf):                  # already there from a run that stopped
                    continue
                try:
                    save(pdf, get(f"{DOCS}/{n[-2:]}/{n}/{name}").content)
                except RuntimeError as e:
                    failed.append(f"{n} {name}: {e}")
            w.writerow(r); rows.append(n)
            if len(rows) % 100 == 0:
                print(f"  {len(rows)} saved", flush=True)
    got = set(rows); missing = [i for i in ids if i not in got]
    print(f"{len(rows)} trials saved in {os.path.abspath(out)}")
    if missing:
        print("Not returned by ClinicalTrials.gov (wrong or replaced number):", ", ".join(missing))
    for x in failed:
        print("Document not saved:", x)
    if missing or failed:
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as e:
        sys.exit(f"Stopped: {e}")
