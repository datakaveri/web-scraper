# Web Scraper: full manual

New here? Read `README.md` first. For clinical trials, `app/clinical_trials.py` is much faster than this pipeline.

Give it links (a topic search or web addresses). It picks an engine for each link (Playwright, Crawl4AI or Scrapling), saves the pages as Markdown and downloads the files it finds. See `docs/pipeline.pdf`.

## What you need
- **Python 3.12.** On Windows, install it from python.org; the setup uses the `py` launcher.
- About **3 GB of free disk space** for the three environments and their browsers.
- Internet access for the first setup.

No models are shared in this folder. The setup downloads everything: the Python packages and the browsers that Playwright, Crawl4AI and Scrapling use.

## Windows
1. Double-click **`setup.bat`**. This is a one-time step and takes 5–15 minutes.
2. Optional: open `keys.env` and add your keys (see below).
3. Double-click **`start.bat`**. The UI opens at http://127.0.0.1:8790

Or from a terminal:
```bat
setup.bat
start.bat
```

## Linux / macOS
```bash
cd web-scraper
bash setup.sh     # one time, 10-20 min; finds Python 3.12 (python3.12, uv, or python3), may ask for sudo for the browser's libraries
./start.sh        # then open http://127.0.0.1:8790   (another port: PIPELINE_PORT=9000 ./start.sh)
```
- No Python 3.12? `sudo apt install python3.12 python3.12-venv`, or `uv python install 3.12`. A different name: `PYTHON=/path/to/python3.12 bash setup.sh`.
- `envs/` is not shared: it is built by `setup.sh` on each computer (the Windows one does not work on Linux).
- On Linux, "Open folder" in the UI uses `xdg-open`; saved Site logins use the system keychain (`keyring`).

## Taking over this folder
What is **not** in a shared copy, on purpose, and what to do:
- `keys.env` (API keys): setup makes it from `keys.env.example`; add your own keys (all optional, links in the file).
- Site logins and saved sign-ins (`logins.vault`, `output/_sessions/`): they belong to the person who made them and the vault only opens on their PC. Add your own in Engine settings › Playwright › Site logins, or with **Sign in now**.
- `output/`: every earlier run, with its `final/` folder and `README.md`, opens in **History**. A test login for the Engine check site is added on the first start.

## Keys (optional)
Fill these in `keys.env` (it is created from `keys.env.example`). Never share your filled-in `keys.env`.

