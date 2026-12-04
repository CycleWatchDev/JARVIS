"""Log files in ~/.jarvis/logs: what went wrong and when, so a problem can be traced afterwards.

Every line, tracebacks included, goes through privacy.redact() as it is written, so the Schoology
calendar link, keys and tokens can never end up in a log. Files rotate at 1 MB, five kept.
"""
from __future__ import annotations

import logging
import logging.handlers
import sys
from pathlib import Path

from .privacy import redact

FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
NOISY = ("httpx", "httpcore", "urllib3", "asyncio", "claude_agent_sdk", "mcp", "openwakeword",
         "faster_whisper", "comtypes", "PIL")


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


class Console(logging.StreamHandler):
    """Always writes to the current stderr (never a stale one left over from earlier)."""

    def emit(self, record: logging.LogRecord) -> None:
        self.stream = sys.stderr
        super().emit(record)


def setup_logging(data_dir: Path | str, verbose: bool = False) -> Path | None:
    """Console: warnings (or everything with -v). File: info and up, redacted, rotated."""
    # if a handler can't write, logging would print the exception being handled, unredacted (it can
    # hold the calendar link) to the screen. Drop such reports instead.
    logging.raiseExceptions = False
    root = logging.getLogger()
    for h in list(root.handlers):
        if getattr(h, "_jarvis", False):
            root.removeHandler(h)
            h.close()
    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    console = Console()
    console.setLevel(logging.DEBUG if verbose else logging.WARNING)
    console.setFormatter(RedactingFormatter(FORMAT))
    console._jarvis = True
    root.addHandler(console)
    for name in NOISY:
        logging.getLogger(name).setLevel(logging.DEBUG if verbose else logging.WARNING)
    path = Path(data_dir) / "logs" / "jarvis.log"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(path, maxBytes=1_000_000, backupCount=5, encoding="utf-8",
                                                  delay=True)
    except OSError:
        return None
    fh.setLevel(logging.INFO)
    fh.setFormatter(RedactingFormatter(FORMAT))
    fh._jarvis = True
    root.addHandler(fh)
    return path
