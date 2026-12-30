# Notes for AI coding tools

Read `README.md` for what this does and `RUN.md` for every option. This file covers the code and how to make it faster.

## Choose the tool first
- ClinicalTrials.gov: `app/clinical_trials.py` (official API v2). Do not scrape its pages: they serve a reCAPTCHA page to scrapers.
- PubMed / PMC: prefer NCBI's APIs (E-utilities, PMC's article datasets) over scraping. Not built here.
- Everything else: `app/run.py`, or the UI (`app/app.py`), which runs `run.py` as a subprocess.

## Layout
| File | Role |
|---|---|
| `app/run.py` | The pipeline. `Run.link()` handles one link: robots.txt, `probe()` (one plain request), `classify()` (picks the engine), then the engine jobs |
| `app/crawl4ai_engine.py` | Default engine. Runs in `envs/crawl4ai`, takes a `job.json` |
| `app/scrapling_engine.py` | Stealth browser engine. Runs in `envs/scrapling` |
| `app/page_check.py` | Detects challenges, logins and cookie banners; imported by the engines too |
| `app/corpus.py`, `app/metadata.py` | Build `clean/` and `final/` after a run |
| `app/clinical_trials.py` | Standalone; needs only `requests` |

Three environments exist because the engines' packages conflict. Run `run.py` with `envs/main`.

## Where the time goes
1. **A new process and browser for every link.** `Run.link()` starts an engine subprocess per link, plus a second Crawl4AI process to write Markdown after Scrapling. This is the main cost for a list of addresses.
2. **Links on one site run one after another**, even with `--parallel`, which only works across different sites.
3. **Fixed waits.** `crawl4ai_engine.py` waits 2 s after load, then scrolls up to 10 times at 0.6 s.
4. **Scrapling** is the slowest engine.
5. `Robots.wait()` leaves at least 1 s between plain requests to a site. That is politeness, not waste.

## Making it faster, best first
1. **Use an API or data download** when the site has one.
2. **Flags, no code:** `--parallel 4` (different sites), `--scroll 0` (pages that do not load more on scroll), `--depth 0` (only the pages given), `--explorer off`, `--types .pdf` (fewer downloads).
3. **Skip the browser for plain HTML.** `probe()` already has the page (first 300 KB). If it is status 200, passes `page_check.blocked` and `page_check.needs`, and holds the text you want, save it without starting an engine. Fetch it whole if it was cut at 300 KB.
4. **Batch links on one site.** At depth 0 the Crawl4AI engine already takes many addresses in `job["starts"]` and opens them with `arun_many` in one browser. `Run.link()` sends one at a time. Group by site, send one job, then map pages back to links by address. Keep the crawl delay.
5. **Skip pages already saved**, using `manifest.csv` from earlier runs.

Time the same list before and after, and compare the text saved, not only the seconds.

## Rules
- Respect robots.txt, `Crawl-delay` and 429. Do not remove `Robots.wait()`.
- A 401, 403 or 405, or a CAPTCHA, means the site refuses. Report it and look for an API or permission. Do not add ways around it.
- Never print or commit `keys.env`, `logins.vault` or `output/_sessions/`.
- The server listens on 127.0.0.1 only and has no login. Do not expose it to a network.

## Check your change
From `app/`:
```
../envs/main/Scripts/python.exe run.py https://www.niddk.nih.gov/health-information/clinical-trials https://www.cancer.gov/research/participate/clinical-trials --depth 0 --parallel 2 --name check
```
Expected: both links `ok`, and `output/check/final/index.csv` lists two page texts. Delete `output/check` before running it again. On Linux / macOS the Python is `../envs/main/bin/python`.
