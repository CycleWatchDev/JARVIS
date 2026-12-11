"""Settings > Report a problem: a bug report with the details needed to fix it, made safe to share.

The report is JARVIS's version, the kind of computer, and the end of ~/.jarvis/logs/jarvis.log with
web links, emails, phone numbers, known secrets and your user folder hidden. You see all of it first.
Then it goes on your clipboard and GitHub's bug form opens; you paste it there and press Submit
yourself. Only the kind of computer goes in the form's address. Nothing is sent by JARVIS.
"""
from __future__ import annotations

import platform as _platform
import re
import sys
from pathlib import Path
from urllib.parse import urlencode

from . import __version__
from .privacy import redact

REPO = "CycleWatchDev/JARVIS"
LINES = 80
EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE = re.compile(r"(?<![\w:,.-])(?:\+?\d{1,2}[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}(?![\w])")
USER_DIR = re.compile(r"(?i)([\\/](?:Users|home)[\\/])[^\\/\s\"':]+")


def computer() -> str:
    """The bug form's 'Computer' choice for this machine."""
    if sys.platform == "darwin":
        return "Mac (Apple Silicon)" if _platform.machine() == "arm64" else "Mac (Intel)"
    if sys.platform == "win32":
        try:
            build = int(_platform.version().split(".")[-1])
        except ValueError:
            build = 0
        return "Windows 11" if build >= 22000 else "Windows 10"
    return "Other"


def clean(text: str, home: str | None = None) -> str:
    """Hides what a public bug report shouldn't show: links, emails, phone numbers, secrets, your
    user folder's name."""
    s = redact(text)
    home = home if home is not None else str(Path.home())
    for h in {home, home.replace("\\", "/")}:
        if len(h) > 3:
            s = s.replace(h, "~")
    s = USER_DIR.sub(r"\1<you>", s)
    s = EMAIL.sub("<email>", s)
    return PHONE.sub("<number>", s)


def log_tail(data_dir: Path, lines: int = LINES) -> list[str]:
    path = Path(data_dir) / "logs" / "jarvis.log"
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().splitlines()[-lines:]
    except OSError:
        return []


def build(data_dir: Path, lines: int = LINES, home: str | None = None) -> dict:
    """{'text', 'computer'}: what you see, check, and paste into the bug form."""
    pc = computer()
    os_line = (f"macOS {_platform.mac_ver()[0]}" if sys.platform == "darwin"
               else f"{_platform.system()} {_platform.release()} (build {_platform.version()})")
    tail = log_tail(data_dir, lines)
    head = [f"JARVIS {__version__} · {pc} · {os_line} · Python {_platform.python_version()}", ""]
    body = ([f"Last {len(tail)} lines of jarvis.log (links, emails, numbers and your user folder hidden):", ""]
            + tail) if tail else ["No log yet (~/.jarvis/logs/jarvis.log is empty or missing)."]
    return {"text": clean("\n".join(head + body), home), "computer": pc}


def issue_url(pc: str) -> str:
    """GitHub's bug form with only the kind of computer filled in (never the log: it goes on the
    clipboard instead, so nothing private ends up in a web address)."""
    q = {"template": "bug_report.yml", "labels": "bug"}
    if pc in ("Windows 11", "Windows 10", "Mac (Apple Silicon)", "Mac (Intel)"):
        q["system"] = pc
    return f"https://github.com/{REPO}/issues/new?" + urlencode(q)
