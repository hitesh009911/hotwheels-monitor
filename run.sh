#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -f "config.yaml" ] && [ -f "config.example.yaml" ]; then
  cp config.example.yaml config.yaml
  echo "Created config.yaml from config.example.yaml (edit it later to enable Telegram alerts)."
fi

if [ ! -x "venv/bin/python" ]; then
  echo "Creating Python virtual environment..."
  python3 -m venv venv
fi

if ! ./venv/bin/python -c "import playwright, yaml, requests" >/dev/null 2>&1; then
  echo "Installing Python requirements..."
  ./venv/bin/python -m pip install -r requirements.txt
  echo "Installing Chromium for Playwright..."
  ./venv/bin/python -m playwright install chromium
fi

if [ ! -d "frontend/node_modules" ]; then
  echo "Installing frontend dependencies..."
  npm --prefix frontend install
fi

if [ ! -f "frontend/dist/index.html" ] || [ -n "$(find frontend/src -type f -newer frontend/dist/index.html -print -quit)" ]; then
  echo "Building React dashboard..."
  npm --prefix frontend run build
fi

echo "Starting Hot Wheels Monitor (monitor + API + React UI) at http://127.0.0.1:8080"
exec ./venv/bin/python web_dashboard.py
