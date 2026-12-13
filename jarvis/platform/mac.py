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


def run(cmd: list[str], timeout: float = 15, input: str | None = None) -> subprocess.CompletedProcess:
    """Runs one macOS command: list arguments, no shell, output captured, never raises on a bad exit.
    `input` is sent to the command (pbcopy)."""
    if not isinstance(cmd, list) or not all(isinstance(a, str) for a in cmd):
        raise TypeError("commands are lists of strings (no shell)")
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False, input=input)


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


def screen_locked(quartz=None) -> bool:
    """Is the lock screen up? Quartz's session info says so (CGSSessionScreenIsLocked); a session
    that isn't on the console (another user is using the Mac) counts as locked too. Whenever it
    can't tell (no PyObjC, no session info): True, so nothing is ever said at a lock screen."""
    q = quartz if quartz is not None else _quartz()
    if q is None:
        return True
    try:
        info = q.CGSessionCopyCurrentDictionary()
    except Exception:
        return True
    if not info:
        return True
    if not bool(info.get("kCGSSessionOnConsoleKey", True)):
        return True
    return bool(info.get("CGSSessionScreenIsLocked", False))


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
    from ..installer import is_installer, mac_bundle
    bundle = mac_bundle(root)
    if bundle is not None and is_installer(root):       # the Mac app: start it the way Finder does
        args = [str(bundle / "Contents" / "MacOS" / "JARVIS")]
    else:
        args = [str(venv_python(root)), "-m", "jarvis", "voice"]
    return {
        "Label": LAUNCH_AGENT_LABEL,
        "ProgramArguments": args,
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


# ------------------------------------------------------------------------------------- the screen (Stage 2)

SCREEN_PERMISSION = (
    "macOS hasn't allowed JARVIS to see the screen yet. Open System Settings > Privacy & Security > "
    "Screen & System Audio Recording, switch on Terminal (or Python, if JARVIS started at login), "
    "then quit and restart JARVIS.")


def _quartz():
    try:
        import Quartz                     # pyobjc-framework-Quartz (requirements.txt, Mac only)
        return Quartz
    except Exception:
        return None


def screen_access(quartz=None) -> bool | None:
    """Has macOS allowed this app to record the screen? None if it can't be asked (no PyObjC)."""
    q = quartz or _quartz()
    if q is None or not hasattr(q, "CGPreflightScreenCaptureAccess"):
        return None
    try:
        return bool(q.CGPreflightScreenCaptureAccess())
    except Exception:
        return None


def monitor_under_cursor(quartz=None) -> tuple[int, int, int, int] | None:
    """(left, top, right, bottom) of the display the mouse is on, in points, with (0, 0) at the
    top-left of the main display (Quartz's global coordinates; the same ones `screencapture -R` and
    the pointing overlay use). None if it can't tell (no PyObjC): then the main display is used."""
    q = quartz or _quartz()
    if q is None:
        return None
    try:
        loc = q.CGEventGetLocation(q.CGEventCreate(None))
        display = None
        try:
            err, ids, count = q.CGGetDisplaysWithPoint(loc, 1, None, None)
            if not err and count:
                display = ids[0]
        except Exception:
            pass
        if display is None:
            display = q.CGMainDisplayID()
        b = q.CGDisplayBounds(display)
        left, top = int(round(b.origin.x)), int(round(b.origin.y))
        return (left, top, left + int(round(b.size.width)), top + int(round(b.size.height)))
    except Exception:
        return None


def grab_screen(bbox=None, quartz=None):
    """A picture of the screen (the display in `bbox`, else the main display), as a PIL image.

    `screencapture` writes to a file: it goes in a private temporary folder and is deleted at once,
    never kept. Without Screen Recording permission macOS shows only the wallpaper, so that is
    checked first (and asked for, once)."""
    q = quartz or _quartz()
    if screen_access(q) is False:
        try:
            q.CGRequestScreenCaptureAccess()          # macOS shows its own prompt, once
        except Exception:
            pass
        raise PermissionError(SCREEN_PERMISSION)
    import tempfile
    from PIL import Image
    with tempfile.TemporaryDirectory(prefix="jarvis-screen-") as d:
        f = os.path.join(d, "screen.png")
        cmd = ["screencapture", "-x", "-t", "png"]
        if bbox is not None:
            left, top, right, bottom = (int(v) for v in bbox)
            cmd += ["-R", f"{left},{top},{right - left},{bottom - top}"]
        else:
            cmd += ["-m"]                             # the main display
        cmd.append(f)
        _check(run(cmd, timeout=20), "see the screen")
        if not os.path.exists(f):
            raise PermissionError(SCREEN_PERMISSION)
        with Image.open(f) as img:
            img.load()
            return img.copy()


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
