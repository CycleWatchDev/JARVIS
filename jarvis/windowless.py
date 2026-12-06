"""No stray black console windows when JARVIS runs from its icon (pythonw, no console of its own).

Windows gives every console program a console window of its own when its parent has none. For
JARVIS that meant a "claude" console window sat on the screen next to the app (and netsh, PowerShell
and the desktop-control server flashed their own). Closing that "claude" window looked harmless but
hung up the Claude connection: the SDK reported "Command failed with exit code 129" and JARVIS's
answers stopped until it reconnected.

hide_child_consoles() makes every program JARVIS starts run with CREATE_NO_WINDOW: still a console
program with its pipes, just never a visible window. Programs that ask for their own console
(CREATE_NEW_CONSOLE, DETACHED_PROCESS) are left as they are. With a console of its own (Start
JARVIS.bat, a terminal) nothing changes: children share that console, as before.
"""
from __future__ import annotations

import subprocess
import sys

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_CONSOLE = 0x00000010
DETACHED_PROCESS = 0x00000008

_patched = False


def has_console() -> bool:
    if sys.platform != "win32":
        return True
    import ctypes
    return bool(ctypes.windll.kernel32.GetConsoleWindow())


def flags_for(creationflags: int) -> int:
    if creationflags & (CREATE_NEW_CONSOLE | DETACHED_PROCESS):
        return creationflags
    return creationflags | CREATE_NO_WINDOW


def hide_child_consoles(force: bool = False) -> bool:
    """Call once at start. Returns True if child consoles are now hidden."""
    global _patched
    if _patched:
        return True
    if sys.platform != "win32" or (has_console() and not force):
        return False
    original = subprocess.Popen.__init__

    def __init__(self, *args, creationflags: int = 0, **kwargs):
        original(self, *args, creationflags=flags_for(creationflags), **kwargs)

    __init__._jarvis_windowless = True          # type: ignore[attr-defined]
    subprocess.Popen.__init__ = __init__        # type: ignore[method-assign]
    _patched = True
    return True
