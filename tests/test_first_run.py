"""Stage 1.12: the setup steps in the app (setup_wizard.py) and "Jarvis, check yourself" (selfcheck.py)."""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from jarvis import selfcheck, setup_wizard as sw
from jarvis.selfcheck import Result

ROOT = Path(__file__).resolve().parent.parent
SECRET_LINK = "https://calendar.example.com/private/abc123secret/basic.ics"


# ------------------------------------------------------------------ the steps

def test_steps_open_by_themselves_only_for_an_installer_install(tmp_path):
    st = sw.steps_state(tmp_path, installed=True)
    assert [s["key"] for s in st["steps"]] == ["claude", "voice", "mic", "phone", "calendar", "email"]
    assert all(s["status"] == "todo" for s in st["steps"]) and st["show"]
    assert not sw.steps_state(tmp_path, installed=False)["show"]          # git/ZIP: Setup script did it
    assert not sw.steps_state(tmp_path)["show"]                           # this source copy isn't one


def test_steps_can_be_done_skipped_and_finished(tmp_path):
    sw.mark_step(tmp_path, "claude", "done", installed=True)
    st = sw.mark_step(tmp_path, "mic", "skipped", installed=True)
    assert {s["key"]: s["status"] for s in st["steps"]}["mic"] == "skipped"
    assert sw.mark_step(tmp_path, "nonsense", "done", installed=True) == st    # unknown step: ignored
    assert sw.mark_step(tmp_path, "voice", "deleted", installed=True) == st    # unknown status: ignored
    st = sw.finish_steps(tmp_path, installed=True)
    assert st["finished"] and not st["show"]
    sw.steps_file(tmp_path).write_text("[broken", encoding="utf-8")
    assert sw.steps_state(tmp_path, installed=True)["show"]                    # a broken file: start over


def test_claude_check_never_involves_an_api_key():
    assert sw.claude_check(lambda: None) == {"installed": False, "signed_in": False, "email": ""}
    r = sw.claude_check(lambda: "claude", lambda cli: {"loggedIn": True, "email": "student@example.com"})
    assert r == {"installed": True, "signed_in": True, "email": "student@example.com"}
    js = (ROOT / "jarvis/app/web/app.js").read_text(encoding="utf-8")
    setup = js.split("const SETUP_STEPS = {")[1].split("\n  };")[0]
    assert "never asks for an API key" in setup and "ANTHROPIC" not in setup


def test_sign_in_link_is_only_ever_claudes_own_site():
    assert sw.sign_in_link("Open https://claude.ai/oauth/authorize?code=x to sign in.") == \
        "https://claude.ai/oauth/authorize?code=x"
    assert sw.sign_in_link("https://console.anthropic.com/login") == "https://console.anthropic.com/login"
    for bad in ("https://claude.ai.evil.example/x", "https://evilclaude.ai/x", "http://claude.ai/x", "no link"):
        assert sw.sign_in_link(bad) is None


def test_sign_in_runs_claudes_own_login_in_the_background():
    started = []

    class Proc:
        stdout = iter(["Opening browser...\n", "If it didn't open, visit https://claude.ai/oauth/x\n"])

        def poll(self):
            return None
    s = sw.SignIn(popen=lambda cmd, **kw: started.append((cmd, kw)) or Proc(), cli_finder=lambda: "claude")
    r = s.start()
    assert r["ok"] and started[0][0] == ["claude", "auth", "login", "--claudeai"]
    assert started[0][1]["stdin"] is not None                         # never waits for typing
    import time
    for _ in range(50):
        if s.link:
            break
        time.sleep(0.02)
    assert s.status() == {"ok": True, "running": True, "link": "https://claude.ai/oauth/x"}
    assert s.start()["running"] and len(started) == 1                # a second press doesn't start another
    assert not sw.SignIn(cli_finder=lambda: None).start()["ok"]


