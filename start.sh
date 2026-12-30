#!/usr/bin/env bash
# Starts the Scraping Pipeline and opens its page: http://127.0.0.1:8790 (another port: PIPELINE_PORT=9000 ./start.sh)
cd "$(dirname "$0")"
if [ ! -x envs/main/bin/python ] || [ ! -x envs/crawl4ai/bin/python ] || [ ! -x envs/scrapling/bin/python ]; then
  echo "The environments are not set up yet. Run once:  bash setup.sh"
  exit 1
fi
[ -f keys.env ] || cp keys.env.example keys.env
cd app
exec ../envs/main/bin/python app.py
