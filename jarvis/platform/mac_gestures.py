"""What gestures do on a Mac (Stage 5): gestures.GestureActions through Quartz events, like
gesture_actions.WindowsActions does on Windows.

  move_cursor  a mouse-moved event (a left-dragged one while a fist holds the button, so drags work)
  mouse_down / mouse_up   the fist click: never pressed twice, and let go on every way out (the controller)
  scroll       wheel lines (+ up, - down). A run of scrolling stays in the window it started in.
  pause_media  the play/pause media key (platform/mac_media.py)
  wake / stop_speaking  callbacks the app passes in

Coordinates are global points with a top-left origin, the main display's size (screen_rect). Nothing
here ever answers a confirmation. Every event needs the Accessibility permission (MacInput.require).
"""
from __future__ import annotations

import logging
import time
from typing import Callable

from .mac_control import MacInput, window_under

log = logging.getLogger(__name__)
SCROLL_RUN = 0.6          # s between notches that still count as the same scroll (as on Windows)
NOTCH_PX = 40             # pixels for one wheel notch: about Windows' three lines of text
RECHECK = 5.0             # s between permission checks while Accessibility is off


class MacActions:
    def __init__(self, control: MacInput | None = None, wake: Callable[[], None] | None = None,
                 stop_speaking: Callable[[], None] | None = None, media=None):
        self.ctl = control if control is not None else MacInput()
        self._wake, self._stop = wake, stop_speaking
        self._media = media
        self._down = False
        self._pos: tuple[float, float] | None = None
        self._scroll_win, self._scroll_t = None, -1e9
        self.clock = time.monotonic
        self._allowed, self._checked, self._said = None, -1e9, False

    def _ok(self) -> bool:
        """Accessibility allowed? Checked every few seconds while it's off, so 30 frames a second don't
        each fail with an error; macOS's prompt is asked for and the reason logged once."""
        now = self.clock()
        if self._allowed is True:
            return True
        if now - self._checked < RECHECK:
            return False
        self._checked = now
        try:
            self.ctl.require()
            self._allowed = True
        except Exception as exc:
            self._allowed = False
            if not self._said:
                self._said = True
                log.warning("gestures can't move the pointer: %s", exc)
        return bool(self._allowed)

    @property
    def q(self):
        return self.ctl.q

    # --- GestureActions ---------------------------------------------------------------------------
    def screen_rect(self) -> tuple[int, int, int, int]:
        b = self.q.CGDisplayBounds(self.q.CGMainDisplayID())
        return (int(b.origin.x), int(b.origin.y), int(b.origin.x + b.size.width), int(b.origin.y + b.size.height))

    def cursor_pos(self) -> tuple[int, int] | None:
        try:
            x, y = self.ctl.cursor()
            return (int(x), int(y))
        except Exception:
            return None

    def move_cursor(self, x: int, y: int) -> None:
        if not self._ok():
            return
        self._pos = (float(x), float(y))
        self.ctl._mouse("kCGEventLeftMouseDragged" if self._down else "kCGEventMouseMoved", x, y)

    def _here(self) -> tuple[float, float]:
        if self._pos is None:
            self._pos = self.ctl.cursor()
        return self._pos

    def mouse_down(self) -> None:
        if self._down or not self._ok():
            return
        self._down = True
        self.ctl._mouse("kCGEventLeftMouseDown", *self._here(), clicks=1)

    def mouse_up(self) -> None:
        if not self._down:
            return
        self._down = False
        try:
            self.ctl._mouse("kCGEventLeftMouseUp", *self._here(), clicks=1)
        except Exception:
            pass                                   # never raise while letting go

    def _window_under_cursor(self):
        try:
            from .mac_control import _windows
            w = window_under(self.ctl.cursor(), _windows(self.q))
        except Exception:
            return None
        return None if w is None else w.get("kCGWindowNumber", id(w))

    def scroll(self, notches: float) -> None:
        """+ up, - down, in wheel notches (fractions too), sent as pixels so the page glides."""
        px = int(round(max(-10.0, min(10.0, float(notches))) * NOTCH_PX))
        if not px or not self._ok():
            return
        win, now = self._window_under_cursor(), self.clock()
        if win is None:
            return
        if now - self._scroll_t < SCROLL_RUN and self._scroll_win is not None and win != self._scroll_win:
            self._scroll_t = now                   # the pointer left the window being scrolled: stop
            return
        if now - self._scroll_t >= SCROLL_RUN or self._scroll_win is None:
            self._scroll_win = win
        self._scroll_t = now
        x, y = self.ctl.cursor()
        self.ctl.scroll_pixels(x, y, up=px)        # + notches is up, like the Windows wheel

    def pause_media(self) -> None:
        if self._media is not None:
            self._media()
            return
        from .mac_media import press
        press("play_pause", control=self.ctl)

    def wake(self) -> None:
        if self._wake:
            self._wake()

    def stop_speaking(self) -> None:
        if self._stop:
            self._stop()
