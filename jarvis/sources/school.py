"""School sources: Schoology, Canvas and Google Classroom all feed one homework list.

Every platform hands JARVIS the same thing, a private calendar link (.ics), so they all go through
sources/ical.py and land in the same store. The morning brief, "what's due", reminders, nudges, the
School card on the laptop and phone, and Routines all read that store, so they work the same for
every platform. A student can connect more than one (say a Canvas school plus Google Classroom).

  Schoology         SCHOOLOGY_ICAL_URL   (plus the optional Schoology API keys, see schoology_api.py)
  Canvas            CANVAS_ICAL_URL      (plus an optional CANVAS_TOKEN, see canvas_api.py)
  Google Classroom  CLASSROOM_ICAL       one secret iCal address per class, comma-separated

The links work like passwords: they live only in settings.cfg, are hidden from logs and from Claude
(privacy.SECRET_ENV, agent.HIDDEN_FROM_CLAUDE), and are never shown back. Example links in this file
and the tests are made up.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from urllib.parse import unquote, urlparse

# What the setup screens show for each platform. The example links are made up.
PLATFORMS: dict[str, dict] = {
    "schoology": {
        "label": "Schoology",
        "env": "SCHOOLOGY_ICAL_URL",
        "example": "webcal://yourschool.schoology.com/calendar/feed/ical/1700000000/abc123example/ical.ics",
        "steps": ["Open Schoology and click your name, then Settings.",
                  "Under Account Settings, find Share Your Schoology Calendar and press Enable.",
                  "Copy the iCal link it shows and paste it here."],
    },
    "canvas": {
        "label": "Canvas",
        "env": "CANVAS_ICAL_URL",
        "example": "https://yourschool.instructure.com/feeds/calendars/user_AbC123example.ics",
        "steps": ["Open Canvas and click Calendar on the left.",
                  "At the bottom right, click Calendar Feed.",
                  "Copy the link and paste it here."],
    },
    "classroom": {
        "label": "Google Classroom",
        "env": "CLASSROOM_ICAL",
        "example": ("https://calendar.google.com/calendar/ical/classroom123example%40group.calendar.google.com"
                    "/private-0a1b2c3dexample/basic.ics"),
        "steps": ["Open Google Calendar on a computer (each Classroom class has its own calendar there).",
                  "Click the gear, then Settings. On the left, under Settings for my calendars, click the class.",
                  "Scroll to Secret address in iCal format, copy it and paste it here.",
                  "Do this once for each class. If you don't see a secret address, your school has turned "
                  "it off; ask your school, or use Canvas or Schoology if your school has one."],
    },
}


@dataclass(frozen=True)
class Feed:
    name: str            # the store's source is f"ical:{name}"; stable for a given link
    url: str
    platform: str | None  # 'schoology' | 'canvas' | 'classroom' | None (any other calendar)


def _host_path(url: str) -> tuple[str, str]:
    u = urlparse(re.sub(r"^webcals?://", "https://", str(url or "").strip(), flags=re.I))
    return (u.hostname or "").lower(), unquote(u.path or "").lower()


def detect_platform(url: str) -> str | None:
    """Which school platform a calendar link comes from, or None for any other calendar.
    A Google Calendar link counts as Classroom only when the calendar is a Classroom class calendar
    (its id says 'classroom'); a student's own Google calendar stays a plain calendar."""
    host, path = _host_path(url)
    if host.endswith("schoology.com"):
        return "schoology"
    if host.endswith("instructure.com") or "/feeds/calendars/" in path:
        return "canvas"
    if host == "calendar.google.com" and "/calendar/ical/" in path and "classroom" in path:
        return "classroom"
    return None


def link_name(platform: str, url: str) -> str:
    """A source name that stays the same for a given link (so done-marks survive adding or removing
    another class), with nothing secret in it: 6 characters of a one-way hash."""
    tag = hashlib.sha1(url.strip().encode()).hexdigest()[:6]
    return f"{PLATFORMS[platform]['label'].split()[-1]} {tag}"


def feeds(cfg) -> list[Feed]:
    """Every calendar link JARVIS should read, with the platform that says how to read it."""
    out: list[Feed] = []
    if cfg.schoology_ical_url:
        out.append(Feed("Schoology", cfg.schoology_ical_url, "schoology"))   # name kept from 2.0
    if getattr(cfg, "canvas_ical_url", None):
        out.append(Feed("Canvas", cfg.canvas_ical_url, "canvas"))
    for url in getattr(cfg, "classroom_ical", None) or []:
        out.append(Feed(link_name("classroom", url), url, "classroom"))
    for name, url in cfg.extra_ical.items():
        out.append(Feed(name, url, detect_platform(url)))
    return out


def connected(cfg) -> list[dict]:
    """What the Settings > School screen shows: which platforms are connected and how. No links."""
    rows = []
    if cfg.has_api or cfg.schoology_ical_url:
        rows.append({"platform": "schoology", "label": "Schoology",
                     "how": "full access (API keys)" if cfg.has_api else "calendar link"})
    if getattr(cfg, "canvas_ical_url", None) or getattr(cfg, "canvas_token", None):
        how = " and ".join(x for x, on in (("calendar link", cfg.canvas_ical_url),
                                           ("access token", cfg.canvas_token)) if on)
        rows.append({"platform": "canvas", "label": "Canvas", "how": how})
    n = len(getattr(cfg, "classroom_ical", None) or [])
    if n:
        rows.append({"platform": "classroom", "label": "Google Classroom",
                     "how": f"{n} class calendar{'s' if n != 1 else ''}"})
    if cfg.extra_ical:
        rows.append({"platform": "other", "label": "Other calendars",
                     "how": f"{len(cfg.extra_ical)} calendar{'s' if len(cfg.extra_ical) != 1 else ''}"})
    return rows


def platform_info() -> list[dict]:
    """The picker on the setup and Settings screens: label, made-up example link, how to find it."""
    return [{"key": k, "label": v["label"], "example": v["example"], "steps": list(v["steps"])}
            for k, v in PLATFORMS.items()]
