#!/bin/bash
# JARVIS setup for macOS. Double-click it (the first time: right-click > Open, see docs/SETUP_MAC.md).
# It finds Python 3.12, makes JARVIS's own Python environment (.venv), installs what JARVIS needs,
# runs the setup questions, then starts JARVIS. Running it again is safe: it only fills in what's missing.

cd "$(dirname "$0")" || exit 1
DIR="$(pwd)"

fail() {
  echo
  echo "  Something went wrong above. Copy everything in this window and send it to Claude"
  echo "  (never send settings.cfg: it holds your private calendar link)."
  echo
  read -r -p "  Press Return to close. " _
  exit 1
}

if [ ! -f "$DIR/requirements.txt" ]; then
  echo
  echo "  JARVIS needs to be unzipped first: double-click the .zip in Finder,"
  echo "  open the new folder, and run 'Setup JARVIS.command' from there."
  echo
  read -r -p "  Press Return to close. " _
  exit 1
fi

echo
echo "  ==============================="
echo "        J.A.R.V.I.S.  -  setup"
echo "  ==============================="
echo

# ---- Python 3.12 ---------------------------------------------------------------------------
PY=""
for c in /opt/homebrew/bin/python3.12 /usr/local/bin/python3.12 \
         /Library/Frameworks/Python.framework/Versions/3.12/bin/python3.12 \
         "$(command -v python3.12 2>/dev/null)"; do
  if [ -n "$c" ] && [ -x "$c" ] && "$c" -c 'import sys; assert sys.version_info[:2] == (3, 12)' 2>/dev/null; then
    PY="$c"
    break
  fi
done
if [ -z "$PY" ]; then
  echo "  JARVIS needs Python 3.12, and it isn't on this Mac yet. Either:"
  echo "    - with Homebrew (https://brew.sh), run in Terminal:   brew install python@3.12"
  echo "    - or get the macOS installer for Python 3.12 from https://www.python.org/downloads/macos/"
  echo "  Then double-click 'Setup JARVIS.command' again."
  echo
  read -r -p "  Press Return to close. " _
  exit 1
fi
echo "  Using $PY"

# ---- JARVIS's own Python environment -------------------------------------------------------
if [ ! -x ".venv/bin/python" ]; then
  echo "  Creating JARVIS's Python environment..."
  "$PY" -m venv .venv || fail
fi
VPY="$DIR/.venv/bin/python"

echo "  Installing JARVIS (a few minutes the first time)..."
"$VPY" -m pip install --upgrade pip -q || fail
"$VPY" -m pip install -r requirements.txt -q || fail

echo "  Installing voice features (optional)..."
if ! "$VPY" -m pip install -r requirements-voice.txt -q; then
  echo "  Voice didn't install; you can still type to JARVIS. Send the lines above to Claude if you want it."
fi

# ---- Setup questions (Claude sign-in, Schoology, start at login) ----------------------------
"$VPY" -m jarvis setup || fail

echo
echo "  Starting JARVIS..."
exec "$DIR/Start JARVIS.command"
