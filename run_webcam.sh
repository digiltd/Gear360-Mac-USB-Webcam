#!/usr/bin/env bash
# macOS/Linux launcher: creates a venv, installs deps, runs the streamer.
set -e
cd "$(dirname "$0")"
if [ "$(uname)" = "Darwin" ] && ! command -v brew >/dev/null; then
  echo "Homebrew not found (optional): libusb-package bundles libusb if available."
fi
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt
exec .venv/bin/python gear360_webcam.py "$@"
