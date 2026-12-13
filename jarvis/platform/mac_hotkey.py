"""The talk hotkey on a Mac (Stage 5): Cmd+Option+J, like Ctrl+Alt+J on Windows.

A Quartz event tap watches key presses on its own thread (its own run loop), with no admin rights:
the `keyboard` library needs root on a Mac, this doesn't. macOS only lets an app watch keys after the
user allows it (System Settings > Privacy & Security > Accessibility, the same switch as Stage 3).

Only the exact combination is acted on and swallowed, so the app in front doesn't also get it (in
Chrome, Cmd+Option+J would open the developer console). Every other key passes through untouched and
is never recorded or logged: the callback only compares the key code and the modifier flags.
"""
from __future__ import annotations

import logging
import threading

log = logging.getLogger(__name__)

KEY_J = 38
KEY_PERIOD = 47                                   # Cmd+Option+. : JARVIS's emergency stop (trust.py)
CMD, ALT, CTRL, SHIFT = 0x100000, 0x80000, 0x40000, 0x20000
COMBO = CMD | ALT
KEY_DOWN = 10                                     # kCGEventKeyDown
AUTOREPEAT_FIELD = 8                              # kCGKeyboardEventAutorepeat
KEYCODE_FIELD = 9                                 # kCGKeyboardEventKeycode
TAP_DISABLED = (0xFFFFFFFE, 0xFFFFFFFF)           # by timeout, by user input
NEEDS_PERMISSION = ("The Cmd+Option+J hotkey needs macOS's Accessibility permission: System Settings > "
                    "Privacy & Security > Accessibility, switch on Terminal (or Python). Then restart JARVIS. "
                    "\"Hey Jarvis\" works without it.")


def _quartz():
    try:
        import Quartz
        return Quartz
    except Exception:
        return None


def is_combo(keycode: int, flags: int, key: int = KEY_J) -> bool:
    """Exactly Cmd+Option+<key> (J by default): no Ctrl or Shift as well."""
    return int(keycode) == key and (int(flags) & (CMD | ALT | CTRL | SHIFT)) == COMBO


class MacHotkey:
    """start() returns False (and logs how to fix it) when macOS doesn't allow the tap."""

    def __init__(self, on_press, quartz=None, key: int = KEY_J):
        self.on_press, self.key = on_press, key
        self.q = quartz if quartz is not None else _quartz()
        self.tap = None
        self.error = ""
        self._loop = None

    def _callback(self, proxy, etype, event, refcon):
        q = self.q
        if etype in TAP_DISABLED:                  # macOS switched the tap off (slow callback): back on
            if self.tap is not None:
                q.CGEventTapEnable(self.tap, True)
            return event
        if etype != KEY_DOWN:
            return event
        try:
            code = q.CGEventGetIntegerValueField(event, KEYCODE_FIELD)
            if not is_combo(code, q.CGEventGetFlags(event), self.key):
                return event
            if not q.CGEventGetIntegerValueField(event, AUTOREPEAT_FIELD):
                threading.Thread(target=self.on_press, name="jarvis-hotkey", daemon=True).start()
            return None                            # swallowed: the app in front never sees it
        except Exception:
            return event

    def start(self) -> bool:
        q = self.q
        if q is None:
            self.error = "The hotkey needs PyObjC; run Setup JARVIS again."
            log.warning(self.error)
            return False
        mask = 1 << KEY_DOWN
        self.tap = q.CGEventTapCreate(q.kCGSessionEventTap, q.kCGHeadInsertEventTap,
                                      q.kCGEventTapOptionDefault, mask, self._callback, None)
        if self.tap is None:
            self.error = NEEDS_PERMISSION
            log.warning(NEEDS_PERMISSION)
            return False
        ready = threading.Event()

        def loop():
            source = q.CFMachPortCreateRunLoopSource(None, self.tap, 0)
            self._loop = q.CFRunLoopGetCurrent()
            q.CFRunLoopAddSource(self._loop, source, q.kCFRunLoopCommonModes)
            q.CGEventTapEnable(self.tap, True)
            ready.set()
            q.CFRunLoopRun()

        threading.Thread(target=loop, name="jarvis-mac-hotkey", daemon=True).start()
        ready.wait(2)
        log.info("hotkey: Cmd+Option+J")
        return True

    def stop(self) -> None:
        if self.tap is not None and self.q is not None:
            try:
                self.q.CGEventTapEnable(self.tap, False)
                if self._loop is not None:
                    self.q.CFRunLoopStop(self._loop)
            except Exception:
                pass
        self.tap = self._loop = None
