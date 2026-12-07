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
    for k in ("SCHOOLOGY_ICAL_URL", "SCHOOLOGY_KEY", "SCHOOLOGY_SECRET", "EXTRA_ICAL", "NTFY_TOPIC"):
        monkeypatch.delenv(k, raising=False)
    yield
