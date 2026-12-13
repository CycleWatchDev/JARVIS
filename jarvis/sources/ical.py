"""iCalendar (.ics) feeds: the Schoology calendar feed (works even when your
school blocks API keys), the Canvas calendar feed, Google Classroom's class calendars,
and any other calendar you want JARVIS to see (Google Calendar "secret address in
iCal format", Outlook, Apple, school site).

Each school platform marks homework differently, so parse_ics takes a platform:
  schoology  the item's UID or URL says 'assignment'; the class is in the title (course_labels)
  canvas     UID 'event-assignment-123' (or URL '#assignment_123'); the class is in [brackets]
             at the end of the title
  classroom  the item's description (or URL) links to classroom.google.com; the class is the
             calendar's own name (X-WR-CALNAME), because Classroom makes one calendar per class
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
    if b"BEGIN:VCALENDAR" not in resp.content[:4096]:
        raise ValueError("the page isn't an iCalendar feed (maybe a sign-in page)")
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


_BRACKET = re.compile(r"^(?P<rest>.*?)\s*\[(?P<course>[^\[\]]+)\]\s*$")
_CANVAS_ASSIGNMENT = re.compile(r"event-assignment-|[#/_]assignments?[_/]\d", re.I)
_CLASSROOM_LINK = re.compile(r"classroom\.google\.com/", re.I)
_CLASSROOM_PREFIX = re.compile(r"^(?:assignment|quiz assignment|question|material)\s*:\s*", re.I)


def canvas_item(summary: str, uid: str, url: str) -> tuple[str, str | None, str]:
    """(kind, course, title) for a Canvas feed item: 'Lab report [Biology 9]' -> course 'Biology 9'."""
    kind = "assignment" if _CANVAS_ASSIGNMENT.search(uid + " " + url) else "event"
    m = _BRACKET.match(summary)
    if m and m["rest"].strip():
        return kind, m["course"].strip(), m["rest"].strip()
    return kind, None, summary


def classroom_item(summary: str, desc: str, url: str) -> tuple[str, str]:
    """(kind, title) for a Google Classroom calendar item. Homework links back to Classroom in its
    description; a plain event the teacher put on the class calendar doesn't."""
    if _CLASSROOM_LINK.search(desc + " " + url):
        return "assignment", _CLASSROOM_PREFIX.sub("", summary).strip() or summary
    return "event", summary


_PAREN = re.compile(r"^(?P<rest>.*?)\s*\((?P<course>[^()]+)\)\s*$")


def _prefix_split(summary: str) -> tuple[frozenset, str, str] | None:
    """'Pre-AP EN - Musso - Unit 4 Quiz' -> ({'Pre-AP EN','Musso'}, 'Pre-AP EN - Musso', 'Unit 4 Quiz').
    Also 'Adv. Geometry-Watkins-Unit 5 Test'. Teachers write course and name in either order."""
    for sep in (r"\s+-\s+", r"-"):
        parts = re.split(sep, summary, maxsplit=2)
        if len(parts) == 3 and all(p.strip() for p in parts) and len(parts[0]) <= 30 and len(parts[1]) <= 30:
            a, b, rest = (p.strip() for p in parts)
            return frozenset((a.lower(), b.lower())), f"{a} - {b}", rest
    return None


def course_labels(summaries: list[str]) -> dict[str, tuple[str, str]]:
    """Schoology's feed doesn't say which class an item belongs to; teachers put it in the title.
    A 'Course - Teacher -' prefix or a '(Course)' suffix counts only if it repeats on 2+ items,
    so a one-off note like '(Retake if necessary)' isn't mistaken for a class.
    Returns {summary: (course label, title without the label)}."""
    prefix_groups: dict[frozenset, list[tuple[str, str, str]]] = {}
    paren_count: dict[str, int] = {}
    for s in summaries:
        p = _prefix_split(s)
        if p:
            prefix_groups.setdefault(p[0], []).append((s, p[1], p[2]))
        m = _PAREN.match(s)
        if m:
            paren_count[m["course"].strip()] = paren_count.get(m["course"].strip(), 0) + 1
    out: dict[str, tuple[str, str]] = {}
    for group in prefix_groups.values():
        if len(group) < 2:
            continue
        labels = [lab for _, lab, _ in group]
        label = max(set(labels), key=labels.count)          # the most common spelling/order
        for s, _, rest in group:
            out[s] = (label, rest)
    for s in summaries:
        m = _PAREN.match(s)
        if s not in out and m and paren_count.get(m["course"].strip(), 0) >= 2:
            out[s] = (m["course"].strip(), m["rest"].strip() or s)
    return out


def parse_ics(raw: bytes, calendar_name: str, tz_name: str, is_schoology: bool = False,
              now: datetime | None = None, past_days: int = 45, future_days: int = 180,
              platform: str | None = None) -> list[dict]:
    """platform: 'schoology', 'canvas', 'classroom' or None (any other calendar).
    is_schoology=True is the older spelling of platform='schoology'."""
    platform = platform or ("schoology" if is_schoology else None)
    is_schoology = platform == "schoology"
    if icalendar is None:
        raise RuntimeError("pip install icalendar recurring-ical-events")
    tz = ZoneInfo(tz_name)
    cal = icalendar.Calendar.from_ical(raw)
    now = now or datetime.now(tz).replace(tzinfo=None)
    lo, hi = now - timedelta(days=past_days), now + timedelta(days=future_days)
    comps = list(recurring_ical_events.of(cal, components=["VEVENT", "VTODO"]).between(lo, hi))

    out: list[dict] = []
    # learn course labels from the whole feed (not just the date window) so patterns repeat
    labels = course_labels([str(c.get("SUMMARY") or "") for c in cal.walk()
                            if c.name in ("VEVENT", "VTODO")]) if is_schoology else {}
    # a Classroom calendar is one class: its own name is the course
    cal_title = str(cal.get("X-WR-CALNAME") or "").strip()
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
        title = summary
        if is_schoology:
            low = (uid_raw + " " + url).lower()
            if "assignment" in low:
                kind = "assignment"
            if summary in labels:
                course, title = labels[summary]
        elif platform == "canvas":
            kind, course, title = canvas_item(summary, uid_raw, url)
        elif platform == "classroom":
            kind, title = classroom_item(summary, desc, url)
            course = cal_title or None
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
            "title": title,
            "description": desc,
            "due_local": due_local,
            "all_day": int(all_day),
            "url": url or None,
            "status": "open",
            "meta": {"calendar": calendar_name, "ical_uid": uid_raw, "original_title": summary,
                     **({"platform": platform} if platform else {})},
        })
    return out
