"""Keep secrets out of anything JARVIS prints, logs or stores: calendar links, API keys, tokens.

Calendar feed links (Schoology "Share Your Schoology Calendar", the Canvas Calendar Feed, a Google
Classroom class calendar's "secret address") and the optional Canvas access token work like
passwords: anyone with the link can read the calendar. So every error message is passed through
redact() before it reaches the screen, a log file or the database.
"""
from __future__ import annotations

import os
import re

import requests

URL = re.compile(r"(?:https?|webcals?)://[^\s\"'<>()]+", re.I)
SECRET_ENV = ("SCHOOLOGY_ICAL_URL", "SCHOOLOGY_KEY", "SCHOOLOGY_SECRET", "EXTRA_ICAL",
              "CANVAS_ICAL_URL", "CANVAS_TOKEN", "CLASSROOM_ICAL",
              "NTFY_TOPIC", "ANTHROPIC_API_KEY")
LIST_ENV = ("EXTRA_ICAL", "CLASSROOM_ICAL")     # comma-separated: each piece is its own secret


def _host(url: str) -> str:
    m = re.match(r"[a-z]+://([^/?#]+)", url, re.I)
    return m.group(1) if m else "link"


_RUNTIME: set[str] = set()       # secrets made while JARVIS runs, e.g. the paired phones' keys
MAX_RUNTIME = 64


def register_secret(value: object) -> None:
    """A secret JARVIS made itself (a phone's key): hidden in output, refused in any tool call."""
    v = str(value or "")
    if len(v) >= 16 and v not in _RUNTIME and len(_RUNTIME) < MAX_RUNTIME:
        _RUNTIME.add(v)


def secret_values(secrets: tuple[str, ...] = ()) -> list[str]:
    """Every secret value JARVIS knows about (settings values plus a link's long path pieces),
    longest first. Used to hide them in output and to refuse tool calls that would carry them."""
    values = list(secrets) + list(_RUNTIME)
    for k in SECRET_ENV:
        v = os.environ.get(k) or ""
        values += [p.split("=", 1)[-1].strip() for p in v.split(",")] if k in LIST_ENV else [v]
    # a link's long path pieces (ids, tokens) are secret on their own too, e.g. in an https:// copy
    values += [seg for v in values if v and "://" in v for seg in re.split(r"[/?=&#]", v.split("://", 1)[1])
               if len(seg) >= 10 and not seg.endswith((".com", ".org", ".net"))]
    return sorted({v for v in values if v and len(v) >= 6}, key=len, reverse=True)


def redact(text: object, secrets: tuple[str, ...] = ()) -> str:
    """Replace every web address with just its site name, and any known secret value with '***'."""
    s = str(text)
    for v in secret_values(secrets):
        s = s.replace(v, "***")
    return URL.sub(lambda m: f"<{_host(m.group(0))} link hidden>", s)


def explain_fetch_error(exc: BaseException) -> str:
    """A plain-English reason a calendar download failed, with no link in it."""
    if isinstance(exc, requests.ConnectionError):
        return "couldn't reach the site (no internet connection, or the site is down)"
    if isinstance(exc, requests.Timeout):
        return "the site took too long to answer; try again in a minute"
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        code = exc.response.status_code
        if code in (401, 403, 404, 410):
            return (f"the calendar link was refused (HTTP {code}). Calendar sharing may have been "
                    "turned off or the link reset; get a new link from your school site (Schoology, "
                    "Canvas or Google Calendar) and connect it again")
        return f"the site returned an error (HTTP {code}); try again later"
    if isinstance(exc, ValueError):
        return f"that link didn't return a calendar ({redact(exc)[:120]})"
    return redact(f"{type(exc).__name__}: {exc}")[:200]
