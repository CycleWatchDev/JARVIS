"""Mac Stage 3 (docs/MACOS.md): controlling the Mac, tested on Windows by pretending to be one.

Quartz and AppKit are faked: nothing here moves the real mouse or presses a real key. Every desktop
safety rule must hold for the `mac` tools exactly as for Windows-MCP's."""
import asyncio
import subprocess
import sys
import types
from pathlib import Path

import pytest

# Import first as the real OS (see test_macos_stage1.py: some libraries pick POSIX modules on "darwin").
import claude_agent_sdk  # noqa: F401
import jarvis.agent as agent
import jarvis.policy as policy
from jarvis.mac_tools import LOOK_FIRST, build_mac_tools
from jarvis.platform import mac
from jarvis.platform import mac_control as mc
from jarvis.policy import ALLOW, CONFIRM, DENY, Turn, decide

ROOT = Path(__file__).resolve().parents[1]
REAL_LOOKUP = policy.window_lookup          # conftest replaces it in every test; this is the real one
SHOT = {"bbox": (0, 0, 1512, 982), "size": (1568, 1018)}


# ============================================================================ fakes

class FakeQ:
    """Records the Quartz events JARVIS would post."""

    def __init__(self, allowed=True, windows=()):
        self.allowed, self.windows = allowed, list(windows)
        self.posted, self.requested = [], 0

    def CGPreflightPostEventAccess(self):
        return self.allowed

    def CGRequestPostEventAccess(self):
        self.requested += 1

    def CGEventCreateMouseEvent(self, src, kind, point, button):
        return {"mouse": kind, "at": point, "button": button}

    def CGEventSetIntegerValueField(self, ev, field, value):
        ev["clicks"] = value

    def CGEventCreateScrollWheelEvent(self, src, unit, count, dy, dx):
        return {"scroll": (dy, dx)}

    def CGEventCreateKeyboardEvent(self, src, key, down):
        return {"key": key, "down": down}

    def CGEventSetFlags(self, ev, flags):
        ev["flags"] = flags

    def CGEventKeyboardSetUnicodeString(self, ev, n, text):
        ev["text"] = text

    def CGEventPost(self, tap, ev):
        self.posted.append(ev)

    def CGEventCreate(self, src):
        return None

    def CGEventGetLocation(self, ev):
        return (100.0, 200.0)

    def CGWindowListCopyWindowInfo(self, opts, wid):
        return self.windows


def win(owner, title, x, y, w, h, pid=1, layer=0, alpha=1.0):
    return {"kCGWindowOwnerName": owner, "kCGWindowName": title, "kCGWindowOwnerPID": pid,
            "kCGWindowLayer": layer, "kCGWindowAlpha": alpha,
            "kCGWindowBounds": {"X": x, "Y": y, "Width": w, "Height": h}}


def appkit(name, pid):
    app = types.SimpleNamespace(localizedName=lambda: name, processIdentifier=lambda: pid)
    ws = types.SimpleNamespace(frontmostApplication=lambda: app)
    return types.SimpleNamespace(NSWorkspace=types.SimpleNamespace(sharedWorkspace=lambda: ws))


class FakeControl:
    def __init__(self, error=None):
        self.calls, self.error = [], error

    def __getattr__(self, name):
        def call(*args):
            if self.error:
                raise self.error
            self.calls.append((name, args))
            return (100.0, 200.0) if name == "cursor" else None
        return call


def tools(control=None, shot=SHOT):
    built = {t.name: t for t in build_mac_tools(control=control or FakeControl(), shot=shot,
                                                 sleep=lambda s: asyncio.sleep(0))}
    return lambda n, **a: asyncio.run(built[n].handler(a))


def text(out):
    return out["content"][0]["text"]


# ============================================================================ keys

@pytest.mark.parametrize("combo, key, flags", [
    ("cmd+c", 8, 0x100000), ("Cmd + Shift + T", 17, 0x120000), ("return", 36, 0),
    ("option+left", 123, 0x80000), ("ctrl+a", 0, 0x40000), ("⌘+v", 9, 0x100000), ("f5", 96, 0),
])
def test_parse_combo(combo, key, flags):
    assert mc.parse_combo(combo) == (key, flags)


