"""The JARVIS app icon (an arc reactor in cyan) and the Desktop / Start menu shortcuts.

The icon is drawn here with Pillow, so there is no image file to license. `python -m jarvis shortcuts`
writes jarvis.ico to ~/.jarvis and adds "JARVIS" to the Desktop and the Start menu. The shortcuts run
pythonw (no console window). Clicking one while JARVIS is already running brings its window up.
"""
from __future__ import annotations

import math
import os
import subprocess
import sys
from pathlib import Path

APP_ID = "JacksonCoderWins.JARVIS"          # groups the window and the pinned icon on the taskbar
SIZES = (16, 24, 32, 48, 64, 128, 256)
ICON_VERSION = 1
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def draw(size: int = 256):
    """An arc reactor on a dark rounded tile, as an RGBA Pillow image."""
    from PIL import Image, ImageDraw, ImageFilter
    s = 4 * size                                   # draw big, then shrink for clean edges
    c = s / 2
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, s - 1, s - 1), radius=int(s * 0.22), fill=(4, 12, 18, 255))

    glow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    g = ImageDraw.Draw(glow)
    r = s * 0.30
    g.ellipse((c - r, c - r, c + r, c + r), fill=(79, 209, 255, 150))
    img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(s * 0.08)))

    cyan, hi, dim = (79, 209, 255, 255), (200, 246, 255, 255), (40, 120, 160, 255)
    def ring(rad, width, col):
        d.ellipse((c - rad, c - rad, c + rad, c + rad), outline=col, width=max(1, int(width)))
    ring(s * 0.40, s * 0.035, cyan)                # outer ring
    ring(s * 0.335, s * 0.012, dim)
    # ten coil segments between the rings
    for k in range(10):
        a0 = k * 36 + 5
        d.arc((c - s * 0.30, c - s * 0.30, c + s * 0.30, c + s * 0.30), a0, a0 + 26,
              fill=cyan, width=int(s * 0.06))
    # three spokes from the core (the classic triangle)
    for k in range(3):
        a = math.radians(-90 + k * 120)
        x0, y0 = c + math.cos(a) * s * 0.12, c + math.sin(a) * s * 0.12
        x1, y1 = c + math.cos(a) * s * 0.25, c + math.sin(a) * s * 0.25
        d.line((x0, y0, x1, y1), fill=hi, width=int(s * 0.025))
    ring(s * 0.13, s * 0.03, hi)
    core = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ImageDraw.Draw(core).ellipse((c - s * 0.10, c - s * 0.10, c + s * 0.10, c + s * 0.10), fill=(235, 252, 255, 255))
    img.alpha_composite(core.filter(ImageFilter.GaussianBlur(s * 0.012)))
    return img.resize((size, size), Image.LANCZOS)


def icon_path(data_dir: Path | None = None) -> Path:
    base = Path(data_dir) if data_dir else Path(os.path.expanduser("~")) / ".jarvis"
    return base / f"jarvis-v{ICON_VERSION}.ico"


def ensure_icon(data_dir: Path | None = None) -> Path:
    p = icon_path(data_dir)
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        big = draw(256)
        tmp = p.with_suffix(".tmp")
        big.save(tmp, format="ICO", sizes=[(n, n) for n in SIZES])
        tmp.replace(p)
    return p


def icns_path(data_dir: Path | None = None) -> Path:
    base = Path(data_dir) if data_dir else Path(os.path.expanduser("~")) / ".jarvis"
    return base / f"jarvis-v{ICON_VERSION}.icns"


def ensure_icns(data_dir: Path | None = None) -> Path:
    """The Mac's icon file (.icns, every size up to 1024), drawn like the Windows one."""
    p = icns_path(data_dir)
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        draw(1024).save(tmp, format="ICNS")
        tmp.replace(p)
    return p


