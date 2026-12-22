#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

echo "> NIC 2.0 — macOS Setup"

PY_BIN="$(command -v python3 || true)"
if [ -z "$PY_BIN" ]; then
  echo "X python3 not found. Install Python 3.11+ via Homebrew or python.org."
  exit 1
fi

if [ ! -d ".venv" ]; then
  echo "> Creating .venv..."
  "$PY_BIN" -m venv .venv
fi

.venv/bin/python -m pip install --upgrade pip -q
echo "> Installing Python dependencies..."
.venv/bin/pip install -r requirements.txt -q

if command -v node >/dev/null 2>&1 && [ -f "whatsapp_bridge/package.json" ]; then
  echo "> Installing WhatsApp Bridge Node dependencies..."
  (cd whatsapp_bridge && npm install --no-audit --no-fund --silent)
fi

if [ ! -f ".env" ] && [ -f "env.example" ]; then
  cp env.example .env
  echo "> Created .env from env.example"
fi

if command -v swift >/dev/null 2>&1 && [ -d "NICMac" ]; then
  echo "> Building native macOS SwiftUI app (NICMac)..."
  (cd NICMac && swift build -c release)
fi

echo ""
echo "Setup complete! Run ./start_mac.command or 'python main.py web'."
