"""A quicker setup: uv installs, a skippable Schoology step, and the Mac permissions asked up front."""
import sys
from pathlib import Path

import pytest

from jarvis import setup_wizard as sw

ROOT = Path(__file__).resolve().parent.parent


# ============================================================================ Windows script

def test_windows_setup_installs_with_uv_and_falls_back_to_pip():
    raw = (ROOT / "Setup JARVIS.bat").read_bytes()
    assert raw.count(b"\n") == raw.count(b"\r\n")                 # cmd.exe needs CRLF for :labels
    text = raw.decode("utf-8")
    assert '"%VPY%" -m pip install --upgrade pip uv -q' in text
    assert "call :install requirements.txt" in text and "call :install requirements-voice.txt" in text
    sub = text[text.index("\r\n:install\r\n"):text.index("\r\n:fail\r\n")]
    assert '"%UVX%" pip install --python "%VPY%" -q -r %1 && exit /b 0' in sub
    assert '"%VPY%" -m pip install -q -r %1' in sub                  # pip still works without uv
    assert text.index("exit /b 0\r\n\r\n:install") > 0              # the main part never falls into it
    assert 'if "%JARVIS_SETUP_INSTALL_ONLY%"=="1"' in text
    assert text.index("JARVIS_SETUP_INSTALL_ONLY") < text.index("-m jarvis setup")


def test_uv_is_a_requirement():
    lines = [l.split("#")[0].strip() for l in (ROOT / "requirements.txt").read_text().splitlines()]
    assert "uv" in lines


# ============================================================================ Schoology is optional

class Cfg:
    has_api = False
    schoology_ical_url = ""


def run_until_schoology(monkeypatch, tmp_path, answers):
    """Runs the wizard's first two steps with scripted yes/no answers; returns what it asked."""
    asked = []
    monkeypatch.setattr(sw, "default_env_path", lambda: tmp_path / ".env")
    monkeypatch.setattr(sw.Config, "load", classmethod(lambda cls, p: Cfg()))
    monkeypatch.setattr(sw, "claude_login", lambda: True)
    monkeypatch.setattr(sw, "ask", lambda q, d=True: asked.append(q) or answers.get(q, d))
    connected = []
    monkeypatch.setattr(sw, "connect_schoology", lambda cfg: connected.append(1) or {})

    class Stop(Exception):
        pass

    def stop(*a, **k):
        raise Stop
    monkeypatch.setattr(sw, "prompt", stop)                        # step 3 asks for a link: stop there
    with pytest.raises(Stop):
        sw.run()
    return asked, connected


def test_no_schoology_skips_the_whole_step(monkeypatch, tmp_path, capsys):
    asked, connected = run_until_schoology(monkeypatch, tmp_path, {"Does your school use Schoology?": False})
    assert "Does your school use Schoology?" in asked and connected == []
    assert "JARVIS works without it" in capsys.readouterr().out


def test_schoology_yes_connects_as_before(monkeypatch, tmp_path):
    asked, connected = run_until_schoology(monkeypatch, tmp_path, {})
    assert "Does your school use Schoology?" in asked and connected == [1]


def test_automatic_setup_still_connects_schoology(monkeypatch, tmp_path):
    """Windows' Setup JARVIS runs with every question on its default: Schoology stays on."""
    monkeypatch.setattr(sw, "AUTO", True)
    asked, connected = run_until_schoology(monkeypatch, tmp_path, {})
    assert connected == [1]


# ============================================================================ Mac permissions

class Q:
    """Quartz's permission calls: each starts off, and a request may switch it on."""

    def __init__(self, screen=False, control=False, grant_on_request=True):
        self.screen, self.control, self.grant = screen, control, grant_on_request
        self.requests = []

    def CGPreflightScreenCaptureAccess(self):
        return self.screen

    def CGRequestScreenCaptureAccess(self):
        self.requests.append("screen")
        self.screen = self.screen or self.grant
        return self.screen

    def CGPreflightPostEventAccess(self):
        return self.control

    def CGRequestPostEventAccess(self):
        self.requests.append("control")
        self.control = self.control or self.grant
        return self.control


