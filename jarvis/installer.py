"""JARVIS installed from the Windows installer or the Mac app (built by .github/workflows/installers.yml).

How an installer install is laid out:
  - Windows: %LOCALAPPDATA%\\Programs\\JARVIS\\<version>\\ holds JARVIS's files and its own Python
    (runtime\\). Each version gets its own folder, so the one that's running is never overwritten.
    The Start menu and desktop shortcuts point at the newest folder.
  - Mac: JARVIS.app, with JARVIS's files and its own Python inside Contents/Resources.
  - Both: an install.json file next to the jarvis folder says "installer". Settings live in
    ~/.jarvis/settings.cfg, outside the app, so an update or an uninstall never touches them.

Updating (only after the user says yes in the app):
  1. The new installer is downloaded from this project's GitHub release, and its SHA-256 is checked
     against the SHA256SUMS.txt file of the same release. A wrong or missing sum: it's deleted.
  2. A way back is kept: on Windows the old version folder stays; on a Mac the old JARVIS.app is
     copied to ~/.jarvis/updates/previous first.
  3. A small helper (this file, run from the old version) waits for JARVIS to close, installs the new
     version, starts it, and waits for it to say it started (it writes ~/.jarvis/updates/started.json).
  4. If the new version doesn't start within a few minutes, the helper puts the old version back,
     starts it, and JARVIS tells the user what happened.
Nothing else is downloaded or run, and settings.cfg is never read or copied by any of this.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
MARKER = "install.json"
REPO = "CycleWatchDev/JARVIS"
DOWNLOADS = f"https://github.com/{REPO}/releases/download/"
SUMS = "SHA256SUMS.txt"
MAX_BYTES = 4 * 1024 ** 3                  # no installer is anywhere near this big
START_WAIT_S = 240                         # a first start can be slow (macOS checks a new app first)
KEEP_VERSIONS = 2                          # Windows: the running version and the one before it

WINDOWS_ASSET = re.compile(r"^JARVIS-Setup-(\d+\.\d+\.\d+)\.exe$")
MAC_ASSET = re.compile(r"^JARVIS-(\d+\.\d+\.\d+)-mac\.dmg$")


# ------------------------------------------------------------------------------------- what this is

def info(root: Path = ROOT) -> dict | None:
    """The install.json the installer build wrote, or None for a git or ZIP download."""
    try:
        data = json.loads((Path(root) / MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("kind") == "installer" else None


def is_installer(root: Path = ROOT) -> bool:
    return info(root) is not None


def data_dir() -> Path:
    return Path(os.environ.get("JARVIS_DATA_DIR") or Path.home() / ".jarvis").expanduser()


def updates_dir(data: Path | None = None) -> Path:
    return Path(data or data_dir()) / "updates"


def mac_bundle(root: Path = ROOT) -> Path | None:
    """JARVIS.app, when this is the Mac app (root is JARVIS.app/Contents/Resources)."""
    root = Path(root)
    if root.name == "Resources" and root.parent.name == "Contents" and root.parent.parent.suffix == ".app":
        return root.parent.parent
    return None


def runtime_python(root: Path, windowless: bool = False, plat: str | None = None) -> Path:
    plat = plat or sys.platform
    if plat == "win32":
        return Path(root) / "runtime" / ("pythonw.exe" if windowless else "python.exe")
    return Path(root) / "runtime" / "bin" / "python3"


def launch_command(root: Path = ROOT, plat: str | None = None) -> list[str]:
    """How to start the JARVIS app in an installer install, like clicking its icon."""
    plat = plat or sys.platform
    if plat == "darwin":
        bundle = mac_bundle(root)
        if bundle is not None:
            return ["open", "-n", str(bundle)]
    return [str(runtime_python(root, windowless=True, plat=plat)), "-m", "jarvis", "voice"]


def mac_app_name(root: Path = ROOT) -> str:
    """The name macOS shows in Privacy & Security for JARVIS: the app itself, or Terminal."""
    return "JARVIS" if mac_bundle(root) is not None and is_installer(root) else "Terminal"


# ------------------------------------------------------------------------------------- "it started"

def started_file(data: Path | None = None) -> Path:
    return updates_dir(data) / "started.json"


def mark_started(version: str, data: Path | None = None, clock=time.time) -> None:
    """Called once the app's page is up: the helper waiting after an update knows it worked."""
    f = started_file(data)
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"version": str(version), "at": clock()}), encoding="utf-8")
    except OSError:
        pass


