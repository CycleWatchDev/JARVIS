"""Desktop control (Windows-MCP): where it lives, how it's installed, how JARVIS starts it.

Two Windows lessons are baked in here:

* The Claude desktop app is a packaged (MSIX) app. Anything a program started from it writes under
  %APPDATA% / %LOCALAPPDATA% is silently redirected into the app's private storage, so uv's default
  Python 3.14 download ends up somewhere a normal terminal can't see (and uv's own shortcut to it
  breaks even inside). Everything uv needs therefore lives in JARVIS's data folder (~/.jarvis/uv),
  which looks the same however JARVIS is started.
* `uvx windows-mcp serve` downloads Python 3.14 and the package on first start, which takes longer
  than Claude's tool-server start-up timeout ("Connection closed"). So it is installed once ahead of
  time (`python -m jarvis desktop install`, also run by setup) and started directly after that.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

PYTHON = "3.14"
PACKAGE = "windows-mcp"
# Windows-MCP's own "take control back" hotkey; shown on the HUD (idea from upstream).
TAKE_BACK_HOTKEY = "Ctrl+Alt+Shift+Backspace"


def uv_root(data_dir: Path) -> Path:
    return Path(data_dir) / "uv"


def uv_env(data_dir: Path) -> dict[str, str]:
    root = uv_root(data_dir)
    return {
        "UV_PYTHON_INSTALL_DIR": str(root / "python"),
        "UV_TOOL_DIR": str(root / "tools"),
        "UV_TOOL_BIN_DIR": str(root / "bin"),
        "UV_CACHE_DIR": str(root / "cache"),
        "UV_PYTHON_PREFERENCE": "only-managed",   # never pick up the Microsoft Store python stub
    }


def server_env(data_dir: Path) -> dict[str, str]:
    return {**uv_env(data_dir), "ANONYMIZED_TELEMETRY": "false", "WINDOWS_MCP_EXCLUDE_TOOLS": "Registry"}


def _scripts_tool(name: str) -> str:
    exe = Path(sys.executable).parent / f"{name}.exe"
    return str(exe) if exe.exists() else (shutil.which(name) or "")


def installed_exe(data_dir: Path) -> Path | None:
    exe = uv_root(data_dir) / "bin" / f"{PACKAGE}.exe"
    return exe if exe.exists() else None


def server_config(data_dir: Path) -> dict | None:
    """The stdio server entry for Claude, or None if desktop control is off / impossible."""
    if sys.platform != "win32" or os.environ.get("JARVIS_DESKTOP_CONTROL", "1") == "0":
        return None
    exe = installed_exe(data_dir)
    if exe:
        cmd, args = str(exe), ["serve"]
    else:                                   # not installed yet: may time out on this first start
        uvx = _scripts_tool("uvx")
        if not uvx:
            return None
        cmd, args = uvx, ["--python", PYTHON, PACKAGE, "serve"]
    return {"type": "stdio", "command": cmd, "args": args, "env": server_env(data_dir)}


def screen_state() -> str:
    """'ok', 'locked', 'screen saver' or 'away' (session disconnected). Windows-MCP refuses to start
    unless the normal desktop is in front, so JARVIS checks this to explain failures and to know when
    a retry can work. Anything unexpected counts as 'ok' so a retry is still attempted."""
    if sys.platform != "win32":
        return "ok"
    try:
        import ctypes
        from ctypes import wintypes
        wts, user32 = ctypes.WinDLL("wtsapi32"), ctypes.WinDLL("user32")
        buf, size = ctypes.c_void_p(), wintypes.DWORD()
        # WTS_CURRENT_SESSION, WTSConnectState (8); WTSActive == 0
        if wts.WTSQuerySessionInformationW(None, 0xFFFFFFFF, 8, ctypes.byref(buf), ctypes.byref(size)):
            try:
                if ctypes.cast(buf, ctypes.POINTER(ctypes.c_int)).contents.value != 0:
                    return "away"
            finally:
                wts.WTSFreeMemory(buf)
        user32.OpenInputDesktop.restype = ctypes.c_void_p
        desk = user32.OpenInputDesktop(0, False, 0x0001)
        if not desk:
            return "locked"         # Winlogon (lock screen / UAC prompt) can't be opened
        try:
            name = ctypes.create_unicode_buffer(64)
            user32.GetUserObjectInformationW(ctypes.c_void_p(desk), 2, name, ctypes.sizeof(name), None)
        finally:
            user32.CloseDesktop(ctypes.c_void_p(desk))
        return {"default": "ok", "screen-saver": "screen saver", "winlogon": "locked"}.get(
            name.value.lower(), "ok")
    except Exception:
        return "ok"


def explain(error: str | None, state: str | None = None) -> str:
    """Plain reason for a desktop-control failure."""
    state = state or screen_state()
    if state != "ok":
        why = {"locked": "the screen is locked", "screen saver": "the screen saver is on",
               "away": "nobody is signed in at the screen"}[state]
        return f"paused because {why}; it starts again when you're back"
    return error or "didn't start"


def install(data_dir: Path, upgrade: bool = False, timeout: float = 900, log=print) -> bool:
    """Install (or upgrade) Windows-MCP into ~/.jarvis/uv. Tries twice; returns success."""
    if sys.platform != "win32":
        log("Desktop control (Windows-MCP) is Windows only. On a Mac it comes in a later update.")
        return False
    uv = _scripts_tool("uv")
    if not uv:
        log("uv isn't installed in JARVIS's Python (pip install -r requirements.txt).")
        return False
    env = {**os.environ, **uv_env(data_dir)}
    cmd = [uv, "tool", "install", "--python", PYTHON, PACKAGE] + (["--upgrade"] if upgrade else [])
    for attempt in (1, 2):
        try:
            r = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=timeout)
        except subprocess.TimeoutExpired:
            log(f"Download took over {int(timeout)} s (attempt {attempt}).")
            continue
        if r.returncode == 0 and installed_exe(data_dir):
            return True
        tail = (r.stderr or r.stdout or "").strip().splitlines()[-3:]
        log(f"Install attempt {attempt} failed: {' / '.join(tail) or 'no output'}")
    return False
