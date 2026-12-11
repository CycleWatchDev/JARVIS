#!/bin/bash
# JARVIS setup for macOS. Double-click it (the first time: right-click > Open, see docs/SETUP_MAC.md).
# It finds Python 3.12 (or, with your yes, downloads a private copy), makes JARVIS's own Python
# environment (.venv), installs what JARVIS needs with uv, runs the setup questions, then starts
# JARVIS. Running it again is safe: it only fills in what's missing.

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

# ---- Fast installs ---------------------------------------------------------------------------
# uv installs Python packages many times faster than pip. It keeps its downloads in ~/.jarvis/uv,
# next to JARVIS's other data. If uv can't be used for any reason, plain pip still works.
UVROOT="$HOME/.jarvis/uv"
export UV_PYTHON_INSTALL_DIR="$UVROOT/python" UV_CACHE_DIR="$UVROOT/cache" UV_LINK_MODE=copy
UV=""

yes_or_no() {          # yes_or_no "Question?" -> 0 for yes (just Return means yes)
  local a=""
  read -r -p "  $1 [Y/n] " a || a=""
  case "$a" in [Nn]*) return 1 ;; *) return 0 ;; esac
}

get_uv() {             # uv on its own (only needed when there's no Python 3.12 yet)
  for c in "$UVROOT/bin/uv" "$(command -v uv 2>/dev/null)"; do
    if [ -n "$c" ] && [ -x "$c" ]; then UV="$c"; return 0; fi
  done
  echo "  Getting the installer (uv, from astral.sh)..."
  curl -LsSf https://astral.sh/uv/install.sh \
    | env UV_INSTALL_DIR="$UVROOT/bin" UV_NO_MODIFY_PATH=1 INSTALLER_NO_MODIFY_PATH=1 sh >/dev/null || return 1
  [ -x "$UVROOT/bin/uv" ] && UV="$UVROOT/bin/uv"
}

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
if [ -z "$PY" ] || [ "${JARVIS_USE_UV_PYTHON:-}" = "1" ]; then
  echo "  JARVIS needs Python 3.12. It can download its own private copy (about 20 MB, into"
  echo "  ~/.jarvis; nothing else on this Mac changes and no password is needed)."
  if yes_or_no "Download it now?" && get_uv && "$UV" python install 3.12 -q; then
    PY="$(UV_PYTHON_PREFERENCE=only-managed "$UV" python find 3.12 2>/dev/null)"
  fi
  if [ -z "$PY" ]; then
    echo "  Python 3.12 isn't set up. Instead you can install it yourself, either:"
    echo "    - with Homebrew (https://brew.sh), run in Terminal:   brew install python@3.12"
    echo "    - or get the macOS installer for Python 3.12 from https://www.python.org/downloads/macos/"
    echo "  Then double-click 'Setup JARVIS.command' again."
    echo
    read -r -p "  Press Return to close. " _
    exit 1
  fi
fi
echo "  Using $PY"

# ---- JARVIS's own Python environment -------------------------------------------------------
if [ ! -x ".venv/bin/python" ]; then
  echo "  Creating JARVIS's Python environment..."
  "$PY" -m venv .venv || fail
fi
VPY="$DIR/.venv/bin/python"

install_reqs() {       # install_reqs requirements.txt -> uv first, pip if uv can't
  if [ -n "$UV" ] && "$UV" pip install --python "$VPY" -q -r "$1"; then return 0; fi
  "$VPY" -m pip install -q -r "$1"
}

echo "  Installing JARVIS (a minute or two the first time)..."
if [ -z "$UV" ]; then
  "$VPY" -m pip install -q --upgrade pip uv && [ -x "$DIR/.venv/bin/uv" ] && UV="$DIR/.venv/bin/uv"
fi
install_reqs requirements.txt || fail

echo "  Installing voice and camera features (optional)..."
if ! install_reqs requirements-voice.txt; then
  echo "  Voice didn't install; you can still type to JARVIS. Send the lines above to Claude if you want it."
fi

if [ "${JARVIS_SETUP_INSTALL_ONLY:-}" = "1" ]; then   # the GitHub check of this script stops here
  echo "  Installed."
  exit 0
fi

# ---- Setup questions (Claude sign-in, Schoology, start at login) ----------------------------
"$VPY" -m jarvis setup || fail

echo
echo "  Starting JARVIS..."
exec "$DIR/Start JARVIS.command"
