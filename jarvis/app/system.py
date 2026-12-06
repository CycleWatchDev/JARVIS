"""What the app's Computer card and sidebar show: live stats, the user's apps, recent files, downloads
and open windows. Everything here is read from this laptop only.

The page never hands us a path or a window handle: it gets lists with ids, and asks to open an id.
So nothing the page shows (an email subject, a file name) can make us open something else."""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

_CACHE: dict[str, tuple[float, list]] = {}


def _cached(key: str, seconds: float, build):
    hit = _CACHE.get(key)
    if hit and time.monotonic() - hit[0] < seconds:
        return hit[1]
    value = build()
    _CACHE[key] = (time.monotonic(), value)
    return value


# --------------------------------------------------------------------------------------- live stats

def wifi() -> dict:
    """{'connected': bool, 'name': str, 'signal': int} from `netsh wlan show interfaces`."""
    if sys.platform != "win32":
        return {"connected": False, "name": "", "signal": 0}
    try:
        out = subprocess.run(["netsh", "wlan", "show", "interfaces"], capture_output=True, text=True,
                             timeout=4, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except Exception:
        return {"connected": False, "name": "", "signal": 0}
    return parse_netsh(out)


def parse_netsh(out: str) -> dict:
    info: dict[str, str] = {}
    for line in out.splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            info.setdefault(k.strip().lower(), v.strip())
    state = info.get("state", "").lower()
    try:
        signal = int(info.get("signal", "0").rstrip("%"))
    except ValueError:
        signal = 0
    return {"connected": state == "connected", "name": info.get("ssid", "") if state == "connected" else "",
            "signal": signal}


def stats() -> dict:
    import psutil
    out = {"cpu": round(psutil.cpu_percent(interval=0.25)), "memory": round(psutil.virtual_memory().percent)}
    try:
        b = psutil.sensors_battery()
        out["battery"] = None if b is None else {"percent": round(b.percent), "plugged": bool(b.power_plugged)}
    except Exception:
        out["battery"] = None
    try:
        d = psutil.disk_usage(os.environ.get("SystemDrive", "C:") + "\\")
        out["disk_free_gb"] = round(d.free / 1e9)
    except Exception:
        out["disk_free_gb"] = None
    out["uptime_h"] = round((time.time() - psutil.boot_time()) / 3600, 1)
    out["wifi"] = _cached("wifi", 15, wifi)
    return out


# --------------------------------------------------------------------------------------- apps

def _start_menu_dirs() -> list[Path]:
    dirs = [Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
            Path(os.environ.get("PROGRAMDATA", "C:/ProgramData")) / "Microsoft/Windows/Start Menu/Programs"]
    return [d for d in dirs if d.is_dir()]


SKIP_WORDS = ("uninstall", "readme", "help", "documentation", "release notes", "website", "license")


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
    return _cached("apps", 300, find_apps)


# --------------------------------------------------------------------------------------- files

def recent_files(limit: int = 30, folder: Path | None = None) -> list[dict]:
    """Recently opened files (Windows' Recent folder), newest first: {'id', 'name', 'when', 'path'}."""
    folder = folder or Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Recent"
    if not folder.is_dir():
        return []
    items = []
    for p in folder.glob("*.lnk"):
        name = p.stem
        if "." not in name:            # folders and drives have no extension: files only
            continue
        try:
            items.append((p.stat().st_mtime, name, str(p)))
        except OSError:
            continue
    items.sort(reverse=True)
    return [{"id": i, "name": n, "when": m, "path": path} for i, (m, n, path) in enumerate(items[:limit])]


def downloads(limit: int = 25, folder: Path | None = None) -> list[dict]:
    folder = folder or Path.home() / "Downloads"
    if not folder.is_dir():
        return []
    items = []
    for p in folder.iterdir():
        if p.name.startswith(".") or p.suffix.lower() in (".tmp", ".crdownload", ".part", ".ini"):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        items.append((st.st_mtime, p.name, str(p), st.st_size if p.is_file() else None))
    items.sort(reverse=True)
    return [{"id": i, "name": n, "when": m, "size": s, "path": path}
            for i, (m, n, path, s) in enumerate(items[:limit])]


def open_path(path: str) -> None:
    os.startfile(path)                                   # noqa: S606  (the user clicked it)


def show_in_folder(path: str) -> None:
    subprocess.Popen(["explorer", "/select,", path])


# --------------------------------------------------------------------------------------- windows

def open_windows() -> list[dict]:
    """Visible top-level windows with a title: {'id', 'title', 'hwnd'}."""
    if sys.platform != "win32":
        return []
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    found: list[tuple[int, str]] = []
    GWL_EXSTYLE, WS_EX_TOOLWINDOW = -20, 0x80

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):   # 4 = GW_OWNER
            return True
        if user32.GetWindowLongW(hwnd, GWL_EXSTYLE) & WS_EX_TOOLWINDOW:
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            title = buf.value.strip()
            if title and title not in ("Program Manager", "Windows Input Experience") \
                    and not title.startswith("J.A.R.V.I.S"):
                found.append((hwnd, title))
        return True

    user32.EnumWindows(cb, 0)
    return [{"id": i, "title": t, "hwnd": h} for i, (h, t) in enumerate(found[:40])]


def focus_window(hwnd: int) -> bool:
    import ctypes
    user32 = ctypes.windll.user32
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)                       # SW_RESTORE
    return bool(user32.SetForegroundWindow(hwnd))


def lock_laptop() -> None:
    import ctypes
    ctypes.windll.user32.LockWorkStation()


# --------------------------------------------------------------------------------------- monitors

def cursor_monitor() -> tuple[int, int, int, int] | None:
    """Work area (left, top, right, bottom) of the monitor the mouse is on, in the same scaled units
    the app's windows use (so 200% display scaling halves the pixel numbers)."""
    if sys.platform != "win32":
        return None
    import ctypes
    from ctypes import wintypes

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                    ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
    user32 = ctypes.windll.user32
    pt = wintypes.POINT()
    if not user32.GetCursorPos(ctypes.byref(pt)):
        return None
    user32.MonitorFromPoint.restype = wintypes.HMONITOR
    mon = user32.MonitorFromPoint(pt, 2)                 # MONITOR_DEFAULTTONEAREST
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if not user32.GetMonitorInfoW(mon, ctypes.byref(mi)):
        return None
    r = mi.rcWork
    scale = 1.0
    try:
        dx, dy = wintypes.UINT(), wintypes.UINT()
        if ctypes.windll.shcore.GetDpiForMonitor(mon, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0:
            scale = dx.value / 96.0
    except Exception:
        pass
    # window positions are in scaled (logical) units on high-DPI screens
    return tuple(int(round(v / scale)) for v in (r.left, r.top, r.right, r.bottom))
