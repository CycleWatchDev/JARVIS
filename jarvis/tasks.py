"""Questions JARVIS answers about your work: what's due, what's late, what's in a course."""
from __future__ import annotations

import html
import re
from datetime import datetime, timedelta, timezone

from .store import DONE_STATES, Store, iso, parse_iso, utcnow

ACTIONABLE = ("assignment", "task", "event")
BIG_WORDS = re.compile(r"\b(test|exam|quiz|midterm|final|project|essay|paper|lab report|presentation)\b", re.I)


def strip_html(text: str | None) -> str:
    if not text:
        return ""
    text = re.sub(r"<(br|p|div|li)[^>]*>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\n{3,}", "\n\n", html.unescape(text)).strip()


class Planner:
    def __init__(self, store: Store):
        self.s = store

    # -- windows ------------------------------------------------------------------
    def _local_day_bounds(self, day_offset: int = 0, days: int = 1, now: datetime | None = None):
        now_l = (now or utcnow()).astimezone(self.s.tz)
        start = now_l.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=day_offset)
        return start.astimezone(timezone.utc), (start + timedelta(days=days)).astimezone(timezone.utc)

    def _open_clause(self, now: datetime) -> tuple[str, tuple]:
        return ("kind IN ('assignment','task','event') AND status NOT IN ('submitted','graded','done')"
                " AND (snoozed_until IS NULL OR snoozed_until <= ?)", (iso(now),))

    def window(self, start: datetime, end: datetime, course: str | None = None,
               include_done: bool = False, now: datetime | None = None) -> list[dict]:
        now = now or utcnow()
        where, params = ("kind IN ('assignment','task','event')", ())
        if not include_done:
            where, params = self._open_clause(now)
        where += " AND due_utc >= ? AND due_utc < ?"
        params += (iso(start), iso(end))
        if course:
            where += " AND course_title LIKE ?"
            params += (f"%{course}%",)
        return self.s.query(where, params)

    def overdue(self, days_back: int = 30, now: datetime | None = None, course: str | None = None) -> list[dict]:
        now = now or utcnow()
        where, params = self._open_clause(now)
        where += " AND kind IN ('assignment','task') AND due_utc < ? AND due_utc >= ?"
        params += (iso(now), iso(now - timedelta(days=days_back)))
        if course:
            where += " AND course_title LIKE ?"
            params += (f"%{course}%",)
        return self.s.query(where, params)

    def named_range(self, name: str, course: str | None = None, now: datetime | None = None) -> list[dict]:
        now = now or utcnow()
        name = (name or "week").lower().replace(" ", "_")
        if name == "overdue":
            return self.overdue(now=now, course=course)
        if name == "today":
            a, b = self._local_day_bounds(0, 1, now)
        elif name == "tomorrow":
            a, b = self._local_day_bounds(1, 1, now)
        elif name in ("week", "this_week", "next_7_days"):
            a, b = now, now + timedelta(days=7)
        elif name in ("next_week",):
            a, b = self._local_day_bounds(7, 7, now)
        elif name in ("month", "next_30_days"):
            a, b = now, now + timedelta(days=30)
        else:  # all upcoming
            a, b = now - timedelta(days=1), now + timedelta(days=365)
        if name == "today":  # today's list also shows what's already late
            return self.overdue(now=now, course=course) + self.window(a, b, course, now=now)
        return self.window(a, b, course, now=now)

    def search(self, text: str, limit: int = 40) -> list[dict]:
        like = f"%{text}%"
        return self.s.query("(title LIKE ? OR description LIKE ? OR course_title LIKE ? OR meta LIKE ?)",
                            (like, like, like, like), order="due_utc IS NULL, due_utc DESC", limit=limit)

    def course_overview(self, course: str, now: datetime | None = None) -> dict:
        now = now or utcnow()
        like = f"%{course}%"
        upcoming = self.s.query(
            "course_title LIKE ? AND kind IN ('assignment','task','event') AND due_utc >= ?",
            (like, iso(now - timedelta(days=1))), limit=40)
        late = self.overdue(now=now, course=course)
        materials = self.s.query("course_title LIKE ? AND kind='material'", (like,),
                                 order="json_extract(meta,'$.folder_path'), title", limit=400)
        news = self.s.query("course_title LIKE ? AND kind='announcement'", (like,),
                            order="json_extract(meta,'$.posted_local') DESC", limit=5)
        graded = self.s.query("course_title LIKE ? AND status='graded'", (like,),
                              order="due_utc DESC", limit=10)
        return {"upcoming": upcoming, "overdue": late, "materials": materials,
                "announcements": news, "recent_grades": graded}

    # -- formatting ----------------------------------------------------------------
    def when(self, it: dict, now: datetime | None = None) -> str:
        due = parse_iso(it.get("due_utc"))
        if not due:
            return "no date"
        now = now or utcnow()
        loc = self.s.to_local(due)
        today = now.astimezone(self.s.tz).date()
        d = loc.date()
        if d == today:
            day = "today"
        elif d == today + timedelta(days=1):
            day = "tomorrow"
        elif d == today - timedelta(days=1):
            day = "yesterday"
        elif abs((d - today).days) < 7:
            day = loc.strftime("%A")
        else:
            day = f"{loc.strftime('%a %b')} {loc.day}"
        if it.get("all_day"):
            return day
        return f"{day} {loc.strftime('%I:%M %p').lstrip('0')}"

    def line(self, it: dict, now: datetime | None = None) -> str:
        status = it.get("status")
        flag = ""
        if status in DONE_STATES:
            flag = f" [{status}]"
        elif it.get("due_utc") and parse_iso(it["due_utc"]) < (now or utcnow()) and it["kind"] != "event":
            flag = " [LATE]"
        big = " *" if BIG_WORDS.search(it.get("title") or "") else ""
        return (f"- {self.when(it, now)} | {it.get('course_title') or ''} | {it.get('title')}{big}{flag}"
                f"  (id: {it['uid']})")

    def format(self, items: list[dict], empty: str = "Nothing here.", now: datetime | None = None) -> str:
        if not items:
            return empty
        return "\n".join(self.line(i, now) for i in items)

    def briefing(self, now: datetime | None = None) -> str:
        now = now or utcnow()
        parts = []
        late = self.overdue(now=now)
        a, b = self._local_day_bounds(0, 1, now)
        today = self.window(a, b, now=now)
        a2, b2 = self._local_day_bounds(1, 1, now)
        tomorrow = self.window(a2, b2, now=now)
        week = self.window(b2, now + timedelta(days=8), now=now)
        big = [i for i in week if BIG_WORDS.search(i.get("title") or "")]
        parts.append(f"OVERDUE ({len(late)}):\n" + self.format(late, "None.", now))
        parts.append(f"TODAY ({len(today)}):\n" + self.format(today, "Nothing due.", now))
        parts.append(f"TOMORROW ({len(tomorrow)}):\n" + self.format(tomorrow, "Nothing due.", now))
        parts.append(f"REST OF THE WEEK ({len(week)}):\n" + self.format(week, "Clear.", now))
        if big:
            parts.append("BIG ITEMS COMING (tests/projects/essays):\n" + self.format(big, "", now))
        last_brief = self.s.kv_get("last_briefing_utc")
        if last_brief:
            new = self.s.query("kind IN ('assignment','announcement','material') AND first_seen > ?",
                               (last_brief,), order="first_seen DESC", limit=15)
            if new:
                parts.append("NEW SINCE LAST BRIEFING:\n" + "\n".join(
                    f"- [{i['kind']}] {i['course_title']} | {i['title']} (id: {i['uid']})" for i in new))
        ls = self.s.last_sync()
        if ls:
            fin = parse_iso(ls["finished"])
            when = self.when({"due_utc": ls["finished"], "all_day": 0}, now) if fin else "unknown"
            parts.append(f"(Last sync: {when}, {'ok' if ls['ok'] else 'FAILED'})")
        return "\n\n".join(parts)

    def detail(self, it: dict) -> str:
        meta = it.get("meta") or {}
        lines = [
            f"{it['title']}",
            f"Course: {it.get('course_title')}",
            f"Type: {it['kind']}{' / ' + meta['material_type'] if meta.get('material_type') else ''}",
            f"Due: {self.when(it)}" if it.get("due_utc") else "Due: n/a",
            f"Status: {it.get('status')} (set by {it.get('status_source')})",
        ]
        if it.get("grade"):
            lines.append(f"Grade: {it['grade']}")
        if it.get("max_points"):
            lines.append(f"Points: {it['max_points']}")
        if meta.get("folder_path"):
            lines.append(f"Folder: {meta['folder_path']}")
        if it.get("url"):
            lines.append(f"Link: {it['url']}")
        lines.append(f"id: {it['uid']}  source: {it.get('source')}")
        desc = strip_html(it.get("description"))
        if desc:
            lines.append("\n" + desc[:6000])
        return "\n".join(lines)
