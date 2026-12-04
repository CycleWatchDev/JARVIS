"""Keep JARVIS useful when things go wrong: no internet, Claude unreachable, the brain process died.

JARVIS never just stops. Offline, it still answers "what's due" from the last sync (the school list
is on the laptop). When Claude fails mid-request it says so in a sentence and reconnects, picking the
same conversation back up.
"""
from __future__ import annotations

import re
import socket
import time

from .privacy import redact

CLAUDE_HOST = ("api.anthropic.com", 443)
_cache: dict = {"at": -1e9, "ok": True}

SCHOOL_WORDS = re.compile(r"\b(due|homework|assignments?|tests?|quiz(zes)?|exams?|essays?|projects?|"
                          r"schoology|school|class(es)?|briefing|week|today|tomorrow|overdue|late)\b", re.I)


def online(host: tuple[str, int] = CLAUDE_HOST, timeout: float = 2.0, max_age: float = 10.0,
           clock=time.monotonic, connect=socket.create_connection) -> bool:
    """Can we reach Claude? A quick TCP connection, remembered for a few seconds."""
    now = clock()
    if now - _cache["at"] < max_age:
        return _cache["ok"]
    try:
        connect(host, timeout=timeout).close()
        ok = True
    except OSError:
        ok = False
    _cache.update(at=now, ok=ok)
    return ok


def forget_online() -> None:
    _cache["at"] = -1e9


def offline_answer(planner, text: str, address: str = "sir") -> str:
    """What JARVIS can still say with no internet: the school list from the last sync."""
    if not SCHOOL_WORDS.search(text or ""):
        return (f"I'm offline at the moment, {address}, so that will have to wait for the internet. "
                "I can still tell you what's due.")
    span = "today" if re.search(r"\btoday\b", text, re.I) else (
        "tomorrow" if re.search(r"\btomorrow\b", text, re.I) else "week")
    items = planner.named_range(span)
    late = planner.overdue()
    when = {"today": "today", "tomorrow": "tomorrow", "week": "this week"}[span]
    if not items:
        head = f"I'm offline, {address}, but from the last sync you have nothing due {when}."
    else:
        listed = ", ".join(f"{it['title']} {planner.when(it)}" for it in items[:5])
        more = f", and {len(items) - 5} more" if len(items) > 5 else ""
        n = len(items)
        head = (f"I'm offline, {address}, but from the last sync you have {n} item{'s' if n != 1 else ''} "
                f"{when}: {listed}{more}.")
    if late:
        head += f" {len(late)} {'is' if len(late) == 1 else 'are'} overdue."
    return head


def trouble_sentence(problem: object, address: str = "sir") -> str:
    """One spoken sentence for a brain failure, with no links or keys in it."""
    text = redact(problem).lower()
    if any(w in text for w in ("login", "log in", "authenticat", "oauth", "401", "credential")):
        return (f"My Claude sign-in needs renewing, {address}. Run Setup JARVIS, or python -m jarvis login, "
                "and I'll be back.")
    if any(w in text for w in ("rate limit", "429", "usage limit", "overloaded", "529")):
        return f"Claude is busy or I've hit the usage limit, {address}. Give it a few minutes."
    return f"I lost my connection to Claude for a moment, {address}. Ask me again and I'll pick up where we were."