def test_mic_test_only_reports(monkeypatch):
    assert sw.mic_test(probe=lambda s: 0.3)["heard"]
    quiet = sw.mic_test(probe=lambda s: 0.005)
    assert quiet["ok"] and not quiet["heard"] and "barely" in quiet["message"]
    silent = sw.mic_test(probe=lambda s: 0.0)
    assert not silent["ok"] and "silence" in silent["message"]

    def broken(s):
        raise OSError("Invalid device")
    assert "No microphone" in sw.mic_test(probe=broken)["message"]


def test_mic_probe_reads_the_loudest_sound_with_a_fake_microphone():
    import numpy as np

    class Stream:
        def __init__(self, callback, **kw):
            self.cb = callback

        def __enter__(self):
            self.cb(np.array([[0.1], [-0.4]], dtype="float32"), 2, None, None)
            return self

        def __exit__(self, *a):
            return False
    assert sw._mic_probe(0.0, sd=SimpleNamespace(InputStream=Stream)) == pytest.approx(0.4)


def test_calendar_link_is_checked_then_saved_and_never_echoed(tmp_path):
    env = tmp_path / "settings.cfg"
    environ = {}
    bad = sw.connect_calendar("not a link", env, verify=lambda u: True, environ=environ)
    assert not bad["ok"] and not env.exists()
    no = sw.connect_calendar(SECRET_LINK, env, verify=lambda u: False, environ=environ)
    assert not no["ok"] and not env.exists()
    ok = sw.connect_calendar(SECRET_LINK.replace("https://", "webcal://"), env, verify=lambda u: True, environ=environ)
    assert ok["ok"] and "abc123secret" not in json.dumps(ok)
    assert f"EXTRA_ICAL=Calendar={SECRET_LINK}" in env.read_text(encoding="utf-8")
    again = sw.connect_calendar(SECRET_LINK, env, verify=lambda u: True, environ=environ)
    assert "already" in again["message"]
    other = "https://calendar.example.com/private/second/basic.ics"
    sw.connect_calendar(other, env, verify=lambda u: True, environ=environ)
    assert environ["EXTRA_ICAL"] == f"Calendar={SECRET_LINK}, Calendar 2={other}"


def test_a_schoology_link_goes_to_schoology_settings(tmp_path):
    env, environ = tmp_path / "settings.cfg", {}
    link = "webcal://myschool.schoology.com/calendar/feed/ical/123/abc/ical.ics"
    r = sw.connect_calendar(link, env, verify=lambda u: True, environ=environ)
    assert r["ok"] and r["kind"] == "Schoology calendar"
    assert environ == {"SCHOOLOGY_ICAL_URL": link.replace("webcal://", "https://"),
                       "SCHOOLOGY_DOMAIN": "myschool.schoology.com"}


def test_email_step_only_switches_the_gmail_connector(tmp_path):
    env = tmp_path / "settings.cfg"
    environ = {"JARVIS_CONNECTORS": "Google Drive"}
    r = sw.use_email(env, True, environ=environ)
    assert r["on"] and environ["JARVIS_CONNECTORS"] == "Google Drive, Gmail" and "asks before" in r["message"]
    assert sw.use_email(env, True, environ=environ)["on"]                # pressed twice: no duplicate
    assert environ["JARVIS_CONNECTORS"] == "Google Drive, Gmail"
    r = sw.use_email(env, False, environ=environ)
    assert not r["on"] and environ["JARVIS_CONNECTORS"] == "Google Drive"


def test_mac_permission_steps_name_the_app_when_installed(monkeypatch):
    monkeypatch.setattr("jarvis.installer.mac_app_name", lambda root=None: "JARVIS")
    assert sw.mac_app_name() == "JARVIS"


def test_the_page_has_skippable_steps_and_hides_the_calendar_link():
    js = (ROOT / "jarvis/app/web/app.js").read_text(encoding="utf-8")
    assert '["setup", "Setup steps"' in js and '"setup"]' in js.split("const OFF_RAIL")[1].split("\n")[0]
    setup = js.split("function renderSetup(body)")[1].split("// ------------------------------------------------------------------ texting")[0]
    assert '"Skip"' in setup and "setup_mark(key, status)" in setup
    assert 'inp.type = "password"' in setup                             # the private link isn't shown on screen
    for key in ("claude", "voice", "mic", "phone", "calendar", "email"):
        assert f"    {key}: " in setup
    assert "drawPhone(pb)" in setup                                     # the phone page's own pairing
    assert "api().setup_mic_test()" in setup.split("mic: (box)")[1].split("btn.onclick")[1]  # only on the button
    assert "setTimeout(firstRun" in js


