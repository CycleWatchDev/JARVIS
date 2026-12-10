"""The Mac versions of jarvis.platform's helpers, built on macOS's own commands (open, osascript,
pmset, launchctl), so they work without extra packages and can be tested anywhere with a fake `run`.

Every command goes through `run` below: a list of arguments, never a shell, so nothing in a file
name or a message can become a command. Tests replace `run` (mac.run = fake).
"""
from __future__ import annotations

import logging
import os
import plistlib
import re
import subprocess
from pathlib import Path

log = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LAUNCH_AGENT_LABEL = "com.jarvis.assistant"

# Where Mac apps live. /System/Applications holds the built-in ones (Notes, Calendar...).
APP_DIRS = ("/Applications", "~/Applications", "/System/Applications",
            "/System/Applications/Utilities", "/Applications/Utilities")


def run(cmd: list[str], timeout: float = 15) -> subprocess.CompletedProcess:
    """Runs one macOS command: list arguments, no shell, output captured, never raises on a bad exit."""
    if not isinstance(cmd, list) or not all(isinstance(a, str) for a in cmd):
        raise TypeError("commands are lists of strings (no shell)")
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)


def _check(r, what: str) -> None:
    if getattr(r, "returncode", 1) != 0:
        err = (getattr(r, "stderr", "") or "").strip().splitlines()
        raise OSError(f"Couldn't {what}" + (f": {err[-1][:160]}" if err else "."))


def _no_option(s: str) -> str:
    """A path or name can't start with '-', or `open` would read it as an option."""
    s = str(s or "").strip()
    if not s:
        raise OSError("Nothing to open.")
    if s.startswith("-"):
        raise OSError("That name starts with '-', so it can't be opened safely.")
    return s


# ------------------------------------------------------------------------------------- opening things

def open_path(path: str) -> None:
    p = os.path.abspath(os.path.expanduser(_no_option(path)))
    _check(run(["open", p]), "open it")


def show_in_folder(path: str) -> None:
    p = os.path.abspath(os.path.expanduser(_no_option(path)))
    _check(run(["open", "-R", p]), "show it in Finder")


_SCHEME = re.compile(r"^[a-z][a-z0-9+.\-]+:", re.I)


def open_target(target: str) -> None:
    """A link (https:, spotify:), a file or folder (an .app bundle is a folder), or an app by name
    ('Safari', 'Notes'). policy.open_target_risk has already asked about anything that can run."""
    t = _no_option(str(target).strip().strip('"'))
    if _SCHEME.match(t):
        _check(run(["open", t]), "open that link")
        return
    p = os.path.expanduser(t)
    if os.path.exists(p):
        _check(run(["open", os.path.abspath(p)]), "open it")
        return
    _check(run(["open", "-a", t]), f"find an app called {t[:60]}")


# ------------------------------------------------------------------------------------- locking

def lock_screen() -> bool:
    """Turns the display off now. This only LOCKS the Mac when System Settings > Lock Screen >
    "Require password after screen saver begins or display is turned off" is set to "Immediately";
    otherwise the screen just goes dark. Needs a check on a real Mac (Stage 5 turns on auto-lock)."""
    r = run(["pmset", "displaysleepnow"])
    return getattr(r, "returncode", 1) == 0


def screen_locked() -> bool:
    """Is the lock screen up? There's no command for this; the real check (PyObjC, Quartz session
    info) comes with presence in Stage 5. Until then: True, so nothing is ever said at a lock screen."""
    return True


# ------------------------------------------------------------------------------------- notifications

def applescript_string(s: str) -> str:
    """A safe AppleScript string literal: backslashes and quotes escaped, line breaks made spaces,
    so the text can only ever be text, never more script."""
    s = re.sub(r"[\r\n\t\x00-\x1f]+", " ", str(s))
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def notify(title: str, message: str) -> bool:
    script = (f"display notification {applescript_string(message[:250])} "
              f"with title {applescript_string(title[:64])}")
    try:
        r = run(["osascript", "-e", script])
    except Exception as exc:
        log.debug("Mac notification unavailable: %s", type(exc).__name__)
        return False
    return getattr(r, "returncode", 1) == 0


# ------------------------------------------------------------------------------------- start at login

def _uid() -> int:
    return os.getuid()          # Mac/Linux only; tests replace _uid


def agent_file() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LAUNCH_AGENT_LABEL}.plist"


def venv_python(root: Path | None = None) -> Path:
    return (root or PROJECT_ROOT) / ".venv" / "bin" / "python"


def agent_plist(root: Path | None = None) -> dict:
    root = root or PROJECT_ROOT
    return {
        "Label": LAUNCH_AGENT_LABEL,
        "ProgramArguments": [str(venv_python(root)), "-m", "jarvis", "voice"],
        "WorkingDirectory": str(root),
        "RunAtLoad": True,
        "ProcessType": "Interactive",
    }


def set_startup(on: bool) -> Path:
    """A LaunchAgent in ~/Library/LaunchAgents: macOS starts JARVIS when you log in.
    Turning it on also loads it now (launchctl bootstrap), which starts JARVIS if it isn't running;
    a second copy only brings the running one to the front."""
    f = agent_file()
    domain = f"gui/{_uid()}"
    run(["launchctl", "bootout", f"{domain}/{LAUNCH_AGENT_LABEL}"])      # fine if it wasn't loaded
    if on:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(plistlib.dumps(agent_plist()))
        r = run(["launchctl", "bootstrap", domain, str(f)])
        if getattr(r, "returncode", 1) != 0:
            log.warning("launchctl bootstrap failed; JARVIS will still start at the next login")
    else:
        f.unlink(missing_ok=True)
    return f


def startup_status() -> str:
    f = agent_file()
    if not f.exists():
        return "off"
    try:
        data = plistlib.loads(f.read_bytes())
    except Exception:
        return "outdated"
    return "on" if data.get("ProgramArguments") == agent_plist()["ProgramArguments"] else "outdated"


# ------------------------------------------------------------------------------------- apps

def find_apps(dirs: list[Path | str] | None = None) -> list[dict]:
    """*.app bundles in the app folders (and one folder down, like /Applications/Utilities),
    one per name, sorted. Each: {'id', 'name', 'group', 'path'}."""
    seen: dict[str, dict] = {}
    for d in (dirs if dirs is not None else APP_DIRS):
        d = Path(os.path.expanduser(str(d)))
        if not d.is_dir():
            continue
        try:
            found = sorted(d.glob("*.app")) + sorted(p for p in d.glob("*/*.app")
                                                     if p.parent.suffix.lower() != ".app")
        except OSError:
            continue
        for p in found:
            name = p.stem.strip()
            low = name.lower()
            if not name or low in seen:
                continue
            group = p.parent.name if p.parent != d else (d.name if d.name == "Utilities" else "")
            seen[low] = {"name": name, "group": group, "path": str(p)}
    out = sorted(seen.values(), key=lambda a: a["name"].lower())
    for i, a in enumerate(out):
        a["id"] = i
    return out


def apps() -> list[dict]:
    return find_apps()
