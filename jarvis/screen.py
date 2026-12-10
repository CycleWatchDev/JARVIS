"""The screen helper: a picture of the screen the mouse is on, for JARVIS to look at.

Used by the look_at_screen tool (systools.py) and the orb's Screen button. The picture goes only to
Claude, in the same request; it is never kept on disk (on a Mac, `screencapture` writes it to a private
temporary folder that is deleted straight away). What's on the screen is outside content, so
policy.py treats the request as tainted afterwards (anything risky then needs your yes).
"""
from __future__ import annotations

import base64
import io
import sys

MAX_SIDE = 1568          # Claude sees images up to about this size without shrinking them again
JPEG_QUALITY = 80

# The last picture JARVIS took: where it was on the screen and its size, so point_on_screen can turn
# a spot in the picture back into a spot on the real screen.
last: dict = {}


def monitor_under_cursor() -> tuple[int, int, int, int] | None:
    """Full bounds (left, top, right, bottom) of the monitor the mouse is on, in real screen pixels
    (the app makes the process DPI aware, so these match what a screen grab uses)."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
    user32 = ctypes.windll.user32
    pt = wintypes.POINT()
    if not user32.GetCursorPos(ctypes.byref(pt)):
        return None
    user32.MonitorFromPoint.restype = wintypes.HMONITOR
    mon = user32.MonitorFromPoint(pt, 2)                 # MONITOR_DEFAULTTONEAREST
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
        return None
    r = mi.rcMonitor
    return (r.left, r.top, r.right, r.bottom)


def _grab(bbox):
    from PIL import ImageGrab
    return ImageGrab.grab(bbox=bbox, all_screens=True)


def capture(grab=None, monitor=None) -> tuple[str, int, int]:
    """(base64 JPEG, width, height) of the screen the mouse is on, shrunk to MAX_SIDE.
    Windows: Pillow's screen grab, in pixels. Mac: `screencapture`, with the display found in points
    (jarvis.platform.mac), so the pointing overlay lands where the picture showed."""
    if sys.platform == "darwin":
        from .platform import mac
        grab = grab or mac.grab_screen
        monitor = monitor or mac.monitor_under_cursor
    else:
        grab = grab or _grab
        monitor = monitor or monitor_under_cursor
    bbox = monitor()
    img = grab(bbox)
    img = img.convert("RGB")
    img.thumbnail((MAX_SIDE, MAX_SIDE))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=JPEG_QUALITY)
    if bbox is not None:
        last.clear()
        last.update(bbox=tuple(bbox), size=(img.width, img.height))
    return base64.b64encode(buf.getvalue()).decode("ascii"), img.width, img.height


# Hand gestures ("point + what's this?"): the app sets this to a function giving where the user's finger
# last pointed on the real screen, or None. Only a spot, never a picture of the user.
pointer_source = None
POINT_MAX_AGE = 10.0        # seconds: covers saying "what's this?" and JARVIS getting to the tool


def pointed_in_picture(shot: dict | None = None) -> tuple[int, int] | None:
    """Where the user is pointing, in the pixels of the last picture (look_at_screen), or None."""
    shot = last if shot is None else shot
    src = pointer_source
    if src is None or not shot.get("bbox") or not shot.get("size"):
        return None
    try:
        p = src(POINT_MAX_AGE)
    except Exception:
        return None
    if not p:
        return None
    (left, top, right, bottom), (w, h) = shot["bbox"], shot["size"]
    x, y = p
    if not (left <= x < right and top <= y < bottom):
        return None                                   # pointing at another screen
    return (round((x - left) * w / max(right - left, 1)), round((y - top) * h / max(bottom - top, 1)))