# ------------------------------------------------------------------ "Jarvis, check yourself"

@pytest.mark.parametrize("text", ["Jarvis, check yourself", "check yourself.", "Hey Jarvis run a self-check",
                                  "self check", "Jarvis, diagnostics", "run a diagnostic", "check your systems please",
                                  "can you check yourself", "do a system check", "are you working properly?"])
def test_self_check_words(text):
    assert selfcheck.is_self_check(text)


@pytest.mark.parametrize("text", ["check my email", "check yourself before you wreck yourself", "what's due",
                                  "", "check the weather", "diagnose my laptop's wifi"])
def test_not_self_check_words(text):
    assert not selfcheck.is_self_check(text)


DEVS = [{"name": "Mic", "inputs": 1, "outputs": 0}, {"name": "Speakers", "inputs": 0, "outputs": 2}]


def test_mic_checks():
    assert selfcheck.check_mic(SimpleNamespace(mic_blocked=False), DEVS).ok
    blocked = selfcheck.check_mic(SimpleNamespace(mic_blocked=True), DEVS)
    assert blocked.ok is False and "Privacy" in blocked.fix
    none = selfcheck.check_mic(None, [d for d in DEVS if not d["inputs"]])
    assert none.ok is False and "Plug in" in none.fix
    assert selfcheck.check_mic(None, DEVS).ok is False                  # JARVIS open but not listening
    assert selfcheck.check_mic(None, DEVS, running=False).ok             # the doctor: plugged in is enough


def test_speaker_checks():
    assert selfcheck.check_speakers(SimpleNamespace(fell_back=""), DEVS).ok
    fb = selfcheck.check_speakers(SimpleNamespace(fell_back="Windows voice"), DEVS)
    assert fb.ok and "internet" in fb.fix
    assert selfcheck.check_speakers(object(), [DEVS[0]]).ok is False
    assert selfcheck.check_speakers(None, DEVS).ok is False
    assert selfcheck.check_speakers(None, DEVS, running=False).ok


def test_brain_checks_say_how_to_fix_without_an_api_key():
    assert selfcheck.check_brain({"loggedIn": True}, True).ok
    out = selfcheck.check_brain({}, None)
    assert out.ok is False and "Sign in to Claude" in out.fix and "API" not in out.fix
    assert "missing" in selfcheck.check_brain(None, None).says
    assert "internet" in selfcheck.check_brain({"loggedIn": True}, False).fix


def test_phone_checks():
    assert selfcheck.check_phone(False, None).ok is None
    assert selfcheck.check_phone(True, {"running": False}).ok is False
    assert selfcheck.check_phone(True, {"running": True, "paired": 0}).ok is None
    assert selfcheck.check_phone(True, {"running": True, "paired": 2}).says == "On, with 2 phones paired."
    assert selfcheck.check_phone(True, {"running": True, "paired": 1, "blocked": True}).ok is False
    assert selfcheck.check_phone(True, None, running=False).ok is None


def test_calendar_checks_never_show_the_link():
    now = datetime(2026, 12, 12, 12, tzinfo=timezone.utc)
    none = SimpleNamespace(has_api=False, schoology_ical_url=None, extra_ical={})
    assert selfcheck.check_calendar(none, None).ok is None
    cfg = SimpleNamespace(has_api=False, schoology_ical_url=None, extra_ical={"Calendar": SECRET_LINK})
    assert selfcheck.check_calendar(cfg, None).ok is None
    fresh = {"ok": 1, "finished": (now - timedelta(minutes=20)).isoformat()}
    assert selfcheck.check_calendar(cfg, fresh, now).ok
    old = {"ok": 1, "finished": (now - timedelta(hours=9)).isoformat()}
    assert "9 hours" in selfcheck.check_calendar(cfg, old, now).says
    bad = selfcheck.check_calendar(cfg, {"ok": 0, "message": SECRET_LINK}, now)
    assert bad.ok is False and "abc123secret" not in json.dumps(bad.as_dict())