| Key | What it does | Without it |
|---|---|---|
| `GEMINI_API_KEY` | Gemini's clean text of each page | Rule-based text only |
| `TAVILY_API_KEY` | Topic search through Tavily (made for AI agents), with its own relevance score | Other engines |
| `JINA_API_KEY` | Jina search, and the **Jina Reranker**: a relevance score 0–1 for every result of every engine | No relevance score (Tavily's own score if Tavily is used) |
| `LANGSEARCH_API_KEY` | Topic search through LangSearch (search only: its reranker is broken on their side) | Other engines |

Free keys: Tavily 1,000 searches a month (tavily.com); Jina one key for search and reranker (jina.ai). Without any key the free **Metasearch** (ddgs library, 10 engines) is used.

## Auto-scroll and proxy
- **Auto-scroll** (How to scrape, or `--scroll 10`; default 10, 0 = off): for pages that load more as you scroll. It stops early when nothing new loads.
- **Proxy** (Engine settings › General, or `--proxy http://user:pass@host:port`): every request goes through it. Get the address from your VPN or proxy provider. The password is never shown or saved.

## Cookie banners and CAPTCHAs
- **Cookie banners** (Engine settings › General, or `--cookies necessary|reject|accept|off`):
  - *Accept necessary only* (default): "Necessary only", else "Reject", and "Accept all" only when the banner has neither.
  - *Reject*: never accepts; a banner with only "Accept" stays.  *Accept all*.  *Leave them*.
  - Banners drawn inside an iframe (some consent tools, e.g. Sourcepoint) are not clicked yet.
- **CAPTCHAs always come to you** (no AI solves them in a run): a window opens on the CAPTCHA, you solve it, it closes by itself, the session is saved and the run goes on.
- **Cloudflare checks (including Turnstile) never come to you**: Scrapling handles them.
- **Logins**: the saved session first, then the saved Site login; if there is none or it fails, a window opens for you. **Let me sign in** = always you, even when a login is saved.
- **One window at a time:** when several links need a login or a CAPTCHA at once, they wait in a queue; the log says how many are ahead.

## Logins (Engine settings › Playwright › Logins)
- **Site logins**: a username and password per site. Used only when that site shows a login form. A login saved for `example.org` is also used on `www.example.org` and on another sub-site such as `portal.example.org` (when it is the only login saved for that site).
- **Sign in now**: type an address, a window opens there, you sign in yourself (and solve any CAPTCHA). The login is kept for that site and every engine uses it.
- **Let me sign in**: you sign in to every login page yourself, even when a login is saved. A test login for the Engine check site (the-internet.herokuapp.com) is saved once by default.

Site logins are stored like this:
- Kept encrypted in `logins.vault`: Windows encryption (DPAPI) on Windows, the system keychain on Linux / macOS (`keyring` package). Only your user account on your PC can read it, so **do not share it**: on another PC it cannot be opened anyway.
- Passwords are never shown again, never logged and never written into a run folder; only the server on 127.0.0.1 can change them.

## Sign-in check (our own test pages)
In Web addresses press **Sign-in check · 5**: two login pages, two CAPTCHA pages and a cookie wall, served by the pipeline itself at `/test/` (made up, nothing leaves your PC). It turns on **Let me sign in**; press Run and a window opens for each login and CAPTCHA, one at a time, and you solve them yourself. The logins are `test1` / `pass1` and `test2` / `pass2` (shown on the page). The cookie wall is clicked by the pipeline. Each press of the chip starts from zero.

## Blocker test
Put addresses in the Web addresses box (or press **Blocker sites** for nine real sites, one per kind of blocker) and press **▶ Blocker test**. The report is one table: a row per site, a column per blocker; hover a dot for the detail and the fix. For each site it checks robots.txt, bot protection, access denied, rate limit, browser refused, Cloudflare check, CAPTCHA, login wall, region block, cookie banner, JavaScript, scroll loading, iframes and download buttons, and says which engine gets through. Nothing is scraped or bypassed.

## Different port
```bash
PIPELINE_PORT=9000 ./start.sh                    # Linux/macOS
set PIPELINE_PORT=9000 && start.bat              # Windows cmd
```

## Folders
| Folder | What is in it |
|---|---|
| `app/` | Backend (`app.py` is the server, `run.py` the pipeline) plus the engines and `web/` (the UI) |
| `envs/` | Created by setup: `main`, `crawl4ai`, `scrapling` |
| `output/<run name>/final/` | **The clean output.** `files/` every downloaded file, `text/` the clean text of every page (`.txt` by rules, always; `.gemini.txt` by Gemini when it worked), `metadata/` one `.json` per item (source link, page it was found on, start link, title, when extracted, engine, size, sha256, the search result as returned, scores, Gemini's status), `index.csv` everything in one table |
| `output/<run name>/README.md` | What every file and folder of that run is |
| `output/<run name>/pages/<link>/` | Raw pages (`.html`), rule-cleaned Markdown (`.md`), Gemini's version (`.gemini.json`), `links_found.json` (every link on the start page), `buttons_found.json` (every button the explorer clicked and what it did) |
| `output/<run name>/files/`, `clean/` | Working copies (downloads as fetched; both texts for the **Clean text** button) |
| `output/<run name>/ranking.json` | Per page: relevance score 0–1, Authority 0–7, E-A-T 0–7. The **Ranking** button shows it |
| `output/<run name>/manifest.csv`, `links.csv`, `plan.json`, `run.log` | Every saved item with its source; result per link; settings used; the full log |
| `output/_sessions/` | Saved logins, one per site |
| `output/_relevance_compare/` | Search compare results (JSON + CSV) |
| `output/_button_test/` | Button test reports |
| `docs/` | `pipeline.pdf` / `.png` (how it works), `engines.pdf` / `.png` |
| `tests/` | `sample_health_sources.pdf` to try the pipeline, plus the script that made it |
| `requirements/` | Package versions for each environment |

## Command line (no UI)
Run these from `app/`, using the main environment's Python (`../envs/main/Scripts/python.exe` on Windows, `../envs/main/bin/python` on Linux):
```bash
python run.py https://example.org https://another.site --depth 0
python run.py --topic "electric mobility reports" --count 10   # writes a plan to review, then add --go
python run.py ../tests/sample_health_sources.pdf --auto --parallel 2
python run.py --help
```

## Problems
- **"server not reachable" in the UI:** the server stopped (often low memory). Run `start` again.
- **The page looks old after an update:** press Ctrl+F5.
- **Setup failed on the browser step:** run that one command again. Browser downloads sometimes time out.


## Depth: how far a crawl goes
```
depth 0   [start page]                                   only the page you gave
depth 1   [start page] -> every page it links to          (same site)
depth 2   [start page] -> those pages -> every page THEY link to
```
- Depth 1 = **all** links on the start page, not the first one. No page is opened twice (each engine keeps a list of addresses seen).
- **Max pages** stops the crawl whatever the depth: 20 links a page at depth 2 can mean 400 pages.
- **auto** (blank): depth 2 for a site's home page, 0 for any other address, 5 when a number of files is wanted.

## Browser explorer (Engine settings › General)
The crawlers (Crawl4AI, Scrapling) only follow links. Many sites put data behind **buttons** that have no address (iudx.io's dataset cards and Download button). The explorer clicks, on any site, with nothing written for one site:
- opens each header menu one by one and takes what it shows; clicks every button and card that is not a link, cards first, and notes where each leads; turns listing pages; presses **Download / Export** (a zip: the files inside that match the file types are kept)
- finds what is clickable from the page itself, without AI: buttons, things marked clickable (role, onclick, tabindex, app routes), things with the hand cursor; a box wrapping a real link is followed as that link
- closes popups over the page (welcome tips, notices) first; reports a popup a click opens (`opened a popup: Login`)
- **never clicks** anything that changes data or the account (delete, submit, buy, like, bookmark, upload, logout), view-only controls (sort, filter, grid/list, per page), pagination buttons, or the skip words
- with a saved login it signs in first, and again inside the browser for sites that lose the sign-in on reload (single sign-on, no password)
- limits: 2.5 minutes for menus, 2 minutes of clicking per page, 12 s wait for a download
- **Auto** = for sites drawn in the browser (every address returns the same app page); **Always** = every site (slower); **Off**.
- Every run saves `pages/<link>/buttons_found.json`: each button, and what it did (new page, download, opened a menu or popup, opened something on the page, nothing visible).
- Test it alone: `python app/button_test.py <site> <site>` (report in `output/_button_test/`).

## Priority links and skip pages (Engine settings › General)
- **Priority links** (off by default): links about datasets, downloads, catalogues, reports, models, use cases are opened first (+3 per such word in the address or link text, −2 for FAQ / contact / about-type pages).
- **Skip pages** (on by default): about, contact, FAQ, sitemap, privacy, terms, careers, leadership, logout… are never opened. Matched on the last part of the address (`/contact-us`) or the whole link text. Login and sign-up pages are opened: the pipeline signs in there.
- **Sign in first**: when a site has a saved login and no working session, the pipeline presses the page's Login / Sign in button and signs in before crawling.
- The log lists every link on the start page: `*` priority, `-` skipped.

## Search engines and relevance scores
| Engine | Key | Relevance score |
|---|---|---|
| **Jina** | `JINA_API_KEY` | Jina Reranker 0–1 (scores every result of every engine) |
| **Tavily** | `TAVILY_API_KEY` | its own score 0–1 for the results it found |
| **Both** | both keys | Jina + Tavily together: each result scored by the Jina Reranker, Tavily's also by Tavily (cross-rating) |
| **LangSearch** | `LANGSEARCH_API_KEY` | none: its reranker answers `500 rerank engine error` and is gone from their docs |
| **Metasearch** | none | none (ddgs reads public results pages of 10 engines; free, unofficial) |
- Every result shows both scores, or why one is missing ("Tavily cannot score links it did not find").
- **Search compare** button (next to Ranking): both engines on 2–3 topics, every link with who found it and both scores, and how much the scores agree. Same from the command line: `python app/compare_relevance.py "topic 1" "topic 2"`.

## Authority 0–7 (Ranking)
| Score | Group |
|---|---|
| 7 | Official: government (central, state, local), regulators, international organisations, their official social accounts |
| 6 | Scholarly: peer-reviewed journals, universities and research institutes (IITs, NITs, IISc) |
| 5 | Expert, reference & organisations: Wikipedia, Britannica, think tanks, preprints, industry bodies, NGOs, PSUs; government or university recognised from the page |
| 4 | News: agencies, national, regional and trade press |
| 3 | Press releases & explainers: PR wires, explainer / exam-prep / aggregator sites, user-edited wikis |
| 2 | Blogs & Q&A: Medium, Substack, Stack Overflow, Quora |
| 1 | Forums, social posts & unknown sites |
| 0 | No accountability: content farms, spam, sites rated unreliable (list empty for now) |

E-A-T = (Authority + Expertise + Trust) ÷ 3, each 0–7; Expertise and Trust = 7 × checks passed ÷ checks counted.
