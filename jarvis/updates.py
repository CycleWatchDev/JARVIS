"""Tells you when a new JARVIS is out, and installs it when you say so.

Once a day (and when JARVIS starts, if a day has passed) it asks GitHub for the newest official
release of CycleWatchDev/JARVIS. Nothing about you is sent: it's a plain request for public release
info. A newer one shows a notification (once per version) and a banner in the app.

Installing only happens on a click and a "yes" in the app:
  - a git download: `git pull --ff-only`, then the requirements again if they changed;
  - a ZIP download: the release page opens, since there's nothing to pull;
  - the Windows installer or the Mac app: the new installer is downloaded and checked, then installed
    with a way back to this version if the new one doesn't start (jarvis/installer.py).
It never overwrites changes you made to JARVIS's files, and never touches settings.cfg (git ignores it).
Afterwards a restart picks up the new code: JARVIS starts its own Start script once it has closed.
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import __version__

log = logging.getLogger(__name__)

REPO = "CycleWatchDev/JARVIS"
LATEST_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
EVERY_S = 20 * 3600                       # "once a day", a little early so it doesn't drift later
ROOT = Path(__file__).resolve().parent.parent
REQUIREMENTS = ("requirements.txt", "requirements-voice.txt")


def parse_version(text: str) -> tuple[int, ...] | None:
    """'v1.2.3' or '1.2' -> (1, 2, 3) / (1, 2, 0). Anything else (a pre-release, junk) -> None."""
    m = re.fullmatch(r"\s*v?(\d+)\.(\d+)(?:\.(\d+))?\s*", str(text or ""))
    if not m:
        return None
    return tuple(int(x or 0) for x in m.groups())


def is_newer(latest: str, current: str = __version__) -> bool:
    a, b = parse_version(latest), parse_version(current)
    return a is not None and b is not None and a > b


def _plain(text: str, limit: int = 600) -> str:
    """Release notes as plain text for a banner: no markdown marks, no links' addresses."""
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", str(text or ""))       # [words](link) -> words
    t = re.sub(r"(?m)^\s{0,3}#{1,6}\s*", "", t)                          # headings
    t = re.sub(r"(?m)^\s*[-*+]\s+", "• ", t)                             # bullets
    t = t.replace("**", "").replace("__", "").replace("`", "")
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    return t if len(t) <= limit else t[: limit - 1].rstrip() + "…"


def _safe_page(url: str) -> str:
    """Only ever this project's own release pages."""
    url = str(url or "")
    return url if url.startswith(f"https://github.com/{REPO}/releases/") else RELEASES_PAGE


def fetch_latest(get=None, timeout: float = 6.0) -> dict | None:
    """GitHub's newest release as {'version', 'title', 'notes', 'url'}; None when it can't be read."""
    if get is None:
        import requests
        get = requests.get
    try:
        r = get(LATEST_URL, timeout=timeout,
                headers={"Accept": "application/vnd.github+json", "User-Agent": "JARVIS-update-check"})
        if getattr(r, "status_code", 200) != 200:
            return None
        data = r.json()
    except Exception as exc:
        log.info("update check skipped: %s", type(exc).__name__)
        return None
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        return None
    tag = str(data.get("tag_name") or "")
    if parse_version(tag) is None:
        return None
    version = ".".join(str(n) for n in parse_version(tag))
    out = {"version": version, "title": _plain(data.get("name") or f"JARVIS {version}", 80),
           "notes": _plain(data.get("body") or ""), "url": _safe_page(data.get("html_url"))}
    from .installer import release_assets
    assets = release_assets(data)
    if assets:                                    # the installers on the release (only its own files)
        out["assets"] = assets
    return out


def install_kind(root: Path = ROOT) -> str:
    """'installer' for the Windows installer or the Mac app, 'git' when JARVIS was downloaded with git
    (and git is here), else 'zip'."""
    from .installer import is_installer
    if is_installer(root):
        return "installer"
    return "git" if (Path(root) / ".git").exists() and shutil.which("git") else "zip"