@pytest.mark.parametrize("bad", ["", "cmd", "cmd+shift", "cmd+nope", "a+b"])
def test_parse_combo_refuses_what_it_doesnt_know(bad):
    with pytest.raises(ValueError):
        mc.parse_combo(bad)


# ============================================================================ input

def test_a_click_moves_then_presses_and_releases():
    q = FakeQ()
    mc.MacInput(q).click(10, 20)
    kinds = [e["mouse"] for e in q.posted]
    assert kinds == [5, 1, 2] and all(e["at"] == (10.0, 20.0) for e in q.posted)


def test_double_and_right_clicks():
    q = FakeQ()
    mc.MacInput(q).click(1, 1, clicks=2)
    assert [(e["mouse"], e.get("clicks")) for e in q.posted[1:]] == [(1, 1), (2, 1), (1, 2), (2, 2)]
    q = FakeQ()
    mc.MacInput(q).click(1, 1, button="right", clicks=9)              # at most 3
    assert [e["mouse"] for e in q.posted[1:]] == [3, 4] * 3 and q.posted[1]["button"] == 1


def test_drag_always_lets_go():
    q = FakeQ()

    def boom(_):
        raise RuntimeError("stopped")
    with pytest.raises(RuntimeError):
        mc.MacInput(q, sleep=boom).drag(0, 0, 100, 100)
    assert q.posted[-1]["mouse"] == 2                                   # left button up


def test_scroll_and_keys():
    q = FakeQ()
    inp = mc.MacInput(q)
    inp.scroll(5, 5, down=3)
    assert q.posted[-1] == {"scroll": (-3, 0)}
    inp.press("cmd+shift+t")
    assert q.posted[-2:] == [{"key": 17, "down": True, "flags": 0x120000},
                             {"key": 17, "down": False, "flags": 0x120000}]


def test_typing_is_unicode_and_a_new_line_is_return():
    q = FakeQ()
    mc.MacInput(q, sleep=lambda s: None).type_text("héllo 👋\nthere")
    typed = "".join(e["text"] for e in q.posted if "text" in e and e["down"])
    assert typed == "héllo 👋there"
    assert {"key": 36, "down": True, "flags": 0} in q.posted


def test_nothing_moves_without_accessibility():
    q = FakeQ(allowed=False)
    inp = mc.MacInput(q)
    for act in (lambda: inp.click(1, 1), lambda: inp.press("cmd+c"), lambda: inp.type_text("x"),
                lambda: inp.scroll(1, 1, 1), lambda: inp.drag(0, 0, 1, 1), lambda: inp.move(1, 1)):
        with pytest.raises(PermissionError, match="Accessibility"):
            act()
    assert q.posted == [] and q.requested == 6


def test_no_pyobjc_is_a_clear_error(monkeypatch):
    monkeypatch.setattr(mc, "_quartz", lambda: None)
    with pytest.raises(RuntimeError, match="PyObjC"):
        mc.MacInput().click(1, 1)


# ============================================================================ where a click lands

def test_picture_to_screen():
    assert mc.picture_to_screen([784, 509], SHOT) == (756.0, 491.0)
    assert mc.picture_to_screen([0, 0], {"bbox": (-1440, 0, 0, 900), "size": (1440, 900)}) == (-1440.0, 0.0)
    for bad in ([5000, 5], [-1, 5], "x", [1], [True, 2], None):
        assert mc.picture_to_screen(bad, SHOT) is None
    assert mc.picture_to_screen([5, 5], {"bbox": None, "size": None}) is None


WINDOWS = [
    win("JARVIS", "", 700, 400, 60, 60, pid=9, layer=25),             # a pointing mark: skipped
    win("Messages", "Messages", 0, 0, 800, 600, pid=2),
    win("Safari", "Checkout - Amazon.com", 800, 0, 712, 982, pid=3),
    win("Safari", "", 0, 600, 800, 382, pid=3),                       # title hidden by macOS
    win("Dock", "", 0, 0, 1512, 982, pid=4, layer=20, alpha=0),
]


