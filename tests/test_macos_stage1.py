"""Mac Stage 1 (docs/MACOS.md): JARVIS on macOS, tested on Windows by pretending to be a Mac.

`sys.platform` is set to "darwin" per test, and every macOS command goes through a fake
`jarvis.platform.mac.run`, so nothing here opens, locks, notifies or launches anything for real.
"""
import asyncio
import plistlib
import subprocess
import sys
import types
from pathlib import Path

import pytest

# Import everything first, as the real OS: some libraries pick POSIX-only modules at import when they
# see "darwin" (the MCP library imports fcntl), and these tests only change the platform afterwards.
import claude_agent_sdk  # noqa: F401
import jarvis.agent  # noqa: F401
import jarvis.app  # noqa: F401
import jarvis.app.icon  # noqa: F401
import jarvis.app.splash  # noqa: F401
import jarvis.app.system  # noqa: F401
import jarvis.camera  # noqa: F401
import jarvis.desktop  # noqa: F401
import jarvis.overlay  # noqa: F401
import jarvis.presence  # noqa: F401
import jarvis.reminders  # noqa: F401
import jarvis.setup_wizard  # noqa: F401
import jarvis.systools  # noqa: F401
import jarvis.voice  # noqa: F401
from jarvis import platform as plat
from jarvis import policy
from jarvis.platform import mac
from jarvis.policy import ALLOW, CONFIRM, DENY, Turn, decide

ROOT = Path(__file__).resolve().parents[1]


class FakeRun:
    """Stands in for mac.run: records each command, answers with a return code."""

    def __init__(self, code=0, stderr=""):
        self.calls, self.code, self.stderr = [], code, stderr

    def __call__(self, cmd, timeout=15):
        assert isinstance(cmd, list) and all(isinstance(a, str) for a in cmd), "list arguments, no shell"
        self.calls.append(cmd)
        return subprocess.CompletedProcess(cmd, self.code, "", self.stderr)