class Checker:
    """Remembers when it last asked and what it already told you, in ~/.jarvis/update_check.json."""

    def __init__(self, data_dir: Path, fetch=None, notify=None, clock=time.time,
                 current: str = __version__):
        self.file = Path(data_dir) / "update_check.json"
        self.fetch, self.notify, self.clock, self.current = fetch, notify, clock, current
        self.available: dict | None = None
        try:
            self.state = json.loads(self.file.read_text(encoding="utf-8"))
            if not isinstance(self.state, dict):
                self.state = {}
        except (OSError, ValueError):
            self.state = {}
        seen = self.state.get("latest")
        if isinstance(seen, dict) and is_newer(str(seen.get("version")), current):
            self.available = seen                     # known from an earlier check: no need to ask again

    def _save(self) -> None:
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            self.file.write_text(json.dumps(self.state), encoding="utf-8")
        except OSError:
            pass

    def due(self) -> bool:
        return self.clock() - float(self.state.get("last", 0) or 0) >= EVERY_S

    def check(self, force: bool = False) -> dict | None:
        """Asks GitHub if it's time (or forced). Returns the newer release, if there is one."""
        if not force and not self.due():
            return self.available
        latest = (self.fetch or fetch_latest)()
        self.state["last"] = self.clock()
        if latest is None:                            # offline or GitHub busy: try again next time
            self._save()
            return self.available
        if is_newer(latest["version"], self.current):
            self.available = latest
            self.state["latest"] = latest
            if self.state.get("notified") != latest["version"] and self.notify:
                try:
                    self.notify(f"JARVIS {latest['version']} is out", latest["title"])
                except Exception:
                    log.warning("update notification failed", exc_info=True)
                self.state["notified"] = latest["version"]
        else:
            self.available = None
            self.state.pop("latest", None)
        self._save()
        return self.available

    def dismiss(self) -> None:
        if self.available:
            self.state["dismissed"] = self.available["version"]
            self._save()

    def info(self) -> dict:
        """What the app shows: the update (unless you hid this version) and how it would install."""
        a = self.available
        shown = a if a and self.state.get("dismissed") != a["version"] else None
        return {"current": self.current, "update": shown, "kind": install_kind()}


def _run(cmd: list[str], cwd: Path, timeout: float = 600) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def apply_update(root: Path = ROOT, run=_run, python: str = sys.executable) -> dict:
    """Installs the newest JARVIS into a git download. Only called after you said yes in the app.

    Returns {'ok': bool, 'message': str, 'restart': bool}."""
    root = Path(root)
    if install_kind(root) != "git":
        return {"ok": False, "restart": False, "message": "This copy of JARVIS was downloaded as a ZIP, "
                "so it can't update itself. Download the new version from the release page."}
    try:
        changed = run(["git", "status", "--porcelain", "--untracked-files=no"], root)
        if changed.returncode != 0:
            return {"ok": False, "restart": False, "message": "Couldn't read this JARVIS folder with git."}
        if changed.stdout.strip():
            return {"ok": False, "restart": False, "message": "Some of JARVIS's own files were changed on "
                    "this computer, so the update would overwrite them. Nothing was changed."}
        before = run(["git", "rev-parse", "HEAD"], root).stdout.strip()
        pulled = run(["git", "pull", "--ff-only", "-q"], root, timeout=180)
        if pulled.returncode != 0:
            log.warning("update: git pull failed: %s", (pulled.stderr or "")[-400:])
            return {"ok": False, "restart": False, "message": "The download didn't work (no internet, "
                    "or this copy has drifted from GitHub). Nothing was changed."}
        after = run(["git", "rev-parse", "HEAD"], root).stdout.strip()
        if before == after:
            return {"ok": True, "restart": False, "message": "JARVIS is already up to date."}
        names = run(["git", "diff", "--name-only", before, after], root).stdout.split()
        if any(n in REQUIREMENTS for n in names):
            for req in REQUIREMENTS:
                if not (root / req).exists():
                    continue
                r = run([python, "-m", "uv", "pip", "install", "--python", python, "-q", "-r", req], root)
                if r.returncode != 0:
                    r = run([python, "-m", "pip", "install", "-q", "-r", req], root)
                if r.returncode != 0:
                    log.warning("update: installing %s failed: %s", req, (r.stderr or "")[-400:])
                    return {"ok": False, "restart": True, "message": "JARVIS downloaded the update, but "
                            "installing its new parts failed. Run the Setup script again to finish."}
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("update failed: %s", type(exc).__name__)
        return {"ok": False, "restart": False, "message": "The update couldn't run on this computer."}
    log.info("updated JARVIS %s -> %s", before[:8], after[:8])
    return {"ok": True, "restart": True, "message": "Update installed. Restart JARVIS to use it."}


