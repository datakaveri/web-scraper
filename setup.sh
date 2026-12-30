#!/usr/bin/env bash
# One-time setup on Linux / macOS: three Python environments (main, crawl4ai, scrapling) and their browsers.
# Needs Python 3.12 and internet. About 2-3 GB and 10-20 minutes. Run:  bash setup.sh
set -e
cd "$(dirname "$0")"

# Python 3.12: $PYTHON, python3.12, uv's 3.12, or python3 if it is 3.12
PY="${PYTHON:-}"
if [ -z "$PY" ]; then
  if command -v python3.12 >/dev/null 2>&1; then PY=python3.12
  elif command -v uv >/dev/null 2>&1 && uv python find 3.12 >/dev/null 2>&1; then PY="$(uv python find 3.12)"
  elif command -v python3 >/dev/null 2>&1 && python3 -c 'import sys; sys.exit(sys.version_info[:2] != (3, 12))'; then PY=python3
  fi
fi
if [ -z "$PY" ]; then
  echo "Python 3.12 not found. Install it, then run this again:"
  echo "  Ubuntu/Debian:  sudo apt install python3.12 python3.12-venv"
  echo "  or with uv:     curl -LsSf https://astral.sh/uv/install.sh | sh  &&  uv python install 3.12"
  exit 1
fi
echo "Using $($PY --version) ($PY)"
"$PY" -c 'import venv' 2>/dev/null || { echo "The venv module is missing: sudo apt install python3.12-venv"; exit 1; }

echo "== 1/3 main environment (server, Playwright, search)"
"$PY" -m venv envs/main
envs/main/bin/python -m pip install -U pip -r requirements/main.txt
echo "   Playwright's Chromium and the system libraries it needs (this step may ask for your sudo password)"
envs/main/bin/python -m playwright install --with-deps chromium || {
  echo "   System libraries could not be installed (no sudo?). Installing the browser only; if pages fail to open, run:"
  echo "   sudo envs/main/bin/python -m playwright install-deps chromium"
  envs/main/bin/python -m playwright install chromium; }

echo "== 2/3 Crawl4AI environment"
"$PY" -m venv envs/crawl4ai
envs/crawl4ai/bin/python -m pip install -U pip -r requirements/crawl4ai.txt
envs/crawl4ai/bin/crawl4ai-setup

echo "== 3/3 Scrapling environment"
"$PY" -m venv envs/scrapling
envs/scrapling/bin/python -m pip install -U pip -r requirements/scrapling.txt
envs/scrapling/bin/scrapling install

[ -f keys.env ] || cp keys.env.example keys.env
chmod +x start.sh 2>/dev/null || true
echo
echo "Setup done. Put your API keys in keys.env (all optional), then start with:  ./start.sh"
