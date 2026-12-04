"""Only one JARVIS at a time.

Two copies both hear "Hey Jarvis", both answer, and both speak every reminder. A Windows named
mutex is owned by the running copy and vanishes when it exits (even if it crashes or is killed),
so there is never a stale lock file to clean up. Elsewhere a lock file held with an OS lock does
the same job.
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

NAME = "JARVIS-assistant"          # voice and `run` share it: both speak reminders
ERROR_ALREADY_EXISTS = 183


class AlreadyRunning(RuntimeError):
    pass


class SingleInstance:
    def __init__(self, data_dir: Path | str, name: str = NAME):
        self.name = name
        self.info = Path(data_dir) / f"{name}.running"
        self._handle = None
        self._fh = None

    def acquire(self) -> "SingleInstance":
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateMutexW.restype = wintypes.HANDLE
            k32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
            h = k32.CreateMutexW(None, False, f"Local\\{self.name}")
            if h and ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
                k32.CloseHandle(h)
                raise AlreadyRunning(self.describe_other())
            self._handle = h
        else:
            import fcntl
            self.info.parent.mkdir(parents=True, exist_ok=True)
            self._fh = open(self.info.with_suffix(".lock"), "a+")
            try:
                fcntl.flock(self._fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                self._fh.close()
                self._fh = None
                raise AlreadyRunning(self.describe_other())
        try:
            self.info.parent.mkdir(parents=True, exist_ok=True)
            self.info.write_text(f"{os.getpid()} {time.strftime('%I:%M %p').lstrip('0')}", encoding="utf-8")
        except OSError:
            pass
        return self

    def describe_other(self) -> str:
        try:
            pid, started = self.info.read_text(encoding="utf-8").split(" ", 1)
            return f"JARVIS is already running (started {started}, process {pid})."
        except (OSError, ValueError):
            return "JARVIS is already running."

    def release(self) -> None:
        if self._handle:
            import ctypes
            ctypes.WinDLL("kernel32").CloseHandle(self._handle)
            self._handle = None
        if self._fh:
            self._fh.close()
            self._fh = None
        try:
            self.info.unlink()
        except OSError:
            pass

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()
