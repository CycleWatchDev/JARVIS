"""Keep every test away from the user's real settings.cfg (private Schoology link) and ~/.jarvis data."""
import os

import pytest


@pytest.fixture(autouse=True)
def _isolate_from_real_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_ENV_FILE", str(tmp_path / "no-settings.cfg"))
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "jarvis-data"))
    # what's in the foreground on the test machine (Outlook, Teams...) must not change policy answers
    monkeypatch.setattr("jarvis.policy.window_lookup", lambda loc=None: [])
    # no test ever opens the real webcam or locks the laptop
    monkeypatch.setattr("jarvis.camera._open_cv", lambda index: None)
    monkeypatch.setattr("jarvis.presence.lock_workstation", lambda: False)
    # ...or download a camera model (face / hand) from the internet

    def _no_download(url, dest, progress):
        raise OSError("no downloads in tests")
    monkeypatch.setattr("jarvis.camera._fetch", _no_download)
    monkeypatch.setattr("jarvis.gestures._fetch", _no_download)
    # ...or ask GitHub for a new JARVIS
    monkeypatch.setattr("jarvis.updates.fetch_latest", lambda *a, **k: None)
    # ...or ask the real Tailscale for a certificate, or send a real phone notification
    monkeypatch.setattr("jarvis.phone_tls.cert_domain", lambda cli=None: "")
    # ...or ask the real Tailscale for the laptop's address (companion.tailscale_ip)
    monkeypatch.setattr("jarvis.companion._ask_tailscale_ip", lambda: "")
    monkeypatch.setattr("jarvis.companion._ts_ip", (0.0, ""))
    monkeypatch.setattr("jarvis.phone_push._post", lambda *a, **k: 0)
    for k in ("SCHOOLOGY_ICAL_URL", "SCHOOLOGY_KEY", "SCHOOLOGY_SECRET", "EXTRA_ICAL", "NTFY_TOPIC"):
        monkeypatch.delenv(k, raising=False)
    # the Settings > Safety area rules and the emergency stop start fresh (trust.py)
    from jarvis import privacy, trust
    trust._prefs, trust._journal_store = None, None
    trust._approved.clear()
    trust._stoppers.clear()
    privacy._RUNTIME.clear()
    from jarvis import routines                  # no running routines scheduler left over (routines.py)
    routines.current = None
    from jarvis import shopping                  # no price-watch scheduler, and no real store pages read
    shopping.current = None
    from jarvis import missions                  # no missions worker left over (missions.py)
    missions.current = None

    def _no_store_pages(url):
        raise OSError("no store pages in tests")
    monkeypatch.setattr("jarvis.shopping._get", _no_store_pages)
    yield