def on_start(version: str, root: Path = ROOT, data: Path | None = None, plat: str | None = None,
             point=None, prune=None) -> bool:
    """Called each time the installed app is up. The first time a version starts (by an update or by
    running a newer installer by hand), Windows' sign-in shortcut is pointed at it and version folders
    older than the one before are deleted. Then the update helper is told it started. Returns True
    on a version's first start."""
    plat = plat or sys.platform
    first = started_version(data) != str(version)
    if first and plat == "win32":
        try:
            (point or point_shortcuts)(Path(root))
            others = sorted((d.name for d in Path(root).parent.iterdir()
                             if d.is_dir() and d.name != Path(root).name and re.fullmatch(r"\d+\.\d+\.\d+", d.name)),
                            key=lambda v: tuple(int(x) for x in v.split(".")))
            (prune or prune_versions)(Path(root).parent, keep=[Path(root).name] + others[-1:])
        except Exception:
            log.warning("tidying the installed versions failed", exc_info=True)
    mark_started(version, data)
    return first


def started_version(data: Path | None = None) -> str | None:
    try:
        return str(json.loads(started_file(data).read_text(encoding="utf-8")).get("version") or "") or None
    except (OSError, ValueError, AttributeError):
        return None


def result_file(data: Path | None = None) -> Path:
    return updates_dir(data) / "result.json"


def take_result(data: Path | None = None) -> str | None:
    """What the last update did, in plain words, once (the app shows it, then it's gone)."""
    f = result_file(data)
    try:
        r = json.loads(f.read_text(encoding="utf-8"))
        f.unlink(missing_ok=True)
    except (OSError, ValueError):
        return None
    if not isinstance(r, dict):
        return None
    if r.get("rolled_back"):
        return (f"JARVIS {r.get('to_version')} didn't start, so JARVIS went back to {r.get('from_version')}. "
                "Nothing else changed. Please report it from Settings > Report a problem.")
    if r.get("failed"):
        return f"The update to JARVIS {r.get('to_version')} didn't install, so nothing changed."
    if r.get("ok"):
        return f"JARVIS {r.get('to_version')} is installed."
    return None


# ------------------------------------------------------------------------------------- the download

def release_assets(data: dict) -> list[dict]:
    """A release's files as [{'name', 'url', 'size'}], only ones hosted on this project's releases."""
    out = []
    for a in (data or {}).get("assets") or []:
        if not isinstance(a, dict):
            continue
        url, name = str(a.get("browser_download_url") or ""), str(a.get("name") or "")
        if url.startswith(DOWNLOADS) and name and "/" not in name and "\\" not in name:
            out.append({"name": name, "url": url, "size": int(a.get("size") or 0)})
    return out


def pick_asset(assets: list[dict], version: str, plat: str | None = None) -> dict | None:
    """The installer for this computer and that version (and nothing else)."""
    plat = plat or sys.platform
    pat = WINDOWS_ASSET if plat == "win32" else MAC_ASSET if plat == "darwin" else None
    if pat is None:
        return None
    for a in assets:
        m = pat.match(a["name"])
        if m and m.group(1) == version:
            return a
    return None


def parse_sums(text: str) -> dict[str, str]:
    """SHA256SUMS.txt ('<64 hex>  <name>' per line) -> {name: sum}."""
    out = {}
    for line in str(text or "").splitlines():
        m = re.fullmatch(r"\s*([0-9a-fA-F]{64})\s+\*?(\S+)\s*", line)
        if m:
            out[m.group(2)] = m.group(1).lower()
    return out


def _get():
    import requests
    return requests.get


HEADERS = {"User-Agent": "JARVIS-update"}


