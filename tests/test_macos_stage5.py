"""Mac Stage 5 (docs/MACOS.md): camera, presence and auto-lock, gestures, the talk hotkey, media keys
and what's playing, tested on Windows by pretending to be a Mac.

Quartz, AppKit and osascript are faked: no camera opens, no key or click is posted for real."""
import json
import subprocess
import sys
import types
from pathlib import Path

import pytest

# Import first as the real OS (see test_macos_stage1.py: some libraries pick POSIX modules on "darwin").
import claude_agent_sdk  # noqa: F401
import jarvis.app  # noqa: F401
import jarvis.systools  # noqa: F401
from jarvis import camera, hudmode
from jarvis.platform import mac
from jarvis.platform import mac_gestures as mg
from jarvis.platform import mac_hotkey as hk
from jarvis.platform import mac_media as mm

ROOT = Path(__file__).resolve().parents[1]


def ns(**k):
    return types.SimpleNamespace(**k)


@pytest.fixture
def on_mac(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")


# ============================================================================ the lock screen

class Session:
    def __init__(self, info):
        self.info = info

    def CGSessionCopyCurrentDictionary(self):
        if isinstance(self.info, Exception):
            raise self.info
        return self.info


@pytest.mark.parametrize("info, locked", [
    ({"CGSSessionScreenIsLocked": True, "kCGSSessionOnConsoleKey": True}, True),
    ({"kCGSSessionOnConsoleKey": True}, False),
    ({"CGSSessionScreenIsLocked": False, "kCGSSessionOnConsoleKey": False}, True),     # someone else's turn
    (None, True), ({}, True), (RuntimeError("no session"), True),
])
def test_screen_locked(info, locked):
    assert mac.screen_locked(Session(info)) is locked


def test_no_pyobjc_counts_as_locked(monkeypatch):
    monkeypatch.setattr(mac, "_quartz", lambda: None)
    assert mac.screen_locked() is True


def test_auto_lock_on_a_mac_still_only_turns_the_display_off(on_mac, monkeypatch):
    calls = []
    monkeypatch.setattr(mac, "run", lambda cmd, timeout=15: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0))
    from jarvis import platform                    # what presence.lock_workstation() calls (conftest fakes that)
    assert platform.lock_screen() is True and calls == [["pmset", "displaysleepnow"]]


# ============================================================================ the camera

def test_camera_opens_on_a_mac(on_mac, tmp_path):
    from jarvis.prefs import Prefs
    prefs = Prefs(tmp_path)
    prefs.values.update(camera=True)
    assert camera.supported() and camera.wanted(prefs)
    cam = camera.Camera(prefs, opener=lambda i: None)
    assert cam.status()["error"] != camera.NOT_ON_MAC
    prefs.values.update(camera=False, gestures=False)
    assert not camera.wanted(prefs)                   # still off unless switched on


def test_camera_settings_switch_on_a_mac(on_mac, tmp_path):
    from jarvis.app import Api
    from jarvis.prefs import Prefs
    ui = ns(prefs=Prefs(tmp_path), speaker=None, cfg=None, data_dir=tmp_path, _lists={})
    ui.prefs.watch(lambda k, v: None)
    r = Api(ui).set_pref("camera", True)
    assert r["camera"] is True and "error" not in r


# ============================================================================ gestures

class Q:
    """Fake Quartz for MacInput / MacActions: records posted events."""

    def __init__(self, allowed=True, windows=()):
        self.allowed, self.windows = allowed, list(windows)
        self.posted, self.where, self.requested = [], (100.0, 200.0), 0

    def CGPreflightPostEventAccess(self):
        return self.allowed

    def CGRequestPostEventAccess(self):
        self.requested += 1

    def CGEventCreateMouseEvent(self, src, kind, point, button):
        return {"mouse": kind, "at": point}

    def CGEventSetIntegerValueField(self, ev, field, value):
        ev["clicks"] = value

    def CGEventCreateScrollWheelEvent(self, src, unit, count, dy, dx):
        return {"scroll": (dy, dx), "unit": unit}

    def CGEventPost(self, tap, ev):
        self.posted.append(ev)

    def CGEventCreate(self, src):
        return None

    def CGEventGetLocation(self, ev):
        return self.where

    def CGWindowListCopyWindowInfo(self, opts, wid):
        return self.windows

    def CGMainDisplayID(self):
        return 1

    def CGDisplayBounds(self, d):
        return ns(origin=ns(x=0, y=0), size=ns(width=1512, height=982))


