"""Pointing on a Mac (Stage 2): the marks point_on_screen draws, as small native macOS windows.

The Windows version is a Tk window (overlay.py). On a Mac, Tk and AppKit windows only work on the
main thread, which runs the JARVIS app (pywebview's Cocoa loop), so these are plain AppKit windows
made there, through PyObjC's callAfter.

Like the Windows marks, and never more:
- one SMALL window per mark, just big enough for its ring (or box) and label: never full-screen
  (a full-screen see-through window once froze the laptop), at most six;
- click-through (ignoresMouseEvents), never focused (borderless windows can't become key; they're
  shown with orderFrontRegardless, which doesn't activate JARVIS), kept above other windows;
- drawn once (no animation loop), left out of screen captures (sharingType none), and closed by
  themselves after `seconds`, or at once by clear() (look_at_screen calls it before every picture).

Coordinates: marks arrive in points relative to the display's top-left corner (screen.py's bbox is in
Quartz's global points, top-left origin). AppKit windows use bottom-left origin: `cocoa_rect` flips.
`mark_layout` is pure Python, so the geometry is tested on any OS; the AppKit part needs a real Mac.
"""
from __future__ import annotations

import logging
import math
import time

log = logging.getLogger(__name__)

RING = 24            # ring radius around a point
GLOW = 6             # the faint outer ring / box
EDGE = 4             # room for line widths
LABEL_GAP = 14       # ring to label
LABEL_PAD_X, LABEL_PAD_Y = 10, 5
FONT_SIZE = 13
PAD = 4              # window margin
BOX_MIN = 8          # w and h above this: a box around a region instead of a ring

CYAN, GLOW_RGB, PANEL, AMBER, INK = (0x4f, 0xd1, 0xff), (0x0b, 0x4f, 0x66), (0x06, 0x13, 0x1c), \
    (0xff, 0xb8, 0x5c), (0xe8, 0xfa, 0xff)


def mark_layout(mark: dict, screen: tuple, label_size: tuple[float, float] = (0, 0)) -> dict:
    """Where one mark's window goes and what's drawn in it.

    mark: {'x', 'y', 'w', 'h'} in points from the display's top-left (overlay.to_screen's output).
    screen: (left, top, right, bottom) of that display in global points (top-left origin).
    label_size: the label text's (width, height), (0, 0) for none.
    Returns {'frame': (l, t, r, b) global points, 'kind': 'ring'|'box', 'shape': (x0, y0, x1, y1),
    'label': (x0, y0, x1, y1) | None}, with shape and label relative to the frame's top-left."""
    left, top, right, bottom = (float(v) for v in screen)
    cx, cy = left + float(mark.get("x", 0)), top + float(mark.get("y", 0))
    w, h = float(mark.get("w") or 0), float(mark.get("h") or 0)
    if w > BOX_MIN and h > BOX_MIN:
        kind = "box"
        shape = (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)
        reach = GLOW + EDGE
    else:
        kind = "ring"
        shape = (cx - RING, cy - RING, cx + RING, cy + RING)
        reach = GLOW + EDGE
    outer = (shape[0] - reach, shape[1] - reach, shape[2] + reach, shape[3] + reach)
    label = None
    lw, lh = label_size
    if lw > 0 and lh > 0:
        bw, bh = lw + 2 * LABEL_PAD_X, lh + 2 * LABEL_PAD_Y
        lx = outer[2] + LABEL_GAP
        if lx + bw > right:                               # no room on the right: put it on the left
            lx = outer[0] - LABEL_GAP - bw
        ly = outer[1] if kind == "box" else cy - bh / 2
        label = (lx, ly, lx + bw, ly + bh)
    rects = [outer] + ([label] if label else [])
    frame = (max(left, math.floor(min(r[0] for r in rects) - PAD)),
             max(top, math.floor(min(r[1] for r in rects) - PAD)),
             min(right, math.ceil(max(r[2] for r in rects) + PAD)),
             min(bottom, math.ceil(max(r[3] for r in rects) + PAD)))
    frame = tuple(int(v) for v in frame)
    if frame[2] - frame[0] < 1 or frame[3] - frame[1] < 1:
        frame = (int(cx) - 1, int(cy) - 1, int(cx) + 1, int(cy) + 1)

    def rel(r):
        return (r[0] - frame[0], r[1] - frame[1], r[2] - frame[0], r[3] - frame[1])
    return {"frame": frame, "kind": kind, "shape": rel(shape), "label": rel(label) if label else None}


