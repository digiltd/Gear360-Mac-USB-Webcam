#!/usr/bin/env bash
# Build dist/Gear360.app and dist/Gear360-arm64.zip (ad-hoc signed). macOS arm64 only.
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-python3.14}"
"$PY" -c "import tkinter" || { echo "Need Python with Tk (brew install python-tk@3.14)"; exit 1; }
[ -d .venv-build ] || "$PY" -m venv .venv-build
.venv-build/bin/pip install -q -r requirements.txt -r requirements-build.txt
rm -rf build dist
.venv-build/bin/pyinstaller --noconfirm --distpath dist --workpath build packaging/gear360.spec
# Helper bundle "Gear360 Preview.app": the streamer child runs from it so macOS shows
# its own Dock name/icon ("Gear360 Preview"). Its executable is a copy of the main binary
# (codesign rejects a symlinked executable) and its Frameworks dir links back to the main
# app's, which is where the PyInstaller bootloader looks for the libraries.
H="dist/Gear360.app/Contents/Helpers/Gear360 Preview.app/Contents"
mkdir -p "$H/MacOS" "$H/Resources"
cp dist/Gear360.app/Contents/MacOS/Gear360 "$H/MacOS/Gear360 Preview"
ln -sfn ../../../Frameworks "$H/Frameworks"
cp packaging/PreviewHelper-Info.plist "$H/Info.plist"
cp packaging/Gear360-Preview.icns "$H/Resources/"

# Syphon.framework ships a root-level Modules/ dir (clang module map, unused at runtime)
# that makes codesign reject the framework as having unsealed contents.
find dist/Gear360.app -path '*Syphon.framework/Modules' -prune -exec rm -rf {} +
codesign --force -s - "dist/Gear360.app/Contents/Helpers/Gear360 Preview.app"
codesign --force --deep -s - dist/Gear360.app
codesign --verify --deep --strict dist/Gear360.app
ditto -c -k --keepParent dist/Gear360.app dist/Gear360-arm64.zip
if [ "${1:-}" = "--dmg" ]; then
  hdiutil create -volname Gear360 -srcfolder dist/Gear360.app -ov dist/Gear360-arm64.dmg
fi
echo "Built dist/Gear360.app and dist/Gear360-arm64.zip"
