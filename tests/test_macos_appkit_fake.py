"""The Mac's drawing code (pointing marks and the hand outline) run through a STRICT fake AppKit: it
knows only real AppKit names, so a misspelled selector, a wrong frame, or a window that could take
clicks or focus fails here instead of on the Mac. Every call is recorded and checked."""
import sys
import types

import pytest

import claude_agent_sdk  # noqa: F401
import jarvis.app  # noqa: F401
from jarvis.platform import mac_overlay as mo

MAIN_W, MAIN_H = 1512.0, 982.0

# Real AppKit names this code may use, per kind of object (from Apple's AppKit headers).
WINDOW_METHODS = {"initWithContentRect_styleMask_backing_defer_", "setReleasedWhenClosed_", "setOpaque_",
                  "setBackgroundColor_", "setHasShadow_", "setIgnoresMouseEvents_", "setLevel_",
                  "setCollectionBehavior_", "setSharingType_", "setContentView_", "orderFrontRegardless",
                  "setFrame_display_", "orderOut_", "close"}
VIEW_METHODS = {"initWithFrame_", "setFrame_", "setNeedsDisplay_"}
PATH_METHODS = {"moveToPoint_", "lineToPoint_", "setLineWidth_", "stroke", "fill"}


class Strict:
    """An object that allows only the listed methods and records each call."""

    def __init__(self, kind, allowed, log):
        object.__setattr__(self, "_kind", kind)
        object.__setattr__(self, "_allowed", allowed)
        object.__setattr__(self, "_log", log)

    def __getattr__(self, name):
        if name not in self._allowed:
            raise AttributeError(f"{self._kind} has no '{name}' in AppKit")

        def call(*args):
            self._log.append((self._kind, name, args))
            if name in ("initWithContentRect_styleMask_backing_defer_", "initWithFrame_"):
                return self
            return None
        return call


class Rect(tuple):
    @property
    def size(self):
        return types.SimpleNamespace(width=self[2], height=self[3])


def fake_appkit(log):
    ak = types.ModuleType("AppKit")
    ak.NSMakeRect = lambda x, y, w, h: Rect((x, y, w, h))
    ak.NSMakePoint = lambda x, y: (x, y)
    ak.NSScreen = types.SimpleNamespace(screens=lambda: [types.SimpleNamespace(
        frame=lambda: Rect((0, 0, MAIN_W, MAIN_H)))])

    class NSWindow:
        @staticmethod
        def alloc():
            return Strict("NSWindow", WINDOW_METHODS, log)

    class NSView:                                     # subclassed by the code, like a real NSView
        @classmethod
        def alloc(cls):
            v = cls.__new__(cls)
            v.frame_set = []
            return v

        def initWithFrame_(self, r):
            log.append(("NSView", "initWithFrame_", (r,)))
            return self

        def setFrame_(self, r):
            log.append(("NSView", "setFrame_", (r,)))

        def setNeedsDisplay_(self, flag):
            log.append(("NSView", "setNeedsDisplay_", (flag,)))

        def __getattr__(self, name):
            raise AttributeError(f"NSView has no '{name}' in AppKit")

    class Color:
        def setStroke(self):
            log.append(("NSColor", "setStroke", ()))

        def setFill(self):
            log.append(("NSColor", "setFill", ()))

    ak.NSWindow, ak.NSView = NSWindow, NSView
    ak.NSColor = types.SimpleNamespace(clearColor=lambda: Color(),
                                       colorWithSRGBRed_green_blue_alpha_=lambda r, g, b, a: Color())
    path = lambda *a: Strict("NSBezierPath", PATH_METHODS, log)       # noqa: E731
    ak.NSBezierPath = types.SimpleNamespace(bezierPath=path, bezierPathWithOvalInRect_=path,
                                            bezierPathWithRect_=path,
                                            bezierPathWithRoundedRect_xRadius_yRadius_=path)
    ak.NSFont = types.SimpleNamespace(boldSystemFontOfSize_=lambda s: ("font", s))
    ak.NSFontAttributeName, ak.NSForegroundColorAttributeName = "NSFont", "NSColor"

    class AStr:
        def size(self):
            return types.SimpleNamespace(width=60.0, height=16.0)

        def drawAtPoint_(self, p):
            log.append(("NSAttributedString", "drawAtPoint_", (p,)))
    ak.NSAttributedString = types.SimpleNamespace(
        alloc=lambda: types.SimpleNamespace(initWithString_attributes_=lambda s, a: AStr()))
    for name, value in (("NSWindowStyleMaskBorderless", 0), ("NSBackingStoreBuffered", 2),
                        ("NSStatusWindowLevel", 25), ("NSWindowSharingNone", 0),
                        ("NSWindowCollectionBehaviorCanJoinAllSpaces", 1),
                        ("NSWindowCollectionBehaviorStationary", 16),
                        ("NSWindowCollectionBehaviorIgnoresCycle", 64),
                        ("NSWindowCollectionBehaviorFullScreenAuxiliary", 256)):
        setattr(ak, name, value)
    return ak


