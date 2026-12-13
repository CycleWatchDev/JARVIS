"""Stage 1.12 "Trust": area rules that only tighten, the emergency stop, the Safety dashboard, and the
phone-link fixes from the self-review."""
import asyncio
import itertools
import os
import threading
from pathlib import Path

import pytest

from jarvis import policy, trust
from jarvis.policy import ALLOW, CONFIRM, DENY, Turn
from jarvis.safety_log import SafetyLog
from jarvis.store import Store


class FakePrefs(dict):
    """Enough of prefs.Prefs for trust.py: get, set and watch."""
    def __init__(self, **modes):
        super().__init__({trust.pref_key(a): m for a, m in modes.items()})
        self.watchers = []

    def set(self, key, value):
        self[key] = value
        for fn in self.watchers:
            fn(key, value)

    def watch(self, fn):
        self.watchers.append(fn)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "t.db", "America/Chicago")


# tool calls from every corner of policy.py: JARVIS's own, the desktop, built-ins, connectors, money, secrets
SAMPLES = (
    [(f"mcp__jarvis__{n}", {}) for n in sorted(policy.SAFE_OWN | policy.RUNS_CODE_OWN | policy.OWN_SELF_CONFIRM)]
    + [("mcp__jarvis__open_url", {"url": "https://example.com"}),
       ("mcp__jarvis__open_url", {"url": "https://example.com/checkout"}),
       ("mcp__jarvis__open_app", {"target": "notepad"}), ("mcp__jarvis__open_app", {"target": "C:/x/run.bat"}),
       ("mcp__jarvis__forget", {}), ("mcp__jarvis__send_to_phone", {"url": "https://example.com"}),
       ("mcp__jarvis__nudge_settings", {}), ("mcp__jarvis__delete_deck", {}), ("mcp__jarvis__made_up", {})]
    + [(f"mcp__{srv}__{n}", a) for srv in ("windows", "mac") for n, a in (
        ("Screenshot", {}), ("Snapshot", {}), ("Click", {"loc": [5, 5]}), ("Type", {"text": "hi"}),
        ("Type", {"text": "hi", "press_enter": True}), ("Shortcut", {"shortcut": "ctrl+c"}),
        ("Shortcut", {"shortcut": "alt+s"}), ("App", {"mode": "launch", "name": "Notepad"}),
        ("FileSystem", {"mode": "read", "path": "C:/notes.txt"}), ("FileSystem", {"mode": "delete", "path": "C:/a"}),
        ("FileSystem", {"mode": "read", "path": "C:/x/settings.cfg"}), ("PowerShell", {"command": "Get-Date"}),
        ("Scrape", {"url": "https://example.com"}), ("Clipboard", {"mode": "get"}), ("Process", {"mode": "list"}),
        ("AppleScript", {"script": 'tell application "Messages" to send "hi"'}))]
    + [("WebSearch", {"query": "weather"}), ("WebFetch", {"url": "https://example.com"}), ("ToolSearch", {}),
       ("Bash", {"command": "ls"}), ("Read", {"file_path": "x"})]
    + [("mcp__claude_ai_Gmail__search_threads", {"q": "x"}), ("mcp__claude_ai_Gmail__send_message", {"to": "a"}),
       ("mcp__claude_ai_Gmail__create_draft", {}), ("mcp__claude_ai_Google_Calendar__list_events", {}),
       ("mcp__claude_ai_Google_Calendar__create_event", {}), ("mcp__claude_ai_Google_Drive__read_file_content", {}),
       ("mcp__claude_ai_Google_Drive__trash_file", {}), ("mcp__claude_ai_Shop__checkout_cart", {}),
       ("mcp__claude_ai_Bank__transfer_money", {}), ("mcp__claude_ai_Slack__send_message", {}),
       ("mcp__laptop__list_contacts", {}),
       ("mcp__windows__Type", {"text": "4111 1111 1111 1111"})]
)


def _decide_all(monkeypatch, modes: dict | None, tainted: bool = False):
    monkeypatch.setenv("JARVIS_CONNECTORS", "all")
    trust._prefs = FakePrefs(**modes) if modes else None
    out = []
    for tool, args in SAMPLES:
        t = Turn()
        if tainted:
            t.saw("WebFetch", {"url": "https://example.com"})
        out.append(t.decide(tool, args))
    return out


