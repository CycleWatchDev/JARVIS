"""Mac Stage 2 (docs/MACOS.md): screen help on a Mac, tested on Windows by pretending to be one.

Quartz, `screencapture` (through mac.run) and the main-thread calls are all faked: nothing here takes a
real picture or opens a window. The AppKit drawing itself needs a real Mac (the Stage 2 Mac test)."""
import asyncio
import subprocess
import sys
import types
from pathlib import Path

import pytest
from PIL import Image

# Import first as the real OS (see test_macos_stage1.py: some libraries pick POSIX modules on "darwin").
import claude_agent_sdk  # noqa: F401
import jarvis.app  # noqa: F401
import jarvis.screen as screen
import jarvis.systools  # noqa: F401
from jarvis.overlay import MAX_SECONDS, Overlay, to_screen
from jarvis.platform import mac
from jarvis.platform import mac_overlay as mo

ROOT = Path(__file__).resolve().parents[1]


def ns(**k):
    return types.SimpleNamespace(**k)


class FakeQuartz:
    def __init__(self, allowed=True, displays=(7,), bounds=(-1440, 0, 1440, 900), where=(-100, 50)):
        self.allowed, self.displays, self.bounds, self.where = allowed, displays, bounds, where
        self.requested = 0

    def CGPreflightScreenCaptureAccess(self):
        return self.allowed

    def CGRequestScreenCaptureAccess(self):
        self.requested += 1
        return False

    def CGEventCreate(self, source):
        return "event"

    def CGEventGetLocation(self, event):
        return self.where

    def CGGetDisplaysWithPoint(self, loc, n, a, b):
        if self.displays is None:
            raise TypeError("no such call")
        return (0, self.displays, len(self.displays))

    def CGMainDisplayID(self):
        return 1

    def CGDisplayBounds(self, display):
        x, y, w, h = self.bounds if display != 1 else (0, 0, 1512, 982)
        return ns(origin=ns(x=x, y=y), size=ns(width=w, height=h))


class ShotRun:
    """Fake `screencapture`: writes a picture where it was asked to, and remembers the command."""

    def __init__(self, code=0, size=(2880, 1800), write=True):
        self.calls, self.code, self.size, self.write = [], code, size, write

    def __call__(self, cmd, timeout=15):
        assert isinstance(cmd, list) and all(isinstance(a, str) for a in cmd)
        self.calls.append(cmd)
        if self.write and self.code == 0:
            Image.new("RGB", self.size, (10, 20, 30)).save(cmd[-1], "PNG")
        return subprocess.CompletedProcess(cmd, self.code, "", "could not create image" if self.code else "")