def test_a_check_that_breaks_is_reported_not_raised():
    def boom():
        raise RuntimeError("x")
    out = selfcheck.run_checks({"Microphone": lambda: Result("Microphone", True, "fine"), "Brain": boom})
    assert out[0].ok and out[1].ok is False and "Couldn't check the brain" in out[1].says


def test_spoken_summary_is_short_and_plain():
    good = [Result("Microphone", True, "ok"), Result("Phone link", None, "off", "x")]
    assert selfcheck.spoken(good, "sir") == "All systems are working, sir. Not set up yet: phone link."
    bad = good + [Result("Brain", False, "JARVIS isn't signed in to Claude.", "Open Settings > Setup steps.")]
    words = selfcheck.spoken(bad, "sir")
    assert words.startswith("I found 1 problem, sir.") and "Open Settings > Setup steps." in words
    rep = selfcheck.report(bad)
    assert "PROBLEM Brain" in rep and "To fix: Open Settings" in rep


def test_gather_uses_what_the_running_jarvis_has():
    class Prefs:
        def get(self, k):
            return k == "phone"
    store = SimpleNamespace(last_sync=lambda: {"ok": 1, "finished": datetime.now(timezone.utc).isoformat()})
    cfg = SimpleNamespace(has_api=True, schoology_ical_url=None, extra_ical={})
    out = selfcheck.gather(ears=SimpleNamespace(mic_blocked=False), speaker=SimpleNamespace(fell_back=""),
                           online=True, prefs=Prefs(), companion=SimpleNamespace(brief=lambda: {"running": True, "paired": 1}),
                           cfg=cfg, store=store, devices=DEVS, brain=lambda: {"loggedIn": True})
    assert [r.name for r in out] == ["Microphone", "Speakers", "Brain", "Phone link", "Calendar"]
    assert all(r.ok for r in out)


def test_saying_check_yourself_is_handled_on_the_laptop(monkeypatch):
    import jarvis.app as app_mod
    ui = app_mod.AppUI.__new__(app_mod.AppUI)
    calls = []
    ui.self_check = lambda speak=False, wait=False: calls.append(speak)
    assert ui.hud_voice("Jarvis, check yourself") == "Running a self-check."
    assert calls == [True]
    assert ui.hud_voice("what's due this week") is None                 # everything else goes to Claude


def test_self_check_speaks_and_shows_in_chat(monkeypatch):
    import jarvis.app as app_mod
    from collections import deque
    ui = app_mod.AppUI.__new__(app_mod.AppUI)
    said = []
    ui.speaker = SimpleNamespace(say=said.append)
    ui.chat = deque(maxlen=50)
    ui._check_results = lambda: [Result("Brain", False, "Not signed in.", "Sign in.")]
    out = ui.self_check(speak=True, wait=True)
    assert out == [{"name": "Brain", "ok": False, "says": "Not signed in.", "fix": "Sign in."}]
    assert said and said[0].startswith("I found 1 problem") and ui.chat[-1]["who"] == "jarvis"


def test_doctor_prints_the_quick_check_first(tmp_path):
    from jarvis.doctor import quick_check
    cfg = SimpleNamespace(data_dir=tmp_path)
    seen = {}

    def gather(**kw):
        seen.update(kw)
        return [Result("Microphone", True, "A microphone is connected.")]
    text = quick_check(cfg, None, gather=gather)
    assert "check yourself" in text and "OK      Microphone" in text
    assert seen["running"] is False


def test_the_check_never_changes_settings():
    src = (ROOT / "jarvis/selfcheck.py").read_text(encoding="utf-8")
    assert "write_env" not in src and ".set(" not in src and "InputStream" not in src