def download(asset: dict, assets: list[dict], dest_dir: Path, get=None, progress=None) -> Path:
    """Downloads the installer into dest_dir and checks it. Returns its path; raises ValueError with
    plain words when anything is off (the partial file is deleted)."""
    get = get or _get()
    sums = next((a for a in assets if a["name"] == SUMS), None)
    if sums is None:
        raise ValueError("This release has no checksum file, so JARVIS won't install it.")
    r = get(sums["url"], timeout=30, headers=HEADERS)
    if getattr(r, "status_code", 200) != 200:
        raise ValueError("Couldn't download the checksum file. Try again later.")
    want = parse_sums(r.text).get(asset["name"])
    if not want:
        raise ValueError("The checksum file doesn't list this installer, so JARVIS won't install it.")
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / asset["name"]
    part = out.with_name(out.name + ".part")
    h, size = hashlib.sha256(), 0
    try:
        with get(asset["url"], timeout=60, headers=HEADERS, stream=True) as resp:
            if getattr(resp, "status_code", 200) != 200:
                raise ValueError("The download didn't start. Try again later.")
            with open(part, "wb") as f:
                for chunk in resp.iter_content(chunk_size=1 << 20):
                    if not chunk:
                        continue
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise ValueError("The download was far too big, so it was stopped.")
                    h.update(chunk)
                    f.write(chunk)
                    if progress and asset.get("size"):
                        progress(min(1.0, size / asset["size"]))
        if asset.get("size") and size != asset["size"]:
            raise ValueError("The download was cut short. Try again.")
        if h.hexdigest() != want:
            raise ValueError("The download didn't match its checksum, so it was deleted.")
        part.replace(out)
        return out
    except ValueError:
        part.unlink(missing_ok=True)
        raise
    except Exception as exc:
        part.unlink(missing_ok=True)
        raise ValueError("The download didn't finish (no internet?). Nothing was changed.") from exc


# ------------------------------------------------------------------------------------- the plan

@dataclass
class Plan:
    """Everything the helper needs, written to ~/.jarvis/updates/plan.json."""
    platform: str
    old_version: str
    new_version: str
    old_root: str          # Windows: the old version folder; Mac: .../JARVIS.app/Contents/Resources
    installer: str         # the checked .exe or .dmg
    data: str              # ~/.jarvis
    pid: int               # the JARVIS that has to close first
    previous: str = ""     # Mac: the copy of the old JARVIS.app

    def save(self) -> Path:
        f = updates_dir(Path(self.data)) / "plan.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(asdict(self), indent=1), encoding="utf-8")
        return f

    @classmethod
    def load(cls, path: Path) -> "Plan":
        return cls(**json.loads(Path(path).read_text(encoding="utf-8")))

    @property
    def app_path(self) -> Path:
        """Mac: where JARVIS.app lives (and goes back to)."""
        return Path(self.old_root).parent.parent

    @property
    def new_root(self) -> Path:
        """Windows: the new version's folder, next to the old one."""
        return Path(self.old_root).parent / self.new_version


def prepare(plan: Plan, copy=None) -> Plan:
    """Keeps a way back before anything changes. Mac: copies JARVIS.app to ~/.jarvis/updates/previous
    (ditto keeps the app's links and permissions). Windows: nothing to copy, the old folder stays."""
    if plan.platform == "darwin":
        prev = updates_dir(Path(plan.data)) / "previous" / plan.app_path.name
        if prev.exists():
            shutil.rmtree(prev)
        prev.parent.mkdir(parents=True, exist_ok=True)
        (copy or _ditto)(plan.app_path, prev)
        plan.previous = str(prev)
    return plan


def _ditto(src: Path, dst: Path) -> None:
    subprocess.run(["ditto", str(src), str(dst)], check=True, capture_output=True, timeout=900)


def helper_command(plan_file: Path, plan: Plan) -> tuple[list[str], Path]:
    """The helper runs from the version that stays put: the old Windows folder, or the Mac copy."""
    if plan.platform == "darwin":
        res = Path(plan.previous) / "Contents" / "Resources"
        return [str(runtime_python(res, plat="darwin")), "-m", "jarvis.installer", "--finish", str(plan_file)], res
    root = Path(plan.old_root)
    return [str(runtime_python(root, windowless=True, plat="win32")), "-m", "jarvis.installer", "--finish",
            str(plan_file)], root


