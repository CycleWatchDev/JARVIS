#!/bin/bash
# Starts JARVIS on a Mac. Double-click it (the first time: right-click > Open).
cd "$(dirname "$0")" || exit 1

if [ ! -x ".venv/bin/python" ]; then
  echo "  Run 'Setup JARVIS.command' first."
  read -r -p "  Press Return to close. " _
  exit 1
fi

".venv/bin/python" -m jarvis voice
code=$?
# 2 = JARVIS is already running: nothing to fix
if [ "$code" -ne 0 ] && [ "$code" -ne 2 ]; then
  echo
  echo "  JARVIS stopped with an error (code $code). Copy this window, and ~/.jarvis/logs/jarvis.log,"
  echo "  and send them to Claude (never settings.cfg)."
  read -r -p "  Press Return to close. " _
fi
exit "$code"
