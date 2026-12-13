"""The morning brief: what's due today and this week, and the weather, in a few short lines.

Sent to the phone at the time set in JARVIS (☀️ on the phone page, or Settings) as a notification and a
message in the phone chat, which can be read out. Made from JARVIS's own calendar copy and the HUD's
weather: nothing new is fetched for it but the weather."""
from __future__ import annotations

import logging
from datetime import datetime

log = logging.getLogger("jarvis.brief")

TIMES = tuple(f"{h:02d}:{m:02d}" for h in range(5, 12) for m in (0, 30))     # 05:00 ... 11:30
RECAP_TIMES = tuple(f"{h:02d}:{m:02d}" for h in range(17, 23) for m in (0, 30))   # 17:00 ... 22:30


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
            store = getattr(planner, "s", None)
            if store is not None:
                try:
                    from .study import today_line
                    line = today_line(store, now)
                except Exception as exc:
                    log.warning("brief: study plan unavailable (%s)", type(exc).__name__)
                    line = ""
                if line:
                    lines.append(line)
    if weather and weather.get("ok"):
        unit = "°" + str(weather.get("units") or "")
        bits = [f"{weather.get('temp')}{unit} now"]
        if weather.get("high") is not None:
            bits.append(f"high {weather.get('high')}, low {weather.get('low')}")
        lines.append(f"Weather{' in ' + weather['place'] if weather.get('place') else ''}: {', '.join(bits)}.")
        short.append(f"{weather.get('temp')}{unit}")
    first = ", ".join(short)
    return (first[:1].upper() + first[1:] + "." if first else "Here's your day."), " ".join(lines)


def done_today(store, now: datetime | None = None) -> list[str]:
    """Titles marked done today (local day), oldest first, no repeats."""
    from datetime import timedelta, timezone
    from .store import iso, utcnow
    now = now or utcnow()
    local = store.to_local(now)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc)
    rows = store.db.execute("SELECT uid, title FROM done_log WHERE at >= ? AND at < ? ORDER BY at",
                            (iso(start), iso(start + timedelta(days=1)))).fetchall()
    seen, out = set(), []
    for r in rows:
        if r["uid"] not in seen:
            seen.add(r["uid"])
            out.append(str(r["title"] or "Something"))
    return out


def evening_recap(planner, store, now: datetime | None = None, address: str = "sir") -> tuple[str, str]:
    """(short line for the notification, the full recap): what got done today, what's due tomorrow,
    and one suggestion for tonight. Made only from JARVIS's own calendar copy."""
    from .store import parse_iso, utcnow
    now = now or utcnow()
    done = done_today(store, now)
    try:
        late = planner.overdue(days_back=14, now=now)
        tomorrow = planner.named_range("tomorrow", now=now)
        week = planner.named_range("week", now=now)
    except Exception as exc:
        log.warning("recap: calendar unavailable (%s)", type(exc).__name__)
        late, tomorrow, week = [], [], []
    lines = ["Good evening" + (f", {address}" if address else "") + "."]
    if done:
        lines.append(f"Done today: {'; '.join(done[:4])}" + (f"; and {len(done) - 4} more." if len(done) > 4 else "."))
    else:
        lines.append("Nothing was marked done today.")
    lines.append(f"Due tomorrow: {_list(tomorrow)}." if tomorrow else "Nothing is due tomorrow.")
    if late:
        lines.append(f"Still late: {_list(late, 2)}.")
    later = [r for r in week if r not in tomorrow and r not in late and r.get("kind") != "event"]
    if late:
        tip = f"Tonight, I'd clear {_item(late[0])} first."
    elif tomorrow:
        tip = f"Tonight, finish {_item(tomorrow[0])} before bed."
    elif later:
        due = parse_iso(later[0].get("due_utc"))
        day = store.to_local(due).strftime("%A") if due else "later this week"
        tip = f"Tonight, you could get a head start on {_item(later[0])} (due {day})."
    else:
        tip = "Nothing pressing. Enjoy your evening."
    lines.append(tip)
    n = len(tomorrow)
    short = (f"{len(done)} done today, {n} due tomorrow." if done or n else "A quiet evening.") + " " + tip
    return short, " ".join(lines)