def cocoa_rect(frame: tuple, main_height: float) -> tuple[float, float, float, float]:
    """A top-left-origin (l, t, r, b) in global points -> AppKit's (x, y, width, height), whose y
    counts up from the bottom of the main display."""
    left, top, right, bottom = frame
    return (left, main_height - bottom, right - left, bottom - top)


def _on_main(fn, *args) -> None:
    from PyObjCTools import AppHelper
    AppHelper.callAfter(fn, *args)


def _later(seconds: float, fn, *args) -> None:
    from PyObjCTools import AppHelper
    AppHelper.callLater(seconds, fn, *args)


def pyobjc_ready() -> bool:
    try:
        import AppKit  # noqa: F401
        from PyObjCTools import AppHelper  # noqa: F401
        return True
    except Exception:
        return False


class MacOverlay:
    """Same calls as overlay.Overlay: show(bbox, marks, seconds), clear() -> bool, available()."""

    def __init__(self, on_main=None, later=None, ready=None):
        self._on_main = on_main or _on_main
        self._later = later or _later
        self._ready = ready or pyobjc_ready
        self.app_running = False         # set by the app once its Cocoa loop is up (AppUI._started)
        self.shown_until = 0.0
        self._token = 0
        self._windows: list = []         # touched on the main thread only

    def available(self) -> bool:
        return bool(self.app_running) and self._ready()

    # --- any thread ---------------------------------------------------------------------------
    def show(self, bbox, marks: list[dict], seconds: float) -> None:
        if not self.available():
            return
        self._token += 1
        self.shown_until = time.time() + seconds
        self._on_main(self._show_main, tuple(bbox), [dict(m) for m in marks][:6], float(seconds), self._token)

    def clear(self) -> bool:
        was = time.time() < self.shown_until
        self.shown_until = 0.0
        self._token += 1
        if was and self.available():
            try:
                self._on_main(self._close_main)
            except Exception:
                pass
        return was

    # --- the main thread ----------------------------------------------------------------------
    def _close_main(self) -> None:
        wins, self._windows = self._windows, []
        for w in wins:
            try:
                w.orderOut_(None)
                w.close()
            except Exception:
                pass

    def _expire(self, token: int) -> None:
        if token == self._token:
            self._close_main()

    def _show_main(self, bbox, marks, seconds, token) -> None:
        self._close_main()
        if token != self._token:
            return                                     # cleared or replaced before it was drawn
        try:
            import AppKit
            screens = AppKit.NSScreen.screens()
            if not screens:
                return
            main_h = screens[0].frame().size.height
            many = len(marks) > 1
            for i, m in enumerate(marks, 1):
                text = ((f"{i}  " if many else "") + str(m.get("label") or "")).strip()
                astr = _label(AppKit, text) if text else None
                size = astr.size() if astr is not None else None
                lay = mark_layout(m, bbox, (size.width, size.height) if size is not None else (0, 0))
                self._windows.append(_window(AppKit, lay, astr, many, main_h))
            self._later(seconds, self._expire, token)
        except Exception as exc:
            log.warning("couldn't draw the pointing marks: %s", type(exc).__name__)
            self._close_main()


# ------------------------------------------------------------------------------- AppKit (a real Mac only)

def _rgb(AppKit, c, alpha: float = 1.0):
    return AppKit.NSColor.colorWithSRGBRed_green_blue_alpha_(c[0] / 255, c[1] / 255, c[2] / 255, alpha)


def _label(AppKit, text: str):
    attrs = {AppKit.NSFontAttributeName: AppKit.NSFont.boldSystemFontOfSize_(FONT_SIZE),
             AppKit.NSForegroundColorAttributeName: _rgb(AppKit, INK)}
    return AppKit.NSAttributedString.alloc().initWithString_attributes_(text, attrs)


