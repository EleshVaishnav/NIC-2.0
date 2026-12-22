#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -x ".venv/bin/python" ]; then
  bash ./install_mac.sh
fi

BIN="NICMac/.build/release/ParmanaMac"
if [ -x "$BIN" ]; then
  echo "Launching NIC 2.0 native macOS app..."
  exec "$BIN"
elif command -v swift >/dev/null 2>&1 && [ -d "NICMac" ]; then
  echo "Building and launching NIC 2.0 native macOS app..."
  (cd NICMac && swift run)
else
  echo "Launching NIC 2.0 Web Console at http://127.0.0.1:8787 ..."
  exec .venv/bin/python -W ignore main.py web --open
fi
