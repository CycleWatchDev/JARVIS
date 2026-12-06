"""The screen helper: a picture of the screen the mouse is on, for JARVIS to look at.

Used by the look_at_screen tool (systools.py) and the orb's Screen button. The picture goes only to
Claude, in the same request; it is never saved to disk. What's on the screen is outside content, so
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


def capture(grab=_grab, monitor=monitor_under_cursor) -> tuple[str, int, int]:
    """(base64 JPEG, width, height) of the screen the mouse is on, shrunk to MAX_SIDE."""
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