@pytest.fixture
def on_mac(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")


# ============================================================================ the screen under the mouse

def test_display_under_the_mouse_in_points():
    q = FakeQuartz()
    assert mac.monitor_under_cursor(q) == (-1440, 0, 0, 900)          # a second display on the left


def test_falls_back_to_the_main_display():
    assert mac.monitor_under_cursor(FakeQuartz(displays=None)) == (0, 0, 1512, 982)
    assert mac.monitor_under_cursor(FakeQuartz(displays=())) == (0, 0, 1512, 982)


def test_no_pyobjc_means_no_display(monkeypatch):
    monkeypatch.setattr(mac, "_quartz", lambda: None)
    assert mac.monitor_under_cursor() is None and mac.screen_access() is None


def test_grab_takes_that_display_and_keeps_nothing(monkeypatch):
    run = ShotRun()
    monkeypatch.setattr(mac, "run", run)
    img = mac.grab_screen((-1440, 0, 0, 900), quartz=FakeQuartz())
    assert img.size == (2880, 1800)
    (cmd,) = run.calls
    assert cmd[:4] == ["screencapture", "-x", "-t", "png"]            # -x: no shutter sound
    assert cmd[4:6] == ["-R", "-1440,0,1440,900"]
    assert not Path(cmd[-1]).exists() and not Path(cmd[-1]).parent.exists()   # the temp folder is gone


def test_grab_without_a_display_takes_the_main_one(monkeypatch):
    run = ShotRun()
    monkeypatch.setattr(mac, "run", run)
    mac.grab_screen(None, quartz=FakeQuartz())
    assert "-m" in run.calls[0] and "-R" not in run.calls[0]


def test_no_screen_permission_asks_once_and_takes_nothing(monkeypatch):
    run = ShotRun()
    monkeypatch.setattr(mac, "run", run)
    q = FakeQuartz(allowed=False)
    with pytest.raises(PermissionError, match="Screen & System Audio Recording"):
        mac.grab_screen((0, 0, 100, 100), quartz=q)
    assert q.requested == 1 and run.calls == []


def test_a_failed_capture_is_an_error(monkeypatch):
    monkeypatch.setattr(mac, "run", ShotRun(code=1))
    with pytest.raises(OSError):
        mac.grab_screen((0, 0, 100, 100), quartz=FakeQuartz())
    monkeypatch.setattr(mac, "run", ShotRun(write=False))     # ran, but wrote nothing: not allowed
    with pytest.raises(PermissionError):
        mac.grab_screen((0, 0, 100, 100), quartz=FakeQuartz())


def test_capture_on_a_mac_remembers_the_display_in_points(on_mac, monkeypatch):
    monkeypatch.setattr(mac, "monitor_under_cursor", lambda: (0, 0, 1512, 982))
    monkeypatch.setattr(mac, "grab_screen", lambda bbox: Image.new("RGB", (3024, 1964)))
    data, w, h = screen.capture()
    assert (w, h) == (1568, 1018) and data
    assert screen.last["bbox"] == (0, 0, 1512, 982) and screen.last["size"] == (1568, 1018)
    # a spot in the picture comes back as points on that display (Retina pixels don't matter)
    m = to_screen({"x": 784, "y": 509, "label": "here"}, screen.last["size"], screen.last["bbox"])
    assert (m["x"], m["y"]) == (756, 491)


def test_windows_capture_is_unchanged(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    seen = []
    screen.capture(grab=lambda bbox: seen.append(bbox) or Image.new("RGB", (100, 50)), monitor=lambda: (0, 0, 100, 50))
    assert seen == [(0, 0, 100, 50)]


def _tools(tmp_path, overlay):
    from jarvis.store import Store
    from jarvis.systools import build_system_tools
    st = Store(tmp_path / "x.db", "America/Chicago")
    tools = {t.name: t for t in build_system_tools(st, opener=lambda u: None, overlay=overlay)}
    return lambda n, **a: asyncio.run(tools[n].handler(a))["content"]


def test_look_at_screen_explains_missing_permission(on_mac, tmp_path, monkeypatch):
    monkeypatch.setattr(mac, "monitor_under_cursor", lambda: (0, 0, 100, 100))

    def refuse(bbox):
        raise PermissionError(mac.SCREEN_PERMISSION)
    monkeypatch.setattr(mac, "grab_screen", refuse)
    out = _tools(tmp_path, Overlay())("look_at_screen")
    assert "Couldn't see the screen" in out[0]["text"] and "Screen & System Audio Recording" in out[0]["text"]


# ============================================================================ the marks: geometry

SCREEN = (0, 0, 1512, 982)


def test_a_ring_window_is_small_and_centred():
    lay = mo.mark_layout({"x": 700, "y": 400, "w": 0, "h": 0}, SCREEN)
    l, t, r, b = lay["frame"]
    assert lay["kind"] == "ring" and lay["label"] is None
    assert (r - l) < 100 and (b - t) < 100                      # never full-screen
    x0, y0, x1, y1 = lay["shape"]
    assert (l + (x0 + x1) / 2, t + (y0 + y1) / 2) == (700, 400)


def test_the_label_sits_right_or_flips_left_at_the_edge():
    right = mo.mark_layout({"x": 400, "y": 300}, SCREEN, (120, 16))
    lx0, _, lx1, _ = right["label"]
    sx0, _, sx1, _ = right["shape"]
    assert lx0 > sx1 and lx1 - lx0 == 120 + 2 * mo.LABEL_PAD_X
    edge = mo.mark_layout({"x": 1490, "y": 300}, SCREEN, (120, 16))
    assert edge["label"][2] < edge["shape"][0]                  # left of the ring
    assert edge["frame"][2] <= SCREEN[2]


def test_a_box_around_a_region():
    lay = mo.mark_layout({"x": 500, "y": 300, "w": 300, "h": 40}, SCREEN, (60, 16))
    x0, y0, x1, y1 = lay["shape"]
    assert lay["kind"] == "box" and (x1 - x0, y1 - y0) == (300, 40)
    l, t, r, b = lay["frame"]
    assert r - l < 300 + 60 + 100 and b - t < 100


def test_windows_stay_on_their_display():
    other = (-1440, 0, 0, 900)                                  # a display left of the main one
    lay = mo.mark_layout({"x": 2, "y": 2}, other, (80, 16))
    l, t, r, b = lay["frame"]
    assert -1440 <= l < r <= 0 and 0 <= t < b <= 900


def test_six_marks_never_add_up_to_a_full_screen_window():
    for x, y in ((10, 10), (1500, 970), (756, 491), (0, 982), (1512, 0), (300, 700)):
        l, t, r, b = mo.mark_layout({"x": x, "y": y, "label": "a long label here"}, SCREEN, (220, 16))["frame"]
        assert (r - l) * (b - t) < 0.05 * 1512 * 982


def test_cocoa_counts_up_from_the_bottom():
    assert mo.cocoa_rect((100, 50, 160, 90), 982) == (100, 892, 60, 40)
    assert mo.cocoa_rect((-1440, 0, -1400, 40), 982) == (-1440, 942, 40, 40)


# ============================================================================ the marks: windows on the main thread

class Main:
    """Fake PyObjC callAfter / callLater: records instead of running on a Cocoa loop."""

    def __init__(self):
        self.now, self.later = [], []

    def on_main(self, fn, *args):
        self.now.append((fn, args))

    def call_later(self, seconds, fn, *args):
        self.later.append((seconds, fn, args))


def _overlay(running=True, ready=True):
    m = Main()
    o = mo.MacOverlay(on_main=m.on_main, later=m.call_later, ready=lambda: ready)
    o.app_running = running
    return o, m


def test_nothing_is_drawn_before_the_app_runs():
    for running, ready in ((False, True), (True, False)):
        o, m = _overlay(running, ready)
        assert o.available() is False
        o.show(SCREEN, [{"x": 1, "y": 1}], 5)
        assert m.now == [] and o.clear() is False


def test_show_goes_to_the_main_thread_once():
    o, m = _overlay()
    o.show(SCREEN, [{"x": i, "y": i, "label": str(i)} for i in range(9)], 5)
    ((fn, (bbox, marks, seconds, token)),) = m.now
    assert fn == o._show_main and bbox == SCREEN and len(marks) == 6 and seconds == 5.0


def test_clear_closes_the_windows_on_the_main_thread():
    o, m = _overlay()
    o.show(SCREEN, [{"x": 1, "y": 1}], 5)
    closed = []
    o._windows = [ns(orderOut_=lambda _: closed.append("out"), close=lambda: closed.append("close"))]
    assert o.clear() is True
    fn, args = m.now[-1]
    fn(*args)
    assert closed == ["out", "close"] and o._windows == []


def test_a_cleared_show_is_never_drawn():
    o, m = _overlay()
    o.show(SCREEN, [{"x": 1, "y": 1}], 5)
    fn, args = m.now[0]
    o.clear()                                  # e.g. look_at_screen, before the main thread got to it
    fn(*args)                                  # returns before touching AppKit
    assert o._windows == [] and m.later == []


def test_only_the_latest_timer_closes_the_marks():
    o, m = _overlay()
    closed = []
    o._windows = [ns(orderOut_=lambda _: None, close=lambda: closed.append(1))]
    o._token = 3
    o._expire(2)                               # an older show's timer
    assert closed == []
    o._expire(3)
    assert closed == [1] and o._windows == []


def test_overlay_uses_the_mac_marks_on_a_mac(on_mac, monkeypatch):
    o = Overlay()
    mac_o, m = _overlay()
    monkeypatch.setattr(o, "_mac", mac_o)
    assert o.available() is True
    o.show((0, 0, 100, 100), [{"x": 5, "y": 5, "w": 0, "h": 0, "label": "x"}] * 8, 999)
    ((fn, (bbox, marks, seconds, token)),) = m.now
    assert seconds == MAX_SECONDS and len(marks) == 6 and o._thread is None      # no Tk thread
    o.hand([(1, 1)] * 21, [])                  # Stage 6: the outline is the Mac overlay's too
    assert o._thread is None and len(m.now) == 2 and m.now[1][0] == mac_o._hand_main
    assert o.clear() is True


def test_point_on_screen_draws_on_a_mac(on_mac, tmp_path, monkeypatch):
    o = Overlay()
    mac_o, m = _overlay()
    monkeypatch.setattr(o, "_mac", mac_o)
    monkeypatch.setattr(screen, "last", {"bbox": (0, 0, 1512, 982), "size": (1568, 1018)})
    out = _tools(tmp_path, o)("point_on_screen", marks=[{"x": 784, "y": 509, "label": "Submit"}])
    assert out[0]["text"].startswith("Showing 1 mark")
    (fn, (bbox, marks, seconds, token)), = m.now
    assert bbox == (0, 0, 1512, 982) and marks[0]["label"] == "Submit" and (marks[0]["x"], marks[0]["y"]) == (756, 491)


def test_the_app_switches_the_mac_marks_on_and_off(on_mac, tmp_path, monkeypatch):
    from test_app import FakeWindow
    from jarvis.overlay import OVERLAY
    fake = types.ModuleType("webview")
    fake.create_window = lambda *a, **k: FakeWindow(*a, **k)
    monkeypatch.setitem(sys.modules, "webview", fake)
    mac_o, m = _overlay(running=False)
    monkeypatch.setattr(OVERLAY, "_mac", mac_o)
    from jarvis.app import AppUI
    u = AppUI(on_submit=lambda t: None, boot=False, music=False, data_dir=tmp_path)
    try:
        u._started()
        assert mac_o.app_running is True
    finally:
        u.close()
    assert mac_o.app_running is False


def test_mac_marks_never_take_focus_or_clicks():
    src = (ROOT / "jarvis" / "platform" / "mac_overlay.py").read_text(encoding="utf-8")
    import re
    src = re.sub(r'"""[\s\S]*?"""', "", src)                     # docstrings
    code = "\n".join(line.split("#")[0] for line in src.splitlines())
    for must in ("setIgnoresMouseEvents_(True)", "orderFrontRegardless()", "setSharingType_",
                 "callAfter", "callLater", "NSWindowStyleMaskBorderless"):
        assert must in code, must
    for never in ("makeKeyAndOrderFront", "makeKeyWindow", "activateIgnoringOtherApps", "becomeKeyWindow",
                  "tkinter", "webview", "threading.Thread", "visibleFrame", "toggleFullScreen"):
        assert never not in code, never


# ============================================================================ persona, requirements

def test_mac_persona_mentions_screen_help():
    from jarvis.agent import adjust_persona
    text = adjust_persona((ROOT / "persona.md").read_text(encoding="utf-8"), "darwin")
    assert "look_at_screen" in text and "point_on_screen" in text and "PowerShell" not in text


def test_pyobjc_installs_on_the_mac_only():
    from packaging.requirements import Requirement
    found = {}
    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        line = line.split(" #")[0].strip()
        if line.startswith("pyobjc"):
            r = Requirement(line)
            found[r.name] = r.marker
    assert set(found) == {"pyobjc-framework-Cocoa", "pyobjc-framework-Quartz"}
    for marker in found.values():
        assert marker.evaluate({"sys_platform": "darwin"}) and not marker.evaluate({"sys_platform": "win32"})
