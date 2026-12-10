"""The Windows versions of jarvis.platform's helpers: the code JARVIS has always used, moved here
unchanged. The old names (app.system.find_apps, setup_wizard.startup_file, ...) still work: they
come from here now.

Nothing Windows-only runs at import, so this file can be imported (and tested) anywhere."""
from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path

log = logging.getLogger(__name__)


# ------------------------------------------------------------------------------------- opening things

def open_path(path: str) -> None:
    os.startfile(path)                                   # noqa: S606  (the user clicked it)


def show_in_folder(path: str) -> None:
    subprocess.Popen(["explorer", "/select,", path])


def open_target(target: str) -> None:
    os.startfile(target)                                 # noqa: S606  (policy.open_target_risk checked it)


# ------------------------------------------------------------------------------------- locking

def lock_screen() -> bool:
    """Locks Windows, like Win+L."""
    if sys.platform != "win32":
        return False
    import ctypes
    return bool(ctypes.windll.user32.LockWorkStation())


def screen_locked() -> bool:
    """True while the lock screen is up (the input desktop can't be opened then)."""
    if sys.platform != "win32":
        return True
    import ctypes
    user32 = ctypes.windll.user32
    h = user32.OpenInputDesktop(0, False, 0x0100)            # DESKTOP_SWITCHDESKTOP
    if not h:
        return True
    user32.CloseDesktop(h)
    return False


# ------------------------------------------------------------------------------------- notifications

def notify(title: str, message: str) -> bool:
    try:
        from plyer import notification
        notification.notify(title=title[:64], message=message[:250], app_name="JARVIS", timeout=15)
        return True
    except Exception as exc:  # no desktop backend available
        log.debug("desktop notification unavailable: %s", exc)
        return False


# ------------------------------------------------------------------------------------- start at sign-in

def startup_folder() -> Path:
    return Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup"


def startup_file() -> Path:
    """A shortcut to the JARVIS app (pythonw, the arc-reactor icon): no console window at sign-in."""
    return startup_folder() / "JARVIS.lnk"


def old_startup_file() -> Path:
    """The old launcher: a .bat that ran Start JARVIS.bat, leaving a console window on the taskbar."""
    return startup_folder() / "JARVIS.bat"


def set_startup(on: bool) -> Path:
    sf = startup_file()
    if on:
        from ..app.icon import ensure_icon, make_shortcut
        make_shortcut(sf, ensure_icon())
    elif sf.exists():
        sf.unlink()
    old_startup_file().unlink(missing_ok=True)
    return sf


def startup_status() -> str:
    if startup_file().exists():
        return "on"
    return "outdated" if old_startup_file().exists() else "off"


# ------------------------------------------------------------------------------------- apps

SKIP_WORDS = ("uninstall", "readme", "help", "documentation", "release notes", "website", "license")


def _start_menu_dirs() -> list[Path]:
    dirs = [Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
            Path(os.environ.get("PROGRAMDATA", "C:/ProgramData")) / "Microsoft/Windows/Start Menu/Programs"]
    return [d for d in dirs if d.is_dir()]


def find_apps(dirs: list[Path] | None = None) -> list[dict]:
    """Start-menu shortcuts, one per name, sorted. Each: {'id', 'name', 'group', 'path'}."""
    seen: dict[str, dict] = {}
    for d in (dirs if dirs is not None else _start_menu_dirs()):
        for p in d.rglob("*"):
            if p.suffix.lower() not in (".lnk", ".url", ".appref-ms"):
                continue
            name = p.stem.strip()
            low = name.lower()
            if any(w in low for w in SKIP_WORDS) or low in seen:
                continue
            group = p.parent.name if p.parent != d else ""
            seen[low] = {"name": name, "group": "" if group.lower() in ("startup",) else group, "path": str(p)}
    apps = sorted(seen.values(), key=lambda a: a["name"].lower())
    for i, a in enumerate(apps):
        a["id"] = i
    return apps


def apps() -> list[dict]:
    return find_apps()
