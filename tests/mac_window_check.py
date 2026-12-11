"""Opens the real JARVIS window on a Mac (GitHub's Mac runner, .github/workflows/mac-window.yml) and
checks that the page reaches JARVIS and gets through the launch screen to the interface.

Not a pytest file: it needs a real screen and WebKit. Exit 0 = the interface showed; 1 = it didn't.
(2026-12-11: on a real Mac the page sat on its loading screen for good, because its page rule blocked
pywebview's link to Python. None of the faked tests could see that.)"""
import json
import os
import tempfile
import threading
import time
from pathlib import Path

from jarvis.app import AppUI, page

PROBE = """JSON.stringify({link: !!(window.pywebview && window.pywebview.api),
  appOn: !!(document.getElementById('app') && document.getElementById('app').classList.contains('on')),
  noLink: !!document.getElementById('noLink')})"""
LIMIT_S = 120

u = AppUI(on_submit=lambda t: None, boot=True, music=False, data_dir=Path(tempfile.mkdtemp()))


def watch():
    t0, last = time.monotonic(), None
    while time.monotonic() - t0 < LIMIT_S:
        time.sleep(3)
        try:
            last = json.loads(u.main.evaluate_js(PROBE))
        except Exception as e:
            last = {"error": f"{type(e).__name__}: {e}"[:200]}
        print(f"[{time.monotonic() - t0:5.1f}s] {last}", flush=True)
        if isinstance(last, dict) and last.get("appOn") and u._booted.is_set():
            print("OK: the JARVIS interface showed on a Mac", flush=True)
            os._exit(0)
    print(f"FAILED: no interface after {LIMIT_S}s (last: {last}; page files: "
          f"{[page(n).name for n in ('index.html', 'orb.html', 'hud.html')]})", flush=True)
    os._exit(1)


started = u._started


def start(*a, **k):
    threading.Thread(target=watch, daemon=True).start()
    return started(*a, **k)


u._started = start
u.run()
