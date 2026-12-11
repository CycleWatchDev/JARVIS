"""The Mac's copies of the JARVIS pages (jarvis/app/__init__.py: page) and the launch screen's time limits.

On a real Mac the page sat on its loading screen for good: its page rule (script-src 'self') blocked
the way pywebview links a page to Python there, so the page never heard back (2026-12-11)."""
import re
import sys
from pathlib import Path

import pytest

import jarvis.app as app_mod

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "jarvis" / "app" / "web"
PAGES = ("index.html", "orb.html", "hud.html")


def rule(html: str) -> str:
    return re.search(r'Content-Security-Policy" content="([^"]+)"', html).group(1)


@pytest.fixture
def web(tmp_path, monkeypatch):
    for n in PAGES:
        (tmp_path / n).write_text((WEB / n).read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(app_mod, "WEB", tmp_path)
    return tmp_path


def test_windows_loads_the_pages_as_they_are(web, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    for n in PAGES:
        assert app_mod.page(n) == web / n
    assert not list(web.glob("*.mac.html"))


@pytest.mark.parametrize("name", PAGES)
def test_a_mac_gets_a_copy_that_only_adds_unsafe_eval(web, monkeypatch, name):
    monkeypatch.setattr(sys, "platform", "darwin")
    p = app_mod.page(name)
    assert p.name == name.replace(".html", ".mac.html") and p.parent == web
    orig, mac = (web / name).read_text(encoding="utf-8"), p.read_text(encoding="utf-8")
    assert mac == orig.replace("script-src 'self';", "script-src 'self' 'unsafe-eval';", 1)
    scripts = rule(mac).split("script-src")[1].split(";")[0].split()
    assert scripts == ["'self'", "'unsafe-eval'"]            # still no inline or outside scripts
    assert "script-src 'self';" in rule(orig)                   # the original stays strict


def test_the_mac_copy_follows_the_original(web, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    p = app_mod.page("orb.html")
    (web / "orb.html").write_text((web / "orb.html").read_text(encoding="utf-8") + "<!-- new -->",
                                  encoding="utf-8")
    assert app_mod.page("orb.html").read_text(encoding="utf-8").endswith("<!-- new -->")
    assert p == app_mod.page("orb.html")


def test_a_page_without_the_rule_or_an_unwritable_folder_falls_back(web, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    (web / "plain.html").write_text("<html></html>", encoding="utf-8")
    assert app_mod.page("plain.html") == web / "plain.html"
    monkeypatch.setattr(Path, "write_text", lambda *a, **k: (_ for _ in ()).throw(OSError("read-only")))
    assert app_mod.page("hud.html") == web / "hud.html"


def test_mac_copies_are_never_committed():
    assert "jarvis/app/web/*.mac.html" in (ROOT / ".gitignore").read_text(encoding="utf-8")


def test_every_window_loads_through_page():
    src = (ROOT / "jarvis" / "app" / "__init__.py").read_text(encoding="utf-8")
    assert src.count('url=str(page("') == 3 and 'url=str(WEB /' not in src


def test_the_launch_screen_never_waits_forever():
    js = (WEB / "app.js").read_text(encoding="utf-8")
    assert "within(api().hello(), 8000, null)" in js and "within(api().system(), 3000, {})" in js
    assert "setTimeout(noLink, 20000)" in js and "This window can't reach JARVIS" in js
    assert "if (started) return;" in js                        # a late pywebviewready can't start it twice


def test_python_logs_a_page_that_never_reaches_it(monkeypatch, caplog):
    import threading
    ui = app_mod.AppUI.__new__(app_mod.AppUI)
    ui._page_heard = threading.Event()
    monkeypatch.setattr(app_mod.AppUI, "PAGE_SILENT_S", 0.01)
    with caplog.at_level("WARNING"):
        ui._watch_page()
    assert "hasn't reached JARVIS" in caplog.text
    caplog.clear()
    ui._page_heard.set()
    with caplog.at_level("WARNING"):
        ui._watch_page()
    assert caplog.text == ""


def test_the_real_window_check_runs_on_a_mac():
    wf = (ROOT / ".github" / "workflows" / "mac-window.yml").read_text(encoding="utf-8")
    assert "runs-on: macos-latest" in wf and "tests/mac_window_check.py" in wf
    assert "permissions:\n  contents: read" in wf and "persist-credentials: false" in wf
    code = "\n".join(l for l in wf.splitlines() if not l.lstrip().startswith("#"))
    for secret in ("secrets.", "settings.cfg", "SCHOOLOGY", "ANTHROPIC"):
        assert secret not in code