@pytest.fixture
def appkit(monkeypatch):
    log = []
    monkeypatch.setitem(sys.modules, "AppKit", fake_appkit(log))
    monkeypatch.setattr(mo, "_VIEW", None)          # the view classes are made from this AppKit
    monkeypatch.setattr(mo, "_HAND_VIEW", None)
    return log


def calls(log, kind, name):
    return [a for k, n, a in log if k == kind and n == name]


def overlay():
    queued = []
    o = mo.MacOverlay(on_main=lambda fn, *a: queued.append((fn, a)), later=lambda *a: None,
                      ready=lambda: True)
    o.app_running = True
    return o, queued


HAND = [(700 + 6 * i, 400 + 5 * i) for i in range(21)]
CONN = [(0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8)]


def test_hand_outline_window_is_small_click_through_and_never_focused(appkit):
    o, queued = overlay()
    o.hand(HAND, CONN)
    ((fn, args),) = queued
    fn(*args)
    win = o._hand_win
    assert calls(appkit, "NSWindow", "setIgnoresMouseEvents_") == [(True,)]
    assert calls(appkit, "NSWindow", "setSharingType_") == [(0,)]          # left out of screen pictures
    assert calls(appkit, "NSWindow", "setLevel_") == [(25,)]
    assert calls(appkit, "NSWindow", "setOpaque_") == [(False,)]
    assert len(calls(appkit, "NSWindow", "orderFrontRegardless")) == 1
    ((rect, display),) = calls(appkit, "NSWindow", "setFrame_display_")
    x, y, w, h = rect
    left, top = 700 - mo.HAND_PAD, 400 - mo.HAND_PAD
    assert (x, w) == (left, 6 * 20 + 2 * mo.HAND_PAD)
    assert y == MAIN_H - (top + h)                       # flipped to AppKit's bottom-left origin
    assert w * h < 0.05 * MAIN_W * MAIN_H                # tiny next to the screen
    pts, conn = o._hand_view.jarvis_hand
    assert pts[0] == (mo.HAND_PAD, mo.HAND_PAD) and conn == tuple(CONN)   # drawn inside its window
    assert win is o._hand_win


def test_hand_outline_draws_every_bone_and_joint(appkit):
    o, queued = overlay()
    o.hand(HAND, CONN)
    fn, args = queued[0]
    fn(*args)
    appkit.clear()
    o._hand_view.drawRect_(None)
    assert len(calls(appkit, "NSBezierPath", "lineToPoint_")) == len(CONN)
    assert len(calls(appkit, "NSBezierPath", "fill")) == len(HAND)
    assert calls(appkit, "NSBezierPath", "setLineWidth_") == [(2,)] * len(CONN)


def test_hand_outline_reuses_one_window_and_hides_it(appkit):
    o, queued = overlay()
    for shift in range(5):
        o.hand([(x + shift * 30, y) for x, y in HAND], CONN)
        fn, args = queued.pop()
        fn(*args)
    assert len(calls(appkit, "NSWindow", "initWithContentRect_styleMask_backing_defer_")) == 1
    assert len(calls(appkit, "NSWindow", "setFrame_display_")) == 5
    o.hand(None, ())
    fn, args = queued.pop()
    fn(*args)
    assert calls(appkit, "NSWindow", "orderOut_") == [(None,)]


def test_a_huge_or_broken_hand_is_hidden_not_drawn(appkit):
    o, queued = overlay()
    o.hand(HAND, CONN)
    fn, args = queued.pop()
    fn(*args)
    for bad in ([(0, 0), (MAIN_W, MAIN_H)], [(float("nan"), 3)] * 21):
        o.hand(bad, CONN)
        fn, args = queued.pop()
        fn(*args)
    assert len(calls(appkit, "NSWindow", "orderOut_")) == 2
    assert len(calls(appkit, "NSWindow", "setFrame_display_")) == 1


def test_pointing_marks_through_the_strict_appkit(appkit):
    o, queued = overlay()
    marks = [{"x": 100, "y": 80, "w": 0, "h": 0, "label": "Save"},
             {"x": 400, "y": 300, "w": 200, "h": 40, "label": "Search box"}]
    o.show((0, 0, MAIN_W, MAIN_H), marks, 4)
    fn, args = queued.pop()
    fn(*args)
    wins = calls(appkit, "NSWindow", "initWithContentRect_styleMask_backing_defer_")
    assert len(wins) == 2
    for (rect, style, backing, defer) in wins:
        x, y, w, h = rect
        assert style == 0 and w < 400 and h < 200 and 0 <= y <= MAIN_H
    assert calls(appkit, "NSWindow", "setIgnoresMouseEvents_") == [(True,)] * 2
    assert len(calls(appkit, "NSWindow", "orderFrontRegardless")) == 2
    appkit.clear()
    for v in o._windows:
        pass
    assert o.clear() is True
    fn, args = queued.pop()
    fn(*args)
    assert len(calls(appkit, "NSWindow", "close")) == 2 and o._windows == []


def test_nothing_ever_asks_for_focus():
    src = open(mo.__file__, encoding="utf-8").read()
    for never in ("makeKeyAndOrderFront", "makeKeyWindow", "makeMainWindow", "activateIgnoringOtherApps",
                  "becomeKeyWindow", "NSApp.activate", "setFrame_display_animate_"):
        assert never not in src, never