@pytest.fixture
def mac_setup(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    opened, mic = [], []
    monkeypatch.setattr(sw, "prompt", lambda t: "")
    return opened, mic


def test_permissions_asked_and_granted(mac_setup, monkeypatch):
    opened, mic = mac_setup
    monkeypatch.setattr(sw, "ask", lambda q, d=True: True)
    q = Q()
    out = sw.mac_permissions(quartz=q, opener=opened.append, mic=lambda: mic.append(1))
    assert mic == [1] and q.requests == ["screen", "control"] and opened == []
    assert out["Screen Recording"] is True and out["Accessibility"] is True


def test_already_on_asks_nothing(mac_setup, monkeypatch):
    opened, mic = mac_setup
    asked = []
    monkeypatch.setattr(sw, "ask", lambda q, d=True: asked.append(q) or False)
    q = Q(screen=True, control=True)
    out = sw.mac_permissions(quartz=q, opener=opened.append, mic=lambda: mic.append(1))
    assert q.requests == [] and opened == [] and mic == []
    assert asked == ["Let JARVIS hear you (Microphone)?"]
    assert out["Screen Recording"] is True and out["Accessibility"] is True


def test_a_no_requests_nothing(mac_setup, monkeypatch):
    opened, mic = mac_setup
    monkeypatch.setattr(sw, "ask", lambda q, d=True: False)
    q = Q()
    out = sw.mac_permissions(quartz=q, opener=opened.append, mic=lambda: mic.append(1))
    assert q.requests == [] and opened == [] and mic == []
    assert out["Screen Recording"] is False and out["Accessibility"] is False


def test_still_off_opens_the_right_settings_page(mac_setup, monkeypatch):
    opened, mic = mac_setup
    monkeypatch.setattr(sw, "ask", lambda q, d=True: True)
    q = Q(grant_on_request=False)
    out = sw.mac_permissions(quartz=q, opener=opened.append, mic=lambda: None)
    assert opened == [sw.MAC_PANES["Screen Recording"], sw.MAC_PANES["Accessibility"]]
    assert all(u.startswith("x-apple.systempreferences:com.apple.preference.security?Privacy_") for u in opened)
    assert out["Screen Recording"] is False and out["Accessibility"] is False


def test_no_pyobjc_or_a_broken_mic_never_stops_setup(mac_setup, monkeypatch):
    opened, _ = mac_setup
    monkeypatch.setattr(sw, "ask", lambda q, d=True: True)

    from jarvis.platform import mac
    monkeypatch.setattr(mac, "_quartz", lambda: None)              # no PyObjC, even on a real Mac

    def broken():
        raise OSError("no microphone")
    out = sw.mac_permissions(quartz=None, opener=opened.append, mic=broken)
    assert opened == [] and out == {"Microphone": None, "Screen Recording": None, "Accessibility": None}


def test_the_mac_wizard_ends_with_the_permissions_step(monkeypatch, tmp_path):
    src = (ROOT / "jarvis" / "setup_wizard.py").read_text(encoding="utf-8")
    mac_part = src[src.index('if sys.platform == "darwin":\n        if ask("Start JARVIS'):]
    assert mac_part.index("set_startup(True)") < mac_part.index("mac_permissions()") < mac_part.index("return 0")


# ============================================================================ the GitHub check

def test_setup_workflow_runs_both_real_scripts_without_secrets():
    wf = (ROOT / ".github" / "workflows" / "setup.yml").read_text(encoding="utf-8")
    assert "permissions:\n  contents: read" in wf and wf.count("persist-credentials: false") == 2
    code = "\n".join(line for line in wf.splitlines() if not line.lstrip().startswith("#"))
    for secret in ("secrets.", "settings.cfg", "SCHOOLOGY", "ANTHROPIC"):
        assert secret not in code, secret
    assert 'call "Setup JARVIS.bat" < NUL' in wf and 'bash "Setup JARVIS.command" < /dev/null' in wf
    assert wf.count('JARVIS_SETUP_INSTALL_ONLY: "1"') == 2 and 'JARVIS_USE_UV_PYTHON: "1"' in wf
    assert "continue-on-error" not in wf
