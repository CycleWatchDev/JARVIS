"""Controlling the Mac (Stage 3): the mouse and keyboard, and which app a click or typing lands in.

- Input: Quartz events (CGEventPost), the same way macOS's own accessibility tools drive the Mac.
  macOS only lets an app post them after the user allows it in System Settings > Privacy & Security >
  Accessibility, so that's checked first (and macOS's prompt is asked for once).
- window_lookup: (app name, window title) of the frontmost app and of the window under a point, for
  policy.py's messaging and shopping rules. It fails CLOSED: whenever it can't say for sure where a
  click goes (no picture to map the point, no window there, or a browser window whose title macOS
  hides without Screen Recording permission), it returns [] and policy.py asks first.

Coordinates: tools give x, y in the pixels of the last look_at_screen picture (screen.last); they
become global points (top-left origin of the main display) here, like the pointing marks.
Quartz is injectable (`quartz=`), so all of this is tested with fakes on any OS.
"""
from __future__ import annotations

import re
import time

ACCESSIBILITY = (
    "macOS hasn't allowed JARVIS to use the mouse and keyboard yet. Open System Settings > Privacy & "
    "Security > Accessibility, switch on Terminal (or Python, if JARVIS started at login), then try again.")

# Browsers: their window title is the page's title (a checkout page, a mail inbox). macOS hides
# titles without Screen Recording permission; then a click in a browser counts as "can't tell".
BROWSERS = {"safari", "google chrome", "firefox", "microsoft edge", "arc", "brave browser", "opera",
            "vivaldi", "chromium", "orion", "zen browser", "duckduckgo"}

# Quartz event types and flags (the values never change; getattr keeps PyObjC's names when present)
_NUM = {"kCGEventLeftMouseDown": 1, "kCGEventLeftMouseUp": 2, "kCGEventRightMouseDown": 3,
        "kCGEventRightMouseUp": 4, "kCGEventMouseMoved": 5, "kCGEventLeftMouseDragged": 6,
        "kCGMouseButtonLeft": 0, "kCGMouseButtonRight": 1, "kCGHIDEventTap": 0,
        "kCGMouseEventClickState": 1, "kCGScrollEventUnitLine": 1,
        "kCGScrollEventUnitPixel": 0}
FLAGS = {"cmd": 0x100000, "shift": 0x20000, "alt": 0x80000, "ctrl": 0x40000, "fn": 0x800000}
MODIFIER_NAMES = {"cmd": "cmd", "command": "cmd", "meta": "cmd", "⌘": "cmd", "win": "cmd", "super": "cmd",
                  "shift": "shift", "⇧": "shift", "alt": "alt", "option": "alt", "opt": "alt", "⌥": "alt",
                  "ctrl": "ctrl", "control": "ctrl", "⌃": "ctrl", "fn": "fn"}
# ANSI key codes (the position on a US keyboard)
KEYS = {
    "a": 0, "s": 1, "d": 2, "f": 3, "h": 4, "g": 5, "z": 6, "x": 7, "c": 8, "v": 9, "b": 11, "q": 12,
    "w": 13, "e": 14, "r": 15, "y": 16, "t": 17, "1": 18, "2": 19, "3": 20, "4": 21, "6": 22, "5": 23,
    "=": 24, "9": 25, "7": 26, "-": 27, "8": 28, "0": 29, "]": 30, "o": 31, "u": 32, "[": 33, "i": 34,
    "p": 35, "l": 37, "j": 38, "'": 39, "k": 40, ";": 41, "\\": 42, ",": 43, "/": 44, "n": 45, "m": 46,
    ".": 47, "`": 50,
    "return": 36, "enter": 36, "tab": 48, "space": 49, "backspace": 51, "delete": 51, "escape": 53,
    "esc": 53, "forwarddelete": 117, "del": 117, "home": 115, "end": 119, "pageup": 116, "pagedown": 121,
    "left": 123, "right": 124, "down": 125, "up": 126,
    "f1": 122, "f2": 120, "f3": 99, "f4": 118, "f5": 96, "f6": 97, "f7": 98, "f8": 100, "f9": 101,
    "f10": 109, "f11": 103, "f12": 111,
}


def _quartz():
    try:
        import Quartz
        return Quartz
    except Exception:
        return None


def _n(q, name: str) -> int:
    return getattr(q, name, _NUM[name])


def parse_combo(combo: str) -> tuple[int, int]:
    """'cmd+shift+t' -> (key code, modifier flags). ValueError for a key it doesn't know."""
    parts = [p for p in str(combo or "").lower().replace(" ", "").split("+") if p]
    if not parts:
        raise ValueError("no keys given")
    flags, key = 0, None
    for p in parts:
        if p in MODIFIER_NAMES:
            flags |= FLAGS[MODIFIER_NAMES[p]]
        elif key is None and p in KEYS:
            key = KEYS[p]
        else:
            raise ValueError(f"unknown key '{p}'")
    if key is None:
        raise ValueError("a shortcut needs one key besides the modifiers")
    return key, flags


