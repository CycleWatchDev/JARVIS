""""Show me how": JARVIS guides you through a task on your own screen, one step at a time.

JARVIS says a step and points at it (point_on_screen), then waits for you (wait_for_user here): it
watches the screen the mouse is on and comes back as soon as the screen changes and settles, which
means you did something, or after about 40 seconds of no change. You do every click yourself; this
only looks. "Hey Jarvis" stops it like any other task.

The watching uses tiny grey thumbnails of the screen, compared and thrown away: nothing is kept or
sent anywhere. JARVIS's own windows (the orb's animation, the app) are ignored, so they don't count as
you doing something. The see-through pointing marks are left out of screen grabs already.
"""
from __future__ import annotations

import asyncio
import os
import sys
import threading
import time

GRID = (64, 36)                 # thumbnail size: a cell is about 30 screen pixels on a 1080p screen
CELL_DELTA = 12                 # a cell "changed" when its average grey moves by more than this
MIN_CELLS = 4                   # ...and this many cells must change: not a blinking cursor or a clock
WAIT_MAX = 40.0                 # seconds per wait; JARVIS calls again to keep waiting
POLL = 0.6
SETTLE_MAX = 3.0                # after a change, wait (up to this long) for the screen to stop moving

_waiting = threading.Event()


def waiting() -> bool:
    """True while JARVIS is waiting for the user to do a step (the 'taking too long' timer pauses)."""
    return _waiting.is_set()


def thumb(img) -> bytes:
    """A tiny grey picture of the screen: one byte per cell."""
    from PIL import Image
    return img.convert("L").resize(GRID, Image.BOX).tobytes()


def mask_for(rects, bbox) -> set[int]:
    """Cells covered by `rects` (JARVIS's own windows) on the monitor `bbox`, to be ignored."""
    left, top, right, bottom = bbox
    w, h = max(right - left, 1), max(bottom - top, 1)
    gw, gh = GRID
    out: set[int] = set()
    for (l, t, r, b) in rects or ():
        if (r - l) * (b - t) >= 0.85 * w * h:          # a screen-sized window (the pointing overlay)
            continue
        c0, c1 = max(0, int((l - left) * gw / w)), min(gw - 1, int((r - left) * gw / w))
        r0, r1 = max(0, int((t - top) * gh / h)), min(gh - 1, int((b - top) * gh / h))
        if c0 > c1 or r0 > r1 or r - l <= 0 or b - t <= 0:
            continue
        for row in range(r0, r1 + 1):
            out.update(range(row * gw + c0, row * gw + c1 + 1))
    return out


def changed_cells(a: bytes, b: bytes, ignore: set[int] = frozenset(), delta: int = CELL_DELTA) -> int:
    return sum(1 for i, (x, y) in enumerate(zip(a, b)) if i not in ignore and abs(x - y) > delta)


def own_windows() -> list[tuple[int, int, int, int]]:
    """Where this process's own visible windows are (the app, the orb, the HUD), in screen pixels."""
    try:
        if sys.platform == "win32":
            return _own_windows_win()
        if sys.platform == "darwin":
            return _own_windows_mac()
    except Exception:
        pass
    return []


def _own_windows_win() -> list[tuple[int, int, int, int]]:
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    me, found = os.getpid(), []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == me and user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd):
            r = wintypes.RECT()
            if user32.GetWindowRect(hwnd, ctypes.byref(r)):
                found.append((r.left, r.top, r.right, r.bottom))
        return True
    user32.EnumWindows(each, 0)
    return found


def _own_windows_mac() -> list[tuple[int, int, int, int]]:
    import Quartz
    me, found = os.getpid(), []
    infos = Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID)
    for w in infos or ():
        if w.get("kCGWindowOwnerPID") == me:
            b = w.get("kCGWindowBounds") or {}
            x, y, wd, ht = (int(b.get(k, 0)) for k in ("X", "Y", "Width", "Height"))
            found.append((x, y, x + wd, y + ht))
    return found


def _default_grab():
    if sys.platform == "darwin":
        from .platform import mac
        return mac.grab_screen, mac.monitor_under_cursor
    from . import screen
    return screen._grab, screen.monitor_under_cursor


async def wait_for_change(timeout: float = WAIT_MAX, grab=None, monitor=None, windows=own_windows,
                          clock=time.monotonic, sleep=asyncio.sleep, poll: float = POLL) -> str:
    """'changed' once the screen the mouse is on changes (beyond JARVIS's own windows) and settles;
    'timeout' after `timeout` seconds without a change."""
    if grab is None or monitor is None:
        g, m = _default_grab()
        grab, monitor = grab or g, monitor or m
    bbox = monitor()
    shot = lambda: thumb(grab(bbox))
    base = await asyncio.to_thread(shot)
    ignore = mask_for(windows(), bbox) if bbox else set()
    _waiting.set()
    try:
        start = clock()
        while clock() - start < timeout:
            await sleep(poll)
            cur = await asyncio.to_thread(shot)
            if changed_cells(base, cur, ignore) >= MIN_CELLS:
                settle = clock()
                prev = cur
                while clock() - settle < SETTLE_MAX:
                    await sleep(0.4)
                    nxt = await asyncio.to_thread(shot)
                    if changed_cells(prev, nxt, ignore) < 2:
                        break
                    prev = nxt
                return "changed"
        return "timeout"
    finally:
        _waiting.clear()
