"""The morning brief: what's due today and this week, and the weather, in a few short lines.

Sent to the phone at the time set in JARVIS (☀️ on the phone page, or Settings) as a notification and a
message in the phone chat, which can be read out. Made from JARVIS's own calendar copy and the HUD's
weather: nothing new is fetched for it but the weather."""
from __future__ import annotations

import logging
from datetime import datetime

log = logging.getLogger("jarvis.brief")

TIMES = tuple(f"{h:02d}:{m:02d}" for h in range(5, 12) for m in (0, 30))     # 05:00 ... 11:30


def _item(r: dict) -> str:
    title = str(r.get("title") or "Something").strip()
    course = str(r.get("course_title") or "").strip()
    return f"{title} ({course})" if course and course.lower() not in title.lower() else title


def _list(rows: list[dict], most: int = 4) -> str:
    names = [_item(r) for r in rows[:most]]
    more = len(rows) - len(names)
    return "; ".join(names) + (f"; and {more} more" if more > 0 else "")


def morning_brief(planner=None, weather: dict | None = None, now: datetime | None = None,
                  address: str = "sir") -> tuple[str, str]:
    """(short line for the notification, the full brief)."""
    hello = "Good morning" + (f", {address}" if address else "") + "."
    lines, short = [hello], []
    if planner is not None:
        try:
            late = planner.overdue(days_back=14)
            today = [r for r in planner.named_range("today") if r not in late]
            tomorrow = planner.named_range("tomorrow")
            week = planner.named_range("week")
        except Exception as exc:
            log.warning("brief: calendar unavailable (%s)", type(exc).__name__)
            late = today = tomorrow = week = []
            lines.append("I couldn't read your calendar just now.")
        else:
            if today:
                lines.append(f"Due today: {_list(today)}.")
                short.append(f"{len(today)} due today")
            else:
                lines.append("Nothing is due today.")
                short.append("nothing due today")
            if late:
                lines.append(f"Still overdue: {_list(late, 3)}.")
                short.append(f"{len(late)} overdue")
            if tomorrow:
                lines.append(f"Tomorrow: {_list(tomorrow, 3)}.")
            if len(week) > len(today) + len(tomorrow):
                lines.append(f"{len(week)} things are due in the next 7 days.")
    if weather and weather.get("ok"):
        unit = "°" + str(weather.get("units") or "")
        bits = [f"{weather.get('temp')}{unit} now"]
        if weather.get("high") is not None:
            bits.append(f"high {weather.get('high')}, low {weather.get('low')}")
        lines.append(f"Weather{' in ' + weather['place'] if weather.get('place') else ''}: {', '.join(bits)}.")
        short.append(f"{weather.get('temp')}{unit}")
    first = ", ".join(short)
    return (first[:1].upper() + first[1:] + "." if first else "Here's your day."), " ".join(lines)