def lookup(loc, front=("Notes", 7)):
    return mc.window_lookup(loc, quartz=FakeQ(windows=WINDOWS), appkit=appkit(*front), shot=SHOT)


def test_the_window_under_a_click():
    assert lookup([100, 100])[-1] == ("Messages", "Messages")
    assert lookup([1000, 100])[-1] == ("Safari", "Checkout - Amazon.com")
    assert lookup([735, 420])[-1] == ("Messages", "Messages")          # under the mark, not the mark


def test_unknown_means_nothing():
    assert lookup([100, 700]) == []                                    # browser, no title
    assert lookup([5000, 5000]) == []                                  # outside the picture
    assert mc.window_lookup([5, 5], quartz=FakeQ(windows=WINDOWS), appkit=appkit("Notes", 7),
                            shot={"bbox": None, "size": None}) == []
    assert mc.window_lookup(None, quartz=FakeQ(windows=[win("Safari", "", 0, 0, 9, 9, pid=3)]),
                            appkit=appkit("Safari", 3), shot=SHOT) == []   # typing into a nameless page
    no_front = types.SimpleNamespace(NSWorkspace=None)                  # AppKit fails: still judged by loc
    assert mc.window_lookup([100, 100], quartz=FakeQ(windows=WINDOWS), appkit=no_front, shot=SHOT) == [
        ("Messages", "Messages")]
    broken = FakeQ()
    broken.CGWindowListCopyWindowInfo = lambda *a: (_ for _ in ()).throw(RuntimeError("no"))
    assert mc.window_lookup([5, 5], quartz=broken, appkit=appkit("Notes", 7), shot=SHOT) == []


