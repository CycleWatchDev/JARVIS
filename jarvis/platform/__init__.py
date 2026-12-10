"""The parts of JARVIS that touch the computer itself, one version per OS behind one small interface.

Everything else (the brain, the safety rules, memory, school sync, voice, the app's pages) is shared
and calls these helpers instead of Windows or Mac calls directly:

    open_path(path)        open a file or folder the user picked, in its usual app
    show_in_folder(path)   show it selected in Explorer / Finder
    open_target(target)    the open_app tool: a file, folder, app link, or (Mac) an app by name
    lock_screen() -> bool  lock the laptop (auto-lock, the Lock button)
    screen_locked() -> bool  is the lock screen up (True when it can't tell: fail closed)
    notify(title, message) -> bool  a desktop notification
    startup_status() / set_startup(on)  start JARVIS when the user signs in
    apps()                 the user's apps, for the Computer card

`windows.py` is today's Windows code, unchanged; `mac.py` is the Mac version, built on macOS's own
commands. Each helper picks its version when it's called (not at import), so tests can pretend to be
a Mac by setting `sys.platform`.

Note: inside the `jarvis` package, `import platform` still means Python's own `platform` module
(imports are absolute); this package is `jarvis.platform` / `from . import platform`.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

# The message for features that aren't on the Mac yet: off, with this, never half-working.
NOT_ON_MAC = "Not on Mac yet"


def is_windows() -> bool:
    return sys.platform == "win32"


def is_mac() -> bool:
    return sys.platform == "darwin"


def os_name() -> str:
    """'Windows', 'Mac' or 'this computer', for words the user hears or reads."""
    return "Windows" if is_windows() else "Mac" if is_mac() else "this computer"


def _impl():
    if sys.platform == "win32":
        from . import windows as m
    elif sys.platform == "darwin":
        from . import mac as m
    else:
        m = None
    return m


# ------------------------------------------------------------------------------------- opening things

def open_path(path: str) -> None:
    """Opens a file or folder the user picked in the app (Computer card, downloads, recent files)."""
    m = _impl()
    if m is None:
        subprocess.Popen(["xdg-open", str(path)])
        return
    m.open_path(str(path))


def show_in_folder(path: str) -> None:
    m = _impl()
    if m is None:
        subprocess.Popen(["xdg-open", str(Path(path).parent)])
        return
    m.show_in_folder(str(path))


def open_target(target: str) -> None:
    """The open_app tool. policy.open_target_risk has already decided whether this needs a yes."""
    m = _impl()
    if m is None:
        subprocess.Popen(["xdg-open", str(target)])
        return
    m.open_target(str(target))


# ------------------------------------------------------------------------------------- locking

def lock_screen() -> bool:
    """Locks the laptop. Only ever locks: never unlocks, signs in or touches a password."""
    m = _impl()
    return bool(m.lock_screen()) if m is not None else False


def screen_locked() -> bool:
    """True while the lock screen is up, and whenever it can't tell (so nothing is said at a lock screen)."""
    m = _impl()
    if m is None:
        return True
    try:
        return bool(m.screen_locked())
    except Exception:
        return True


# ------------------------------------------------------------------------------------- notifications

def notify(title: str, message: str) -> bool:
    """A desktop notification. False if it couldn't be shown (JARVIS still speaks and logs reminders)."""
    m = _impl()
    if m is None:
        return False
    return bool(m.notify(str(title or "JARVIS"), str(message or "")))


# ------------------------------------------------------------------------------------- start at login

def startup_status() -> str:
    """'on', 'off', or 'outdated' (an old or moved launcher that should be redone)."""
    m = _impl()
    return m.startup_status() if m is not None else "off"


def set_startup(on: bool) -> Path:
    m = _impl()
    if m is None:
        raise OSError("Starting with the computer isn't set up for this system.")
    return m.set_startup(bool(on))


def startup_words(status: str) -> str:
    """What `python -m jarvis startup` prints."""
    if is_mac():
        return {"on": "JARVIS starts by itself when you log in to your Mac.",
                "off": "JARVIS does not start when you log in (turn on: python -m jarvis startup on).",
                "outdated": "JARVIS's login item points at another copy of JARVIS: run "
                            "python -m jarvis startup on to point it at this one."}[status]
    return {"on": "JARVIS starts by itself when you sign in to Windows.",
            "off": "JARVIS does not start with Windows (turn on: python -m jarvis startup on).",
            "outdated": "JARVIS starts with Windows through the old launcher, which leaves a console "
                        "window open: run python -m jarvis startup on to switch to the app."}[status]


# ------------------------------------------------------------------------------------- apps

def apps() -> list[dict]:
    """The user's apps, one per name, sorted: {'id', 'name', 'group', 'path'}."""
    m = _impl()
    return m.apps() if m is not None else []