def actions(q, **k):
    from jarvis.platform.mac_control import MacInput
    a = mg.MacActions(control=MacInput(q, sleep=lambda s: None), **k)
    t = [0.0]
    a.clock = lambda: t[0]
    a.tick = lambda s: t.__setitem__(0, t[0] + s)
    return a


WIN = {"kCGWindowOwnerName": "Safari", "kCGWindowName": "x", "kCGWindowNumber": 42, "kCGWindowLayer": 0,
       "kCGWindowBounds": {"X": 0, "Y": 0, "Width": 1512, "Height": 982}}


def test_pinch_drag_moves_with_the_button_held():
    q = Q()
    a = actions(q)
    assert a.screen_rect() == (0, 0, 1512, 982)
    a.move_cursor(10, 10)
    a.mouse_down()
    a.mouse_down()                                         # never pressed twice
    a.move_cursor(50, 60)
    a.mouse_up()
    a.mouse_up()
    assert [(e["mouse"], e["at"]) for e in q.posted] == [
        (5, (10.0, 10.0)), (1, (10.0, 10.0)), (6, (50.0, 60.0)), (2, (50.0, 60.0))]


def test_scroll_is_up_for_positive_and_stays_in_its_window():
    other = dict(WIN, kCGWindowNumber=7)
    q = Q(windows=[WIN])
    a = actions(q)
    a.scroll(2)
    assert q.posted[-1] == {"scroll": (2 * mg.NOTCH_PX, 0), "unit": 0}   # + is up, in pixels: it glides
    q.windows = [other]                                      # the pointer is now over another window
    a.tick(0.1)
    n = len(q.posted)
    a.scroll(-1)
    assert len(q.posted) == n                                # same run: stopped
    a.tick(1.0)
    a.scroll(-1)
    assert q.posted[-1] == {"scroll": (-mg.NOTCH_PX, 0), "unit": 0}       # a new run starts in the new window
    a.tick(1.0)
    a.scroll(0.25)
    assert q.posted[-1] == {"scroll": (mg.NOTCH_PX // 4, 0), "unit": 0}   # a quarter notch is a quarter
    n = len(q.posted)
    a.scroll(0.001)
    assert len(q.posted) == n                                          # under a pixel: nothing


def test_no_window_under_the_pointer_no_scroll():
    q = Q(windows=[])
    a = actions(q)
    a.scroll(3)
    assert q.posted == []


def test_without_accessibility_gestures_do_nothing_quietly(caplog):
    import logging
    q = Q(allowed=False)
    a = actions(q)
    with caplog.at_level(logging.WARNING, logger="jarvis.platform.mac_gestures"):
        for _ in range(100):
            a.move_cursor(1, 1)
            a.mouse_down()
            a.scroll(1)
    assert q.posted == [] and a._down is False
    assert sum("Accessibility" in r.getMessage() for r in caplog.records) == 1 and q.requested == 1
    q.allowed = True
    a.tick(10)
    a.move_cursor(5, 5)
    assert q.posted                                          # works once switched on


def test_pause_wake_and_hush_callbacks():
    seen = []
    a = actions(Q(), wake=lambda: seen.append("wake"), stop_speaking=lambda: seen.append("hush"),
                media=lambda: seen.append("pause"))
    a.wake(); a.stop_speaking(); a.pause_media()
    assert seen == ["wake", "hush", "pause"]


def test_mac_actions_have_every_gesture_action():
    from jarvis.gestures import ACTION_NAMES
    a = actions(Q())
    for name in ACTION_NAMES:
        assert callable(getattr(a, name)), name
    for never in ("confirm", "approve", "answer", "yes"):
        assert not hasattr(a, never)


def test_the_controller_never_clicks_on_jarvis(on_mac, tmp_path, monkeypatch):
    from test_app import FakeWindow
    fake = types.ModuleType("webview")
    fake.create_window = lambda *a, **k: FakeWindow(*a, **k)
    monkeypatch.setitem(sys.modules, "webview", fake)
    from jarvis.app import AppUI
    u = AppUI(on_submit=lambda t: None, boot=False, music=False, data_dir=tmp_path)
    u.main.native = ns(windowNumber=lambda: 77)
    u.hidden = False

    class QW:
        kCGWindowListOptionIncludingWindow = 8

        def __init__(self, found):
            self.found, self.asked = found, []

        def CGWindowListCopyWindowInfo(self, opt, num):
            self.asked.append((opt, num))
            return [{"kCGWindowBounds": {"X": 100, "Y": 50, "Width": 900, "Height": 600}}] if self.found else []
    q = QW(True)
    assert u._own_rects_mac(q) == [(100, 50, 1000, 650)] and q.asked == [(8, 77)]
    with pytest.raises(RuntimeError):
        u._own_rects_mac(QW(False))                          # can't find it: refuse (fail closed)
    u._handles.clear()
    u.main.native = None
    with pytest.raises(RuntimeError):
        u._own_rects_mac(q)


# ============================================================================ the hotkey

@pytest.mark.parametrize("code, flags, yes", [
    (38, hk.CMD | hk.ALT, True), (38, hk.CMD | hk.ALT | 0x100, True),           # + a device bit
    (38, hk.CMD, False), (38, hk.CMD | hk.ALT | hk.SHIFT, False), (38, hk.CMD | hk.ALT | hk.CTRL, False),
    (40, hk.CMD | hk.ALT, False),
])
def test_only_cmd_option_j(code, flags, yes):
    assert hk.is_combo(code, flags) is yes


class TapQ:
    kCGSessionEventTap, kCGHeadInsertEventTap, kCGEventTapOptionDefault, kCFRunLoopCommonModes = 1, 0, 0, "m"

    def __init__(self, tap="tap"):
        self.tap, self.enabled, self.events = tap, [], {}

    def CGEventTapCreate(self, where, place, opt, mask, cb, ref):
        self.cb, self.mask = cb, mask
        return self.tap

    def CFMachPortCreateRunLoopSource(self, a, tap, b):
        return "src"

    def CFRunLoopGetCurrent(self):
        return "loop"

    def CFRunLoopAddSource(self, loop, src, mode):
        pass

    def CGEventTapEnable(self, tap, on):
        self.enabled.append(on)

    def CFRunLoopRun(self):
        pass

    def CFRunLoopStop(self, loop):
        pass

    def CGEventGetIntegerValueField(self, ev, field):
        return ev["repeat"] if field == hk.AUTOREPEAT_FIELD else ev["code"]

    def CGEventGetFlags(self, ev):
        return ev["flags"]


def test_hotkey_wakes_once_and_swallows_only_its_combo():
    import threading
    woke = threading.Event()
    q = TapQ()
    h = hk.MacHotkey(woke.set, quartz=q)
    assert h.start() is True and q.mask == 1 << hk.KEY_DOWN
    other = {"code": 0, "flags": hk.CMD, "repeat": 0}
    assert h._callback(None, hk.KEY_DOWN, other, None) is other          # passed through untouched
    combo = {"code": 38, "flags": hk.CMD | hk.ALT, "repeat": 0}
    assert h._callback(None, hk.KEY_DOWN, combo, None) is None           # swallowed
    assert woke.wait(2)
    woke.clear()
    held = dict(combo, repeat=1)
    assert h._callback(None, hk.KEY_DOWN, held, None) is None and not woke.wait(0.2)   # key repeat: no wake
    h._callback(None, hk.TAP_DISABLED[0], other, None)
    assert q.enabled[-1] is True                                          # re-enabled after a timeout
    h.stop()
    assert q.enabled[-1] is False


def test_hotkey_without_permission_explains():
    h = hk.MacHotkey(lambda: None, quartz=TapQ(tap=None))
    assert h.start() is False and "Accessibility" in h.error


def test_hotkey_never_records_keys():
    src = (ROOT / "jarvis" / "platform" / "mac_hotkey.py").read_text(encoding="utf-8")
    for never in ("log.info(code", "append(code", "KeyboardGetUnicodeString", "open(", "write("):
        assert never not in src, never


def test_ears_start_the_mac_hotkey(on_mac, monkeypatch):
    from jarvis import voice
    started = []

    class FakeHotkey:
        def __init__(self, on_press):
            started.append(on_press)

        def start(self):
            return True
    monkeypatch.setattr(hk, "MacHotkey", FakeHotkey)
    h = voice._mac_hotkey(lambda: "wake")
    assert isinstance(h, FakeHotkey) and started[0]() == "wake"


def test_about_shows_the_mac_hotkey(on_mac, tmp_path, monkeypatch):
    from jarvis.app import Api
    from jarvis.prefs import Prefs
    monkeypatch.setattr(mac, "agent_file", lambda: tmp_path / "none.plist")
    info = Api(ns(prefs=Prefs(tmp_path), speaker=None, cfg=None, data_dir=tmp_path, _lists={})).about()
    assert info["wake"] == "Hey Jarvis, or Cmd+Option+J"


# ============================================================================ media

class FakeEvent:
    def __init__(self, data1):
        self.data1 = data1

    def CGEvent(self):
        return {"media": self.data1}


class FakeAppKit:
    class NSEvent:
        @staticmethod
        def otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
                t, loc, flags, ts, wn, ctx, subtype, data1, data2):
            assert t == 14 and subtype == 8
            return FakeEvent(data1)


def test_media_keys_down_and_up():
    from jarvis.platform.mac_control import MacInput
    q = Q()
    assert mm.press("play_pause", 1, appkit=FakeAppKit, control=MacInput(q)) is True
    assert q.posted == [{"media": (16 << 16) | (0xA << 8)}, {"media": (16 << 16) | (0xB << 8)}]
    q.posted.clear()
    mm.press("volume_up", 3, appkit=FakeAppKit, control=MacInput(q))
    assert len(q.posted) == 6 and all(e["media"] >> 16 == 0 for e in q.posted)
    assert mm.press("launch_rockets", appkit=FakeAppKit, control=MacInput(q)) is False


def test_media_keys_need_accessibility():
    from jarvis.platform.mac_control import MacInput
    q = Q(allowed=False)
    with pytest.raises(PermissionError):
        mm.press("next", appkit=FakeAppKit, control=MacInput(q))
    assert q.posted == []


def test_media_tool_on_a_mac(on_mac, tmp_path, monkeypatch):
    import asyncio
    from jarvis.store import Store
    from jarvis.systools import build_system_tools
    pressed = []
    monkeypatch.setattr(mm, "press", lambda action, times=1: pressed.append((action, times)) or True)
    tools = {t.name: t for t in build_system_tools(Store(tmp_path / "x.db", "America/Chicago"))}
    out = asyncio.run(tools["media"].handler({"action": "next", "times": 2}))
    assert out["content"][0]["text"] == "Done." and pressed == [("next", 2)]

    def refuse(action, times=1):
        raise PermissionError("needs Accessibility")
    monkeypatch.setattr(mm, "press", refuse)
    out = asyncio.run(tools["media"].handler({"action": "next"}))
    assert "Accessibility" in out["content"][0]["text"]


def test_whats_playing():
    out = "Music\tpaused\tOld Song\tSomeone\nSpotify\tplaying\tNew Song\tBand\n"
    line = mm.now_playing_json(runner=lambda cmd, timeout=10: subprocess.CompletedProcess(cmd, 0, out, ""))
    assert hudmode.parse_media(line) == {"playing": True, "paused": False, "title": "New Song",
                                         "artist": "Band", "app": "Spotify"}
    paused = "Music\tpaused\tOld Song\tSomeone\n"
    d = hudmode.parse_media(mm.now_playing_json(runner=lambda c, timeout=10: subprocess.CompletedProcess(c, 0, paused, "")))
    assert d["paused"] and d["app"] == "Music"
    for bad in (subprocess.CompletedProcess([], 1, "", "no"), subprocess.CompletedProcess([], 0, "", "")):
        assert mm.now_playing_json(runner=lambda c, timeout=10, r=bad: r) == ""
    assert mm.parse_now_playing("Evil\tplaying\tx\ty\n") == {"playing": False}     # only Music and Spotify


def test_whats_playing_never_opens_an_app():
    s = mm.NOW_PLAYING_SCRIPT
    assert "is running" in s and s.index("is running") < s.index("run script")
    assert "activate" not in s and "launch" not in s


def test_hud_uses_the_mac_now_playing(on_mac, monkeypatch):
    monkeypatch.setattr(mm, "now_playing_json", lambda: json.dumps({"app": "Music", "status": "Playing",
                                                                    "title": "T", "artist": "A"}))
    assert hudmode.parse_media(hudmode.NowPlaying._powershell())["playing"] is True


# ============================================================================ persona

def test_mac_persona_has_media():
    from jarvis.agent import adjust_persona
    t = adjust_persona((ROOT / "persona.md").read_text(encoding="utf-8"), "darwin")
    assert "`media` tool" in t and "aren't on the Mac yet" not in t