def mac_name_and_icon(data_dir: Path | None = None, appkit=None, foundation=None, on_main=None) -> bool:
    """On a Mac: "JARVIS" instead of "Python" in the menu bar, and the arc reactor in the Dock.
    The name must be set before the Cocoa app starts; the icon is set on the main thread. Any
    failure leaves Python's own name and icon (nothing else depends on them)."""
    try:
        if foundation is None:
            import Foundation as foundation
        info = foundation.NSBundle.mainBundle().infoDictionary()
        if info is not None:
            info["CFBundleName"] = "JARVIS"
        if appkit is None:
            import AppKit as appkit
        path = str(ensure_icns(data_dir))

        def set_icon():
            img = appkit.NSImage.alloc().initWithContentsOfFile_(path)
            if img is not None:
                appkit.NSApplication.sharedApplication().setApplicationIconImage_(img)
        if on_main is None:
            from PyObjCTools.AppHelper import callAfter as on_main
        on_main(set_icon)
        return True
    except Exception:
        return False


def launcher() -> tuple[Path, str]:
    """pythonw from the project's virtual environment, so no console window opens."""
    exe = PROJECT_ROOT / ".venv" / "Scripts" / "pythonw.exe"
    if not exe.exists():
        exe = Path(sys.executable).with_name("pythonw.exe")
    return exe, "-m jarvis voice"


def shortcut_paths() -> list[Path]:
    if sys.platform != "win32":
        return []                    # Windows shortcuts (.lnk); a Mac uses Start JARVIS.command and the Dock
    out = []
    try:
        desk = subprocess.run(["powershell", "-NoProfile", "-Command", "[Environment]::GetFolderPath('Desktop')"],
                              capture_output=True, text=True, timeout=20).stdout.strip()
        if desk:
            out.append(Path(desk) / "JARVIS.lnk")
    except Exception:
        pass
    out.append(Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs/JARVIS.lnk")
    return out


def _ps_quote(s: str) -> str:
    return "'" + str(s).replace("'", "''") + "'"


def make_shortcut(lnk: Path, ico: Path) -> None:
    if sys.platform != "win32":
        raise OSError("Windows shortcuts can only be made on Windows.")
    exe, args = launcher()
    lnk.parent.mkdir(parents=True, exist_ok=True)
    ps = ("$s=(New-Object -ComObject WScript.Shell).CreateShortcut(" + _ps_quote(lnk) + ");"
          f"$s.TargetPath={_ps_quote(exe)};$s.Arguments={_ps_quote(args)};"
          f"$s.WorkingDirectory={_ps_quote(PROJECT_ROOT)};$s.IconLocation={_ps_quote(str(ico) + ',0')};"
          "$s.Description='J.A.R.V.I.S., your voice assistant';$s.WindowStyle=1;$s.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, timeout=30, check=True)
    _set_app_id(lnk)


def _set_app_id(lnk: Path) -> None:
    """Tags the shortcut with APP_ID so a pinned icon and the open window share one taskbar button."""
    try:
        import pythoncom
        from win32com.propsys import propsys, pscon
        store = propsys.SHGetPropertyStoreFromParsingName(str(lnk), None, 2)  # GPS_READWRITE
        store.SetValue(pscon.PKEY_AppUserModel_ID, propsys.PROPVARIANTType(APP_ID, pythoncom.VT_LPWSTR))
        store.Commit()
    except Exception:
        pass


def install(data_dir: Path | None = None) -> list[Path]:
    if sys.platform != "win32":
        return []
    ico = ensure_icon(data_dir)
    made = []
    for lnk in shortcut_paths():
        make_shortcut(lnk, ico)
        made.append(lnk)
    return made


# --- the running app ------------------------------------------------------------------------------
def claim_app_id() -> None:
    """Called early in the app: the taskbar shows JARVIS, not Python."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


def set_window_icon(hwnd: int, ico: Path) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    import ctypes
    u = ctypes.windll.user32
    u.LoadImageW.restype = ctypes.c_void_p
    u.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    u.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    for which, px in ((1, 256), (0, 32)):              # ICON_BIG, ICON_SMALL
        h = u.LoadImageW(None, str(ico), 1, px, px, 0x10)   # IMAGE_ICON, LR_LOADFROMFILE
        if h:
            u.SendMessageW(ctypes.c_void_p(hwnd), 0x80, ctypes.c_void_p(which), ctypes.c_void_p(h))


def allow_focus() -> None:
    """The icon click gave this short-lived copy the right to take focus; pass it on to the running app."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.user32.AllowSetForegroundWindow(-1)      # ASFW_ANY
        except Exception:
            pass


def show_request_file(data_dir: Path) -> Path:
    return Path(data_dir) / "show-window.request"