# Characters a Mac app reads as keys, never typed: the C0 controls but tab and line feed (DEL and BS
# are Delete, which deletes the selected message in Mail; ETX is Enter; ESC is Escape), DEL, the C1
# controls, and U+F700-U+F8FF, AppKit's arrow, Forward Delete and function keys.
_NOT_TYPED = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x84\x86-\x9f\uf700-\uf8ff]")
_LINE_BREAKS = re.compile(r"[\r\u2028\u2029\x85]")


def typeable(text) -> str:
    """Text as Type will type it: every line break (CR, CRLF, the line and paragraph separators,
    NEL) a plain line feed, which presses Return (the policy asks first), and key characters removed."""
    t = str(text).replace("\r\n", "\n")
    return _NOT_TYPED.sub("", _LINE_BREAKS.sub("\n", t))


# ------------------------------------------------------------------------------------- coordinates

def picture_to_screen(loc, shot: dict | None = None) -> tuple[float, float] | None:
    """[x, y] in the last look_at_screen picture -> global points, or None if there's no picture."""
    from .. import screen
    shot = screen.last if shot is None else shot
    if not (isinstance(loc, (list, tuple)) and len(loc) == 2
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in loc)):
        return None
    if not shot.get("bbox") or not shot.get("size"):
        return None
    (left, top, right, bottom), (w, h) = shot["bbox"], shot["size"]
    x, y = float(loc[0]), float(loc[1])
    if not (0 <= x <= w and 0 <= y <= h):
        return None
    return (left + x * (right - left) / max(w, 1), top + y * (bottom - top) / max(h, 1))


# ------------------------------------------------------------------------------------- which app

def _windows(q) -> list:
    opts = getattr(q, "kCGWindowListOptionOnScreenOnly", 1) | getattr(q, "kCGWindowListExcludeDesktopElements", 16)
    return list(q.CGWindowListCopyWindowInfo(opts, getattr(q, "kCGNullWindowID", 0)) or [])


def _frontmost(appkit=None) -> tuple[str, int] | None:
    try:
        if appkit is None:
            import AppKit as appkit
        app = appkit.NSWorkspace.sharedWorkspace().frontmostApplication()
        return (str(app.localizedName() or ""), int(app.processIdentifier()))
    except Exception:
        return None


def window_under(point, windows: list) -> dict | None:
    """The topmost ordinary window containing point (windows are listed front to back). JARVIS's
    own click-through pointing marks (status level 25 and up) and invisible windows are skipped."""
    x, y = point
    for w in windows:
        if int(w.get("kCGWindowLayer", 0)) >= 25 or float(w.get("kCGWindowAlpha", 1) or 0) <= 0:
            continue
        b = w.get("kCGWindowBounds") or {}
        bx, by, bw, bh = (float(b.get(k, 0)) for k in ("X", "Y", "Width", "Height"))
        if bx <= x < bx + bw and by <= y < by + bh:
            return w
    return None


def _known(owner: str, title: str) -> bool:
    return bool(owner) and not (owner.lower() in BROWSERS and not title)


def window_lookup(loc=None, quartz=None, appkit=None, shot: dict | None = None) -> list[tuple[str, str]]:
    """[(app name, window title)] of the frontmost app and of the window under loc (picture pixels).
    [] whenever where it lands can't be told for sure: policy.py then asks."""
    q = quartz or _quartz()
    if q is None:
        return []
    try:
        wins = _windows(q)
    except Exception:
        return []
    out: list[tuple[str, str]] = []
    front = _frontmost(appkit)
    if front:
        name, pid = front
        title = next((str(w.get("kCGWindowName") or "") for w in wins
                      if int(w.get("kCGWindowOwnerPID", -1)) == pid and int(w.get("kCGWindowLayer", 0)) == 0), "")
        if loc is None and not _known(name, title):
            return []
        if name:
            out.append((name, title))
    if loc is not None:
        point = picture_to_screen(loc, shot)
        w = window_under(point, wins) if point else None
        if w is None:
            return []
        owner, title = str(w.get("kCGWindowOwnerName") or ""), str(w.get("kCGWindowName") or "")
        if not _known(owner, title):
            return []
        out.append((owner, title))
    return out


# ------------------------------------------------------------------------------------- mouse and keys

