"""When JARVIS keeps its voice down: night, and school.

Quiet means nothing is spoken or played unasked (reminders, the startup greeting, the boot music);
reminders still appear on screen and on the phone. Anything the user asks for ("Hey Jarvis...") is
answered out loud as usual.

  JARVIS_QUIET_HOURS   default "22:00-07:00" (every day; may cross midnight); empty = never
  JARVIS_SCHOOL_HOURS  default "Mon-Fri 07:45-15:15"; empty = never. Several: "Mon-Thu 07:45-15:15, Fri 07:45-12:30"
"""
from __future__ import annotations

import os
from datetime import datetime, time as dtime
from zoneinfo import ZoneInfo

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DEFAULT_QUIET = "22:00-07:00"
DEFAULT_SCHOOL = "Mon-Fri 07:45-15:15"


def _span(text: str) -> tuple[dtime, dtime]:
    a, b = (dtime(*map(int, part.strip().split(":"))) for part in text.split("-"))
    return a, b


def _inside(t: dtime, a: dtime, b: dtime) -> bool:
    return (a <= t < b) if a < b else (t >= a or t < b)


def _days(text: str) -> set[int]:
    out: set[int] = set()
    for part in text.lower().split("+"):
        if "-" in part:
            a, b = (DAYS.index(x.strip()[:3]) for x in part.split("-"))
            out |= set(range(a, b + 1)) if a <= b else set(range(a, 7)) | set(range(0, b + 1))
        else:
            out.add(DAYS.index(part.strip()[:3]))
    return out


def in_hours(spec: str | None, local: datetime) -> bool:
    """spec: "22:00-07:00", "Mon-Fri 07:45-15:15", or several separated by commas. Invalid = False."""
    for rule in (spec or "").split(","):
        rule = rule.strip()
        if not rule:
            continue
        try:
            if " " in rule:
                days, span = rule.rsplit(" ", 1)
                if local.weekday() not in _days(days):
                    continue
            else:
                span = rule
            if _inside(local.time(), *_span(span)):
                return True
        except (ValueError, TypeError):
            continue
    return False


def quiet_now(cfg=None, now: datetime | None = None) -> str:
    """'' when JARVIS may speak unasked, else why not ('night' or 'school')."""
    tz = ZoneInfo(getattr(cfg, "timezone", None) or os.environ.get("JARVIS_TZ") or "America/Chicago")
    local = (now or datetime.now(tz)).astimezone(tz)
    night = getattr(cfg, "quiet_hours", None) if cfg else os.environ.get("JARVIS_QUIET_HOURS", DEFAULT_QUIET)
    school = getattr(cfg, "school_hours", None) if cfg else os.environ.get("JARVIS_SCHOOL_HOURS", DEFAULT_SCHOOL)
    if in_hours(night, local):
        return "night"
    if in_hours(school, local):
        return "school"
    return ""