@pytest.mark.parametrize("tainted", [False, True])
def test_no_area_setting_ever_loosens_a_decision(monkeypatch, tainted):
    """The rule the whole stage rests on: CONFIRM and DENY never become ALLOW, DENY never becomes CONFIRM."""
    base = _decide_all(monkeypatch, None, tainted)
    assert {d.action for d in base} == {ALLOW, CONFIRM, DENY}         # the samples cover all three
    for mode in trust.MODES:
        for areas in itertools.chain([trust.AREA_KEYS], [(a,) for a in trust.AREA_KEYS]):
            trust._approved.clear()
            trust._approved.update(trust.AREA_KEYS)                   # even with every "once" already said yes to
            got = _decide_all(monkeypatch, {a: mode for a in areas}, tainted)
            for (tool, _), before, after in zip(SAMPLES, base, got):
                assert trust.RANK[after.action] >= trust.RANK[before.action], (mode, areas, tool, before, after)


def test_money_passwords_and_secrets_stay_refused_in_every_mode(monkeypatch):
    monkeypatch.setenv("JARVIS_CONNECTORS", "all")
    for mode in trust.MODES:
        trust._prefs = FakePrefs(**{a: mode for a in trust.AREA_KEYS})
        for tool, args in [("mcp__claude_ai_Shop__checkout_cart", {}), ("mcp__claude_ai_Bank__transfer_money", {}),
                           ("mcp__windows__FileSystem", {"mode": "read", "path": "C:/x/settings.cfg"}),
                           ("mcp__windows__Type", {"text": "4111 1111 1111 1111"})]:
            assert Turn().decide(tool, args).action == DENY, (mode, tool)


def test_area_of_sorts_tools_into_the_six_areas():
    a = trust.area_of
    assert a("mcp__claude_ai_Gmail__send_message") == "email"
    assert a("mcp__claude_ai_Google_Calendar__list_events") == "calendar"
    assert a("mcp__claude_ai_Google_Drive__read_file_content") == "files"
    assert a("mcp__windows__FileSystem") == "files" and a("mcp__mac__FileSystem") == "files"
    assert a("mcp__windows__Click") == "apps" and a("mcp__jarvis__open_app") == "apps"
    assert a("WebSearch") == "browser" and a("mcp__windows__Scrape") == "browser" and a("mcp__jarvis__open_url") == "browser"
    assert a("mcp__jarvis__send_text") == "phone" and a("mcp__laptop__list_contacts") == "phone"
    assert a("mcp__jarvis__list_work") == "calendar" and a("mcp__jarvis__set_reminder") == "calendar"
    assert a("mcp__jarvis__remember") == "" and a("ToolSearch") == "" and a("mcp__claude_ai_Slack__send_message") == ""


def test_off_refuses_and_says_who_can_switch_it_back(monkeypatch):
    trust._prefs = FakePrefs(browser="off")
    d = Turn().decide("WebSearch", {"query": "weather"})
    assert d.action == DENY and "Web browsing is switched off" in d.reason and "only they" in d.reason
    assert Turn().decide("mcp__jarvis__list_work", {}).action == ALLOW          # other areas untouched


def test_ask_every_time_turns_automatic_into_a_question(monkeypatch):
    trust._prefs = FakePrefs(calendar="ask")
    d = Turn().decide("mcp__jarvis__list_work", {})
    assert d.action == CONFIRM and d.area == "calendar" and "every time" in d.reason
    trust.approved(d)
    assert Turn().decide("mcp__jarvis__list_work", {}).action == CONFIRM       # still every time


def test_ask_once_per_session(monkeypatch):
    prefs = FakePrefs(apps="once")
    trust.attach(prefs)
    d = Turn().decide("mcp__windows__Screenshot", {})
    assert d.action == CONFIRM and "once per session" in d.reason
    trust.approved(d)
    assert Turn().decide("mcp__windows__Snapshot", {}).action == ALLOW
    # things that ask today still ask every time, even after the one yes
    assert Turn().decide("mcp__windows__PowerShell", {"command": "Get-Date"}).action == CONFIRM
    trust.stop_all("test")                                                      # the stop forgets the yes
    assert Turn().decide("mcp__windows__Snapshot", {}).action == CONFIRM
    trust.approved(Turn().decide("mcp__windows__Snapshot", {}))
    prefs.set(trust.pref_key("apps"), "once")                                   # a changed setting starts fresh
    assert Turn().decide("mcp__windows__Snapshot", {}).action == CONFIRM