class MacInput:
    """Posts mouse and keyboard events. Every method raises PermissionError(ACCESSIBILITY) until macOS
    allows it."""

    def __init__(self, quartz=None, sleep=time.sleep):
        self.q = quartz if quartz is not None else _quartz()
        self.sleep = sleep

    def allowed(self) -> bool | None:
        q = self.q
        if q is None or not hasattr(q, "CGPreflightPostEventAccess"):
            return None
        try:
            return bool(q.CGPreflightPostEventAccess())
        except Exception:
            return None

    def require(self) -> None:
        if self.q is None:
            raise RuntimeError("Mac control needs PyObjC (pyobjc-framework-Quartz); run Setup JARVIS again.")
        if self.allowed() is False:
            try:
                self.q.CGRequestPostEventAccess()          # macOS's own prompt, once
            except Exception:
                pass
            raise PermissionError(ACCESSIBILITY)

    def _post(self, ev) -> None:
        self.q.CGEventPost(_n(self.q, "kCGHIDEventTap"), ev)

    def _mouse(self, kind: str, x: float, y: float, button: str = "kCGMouseButtonLeft", clicks: int = 0):
        q = self.q
        ev = q.CGEventCreateMouseEvent(None, _n(q, kind), (float(x), float(y)), _n(q, button))
        if clicks:
            q.CGEventSetIntegerValueField(ev, _n(q, "kCGMouseEventClickState"), clicks)
        self._post(ev)

    def cursor(self) -> tuple[float, float]:
        p = self.q.CGEventGetLocation(self.q.CGEventCreate(None))
        return (float(p[0]), float(p[1])) if isinstance(p, (tuple, list)) else (float(p.x), float(p.y))

    def move(self, x: float, y: float) -> None:
        self.require()
        self._mouse("kCGEventMouseMoved", x, y)

    def click(self, x: float, y: float, button: str = "left", clicks: int = 1) -> None:
        self.require()
        right = str(button).lower() == "right"
        down, up = (("kCGEventRightMouseDown", "kCGEventRightMouseUp") if right
                    else ("kCGEventLeftMouseDown", "kCGEventLeftMouseUp"))
        btn = "kCGMouseButtonRight" if right else "kCGMouseButtonLeft"
        self._mouse("kCGEventMouseMoved", x, y)
        for n in range(1, max(1, min(int(clicks or 1), 3)) + 1):
            self._mouse(down, x, y, btn, n)
            self._mouse(up, x, y, btn, n)

    def drag(self, x0: float, y0: float, x1: float, y1: float, steps: int = 12) -> None:
        self.require()
        self._mouse("kCGEventMouseMoved", x0, y0)
        self._mouse("kCGEventLeftMouseDown", x0, y0, clicks=1)
        try:
            for i in range(1, steps + 1):
                self._mouse("kCGEventLeftMouseDragged", x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps)
                self.sleep(0.01)
        finally:
            self._mouse("kCGEventLeftMouseUp", x1, y1, clicks=1)     # never leave the button held

    def scroll(self, x: float, y: float, down: int = 0, right: int = 0) -> None:
        """Lines to scroll: positive `down` scrolls the page down, positive `right` to the right."""
        self.require()
        self._mouse("kCGEventMouseMoved", x, y)
        q = self.q
        ev = q.CGEventCreateScrollWheelEvent(None, _n(q, "kCGScrollEventUnitLine"), 2, -int(down), -int(right))
        self._post(ev)

    def scroll_pixels(self, x: float, y: float, up: int = 0) -> None:
        """Smooth scrolling by pixels (the gestures): positive `up` scrolls the page up."""
        self.require()
        self._mouse("kCGEventMouseMoved", x, y)
        q = self.q
        ev = q.CGEventCreateScrollWheelEvent(None, _n(q, "kCGScrollEventUnitPixel"), 2, int(up), 0)
        self._post(ev)

    def press(self, combo: str) -> None:
        key, flags = parse_combo(combo)
        self.require()
        q = self.q
        for is_down in (True, False):
            ev = q.CGEventCreateKeyboardEvent(None, key, is_down)
            q.CGEventSetFlags(ev, flags)
            self._post(ev)

    def type_text(self, text: str) -> None:
        """Types text as Unicode (any keyboard layout). A line break presses Return; characters an
        app would read as a key are never typed (see typeable)."""
        self.require()
        q = self.q
        for i, line in enumerate(typeable(text).split("\n")):
            if i:
                self.press("return")
            for start in range(0, len(line), 20):
                chunk = line[start:start + 20]
                units = len(chunk.encode("utf-16-le")) // 2
                for is_down in (True, False):
                    ev = q.CGEventCreateKeyboardEvent(None, 0, is_down)
                    q.CGEventKeyboardSetUnicodeString(ev, units, chunk)
                    self._post(ev)
                self.sleep(0.005)

