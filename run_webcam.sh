#!/usr/bin/env bash
# macOS/Linux launcher: creates a venv, installs deps, runs the streamer.
set -e
cd "$(dirname "$0")"
if [ "$(uname)" = "Darwin" ] && ! command -v brew >/dev/null; then
  echo "Homebrew not found (optional): libusb-package bundles libusb if available."
fi
# Prefer Python 3.14..3.11: pyvirtualcam (--vcam) has no wheels for 3.15+.
if [ ! -d .venv ]; then
  PY=python3
  for v in 3.14 3.13 3.12 3.11; do
    if command -v "python$v" >/dev/null; then PY="python$v"; break; fi
  done
  echo "Creating .venv with $PY"
  "$PY" -m venv .venv
fi
.venv/bin/pip install -q -r requirements.txt
if [ "$1" = "--gui" ]; then
  shift
  exec .venv/bin/python gear360_gui.py "$@"
fi
exec .venv/bin/python gear360_webcam.py "$@"