def test_a_yes_to_an_ordinary_question_doesnt_count_as_the_session_yes(monkeypatch):
    trust._prefs = FakePrefs(apps="once")
    trust.approved(Turn().decide("mcp__windows__PowerShell", {"command": "Get-Date"}))
    assert Turn().decide("mcp__windows__Snapshot", {}).action == CONFIRM


def test_texts_are_never_asked_twice_but_off_still_refuses(monkeypatch):
    trust._prefs = FakePrefs(phone="ask")
    assert Turn().decide("mcp__jarvis__send_text", {"to": "Sam", "message": "hi"}).action == ALLOW   # asks itself
    trust._prefs = FakePrefs(phone="off")
    assert Turn().decide("mcp__jarvis__send_text", {"to": "Sam", "message": "hi"}).action == DENY


def test_a_broken_setting_falls_back_to_todays_rules(monkeypatch):
    class Broken:
        def get(self, key):
            raise RuntimeError("boom")
    trust._prefs = Broken()
    assert Turn().decide("WebSearch", {"query": "x"}).action == ALLOW
    trust._prefs = FakePrefs(browser="sideways")
    assert trust.mode_of("browser") == "normal"


def test_settings_live_in_prefs_spec_and_default_to_normal(tmp_path):
    from jarvis.prefs import SPEC, Prefs
    p = Prefs(tmp_path)
    for area in trust.AREA_KEYS:
        assert trust.pref_key(area) in SPEC and p.get(trust.pref_key(area)) == "normal"
    with pytest.raises(ValueError):
        p.set("trust_email", "always")
    trust.attach(p)
    assert trust.set_mode("email", "off")["ok"] and p.get("trust_email") == "off"
    assert not trust.set_mode("email", "loose")["ok"] and not trust.set_mode("money", "normal")["ok"]


def test_no_jarvis_tool_can_change_the_area_settings(tmp_path):
    """Changing a setting is the user's own click: no tool of JARVIS's mentions them, and the one tool that
    changes a setting (nudge_settings) can't reach them."""
    root = Path(__file__).resolve().parents[1] / "jarvis"
    for f in ("agent.py", "systools.py", "phone.py", "bigtask.py", "mcp_server.py", "laptop_mcp.py"):
        text = (root / f).read_text(encoding="utf-8")
        assert "trust_" not in text and "set_mode" not in text, f
    from jarvis.nudges import Nudges
    from jarvis.prefs import Prefs
    n = Nudges.__new__(Nudges)
    n.prefs = Prefs(tmp_path)
    assert not n.set_setting("trust_email", "normal").get("ok", False)
    assert "trust_set" not in policy.SAFE_OWN and "stop_all" not in policy.SAFE_OWN


# --- the permission handler: every decision lands in the safety log ---------------------------------
def test_handler_logs_allowed_asked_and_refused_and_remembers_the_once_yes(store):
    from jarvis.agent import Confirmer, make_permission_handler

    class Yes(Confirmer):
        async def ask(self, d):
            return True
    c = Yes()
    c.journal = SafetyLog(store)
    h = make_permission_handler(c, log=lambda *a: None)
    trust._prefs = FakePrefs(apps="once", browser="off")
    run = lambda tool, args: asyncio.run(h(tool, args, None)).behavior
    assert run("mcp__windows__Screenshot", {}) == "allow"          # asked (once), said yes
    assert run("mcp__windows__Snapshot", {}) == "allow"             # no second question
    assert run("WebSearch", {"query": "x"}) == "deny"
    assert run("mcp__jarvis__list_work", {}) == "allow"
    today = c.journal.today()["counts"]
    assert today["approved"] == 1 and today["refused"] == 1 and today["allowed"] >= 2
    assert all(it["kind"] != "allowed" for it in c.journal.items())    # the history stays questions + refusals


def test_handler_logs_refusals_after_outside_content(store, monkeypatch):
    monkeypatch.setenv("JARVIS_CONNECTORS", "all")
    from jarvis.agent import Confirmer, make_permission_handler
    c = Confirmer()
    c.journal = SafetyLog(store)
    t = Turn()
    t.saw("WebFetch", {"url": "https://example.com"})
    h = make_permission_handler(c, log=lambda *a: None, turn=t)
    assert asyncio.run(h("mcp__claude_ai_Gmail__send_message", {"to": "a@example.com"}, None)).behavior == "deny"
    row = c.journal.items()[0]
    assert row["kind"] == "refused" and row["tainted"] == "a web page"


