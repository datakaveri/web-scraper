<p align="center">
  <img src="app/web/rs.png" alt="Web Scraper logo" width="150">
</p>

<h1 align="center">Web Scraper</h1>

<p align="center">Scrape web pages and download the files they link to, from a simple browser interface.</p>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.12-blue" alt="Python 3.12">
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-lightgrey" alt="Windows, Linux, macOS">
</p>

![Screenshot](docs/screenshot.png)

Enter a topic, a list of web addresses or a PDF of links. The scraper saves each page as HTML and plain text, downloads linked files (PDF, CSV, Excel and others) and logs the source of each one.

It picks an engine for each site: [Crawl4AI](https://github.com/unclecode/crawl4ai) for most pages, [Playwright](https://playwright.dev/python/) for logins and search boxes, and [Scrapling](https://github.com/D4Vinci/Scrapling) for sites behind a browser check. See the [pipeline diagram](docs/pipeline.pdf).

## Installation

Requires Python 3.12 and about 3 GB of disk space.

```bash
git clone https://github.com/datakaveri/web-scraper.git
cd web-scraper
```

Then run the setup once:

- Windows: `setup.bat`
- Linux / macOS: `bash setup.sh`

## Usage

Run `start.bat` (Windows) or `./start.sh` (Linux / macOS) and open http://127.0.0.1:8790.

To use the command line instead:

```bash
cd app
../envs/main/bin/python run.py https://example.org --depth 1 --max-pages 50
```

On Windows, use `..\envs\main\Scripts\python.exe`. Add `--help` to see all options.

## Output

Each run of the scraper is saved in its own folder under `output/`:

```
final/        clean text, downloaded files and index.csv
pages/        raw HTML and Markdown
links.csv     result for each address
```

## Configuration

API keys are optional and go in `keys.env`, which the setup creates. Do not commit this file. All settings are described in [RUN.md](RUN.md).

## Notes

- robots.txt is followed by default. Some sites block automated access.
- Check a site's terms of use before scraping it.

---

Developed at the Indian Institute of Science (IISc), Bengaluru.
