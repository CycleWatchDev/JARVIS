"""iCalendar (.ics) feeds: the Schoology calendar feed (works even when your
school blocks API keys) and any other calendar you want JARVIS to see
(Google Calendar "secret address in iCal format", Outlook, Apple, school site).
"""
from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import requests

try:
    import icalendar
    import recurring_ical_events
except ImportError:  # pragma: no cover
    icalendar = None
    recurring_ical_events = None


def fetch_ics(url: str, session: requests.Session | None = None) -> bytes:
    url = re.sub(r"^webcals?://", "https://", url.strip())
    s = session or requests.Session()
    resp = s.get(url, timeout=60, headers={"User-Agent": "jarvis-school/1.0"})
    resp.raise_for_status()
    return resp.content


def _local_str(value, tz: ZoneInfo) -> tuple[str | None, bool]:
    if value is None:
        return None, False
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(tz).replace(tzinfo=None)
        return value.strftime("%Y-%m-%d %H:%M:%S"), False
    if isinstance(value, date):
        return value.strftime("%Y-%m-%d"), True
    return None, False


def parse_ics(raw: bytes, calendar_name: str, tz_name: str, is_schoology: bool = False,
              now: datetime | None = None, past_days: int = 45, future_days: int = 180) -> list[dict]:
    if icalendar is None:
        raise RuntimeError("pip install icalendar recurring-ical-events")
    tz = ZoneInfo(tz_name)
    cal = icalendar.Calendar.from_ical(raw)
    now = now or datetime.now(tz).replace(tzinfo=None)
    lo, hi = now - timedelta(days=past_days), now + timedelta(days=future_days)
    comps = list(recurring_ical_events.of(cal, components=["VEVENT", "VTODO"]).between(lo, hi))

    out: list[dict] = []
    for comp in comps:
        summary = str(comp.get("SUMMARY") or "(untitled)")
        desc = str(comp.get("DESCRIPTION") or "")
        url = str(comp.get("URL") or "")
        uid_raw = str(comp.get("UID") or summary)
        start = comp.get("DUE") or comp.get("DTSTART")
        start_val = start.dt if start is not None else None
        due_local, all_day = _local_str(start_val, tz)
        if due_local is None:
            continue

        kind = "event"
        course = None
        if is_schoology:
            low = (uid_raw + " " + url).lower()
            if "assignment" in low:
                kind = "assignment"
            # Schoology commonly appends the course name: "Title (Course Name)" or in DESCRIPTION
            m = re.search(r"\(([^()]+)\)\s*$", summary)
            if m:
                course = m.group(1).strip()
        elif comp.name == "VTODO":
            kind = "assignment"

        # recurring instances share UID -> key by start too
        key = hashlib.sha1(f"{calendar_name}|{uid_raw}|{due_local}".encode()).hexdigest()[:16]
        out.append({
            "uid": f"ical:{key}",
            "source": f"ical:{calendar_name}",
            "kind": kind,
            "course_id": None,
            "course_title": course or calendar_name,
            "title": summary,
            "description": desc,
            "due_local": due_local,
            "all_day": int(all_day),
            "url": url or None,
            "status": "open",
            "meta": {"calendar": calendar_name, "ical_uid": uid_raw},
        })
    return out