def test_safety_log_today_and_quiet_tools(store):
    log_ = SafetyLog(store)
    log_.did("mcp__windows__Wait", {})                              # plumbing: not listed
    log_.did("mcp__jarvis__open_app", {"target": "Spotify"})
    log_.record("refused", "send an email", "after reading a page")
    log_.record("stopped", "Stopped everything (phone)", "the emergency stop")
    t = log_.today()
    assert t["counts"]["allowed"] == 1 and t["counts"]["refused"] == 1 and t["counts"]["stopped"] == 1
    assert [i["kind"] for i in log_.items()] == ["stopped", "refused"]
    assert log_.summary()["allowed"] == 1


# --- the emergency stop -----------------------------------------------------------------------------
@pytest.mark.parametrize("text", ["Jarvis, stop everything", "stop everything", "Hey Jarvis stop everything!",
                                  "emergency stop", "STOP ALL TASKS", "jarvis cancel everything now",
                                  "Stop everything please."])
def test_stop_words(text):
    assert trust.wants_stop_all(text)


@pytest.mark.parametrize("text", ["how do I stop everything from crashing", "stop", "stop the music",
                                  "don't stop everything", "", None, "stop everything after the build finishes"])
def test_not_stop_words(text):
    assert not trust.wants_stop_all(text)


def test_stop_all_runs_every_stopper_even_if_one_fails(store):
    hit = []
    trust.attach(None, store)
    trust.on_stop_all("speech", lambda: hit.append("speech"))
    trust.on_stop_all("broken", lambda: 1 / 0)
    trust.on_stop_all("builds", lambda: hit.append("builds") or False)       # nothing was running
    r = trust.stop_all("test")
    assert r["ok"] and r["say"] == "Stopped everything." and hit == ["speech", "builds"]
    assert r["stopped"] == ["speech"]
    assert SafetyLog(store).items()[0]["kind"] == "stopped"


def test_stop_builds_and_focus(tmp_path, store):
    from jarvis.__main__ import _stop_builds, _stop_focus
    from jarvis import nudges
    from jarvis.bigtask import builds_for
    cancelled = []

    class Loop:
        def call_soon_threadsafe(self, fn):
            fn()

    class Task:
        def cancel(self):
            cancelled.append(1)
    b = builds_for(tmp_path)
    b.running[7] = (Loop(), Task())
    assert _stop_builds(tmp_path) and cancelled == [1]
    b.running.clear()
    assert not _stop_builds(tmp_path)
    assert not _stop_focus(store)
    nudges.focus_start(store, 25, "math")
    assert _stop_focus(store) and not nudges.focus_state(store)["on"]


def _companion(store):
    from jarvis.companion import Companion
    from jarvis.tasks import Planner
    c = Companion.__new__(Companion)
    c.planner, c.hud, c._answers, c.loop = Planner(store), None, {}, None
    c.notes, c.said = [], []
    c._laptop_note = c.notes.append
    c._say = lambda who, text: c.said.append((who, text))
    return c


def test_phone_stop_answers_waiting_questions_no(store):
    c = _companion(store)
    loop = asyncio.new_event_loop()
    try:
        fut = loop.create_future()
        c._answers, c.loop = {"q1": fut}, loop
        trust.on_stop_all("the phone's questions", c.cancel_questions)
        r = c.handle("/api/stop_all", {}, {"id": "p1", "name": "Phone 1"})
        loop.run_until_complete(asyncio.sleep(0))
        assert r["ok"] and fut.done() and fut.result() is False
        assert "Stopped everything." in [t for _, t in c.said] and c.notes
    finally:
        loop.close()


def test_phone_stop_words_work_while_busy(store, monkeypatch):
    c = _companion(store)
    c.received, c.bridge, c.working = {}, None, True
    hit = []
    trust.on_stop_all("x", lambda: hit.append(1))
    assert c.send("Jarvis, stop everything")["ok"] and hit == [1]


def test_phone_safety_and_area_routes(store):
    c = _companion(store)
    trust.attach(FakePrefs())
    SafetyLog(store).record("refused", "send an email", "after reading a page")
    d = c.handle("/api/safety", {}, {"id": "p1", "name": "Phone 1"})
    assert d["ok"] and len(d["areas"]) == 6 and d["today"]["counts"]["refused"] == 1
    assert c.handle("/api/trust_set", {"area": "email", "mode": "off"}, {"id": "p1", "name": "Phone 1"})["ok"]
    assert trust.mode_of("email") == "off" and any("Email set to Off" in n for n in c.notes)
    assert not c.handle("/api/trust_set", {"area": "email", "mode": "yolo"}, {"id": "p1", "name": "Phone 1"})["ok"]