def download_installer(update: dict, data_dir: Path, root: Path = ROOT, get=None, copy=None,
                       pid: int | None = None, current: str = __version__):
    """Installer installs, after the user said yes: downloads and checks the new installer and keeps a
    way back. Returns (Plan or None, {'ok', 'message', 'restart'}). Nothing is installed yet: the
    helper does that once JARVIS closes (update_restart)."""
    from . import installer
    if "/AppTranslocation/" in Path(root).as_posix():         # a Mac app opened straight from Downloads (read-only)
        return None, {"ok": False, "restart": False, "message": "Move JARVIS to the Applications folder "
                      "first (drag it there in Finder), open it from there, then update."}
    asset = installer.pick_asset(update.get("assets") or [], str(update.get("version") or ""))
    if asset is None:
        return None, {"ok": False, "restart": False, "message": "This release has no installer for this "
                      "computer yet. Try again later, or download it from the release page."}
    try:
        path = installer.download(asset, update["assets"], installer.updates_dir(data_dir), get=get)
        plan = installer.Plan(platform=sys.platform, old_version=current, new_version=update["version"],
                              old_root=str(Path(root)), installer=str(path), data=str(data_dir),
                              pid=pid or os.getpid())
        installer.prepare(plan, copy=copy)
    except ValueError as exc:
        return None, {"ok": False, "restart": False, "message": str(exc)}
    except (OSError, subprocess.SubprocessError):
        log.warning("update: keeping a copy of this version failed", exc_info=True)
        return None, {"ok": False, "restart": False, "message": "Couldn't keep a copy of this version to "
                      "go back to, so the update was stopped. Nothing was changed."}
    return plan, {"ok": True, "restart": True, "installer": True,
                  "message": f"JARVIS {update['version']} is downloaded and checked."}


def start_script(root: Path = ROOT) -> Path:
    return Path(root) / ("Start JARVIS.bat" if sys.platform == "win32" else "Start JARVIS.command")


def relaunch_after_exit(root: Path = ROOT, pid: int | None = None, popen=subprocess.Popen) -> bool:
    """Starts a small helper that waits for this JARVIS to close, then opens the Start script again
    (a fresh window, like a double-click). The helper is this file run on its own."""
    pid = pid or os.getpid()
    from .installer import is_installer
    if is_installer(root):                            # the installer's copy has no Start script
        script = Path(root) / "install.json"
    else:
        script = start_script(root)
    if not script.exists():
        return False
    flags = 0
    if sys.platform == "win32":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    try:
        popen([sys.executable, "-m", "jarvis.updates", "--relaunch", str(pid), str(script)],
              cwd=str(root), creationflags=flags, start_new_session=sys.platform != "win32",
              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        log.warning("couldn't start the restart helper", exc_info=True)
        return False


def _wait_then_open(pid: int, script: Path, limit_s: float = 90.0) -> int:
    import psutil
    end = time.monotonic() + limit_s
    while time.monotonic() < end and psutil.pid_exists(pid):
        time.sleep(0.5)
    time.sleep(1.0)                                   # let the old copy's lock go
    if script.name == "install.json":                 # an installer install: start it like its icon
        from .installer import launch_command
        subprocess.Popen(launch_command(script.parent), cwd=str(script.parent))
        return 0
    if sys.platform == "win32":
        os.startfile(str(script))                     # a new console window, like a double-click
    else:
        subprocess.Popen(["open", str(script)])       # Terminal opens and runs it
    return 0


if __name__ == "__main__":                            # the restart helper (relaunch_after_exit)
    if len(sys.argv) == 4 and sys.argv[1] == "--relaunch":
        sys.exit(_wait_then_open(int(sys.argv[2]), Path(sys.argv[3])))
    sys.exit(2)