def start_helper(plan: Plan, popen=subprocess.Popen) -> bool:
    cmd, cwd = helper_command(plan.save(), plan)
    flags = 0
    if plan.platform == "win32":
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    try:
        popen(cmd, cwd=str(cwd), creationflags=flags, start_new_session=plan.platform != "win32",
              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        log.warning("couldn't start the update helper", exc_info=True)
        return False


# ------------------------------------------------------------------------------------- the helper

class Ops:
    """What the helper does to the computer. Tests replace each step."""

    def __init__(self, plan: Plan):
        self.plan = plan

    def wait_closed(self, pid: int, limit_s: float = 120.0) -> None:
        import psutil
        end = time.monotonic() + limit_s
        while time.monotonic() < end and psutil.pid_exists(pid):
            time.sleep(0.5)
        time.sleep(1.0)

    def install(self) -> bool:
        p = self.plan
        try:
            if p.platform == "win32":
                r = subprocess.run([p.installer, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], timeout=1800)
                return r.returncode == 0 and runtime_python(p.new_root, plat="win32").exists()
            mnt = Path(p.data) / "updates" / "mnt"
            mnt.mkdir(parents=True, exist_ok=True)
            subprocess.run(["hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", str(mnt), p.installer],
                           check=True, capture_output=True, timeout=300)
            try:
                if p.app_path.exists():
                    shutil.rmtree(p.app_path)
                subprocess.run(["ditto", str(mnt / p.app_path.name), str(p.app_path)], check=True,
                               capture_output=True, timeout=900)
            finally:
                subprocess.run(["hdiutil", "detach", str(mnt), "-force"], capture_output=True, timeout=120)
            return (p.app_path / "Contents" / "Resources" / MARKER).exists()
        except (OSError, subprocess.SubprocessError):
            log.warning("installing the update failed", exc_info=True)
            return False

    def start_new(self) -> None:
        p = self.plan
        if p.platform == "win32":
            _start(launch_command(p.new_root, plat="win32"), p.new_root)
        else:
            _start(["open", "-n", str(p.app_path)], Path(p.data))

    def start_old(self) -> None:
        p = self.plan
        if p.platform == "win32":
            _start(launch_command(Path(p.old_root), plat="win32"), Path(p.old_root))
        else:
            _start(["open", "-n", str(p.app_path)], Path(p.data))

    def started(self, version: str) -> bool:
        return started_version(Path(self.plan.data)) == version

    def stop_new(self) -> None:
        """Ends the new JARVIS if it's running but never said it started (stuck)."""
        import psutil
        p = self.plan
        where = str(p.new_root if p.platform == "win32" else p.app_path).lower()
        for proc in psutil.process_iter(["exe"]):
            try:
                if (proc.info.get("exe") or "").lower().startswith(where) and proc.pid != os.getpid():
                    proc.kill()
            except (psutil.Error, OSError):
                pass
        time.sleep(2.0)

    def restore(self) -> bool:
        """Puts the old version back. Windows: the shortcuts point at the old folder again. Mac: the
        copy goes back to where JARVIS.app was."""
        p = self.plan
        try:
            if p.platform == "win32":
                point_shortcuts(Path(p.old_root))
                return True
            if p.app_path.exists():
                shutil.rmtree(p.app_path)
            subprocess.run(["ditto", p.previous, str(p.app_path)], check=True, capture_output=True, timeout=900)
            return True
        except (OSError, subprocess.SubprocessError):
            log.warning("putting the old version back failed", exc_info=True)
            return False

    def tidy(self) -> None:
        """After a good start: Windows keeps the new folder and the one before it, and fixes the
        sign-in shortcut; the downloaded installer is deleted."""
        p = self.plan
        if p.platform == "win32":
            point_shortcuts(p.new_root)
            prune_versions(p.new_root.parent, keep=[p.new_version, p.old_version])
        Path(p.installer).unlink(missing_ok=True)


def _start(cmd: list[str], cwd: Path) -> None:
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) \
        if sys.platform == "win32" else 0
    subprocess.Popen(cmd, cwd=str(cwd), creationflags=flags, start_new_session=sys.platform != "win32",
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _write_result(plan: Plan, **r) -> dict:
    out = {"from_version": plan.old_version, "to_version": plan.new_version, **r}
    f = result_file(Path(plan.data))
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(out), encoding="utf-8")
    except OSError:
        pass
    return out