def test_voice_stop_words_never_reach_claude(store):
    from jarvis import voice
    import inspect
    src = inspect.getsource(voice.converse)
    body = src[src.index("def local("):]
    assert "wants_stop_all(text)" in body and body.index("wants_stop_all(text)") < body.index("on_command(text)")


def test_pages_have_the_trust_parts():
    root = Path(__file__).resolve().parents[1] / "jarvis" / "app" / "web"
    html = (root / "companion.html").read_text(encoding="utf-8")
    js = (root / "companion.js").read_text(encoding="utf-8")
    for part in ('id="estop"', 'id="safetyCard"', 'id="stopAll"', 'id="safeAreas"', 'id="safeStats"'):
        assert part in html, part
    for part in ("/api/stop_all", "/api/safety", "/api/trust_set"):
        assert part in js, part
    app = (root / "app.js").read_text(encoding="utf-8")
    assert "stop_all()" in app and "trust_set(" in app and "Stop everything" in app
    from jarvis.app import Api
    assert callable(Api.stop_all) and callable(Api.trust_set)


def test_mac_stop_hotkey_is_cmd_option_period():
    from jarvis.platform.mac_hotkey import ALT, CMD, KEY_J, KEY_PERIOD, SHIFT, is_combo
    assert is_combo(KEY_PERIOD, CMD | ALT, KEY_PERIOD) and not is_combo(KEY_J, CMD | ALT, KEY_PERIOD)
    assert not is_combo(KEY_PERIOD, CMD | ALT | SHIFT, KEY_PERIOD) and is_combo(KEY_J, CMD | ALT)


def test_hotkey_failure_is_quiet(monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "keyboard", None)                 # import fails
    monkeypatch.setattr(trust.sys, "platform", "win32")
    assert trust.start_hotkey(lambda: None) is None


# --- the phone-link fixes from the self-review ---------------------------------------------------------
def test_phone_keys_are_private_to_jarvis_own_rules(tmp_path):
    from jarvis.privacy import redact, register_secret
    key = "Zq3xR8mT2vW9yB4nC6dF1gH5jK7lP0sA-u_e"
    register_secret(key)
    assert redact(f"key is {key}") == "key is ***"
    assert policy.decide("mcp__jarvis__remember", {"note": key}).action == DENY
    for path in ("C:/Users/x/.jarvis/companion.json", "/Users/x/.jarvis/phone-push.pem",
                 "/Users/x/.jarvis/phone-tls/key.pem"):
        assert policy.decide("mcp__windows__FileSystem", {"mode": "read", "path": path}).action == DENY, path
    register_secret("short")                                          # too short to be a key: ignored
    assert redact("short") == "short"


def test_paired_phone_keys_get_registered(tmp_path):
    from jarvis import privacy
    from jarvis.companion import Companion
    c = Companion.__new__(Companion)
    c.path, c.lock = tmp_path / "companion.json", threading.Lock()
    c._save({"devices": [{"id": "a1", "name": "Phone 1", "key": "k" * 43}], "networks": [], "brief_day": ""})
    assert "k" * 43 in privacy._RUNTIME
    privacy._RUNTIME.clear()
    c._load()
    assert "k" * 43 in privacy._RUNTIME
    if os.name != "nt":
        assert (c.path.stat().st_mode & 0o777) == 0o600


def test_uploads_list_is_capped(store):
    from jarvis import companion
    c = _companion(store)
    c.received = {}
    for i in range(companion.MAX_RECEIVED + 5):
        c._keep({"id": f"f{i}"})
    assert len(c.received) == companion.MAX_RECEIVED and "f0" not in c.received and f"f{companion.MAX_RECEIVED + 4}" in c.received


@pytest.mark.skipif(os.name != "nt", reason="the Windows download mark")
def test_files_from_the_phone_get_the_download_mark(tmp_path):
    from jarvis import attachments
    f = tmp_path / "photo.jpg"
    f.write_bytes(b"x")
    attachments.add(f, "phone")
    with open(f"{f}:Zone.Identifier", encoding="ascii") as z:
        assert "ZoneId=3" in z.read()
    g = tmp_path / "mine.txt"
    g.write_text("x")
    attachments.add(g, "laptop")
    assert not os.path.exists(f"{g}:Zone.Identifier")
