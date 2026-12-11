"""What gestures do on Windows: the real GestureActions (see gestures.GestureActions), through ctypes.

  move_cursor  SetCursorPos
  mouse_down / mouse_up   a fist made while pointing: down and up together when it opens again (a
               click), or down once the closed hand moves and up when it opens (a drag or a
               highlight). Never pressed twice, and the controller lets go on every way out.
  scroll       the mouse wheel, 120 per notch (+ up, - down). A run of scrolling stays in the window it
               started in: if a different window ends up under the pointer, it stops.
  pause_media  the play/pause media key. Windows only has a toggle key, so if nothing is playing
               this can start playback; a true pause would need the media session API.
  wake / stop_speaking  callbacks the app passes in (JARVIS's own wake and hush).

Nothing here ever answers a confirmation. `user32` is injectable so tests use a fake.
"""
from __future__ import annotations

import ctypes
import logging
import os
import time
from typing import Callable

try:
    from ctypes import wintypes          # for the Windows calls below (they only run on Windows)
except (ImportError, ValueError):        # older Pythons can't import it elsewhere
    wintypes = None

log = logging.getLogger(__name__)

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP, MOUSEEVENTF_WHEEL = 0x0002, 0x0004, 0x0800
WHEEL_DELTA = 120
KEYEVENTF_EXTENDEDKEY, KEYEVENTF_KEYUP = 0x0001, 0x0002

VK_MEDIA_PLAY_PAUSE = 0xB3
EXTENDED = {VK_MEDIA_PLAY_PAUSE}

SM_CXSCREEN, SM_CYSCREEN = 0, 1
GA_ROOT = 2
SCROLL_RUN = 0.6          # s between notches that still count as the same scroll

ULONG_PTR = ctypes.c_size_t
# Windows' LONG, DWORD and WORD by their exact sizes (the same layout as ctypes.wintypes), so this file
# also imports on a Mac, where the tests load it and older Pythons can't import ctypes.wintypes.
LONG, DWORD, WORD = ctypes.c_int32, ctypes.c_uint32, ctypes.c_uint16


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", LONG), ("dy", LONG), ("mouseData", DWORD),
                ("dwFlags", DWORD), ("time", DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", WORD), ("wScan", WORD), ("dwFlags", DWORD),
                ("time", DWORD), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", DWORD), ("wParamL", WORD), ("wParamH", WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", DWORD), ("u", _INPUTUNION)]


def _key(vk: int, up: bool = False) -> INPUT:
    flags = (KEYEVENTF_KEYUP if up else 0) | (KEYEVENTF_EXTENDEDKEY if vk in EXTENDED else 0)
    i = INPUT(type=INPUT_KEYBOARD)
    i.ki = KEYBDINPUT(wVk=vk, wScan=0, dwFlags=flags, time=0, dwExtraInfo=0)
    return i


def _mouse(flags: int, data: int = 0) -> INPUT:
    i = INPUT(type=INPUT_MOUSE)
    i.mi = MOUSEINPUT(dx=0, dy=0, mouseData=data & 0xFFFFFFFF, dwFlags=flags, time=0, dwExtraInfo=0)
    return i


def _load_user32():
    u = ctypes.WinDLL("user32", use_last_error=True)
    u.SendInput.argtypes = (wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
    u.SendInput.restype = wintypes.UINT
    u.WindowFromPoint.argtypes = (wintypes.POINT,)
    u.WindowFromPoint.restype = wintypes.HWND
    u.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
    u.GetAncestor.restype = wintypes.HWND
    return u


class WindowsActions:
    def __init__(self, user32=None, wake: Callable[[], None] | None = None,
                 stop_speaking: Callable[[], None] | None = None, pid: int | None = None):
        self.user32 = user32 if user32 is not None else _load_user32()
        self._wake, self._stop = wake, stop_speaking
        self.pid = os.getpid() if pid is None else pid
        self._down = False                         # is the left button held (a fist dragging)
        self._scroll_win, self._scroll_t = None, -1e9
        self.clock = time.monotonic

    # --- input ------------------------------------------------------------------------------------
    def _send(self, inputs: list[INPUT]) -> None:
        arr = (INPUT * len(inputs))(*inputs)
        self.user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))

    def _chord(self, *vks: int) -> None:
        """Presses the keys in order, then lets them go in reverse."""
        self._send([_key(v) for v in vks] + [_key(v, up=True) for v in reversed(vks)])

    # --- GestureActions ---------------------------------------------------------------------------
    def screen_rect(self) -> tuple[int, int, int, int]:
        return (0, 0, int(self.user32.GetSystemMetrics(SM_CXSCREEN)),
                int(self.user32.GetSystemMetrics(SM_CYSCREEN)))

    def cursor_pos(self) -> tuple[int, int] | None:
        pt = wintypes.POINT()
        if not self.user32.GetCursorPos(ctypes.byref(pt)):
            return None
        return (pt.x, pt.y)

    def move_cursor(self, x: int, y: int) -> None:
        self.user32.SetCursorPos(int(x), int(y))

    def mouse_down(self) -> None:
        if self._down:
            return
        self._down = True
        self._send([_mouse(MOUSEEVENTF_LEFTDOWN)])

    def mouse_up(self) -> None:
        if not self._down:
            return
        self._down = False
        self._send([_mouse(MOUSEEVENTF_LEFTUP)])

    def _window_under_cursor(self):
        pos = self.cursor_pos()
        if pos is None:
            return None
        hwnd = self.user32.WindowFromPoint(wintypes.POINT(*pos))
        return self.user32.GetAncestor(hwnd, GA_ROOT) if hwnd else None

    def scroll(self, notches: float) -> None:
        """+ up, - down, in wheel notches; fractions scroll smoothly (a quarter notch is 30 of the
        wheel's 120 units, which apps add up like a high-resolution wheel)."""
        delta = int(round(max(-10.0, min(10.0, float(notches))) * WHEEL_DELTA))
        if not delta:
            return
        win, now = self._window_under_cursor(), self.clock()
        if win is None:
            return
        if now - self._scroll_t < SCROLL_RUN and self._scroll_win is not None and win != self._scroll_win:
            self._scroll_t = now                   # the pointer left the window being scrolled: stop,
            return                                 # for as long as this run goes on
        if now - self._scroll_t >= SCROLL_RUN or self._scroll_win is None:
            self._scroll_win = win                 # a new run of scrolling: this window
        self._scroll_t = now
        self._send([_mouse(MOUSEEVENTF_WHEEL, delta)])

    def pause_media(self) -> None:
        self._chord(VK_MEDIA_PLAY_PAUSE)

    def wake(self) -> None:
        if self._wake:
            self._wake()

    def stop_speaking(self) -> None:
        if self._stop:
            self._stop()