def test_policy_uses_the_mac_lookup(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(mc, "window_lookup", lambda loc=None: [("Notes", "")])
    assert REAL_LOOKUP([1, 1]) == [("Notes", "")]
    monkeypatch.setattr(mc, "window_lookup", lambda loc=None: 1 / 0)
    assert REAL_LOOKUP([1, 1]) == []


# ============================================================================ the rules, on the mac tools

@pytest.fixture
def on_mac(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")


def where(monkeypatch, app, title=""):
    monkeypatch.setattr(policy, "window_lookup", lambda loc=None: [(app, title)])


def test_plain_clicks_in_ordinary_apps_go_ahead(on_mac, monkeypatch):
    where(monkeypatch, "Notes", "Shopping list")
    for tool, args in (("Click", {"loc": [5, 5]}), ("Type", {"text": "milk"}), ("Scroll", {"direction": "down"}),
                       ("Move", {"loc": [5, 5]}), ("Shortcut", {"shortcut": "cmd+c"}), ("Wait", {"duration": 1}),
                       ("App", {"name": "Notes"}), ("Clipboard", {"mode": "get"})):
        assert decide(f"mcp__mac__{tool}", args).action == ALLOW, tool


@pytest.mark.parametrize("app", ["Messages", "Mail", "FaceTime", "Phone", "Slack", "Discord", "WhatsApp"])
def test_a_click_in_a_messaging_app_asks(on_mac, monkeypatch, app):
    where(monkeypatch, app)
    d = decide("mcp__mac__Click", {"loc": [5, 5]})
    assert d.action == CONFIRM and "send a message" in d.reason
    assert decide("mcp__mac__Move", {"loc": [5, 5], "drag": True}).action == CONFIRM


def test_a_click_on_a_checkout_page_asks(on_mac, monkeypatch):
    where(monkeypatch, "Safari", "Checkout - Amazon.com")
    assert decide("mcp__mac__Click", {"loc": [5, 5]}).action == CONFIRM


@pytest.mark.parametrize("tool, args", [
    ("Click", {"loc": [5, 5]}), ("Type", {"text": "hi"}), ("Shortcut", {"shortcut": "cmd+c"}),
    ("Move", {"loc": [5, 5], "drag": "true"}),
])
def test_cant_tell_where_means_ask(on_mac, tool, args):
    assert decide(f"mcp__mac__{tool}", args).action == CONFIRM          # conftest: lookup finds nothing


@pytest.mark.parametrize("args", [
    {"text": "hi", "press_enter": True}, {"text": "hi\n"}, {"text": "hi", "press_enter": "true"}])
def test_return_asks(on_mac, monkeypatch, args):
    where(monkeypatch, "Notes")
    assert decide("mcp__mac__Type", args).action == CONFIRM


@pytest.mark.parametrize("keys", ["return", "cmd+return", "cmd+enter", "cmd+delete", "cmd+backspace",
                                  "cmd+shift+d", "cmd+d", "command+return", "enter"])
def test_send_and_delete_keys_ask(on_mac, monkeypatch, keys):
    where(monkeypatch, "Notes")
    assert decide("mcp__mac__Shortcut", {"shortcut": keys}).action == CONFIRM


def test_applescript_is_like_powershell(on_mac, monkeypatch):
    where(monkeypatch, "Notes")
    d = decide("mcp__mac__AppleScript", {"script": 'tell application "Finder" to empty trash'})
    assert d.action == CONFIRM
    assert "run an AppleScript" in policy.describe("mcp__mac__AppleScript", {"script": "beep"})
    assert policy.sends_or_deletes("mcp__mac__AppleScript", {"script": "beep"})
    assert policy.taint_source("mcp__mac__AppleScript", {"script": "beep"}) == "command output"
    t = Turn()
    t.saw("mcp__jarvis__look_at_screen", {})
    assert t.decide("mcp__mac__AppleScript", {"script": "beep"}).action == DENY


def test_after_reading_the_screen_typing_and_clicks_are_held_back(on_mac, monkeypatch):
    where(monkeypatch, "Messages")
    t = Turn()
    t.saw("mcp__jarvis__look_at_screen", {})
    assert t.decide("mcp__mac__Click", {"loc": [5, 5]}).action == DENY
    where(monkeypatch, "Notes")
    assert t.decide("mcp__mac__Type", {"text": "from the page", "press_enter": True}).action in (CONFIRM, DENY)
    assert t.decide("mcp__mac__Scroll", {"direction": "down"}).action == ALLOW


def test_every_mac_tool_is_known_to_the_rules():
    names = {tl.name for tl in build_mac_tools(control=FakeControl(), shot=SHOT)}
    for name in names:
        reason = decide(f"mcp__mac__{name}", {}).reason or ""
        assert "unrecognized" not in reason, name
    assert "AppleScript" in policy.WIN_CONFIRM and set(policy.DESKTOP_SERVERS) == {"windows", "mac"}


def test_windows_rules_still_the_same(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    where(monkeypatch, "phoneexperiencehost.exe")
    assert decide("mcp__windows__Click", {"loc": [5, 5]}).action == CONFIRM
    where(monkeypatch, "notepad.exe")
    assert decide("mcp__windows__Click", {"loc": [5, 5]}).action == ALLOW
    assert decide("mcp__windows__PowerShell", {"command": "dir"}).action == CONFIRM
    assert policy.describe("mcp__windows__PowerShell", {"command": "dir"}) == "run a PowerShell command: dir"


# ============================================================================ the tools themselves

def test_clicks_use_picture_pixels():
    ctl = FakeControl()
    out = tools(ctl)("Click", loc=[784, 509], button="right", clicks=2)
    assert text(out) == "Clicked." and ctl.calls == [("click", (756.0, 491.0, "right", 2))]
    assert tools(ctl)("Click", loc="[784, 509]")["content"][0]["text"] == "Clicked."


def test_no_picture_means_look_first():
    ctl = FakeControl()
    run = tools(ctl, shot={"bbox": None, "size": None})
    for name, args in (("Click", {"loc": [1, 1]}), ("Move", {"loc": [1, 1]}), ("Type", {"text": "x", "loc": [1, 1]})):
        out = run(name, **args)
        assert out.get("is_error") and text(out) == LOOK_FIRST
    assert ctl.calls == []


def test_type_clears_types_and_presses_return_in_order():
    ctl = FakeControl()
    tools(ctl)("Type", text="hello", loc=[784, 509], clear=True, press_enter=True)
    assert [c[0] for c in ctl.calls] == ["click", "press", "type_text", "press"]
    assert ctl.calls[1][1] == ("cmd+a",) and ctl.calls[3][1] == ("return",)


def test_drag_and_scroll():
    ctl = FakeControl()
    tools(ctl)("Move", loc=[784, 509], drag=True)
    assert ctl.calls[-1] == ("drag", (100.0, 200.0, 756.0, 491.0))
    tools(ctl)("Scroll", direction="up", wheel_times=99)
    assert ctl.calls[-1] == ("scroll", (100.0, 200.0, -50, 0))


def test_permission_errors_come_back_as_words():
    out = tools(FakeControl(error=PermissionError(mc.ACCESSIBILITY)))("Shortcut", shortcut="cmd+c")
    assert out["is_error"] and "Accessibility" in text(out)


def test_app_and_clipboard_and_applescript_run_without_a_shell(monkeypatch):
    calls = []

    def run(cmd, timeout=15, input=None):
        assert isinstance(cmd, list)
        calls.append((cmd, input))
        return subprocess.CompletedProcess(cmd, 0, "copied text" if cmd == ["pbpaste"] else "", "")
    monkeypatch.setattr(mac, "run", run)
    t = tools()
    assert text(t("App", name="Notes")) == "Notes is in front."
    assert text(t("Clipboard", mode="set", text="hi")) == "Copied to the clipboard."
    assert text(t("Clipboard", mode="get")) == "copied text"
    assert text(t("AppleScript", script="return 1")) == "Done (no output)."
    assert calls == [(["open", "-a", "Notes"], None), (["pbcopy"], "hi"), (["pbpaste"], None),
                     (["osascript", "-e", "return 1"], None)]
    assert t("App", name="-n")["is_error"]                             # never an option


def test_wait_is_capped():
    assert text(tools()("Wait", duration=500)) == "Waited 30 s."


# ============================================================================ wiring

def test_the_mac_server_is_mac_only(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert agent._mac_server() is None                                 # Windows
    monkeypatch.setattr(sys, "platform", "darwin")
    s = agent._mac_server()
    assert s and s["name"] == "mac"
    monkeypatch.setenv("JARVIS_DESKTOP_CONTROL", "0")
    assert agent._mac_server() is None


def test_build_options_adds_mac_tools_on_a_mac(monkeypatch, tmp_path):
    from jarvis.config import Config
    from jarvis.store import Store
    monkeypatch.setattr(agent, "_windows_mcp_server", lambda cfg: None)
    cfg = Config(timezone="America/Chicago", data_dir=tmp_path)
    st = Store(tmp_path / "x.db", "America/Chicago")
    monkeypatch.setattr(sys, "platform", "win32")
    assert "mac" not in agent.build_options(cfg, st).mcp_servers
    monkeypatch.setattr(sys, "platform", "darwin")
    servers = agent.build_options(cfg, st).mcp_servers
    assert servers["mac"]["alwaysLoad"] is True and "windows" not in servers


def test_mac_persona_mentions_the_mac_tools():
    from jarvis.agent import adjust_persona
    t = adjust_persona((ROOT / "persona.md").read_text(encoding="utf-8"), "darwin")
    assert "the `mac` tools" in t and "look_at_screen first" in t and "AppleScript always needs a yes" in t
    assert "Clicking, typing" not in t and "PowerShell" not in t


def test_activity_line_reads_well():
    assert agent.activity_label("mcp__mac__App", {"name": "Notes"}).startswith("App")


def test_mac_control_source_has_no_shell_or_password_typing():
    src = (ROOT / "jarvis" / "platform" / "mac_control.py").read_text(encoding="utf-8")
    src += (ROOT / "jarvis" / "mac_tools.py").read_text(encoding="utf-8")
    for never in ("shell=True", "os.system", "Popen(", "keychain", "security find-"):
        assert never not in src, never