@pytest.fixture
def on_mac(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    run = FakeRun()
    monkeypatch.setattr(mac, "run", run)
    monkeypatch.setattr(mac, "_uid", lambda: 501)
    return run


# ============================================================================ the platform package

def test_flags_and_dispatch_follow_sys_platform(monkeypatch):
    assert plat.IS_WIN == (sys.platform == "win32") and plat.IS_MAC == (sys.platform == "darwin")
    monkeypatch.setattr(sys, "platform", "darwin")
    assert plat.is_mac() and not plat.is_windows() and plat.os_name() == "Mac" and plat._impl() is mac
    monkeypatch.setattr(sys, "platform", "win32")
    from jarvis.platform import windows
    assert plat.is_windows() and plat._impl() is windows and plat.os_name() == "Windows"


def test_open_and_show_in_finder(on_mac, tmp_path):
    f = tmp_path / "essay.docx"
    f.write_text("x")
    plat.open_path(str(f))
    plat.show_in_folder(str(f))
    assert on_mac.calls == [["open", str(f)], ["open", "-R", str(f)]]


def test_open_target_link_file_and_app_by_name(on_mac, tmp_path):
    app = tmp_path / "Notes.app"
    app.mkdir()
    plat.open_target("https://example.com/page")
    plat.open_target("spotify:")
    plat.open_target(str(app))
    plat.open_target("Safari")
    assert on_mac.calls == [["open", "https://example.com/page"], ["open", "spotify:"],
                            ["open", str(app)], ["open", "-a", "Safari"]]


def test_open_never_passes_an_option(on_mac):
    for bad in ("-a Terminal", "--args", "", "   "):
        with pytest.raises(OSError):
            plat.open_target(bad)
    assert on_mac.calls == []


def test_a_failed_open_is_an_error(on_mac):
    on_mac.code, on_mac.stderr = 1, "Unable to find application named 'Nope'"
    with pytest.raises(OSError, match="Nope"):
        plat.open_target("Nope")


def test_lock_screen_turns_the_display_off(on_mac):
    assert plat.lock_screen() is True
    assert on_mac.calls == [["pmset", "displaysleepnow"]]
    on_mac.code = 1
    assert plat.lock_screen() is False


def test_screen_locked_fails_closed_on_a_mac(on_mac, monkeypatch):
    monkeypatch.setattr(mac, "_quartz", lambda: None)        # can't tell (no PyObjC): locked
    assert plat.screen_locked() is True


def test_notification_text_is_escaped(on_mac):
    msg = 'Say "hi" to C:\\temp\\ now'
    assert plat.notify("JARVIS", msg) is True
    (cmd,) = on_mac.calls
    assert cmd[:2] == ["osascript", "-e"] and len(cmd) == 3
    assert cmd[2] == ('display notification "Say \\"hi\\" to C:\\\\temp\\\\ now" '
                      'with title "JARVIS"')


def test_a_notification_can_never_become_more_script(on_mac):
    evil = '" & (do shell script "rm -rf ~") & "\nline two'
    plat.notify('Ti"tle', evil)
    script = on_mac.calls[0][2]
    # unescape the two literals: they come back exactly as given (line breaks made spaces)
    body = script[len("display notification "):script.index(" with title ")]
    title = script[script.index(" with title ") + len(" with title "):]
    for lit, want in ((body, evil.replace("\n", " ")), (title, 'Ti"tle')):
        assert lit.startswith('"') and lit.endswith('"')
        inner = lit[1:-1]
        assert '"' not in inner.replace('\\"', "")         # every quote inside is escaped
        assert inner.replace('\\"', '"').replace("\\\\", "\\") == want
    assert "\n" not in script


def test_mac_run_takes_lists_only():
    with pytest.raises(TypeError):
        mac.run("open /Applications/Calculator.app")


def test_notify_on_windows_still_uses_plyer(monkeypatch):
    sent = []
    fake = types.ModuleType("plyer")
    fake.notification = types.SimpleNamespace(notify=lambda **k: sent.append(k))
    monkeypatch.setitem(sys.modules, "plyer", fake)
    monkeypatch.setattr(sys, "platform", "win32")
    assert plat.notify("Due soon", "Essay") is True
    assert sent and sent[0]["title"] == "Due soon" and sent[0]["app_name"] == "JARVIS"


def test_reminders_become_mac_notifications(on_mac, tmp_path):
    from jarvis.config import Config
    from jarvis.reminders import Notifier
    Notifier(Config(timezone="America/Chicago", data_dir=tmp_path, desktop_notifications=True)).send(
        "Due tomorrow", "Geometry worksheet", speak=False)
    assert on_mac.calls and on_mac.calls[0][0] == "osascript"
    assert '"Geometry worksheet"' in on_mac.calls[0][2]


# ---------------------------------------------------------------------------- start at login

def test_launch_agent_on_status_off(on_mac, tmp_path, monkeypatch):
    agent = tmp_path / "Library" / "LaunchAgents" / "com.jarvis.assistant.plist"
    monkeypatch.setattr(mac, "agent_file", lambda: agent)
    from jarvis import setup_wizard as sw
    monkeypatch.delenv("APPDATA", raising=False)       # a Mac has none: no KeyError any more
    assert sw.startup_status() == "off"

    assert sw.set_startup(True) == agent
    data = plistlib.loads(agent.read_bytes())
    assert data["Label"] == "com.jarvis.assistant" and data["RunAtLoad"] is True
    assert data["ProgramArguments"] == [str(mac.PROJECT_ROOT / ".venv" / "bin" / "python"),
                                        "-m", "jarvis", "voice"]
    assert data["WorkingDirectory"] == str(mac.PROJECT_ROOT)
    assert on_mac.calls == [["launchctl", "bootout", "gui/501/com.jarvis.assistant"],
                            ["launchctl", "bootstrap", "gui/501", str(agent)]]
    assert sw.startup_status() == "on" and plat.startup_status() == "on"

    data["ProgramArguments"][0] = "/somewhere/else/python"
    agent.write_bytes(plistlib.dumps(data))
    assert sw.startup_status() == "outdated"

    on_mac.calls.clear()
    sw.set_startup(False)
    assert not agent.exists() and sw.startup_status() == "off"
    assert on_mac.calls == [["launchctl", "bootout", "gui/501/com.jarvis.assistant"]]


def test_launch_agent_lives_in_the_users_library():
    parts = mac.agent_file().parts
    assert parts[-3:] == ("Library", "LaunchAgents", "com.jarvis.assistant.plist")


def test_startup_words_per_os(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert "log in to your Mac" in plat.startup_words("on")
    monkeypatch.setattr(sys, "platform", "win32")
    assert "Windows" in plat.startup_words("on")


# ---------------------------------------------------------------------------- apps

def test_mac_apps_from_the_app_folders(tmp_path):
    apps_dir, system = tmp_path / "Applications", tmp_path / "System"
    for p in (apps_dir / "Safari.app", apps_dir / "Utilities" / "Terminal.app",
              apps_dir / "Zoom.app" / "Contents" / "Helper.app", system / "Notes.app", system / "Safari.app"):
        p.mkdir(parents=True)
    (apps_dir / "readme.txt").write_text("x")
    apps = mac.find_apps([apps_dir, system, tmp_path / "missing"])
    assert [a["name"] for a in apps] == ["Notes", "Safari", "Terminal", "Zoom"]
    assert [a["id"] for a in apps] == [0, 1, 2, 3]
    term = next(a for a in apps if a["name"] == "Terminal")
    assert term["group"] == "Utilities" and term["path"].endswith("Terminal.app")
    assert next(a for a in apps if a["name"] == "Safari")["path"] == str(apps_dir / "Safari.app")


def test_app_list_goes_through_platform(on_mac, monkeypatch):
    from jarvis.app import system
    system._CACHE.pop("apps", None)
    monkeypatch.setattr(mac, "find_apps", lambda dirs=None: [{"id": 0, "name": "Notes", "group": "", "path": "/x"}])
    try:
        assert system.apps()[0]["name"] == "Notes"
    finally:
        system._CACHE.pop("apps", None)


# ============================================================================ runtime on a Mac

def test_splash_is_skipped_on_a_mac(monkeypatch):
    from jarvis.app import splash
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(splash, "_thread", None)
    splash.show()
    assert splash._thread is None                        # no Tk thread was started


def test_overlay_does_nothing_on_a_mac(monkeypatch):
    from jarvis.overlay import Overlay
    monkeypatch.setattr(sys, "platform", "darwin")
    o = Overlay()
    assert o.available() is False
    o.show((0, 0, 100, 100), [{"x": 1, "y": 1, "w": 0, "h": 0, "label": "here"}])
    o.hand([(1, 1)] * 21, [])
    assert o._thread is None and o.clear() is False


def _tools(tmp_path, **kw):
    from jarvis.store import Store
    from jarvis.systools import build_system_tools
    st = Store(tmp_path / "x.db", "America/Chicago")
    tools = {t.name: t for t in build_system_tools(st, opener=lambda u: None, **kw)}
    return lambda n, **a: asyncio.run(tools[n].handler(a))["content"][0]["text"]


def test_pointing_needs_the_app_on_a_mac(on_mac, tmp_path):
    # Stage 2 draws marks on a Mac, but only once the app's Cocoa loop is running (never from a Tk thread)
    from jarvis.overlay import Overlay
    run = _tools(tmp_path, overlay=Overlay(), last_shot={"bbox": (0, 0, 100, 100), "size": (100, 100)})
    assert "needs the JARVIS app window open" in run("point_on_screen", marks=[{"x": 5, "y": 5}])


def test_open_app_tool_uses_open_on_a_mac(on_mac, tmp_path):
    run = _tools(tmp_path)
    assert run("open_app", target="Calculator") == "Opened Calculator"
    assert on_mac.calls == [["open", "-a", "Calculator"]]


def test_camera_never_opens_on_other_systems(monkeypatch, tmp_path):
    # Stage 5 turned the camera on for Macs (tests/test_macos_stage5.py); elsewhere it stays shut
    monkeypatch.setattr(sys, "platform", "linux")
    from jarvis import camera
    from jarvis.prefs import Prefs
    prefs = Prefs(tmp_path)
    prefs.values.update(camera=True, gestures=True)
    opened = []
    cam = camera.Camera(prefs, opener=lambda i: opened.append(i))
    cam.sync()
    assert not cam.running() and not cam.on and opened == []
    assert cam.status()["error"] == camera.NOT_ON_MAC and cam.status()["wanted"] is False
    assert "Not on this computer" in camera.NOT_ON_MAC


def test_camera_backend_per_os(monkeypatch):
    from jarvis import camera
    cv2 = types.SimpleNamespace(CAP_AVFOUNDATION=1200, CAP_DSHOW=700, CAP_ANY=0)
    monkeypatch.setattr(sys, "platform", "darwin")
    assert camera._backend(cv2) == 1200
    monkeypatch.setattr(sys, "platform", "win32")
    assert camera._backend(cv2) == 700


class _UI:
    def __init__(self, tmp_path):
        from jarvis.prefs import Prefs
        self.prefs = Prefs(tmp_path)
        self.speaker, self.cfg, self.data_dir = None, None, tmp_path
        self._lists = {}


def test_camera_settings_say_not_here_on_other_systems(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    from jarvis.app import Api
    ui = _UI(tmp_path)
    api = Api(ui)
    for key in ("camera", "gestures"):
        r = api.set_pref(key, True)
        assert r["error"].startswith("Not on this computer") and r[key] is False and ui.prefs.get(key) is False
    r = api.gestures_toggle()
    assert r["error"].startswith("Not on this computer") and ui.prefs.get("gestures") is False
    assert "error" not in api.set_pref("camera", False)     # switching off is always fine
    assert "error" not in api.set_pref("follow", True)


def test_camera_settings_unchanged_on_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "win32")
    from jarvis.app import Api
    ui = _UI(tmp_path)
    ui.prefs.watch(lambda k, v: None)
    assert Api(ui).set_pref("gestures", True)["gestures"] is True


def test_about_reads_startup_through_platform(on_mac, tmp_path, monkeypatch):
    from jarvis.app import Api
    monkeypatch.setattr(mac, "agent_file", lambda: tmp_path / "none.plist")
    info = Api(_UI(tmp_path)).about()
    assert info["os"] == "Mac" and info["starts_with_windows"] is False and "Ctrl+Alt+J" not in info["wake"]
    (tmp_path / "none.plist").write_bytes(plistlib.dumps(mac.agent_plist()))
    assert Api(_UI(tmp_path)).about()["starts_with_windows"] is True


@pytest.fixture
def mac_app(on_mac, tmp_path, monkeypatch):
    """AppUI built as on a Mac, with a fake pywebview."""
    from test_app import FakeWindow
    fake = types.ModuleType("webview")
    fake.create_window = lambda *a, **k: FakeWindow(*a, **k)
    fake.started = []
    fake.start = lambda *a, **k: fake.started.append(k)
    monkeypatch.setitem(sys.modules, "webview", fake)
    import jarvis.gesture_actions as ga

    def no_windows_actions(*a, **k):
        raise AssertionError("WindowsActions built on a Mac")
    monkeypatch.setattr(ga, "WindowsActions", no_windows_actions)
    from jarvis.app import AppUI
    u = AppUI(on_submit=lambda t: None, boot=False, music=False, data_dir=tmp_path)
    u.fake_webview = fake
    return u


def test_the_app_starts_on_a_mac_without_windows_actions(mac_app):
    from jarvis.platform.mac_gestures import MacActions
    assert isinstance(mac_app.gesture_ctrl.actions, MacActions)        # Stage 5: the Mac's own


def test_the_app_uses_webkit_on_a_mac(mac_app):
    mac_app.run()
    assert mac_app.fake_webview.started[0]["gui"] is None


def test_own_windows_fail_closed_on_a_mac(mac_app):
    with pytest.raises(RuntimeError):
        mac_app._own_rects()
    # the gesture controller treats "can't tell" as "on JARVIS's own window": no click
    assert mac_app.gesture_ctrl._over_own(10, 10) is True


def test_no_gesture_actions_do_nothing():
    from jarvis.app import NoGestureActions
    from jarvis.gestures import ACTION_NAMES
    a = NoGestureActions()
    for name in ACTION_NAMES:
        assert hasattr(a, name)
    assert a.mouse_down() is False and a.cursor_pos() is None


def test_computer_card_helpers_on_a_mac(on_mac, tmp_path, monkeypatch):
    from jarvis.app import system
    assert system.focus_window(1234) is False
    assert system.lock_laptop() is True and on_mac.calls[-1] == ["pmset", "displaysleepnow"]
    f = tmp_path / "a.pdf"
    f.write_text("x")
    system.open_path(str(f))
    system.show_in_folder(str(f))
    assert on_mac.calls[-2:] == [["open", str(f)], ["open", "-R", str(f)]]
    import psutil
    seen = []
    real = psutil.disk_usage
    monkeypatch.setattr(psutil, "disk_usage", lambda p: seen.append(p) or real(str(tmp_path)))
    system.stats()
    assert seen == ["/"]


def test_presence_on_a_mac(on_mac, monkeypatch):
    import jarvis.presence as presence
    monkeypatch.setattr(mac, "_quartz", lambda: None)        # a lock screen it can't see
    assert presence.windows_locked() is True             # no welcome back at a lock screen it can't see
    # (conftest replaces presence.lock_workstation; the real one goes through platform)
    assert plat.lock_screen() is True and on_mac.calls == [["pmset", "displaysleepnow"]]


def test_presence_lock_goes_through_platform(monkeypatch):
    # conftest stubs presence.lock_workstation; load a private copy of the module to test the real one
    import importlib.util
    import jarvis.presence as presence
    spec = importlib.util.spec_from_file_location("jarvis._presence_copy", presence.__file__)
    copy = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(copy)
    called = []
    monkeypatch.setattr(plat, "lock_screen", lambda: called.append(1) or True)
    assert copy.lock_workstation() is True and called == [1]


def test_audio_devices_listed_per_os(monkeypatch):
    from jarvis.voice import listed_devices
    devs = [{"index": 0, "name": "MacBook Pro Microphone", "api": "Core Audio"},
            {"index": 1, "name": "Microsoft Sound Mapper - Input", "api": "MME"},
            {"index": 2, "name": "Headset", "api": "MME"}]
    monkeypatch.setattr(sys, "platform", "darwin")
    assert len(listed_devices(devs)) == 3
    monkeypatch.setattr(sys, "platform", "win32")
    assert [d["index"] for d in listed_devices(devs)] == [2]


def test_mac_hotkey_failing_is_not_fatal(monkeypatch):
    # Stage 5 replaced the Stage 1 placeholder with the real Cmd+Option+J (tests/test_macos_stage5.py)
    from jarvis import voice
    from jarvis.platform import mac_hotkey
    monkeypatch.setattr(mac_hotkey, "_quartz", lambda: None)
    assert voice._mac_hotkey(lambda: None) is None


def test_ears_skip_the_keyboard_hotkey_on_a_mac():
    src = (ROOT / "jarvis" / "voice.py").read_text(encoding="utf-8")
    i = src.index('if sys.platform == "darwin":\n            self.mac_hotkey = _mac_hotkey(self.wake.set)')
    assert src.index("keyboard.add_hotkey", i) > i


def test_desktop_control_install_is_windows_only(on_mac, tmp_path, monkeypatch):
    from jarvis import desktop
    monkeypatch.setattr(desktop.subprocess, "run", lambda *a, **k: pytest.fail("ran an installer"))
    said = []
    assert desktop.install(tmp_path, log=said.append) is False and "Windows only" in said[0]


def test_setup_asks_before_installing_claude_code_and_a_no_runs_nothing(on_mac, monkeypatch, capsys):
    from jarvis import setup_wizard as sw
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(sw, "claude_cli", lambda: None)
    monkeypatch.setattr(sw.subprocess, "run", lambda *a, **k: pytest.fail("ran a command"))
    asked = []
    monkeypatch.setattr(sw, "ask", lambda q, *a, **k: asked.append(q) or False)
    assert sw.claude_login() is False
    assert "Install it now" in asked[0]
    assert "curl -fsSL https://claude.ai/install.sh | bash" in capsys.readouterr().out
    sw.make_shortcuts(startup=True, desktop=True)           # Windows shortcuts: nothing on a Mac


def test_setup_installs_claude_code_on_a_yes(on_mac, monkeypatch, tmp_path):
    from jarvis import setup_wizard as sw
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr(sw, "claude_cli", lambda: None)
    monkeypatch.setattr(sw, "ask", lambda *a, **k: True)
    ran = []
    fake = tmp_path / "claude"
    def run(cmd, *a, **k):
        ran.append(cmd)
        fake.write_text("x")
        return subprocess.CompletedProcess(cmd, 0)
    monkeypatch.setattr(sw.subprocess, "run", run)
    monkeypatch.setattr(sw.shutil, "which", lambda n: str(fake) if fake.exists() else None)
    monkeypatch.setattr(sw, "claude_status", lambda cli: {"loggedIn": True})
    assert sw.claude_login() is True
    assert ran == [["/bin/bash", "-c", "curl -fsSL https://claude.ai/install.sh | bash"]]   # exactly that


def test_windows_shortcuts_skip_a_mac(on_mac, monkeypatch):
    from jarvis.app import icon
    monkeypatch.setattr(icon.subprocess, "run", lambda *a, **k: pytest.fail("ran PowerShell"))
    assert icon.shortcut_paths() == [] and icon.install() == []
    with pytest.raises(OSError):
        icon.make_shortcut(Path("x.lnk"), Path("x.ico"))


# ============================================================================ Mac safety rules

@pytest.mark.parametrize("app", ["Messages", "Mail", "FaceTime", "Slack", "Discord", "WhatsApp", "Telegram",
                                 "Signal", "Microsoft Teams", "Microsoft Outlook", "zoom.us", "Messenger",
                                 "Thunderbird"])
def test_clicks_in_mac_messaging_apps_ask(app, monkeypatch):
    monkeypatch.setattr(policy, "window_lookup", lambda loc=None: [(app, "")])
    d = decide("mcp__windows__Click", {"loc": [10, 10]})
    assert d.action == CONFIRM and "can send a message" in d.reason
    t = Turn()
    t.saw("mcp__windows__Snapshot", {})
    assert t.decide("mcp__windows__Click", {"loc": [10, 10]}).action == DENY


@pytest.mark.parametrize("keys", ["cmd+return", "cmd+enter", "Cmd+Shift+D", "cmd+delete", "cmd+backspace",
                                  "cmd+d", "command+return", "Command+Backspace", "meta+enter", "meta+d",
                                  "command+shift+d", "⌘+return", "cmd + backspace"])
def test_mac_send_and_delete_keys_ask(keys):
    assert policy.risky_shortcut(keys)
    assert decide("mcp__windows__Shortcut", {"shortcut": keys}).action == CONFIRM
    t = Turn()
    t.saw("mcp__windows__Snapshot", {})
    assert t.decide("mcp__windows__Shortcut", {"shortcut": keys}).action == DENY


@pytest.mark.parametrize("keys", ["cmd+c", "cmd+v", "cmd+tab", "command+space", "cmd+shift+4"])
def test_ordinary_mac_keys_are_not_risky(keys):
    assert not policy.risky_shortcut(keys)


@pytest.mark.parametrize("name", ["Foo.app", "Foo.app/", "run.command", "x.tool", "Auto.workflow", "s.scpt",
                                  "s.applescript", "Install.pkg", "Disk.dmg", "Shell.terminal"])
def test_mac_programs_ask_even_when_they_are_folders(name, tmp_path):
    p = tmp_path / name.rstrip("/")
    p.mkdir()                                             # an .app (and more) is a folder on a Mac
    target = str(p) + ("/" if name.endswith("/") else "")
    assert policy.open_target_risk(target) == "it may be a program or script"
    assert decide("mcp__jarvis__open_app", {"target": target}).action == CONFIRM
    t = Turn()
    t.saw("mcp__jarvis__look_at_screen", {})
    assert t.decide("mcp__jarvis__open_app", {"target": target}).action == DENY


def test_plain_folders_and_documents_still_open(tmp_path):
    (tmp_path / "Homework").mkdir()
    assert policy.open_target_risk(str(tmp_path / "Homework")) == ""
    assert policy.open_target_risk(str(tmp_path / "essay.pdf")) == ""


@pytest.mark.parametrize("path", ["~/Library/Keychains/login.keychain-db", "/Users/sam/Library/Keychains",
                                  "/tmp/backup.keychain", r"C:\Users\sam\Library\Keychains\x"])
def test_the_keychain_is_private(path):
    for tool, args in (("mcp__windows__FileSystem", {"mode": "read", "path": path}),
                       ("mcp__jarvis__open_app", {"target": path})):
        assert decide(tool, args).action == DENY


@pytest.mark.parametrize("tool,args", [
    ("mcp__windows__Click", {"loc": [5, 5]}),
    ("mcp__windows__MultiSelect", {"locs": [[5, 5]]}),
    ("mcp__windows__Type", {"loc": [5, 5], "text": "hello"}),
    ("mcp__windows__MultiEdit", {"locs": [[5, 5, "hi"]]}),
    ("mcp__windows__Shortcut", {"shortcut": "cmd+c"}),
    ("mcp__windows__Move", {"loc": [5, 5], "drag": True}),
])
def test_off_windows_an_unknown_window_never_means_allow(tool, args, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")      # conftest: window_lookup finds nothing
    d = decide(tool, args)
    assert d.action == CONFIRM, d
    t = Turn()
    t.saw("mcp__windows__Snapshot", {})
    assert t.decide(tool, args).action in (CONFIRM, DENY)


def test_unknown_window_rule_leaves_windows_and_harmless_moves_alone(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert decide("mcp__windows__Click", {"loc": [5, 5]}).action == ALLOW          # Windows: as before
    monkeypatch.setattr(sys, "platform", "darwin")
    assert decide("mcp__windows__Scroll", {"loc": [5, 5]}).action == ALLOW
    assert decide("mcp__windows__Move", {"loc": [5, 5]}).action == ALLOW
    monkeypatch.setattr(policy, "window_lookup", lambda loc=None: [("Finder", "Documents")])
    assert decide("mcp__windows__Click", {"loc": [5, 5]}).action == ALLOW


def test_windows_rules_are_unchanged():
    for keys in ("enter", "ctrl+d", "alt+s", "shift+delete"):
        assert policy.risky_shortcut(keys)
    assert policy.MESSAGING_PROGRAMS["phoneexperiencehost.exe"] == "Phone Link"
    assert policy.open_target_risk(r"C:\x\setup.exe") == "it may be a program or script"
    assert decide("mcp__windows__FileSystem", {"mode": "read", "path": r"C:\proj\settings.cfg"}).action == DENY


# ============================================================================ persona, requirements, files

def test_mac_persona_drops_windows_tools(monkeypatch):
    from jarvis.agent import MAC_PERSONA, adjust_persona
    text = (ROOT / "persona.md").read_text(encoding="utf-8")
    for old, _new in MAC_PERSONA:                       # every swap still matches persona.md
        assert old in text, old[:50]
    mac_text = adjust_persona(text, "darwin")
    for word in ("PowerShell", "Phone Link", "Windows", "Snapshot"):
        assert word not in mac_text, word
    assert "running on the user's Mac" in mac_text and "Never move money" in mac_text
    assert adjust_persona(text, "win32") == text


def test_persona_text_follows_the_os(monkeypatch, tmp_path):
    from jarvis import agent
    from jarvis.config import Config
    from jarvis.store import Store
    st = Store(tmp_path / "x.db", "America/Chicago")
    cfg = Config(timezone="America/Chicago", data_dir=tmp_path)
    monkeypatch.setattr(sys, "platform", "win32")
    assert "PowerShell" in agent.persona_text(cfg, st)
    monkeypatch.setattr(sys, "platform", "darwin")
    assert "PowerShell" not in agent.persona_text(cfg, st)


def test_windows_only_packages_skip_the_mac():
    from packaging.requirements import Requirement
    reqs = {}
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.split(" #")[0].strip()
        if line and not line.startswith(("#", "-r")):
            r = Requirement(line)
            reqs[r.name.lower()] = r
    for name in ("pyvda", "keyboard", "plyer"):
        m = reqs[name].marker
        assert m is not None and m.evaluate({"sys_platform": "win32"}) and not m.evaluate({"sys_platform": "darwin"})
    for name in ("pywebview", "psutil", "edge-tts", "claude-agent-sdk"):
        assert reqs[name].marker is None


@pytest.mark.parametrize("name", ["Setup JARVIS.command", "Start JARVIS.command"])
def test_mac_scripts(name):
    raw = (ROOT / name).read_bytes()
    assert raw.startswith(b"#!/bin/bash\n") and b"\r" not in raw
    text = raw.decode("utf-8")
    assert ".venv/bin/python" in text
    try:
        out = subprocess.run(["git", "ls-files", "-s", "--", name], cwd=ROOT, capture_output=True,
                             text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        pytest.skip("git isn't available")
    assert out.startswith("100755"), "the script must be executable in git"


def test_setup_script_steps():
    text = (ROOT / "Setup JARVIS.command").read_text(encoding="utf-8")
    for step in ("python3.12", "/opt/homebrew/bin", "brew install python@3.12", "-m venv .venv",
                 "requirements.txt", "requirements-voice.txt", "-m jarvis setup", "Start JARVIS.command",
                 '"$UV" pip install --python "$VPY"', '-m pip install -q -r "$1"', "JARVIS_SETUP_INSTALL_ONLY"):
        assert step in text, step
    assert "sudo" not in text                                  # never asks for the Mac's password
    # The only download it runs itself is uv (to fetch a private Python 3.12), and only after a yes.
    curls = [line for line in text.splitlines() if "curl" in line]
    assert len(curls) == 1 and "https://astral.sh/uv/install.sh" in curls[0]
    assert 'yes_or_no "Download it now?" && get_uv' in text
    body = text[text.index("get_uv() {"):]
    assert body.index("for c in") < body.index("curl")           # an existing uv is used first


def test_setup_script_says_no_to_the_download_on_n(tmp_path):
    """The yes/no helper itself: Return means yes, n means no, and closed input means yes."""
    import shutil as _sh
    bash = _sh.which("bash")
    if not bash:
        pytest.skip("no bash")
    text = (ROOT / "Setup JARVIS.command").read_text(encoding="utf-8")
    fn = text[text.index("yes_or_no() {"):text.index("get_uv() {")]
    script = tmp_path / "yn.sh"
    script.write_bytes((fn + 'yes_or_no "Q?" && echo YES || echo NO\n').encode())
    for answer, want in (("\n", "YES"), ("n\n", "NO"), ("No\n", "NO"), ("y\n", "YES"), ("", "YES")):
        out = subprocess.run([bash, str(script)], input=answer, capture_output=True, text=True, timeout=30).stdout
        assert out.strip().endswith(want), (answer, out)


def test_gitattributes_keeps_mac_scripts_unix():
    text = (ROOT / ".gitattributes").read_text(encoding="utf-8")
    assert "*.command text eol=lf" in text and "*.sh text eol=lf" in text


def test_mac_setup_guide():
    text = (ROOT / "docs" / "SETUP_MAC.md").read_text(encoding="utf-8")
    for must in ("right-click", "Microphone", "Not on the Mac yet", "jarvis.log", "Never send `settings.cfg`"):
        assert must in text, must