def finish(plan: Plan, ops: Ops | None = None, wait_s: float = START_WAIT_S, poll_s: float = 2.0,
           clock=time.monotonic, sleep=time.sleep) -> dict:
    """The helper: install, start, and go back if the new version never says it started."""
    ops = ops or Ops(plan)
    ops.wait_closed(plan.pid)
    started_file(Path(plan.data)).unlink(missing_ok=True)
    if not ops.install():
        ops.restore()
        ops.start_old()
        return _write_result(plan, failed=True)
    ops.start_new()
    end = clock() + wait_s
    while clock() < end:
        if ops.started(plan.new_version):
            ops.tidy()
            return _write_result(plan, ok=True)
        sleep(poll_s)
    log.warning("JARVIS %s didn't start; going back to %s", plan.new_version, plan.old_version)
    ops.stop_new()
    ops.restore()
    ops.start_old()
    return _write_result(plan, rolled_back=True)


# ------------------------------------------------------------------------------------- Windows folders

def _ps_quote(s) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def shortcut_files() -> list[Path]:
    """The JARVIS shortcuts the installer (or Settings) may have made: Start menu, desktop, sign-in."""
    appdata = Path(os.environ.get("APPDATA", ""))
    progs = appdata / "Microsoft" / "Windows" / "Start Menu" / "Programs"
    out = [progs / "JARVIS.lnk", progs / "Startup" / "JARVIS.lnk"]
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    out += [home / "Desktop" / "JARVIS.lnk", home / "OneDrive" / "Desktop" / "JARVIS.lnk"]
    return out


def shortcut_script(version_root: Path, files: list[Path]) -> str:
    """PowerShell that points each existing shortcut at one version folder's JARVIS."""
    exe = runtime_python(version_root, windowless=True, plat="win32")
    ico = Path(version_root) / "claude_page" / "jarvis-icon.ico"
    parts = []
    for f in files:
        parts.append(f"if (Test-Path -LiteralPath {_ps_quote(f)}) {{"
                     f"$s=$w.CreateShortcut({_ps_quote(f)});$s.TargetPath={_ps_quote(exe)};"
                     f"$s.Arguments='-m jarvis voice';$s.WorkingDirectory={_ps_quote(version_root)};"
                     f"$s.IconLocation={_ps_quote(str(ico) + ',0')};$s.Save()}}")
    return "$w=New-Object -ComObject WScript.Shell;" + ";".join(parts)


def point_shortcuts(version_root: Path, run=subprocess.run, files: list[Path] | None = None) -> None:
    run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
         shortcut_script(version_root, files if files is not None else shortcut_files())],
        capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def prune_versions(parent: Path, keep: list[str]) -> list[str]:
    """Deletes old version folders (only folders named like 1.2.3 that hold an install.json)."""
    gone = []
    for d in Path(parent).iterdir() if Path(parent).is_dir() else []:
        if d.is_dir() and re.fullmatch(r"\d+\.\d+\.\d+", d.name) and d.name not in keep and is_installer(d):
            shutil.rmtree(d, ignore_errors=True)
            gone.append(d.name)
    return sorted(gone)


# ------------------------------------------------------------------------------------- run as the helper

if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--finish":
        try:
            from jarvis.logs import setup_logging      # the helper's notes go to JARVIS's own log
            setup_logging(data_dir())
        except Exception:
            pass
        result = finish(Plan.load(Path(sys.argv[2])))
        sys.exit(0 if result.get("ok") else 1)
    sys.exit(2)