_VIEW = None


def _view_class(AppKit):
    """One NSView subclass for the marks (an Objective-C class can only be defined once)."""
    global _VIEW
    if _VIEW is None:
        class JarvisPointView(AppKit.NSView):
            def isFlipped(self):                       # top-left origin, like the layout
                return True

            def drawRect_(self, rect):
                try:
                    _draw(AppKit, *self.jarvis_mark)
                except Exception:
                    pass
        _VIEW = JarvisPointView
    return _VIEW


def _draw(AppKit, lay: dict, astr, many: bool) -> None:
    P, R = AppKit.NSBezierPath, AppKit.NSMakeRect
    x0, y0, x1, y1 = lay["shape"]
    if lay["kind"] == "box":
        for k, col in ((GLOW + 2, GLOW_RGB), (2, CYAN)):
            p = P.bezierPathWithRect_(R(x0 - k, y0 - k, (x1 - x0) + 2 * k, (y1 - y0) + 2 * k))
            p.setLineWidth_(3)
            _rgb(AppKit, col).setStroke()
            p.stroke()
    else:
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        for r, col in ((RING + GLOW, GLOW_RGB), (RING, CYAN)):
            p = P.bezierPathWithOvalInRect_(R(cx - r, cy - r, 2 * r, 2 * r))
            p.setLineWidth_(3)
            _rgb(AppKit, col).setStroke()
            p.stroke()
        dot = P.bezierPathWithOvalInRect_(R(cx - 4, cy - 4, 8, 8))
        _rgb(AppKit, CYAN).setFill()
        dot.fill()
    if lay["label"] and astr is not None:
        lx0, ly0, lx1, ly1 = lay["label"]
        p = P.bezierPathWithRoundedRect_xRadius_yRadius_(R(lx0 + 1, ly0 + 1, lx1 - lx0 - 2, ly1 - ly0 - 2), 4, 4)
        _rgb(AppKit, PANEL, 0.92).setFill()
        p.fill()
        p.setLineWidth_(2)
        _rgb(AppKit, AMBER if many else CYAN).setStroke()
        p.stroke()
        astr.drawAtPoint_(AppKit.NSMakePoint(lx0 + LABEL_PAD_X, ly0 + LABEL_PAD_Y))


def _const(AppKit, name: str, default: int) -> int:
    return getattr(AppKit, name, default)


def _window(AppKit, lay: dict, astr, many: bool, main_h: float):
    x, y, w, h = cocoa_rect(lay["frame"], main_h)
    win = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        AppKit.NSMakeRect(x, y, w, h), _const(AppKit, "NSWindowStyleMaskBorderless", 0),
        _const(AppKit, "NSBackingStoreBuffered", 2), False)
    win.setReleasedWhenClosed_(False)
    win.setOpaque_(False)
    win.setBackgroundColor_(AppKit.NSColor.clearColor())
    win.setHasShadow_(False)
    win.setIgnoresMouseEvents_(True)                   # clicks go straight through
    win.setLevel_(_const(AppKit, "NSStatusWindowLevel", 25))
    win.setCollectionBehavior_(_const(AppKit, "NSWindowCollectionBehaviorCanJoinAllSpaces", 1)
                               | _const(AppKit, "NSWindowCollectionBehaviorStationary", 16)
                               | _const(AppKit, "NSWindowCollectionBehaviorIgnoresCycle", 64)
                               | _const(AppKit, "NSWindowCollectionBehaviorFullScreenAuxiliary", 256))
    try:
        win.setSharingType_(_const(AppKit, "NSWindowSharingNone", 0))   # not in screen pictures
    except Exception:
        pass
    view = _view_class(AppKit).alloc().initWithFrame_(AppKit.NSMakeRect(0, 0, w, h))
    view.jarvis_mark = (lay, astr, many)
    win.setContentView_(view)
    win.orderFrontRegardless()                         # shown without taking focus
    return win
