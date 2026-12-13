"""Nudges: JARVIS speaks first, once, when something needs you (stage 1.8).

Kinds, each with its own off switch (Settings > Nudges on the laptop, 🔔 on the phone):
  late          work that just went past its due time and isn't marked done
  tonight       after school: what's still due tonight
  new_work      a new assignment or event appears on your school calendar
  grade         a grade is posted (needs the Schoology API keys)
  announcement  a new course announcement (needs the Schoology API keys or a Canvas token)

Every nudge is sent once (the `key` column makes sure), with Done, Snooze and "Not this kind" buttons
on the laptop and the phone. They follow quiet hours like reminders (shown, not spoken), and while
focus mode is on they wait silently and are counted in the check-in at the end.

Nothing here sends anything to anyone else, deletes anything or changes a setting on its own: "Not this
kind" is the user's own click. The only thing a nudge button changes is the item's done mark."""
from __future__ import annotations

import logging
import re
import threading
from datetime import datetime, timedelta, timezone
from typing import Callable

from .store import DONE_STATES, Store, iso, parse_iso, utcnow

log = logging.getLogger("jarvis.nudges")

KINDS = {
    "late": ("Late work", "Work that just went past its due time and isn't marked done."),
    "tonight": ("Due tonight", "After school, what's still due tonight."),
    "new_work": ("New work posted", "A new assignment or event on your school calendar."),
    "grade": ("Grades posted", "A new grade (needs the Schoology API keys)."),
    "announcement": ("Announcements", "A new course announcement (needs the Schoology API keys or a Canvas token)."),
}
TONIGHT_FROM, TONIGHT_UNTIL = 16, 21          # local hours for the "due tonight" nudge
LATE_WINDOW = timedelta(hours=24)              # only work that went late recently (no flood of old items)
LATE_GRACE = timedelta(minutes=15)
SNOOZE = timedelta(hours=1)
GROUP_AT = 3                                   # more new items than this become one notification
FOCUS_MIN, FOCUS_MAX = 5, 180

SCHEMA = """
CREATE TABLE IF NOT EXISTS nudges (
    id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT, item_uid TEXT, key TEXT UNIQUE,
    title TEXT, body TEXT, created TEXT, state TEXT DEFAULT 'open', until TEXT
);
"""
_TAGS = re.compile(r"<[^>]+>")

current: "Nudges | None" = None


def pref_key(kind: str) -> str:
    return f"nudge_{kind}"


class Nudges:
    def __init__(self, store: Store, prefs=None, notifier=None,
                 quiet: Callable[[datetime], str] | None = None):
        self.store, self.prefs, self.notifier = store, prefs, notifier
        self.quiet = quiet or (lambda local: "")      # quiet.quiet_now: '', 'night' or 'school'
        self._lock = threading.Lock()
        self._listeners: list[Callable[[str, list], object]] = []
        with store._lock:
            store.db.executescript(SCHEMA)
            store.db.commit()

    def listen(self, fn: Callable[[str, list], object]) -> None:
        """fn(kind, [(title, body), ...]) for what's newly found each check, whether or not that kind of
        nudge is switched on (routines.py's calendar triggers: one detector, not two)."""
        self._listeners.append(fn)

    def _tell(self, found: dict[str, list]) -> None:
        for kind, rows in found.items():
            for fn in list(self._listeners):
                try:
                    fn(kind, rows)
                except Exception:
                    log.exception("nudge listener failed")

    # --- settings ------------------------------------------------------------------------------
    def _pref(self, key: str, default=True):
        if self.prefs is None:
            return default
        v = self.prefs.get(key)
        return default if v is None else v

    def enabled(self, kind: str) -> bool:
        return bool(self._pref(pref_key(kind), True))

    def settings(self) -> dict:
        from .brief import RECAP_TIMES
        return {"kinds": [{"key": k, "label": lab, "sub": sub, "on": self.enabled(k)} for k, (lab, sub) in KINDS.items()],
                "recap": bool(self._pref("evening_recap", False)),
                "recap_time": self._pref("evening_recap_time", "20:00"), "times": list(RECAP_TIMES)}

    def set_setting(self, key: str, value) -> dict:
        """key: a kind, 'recap' or 'recap_time'. Only the user's own clicks call this."""
        from .brief import RECAP_TIMES
        if self.prefs is None:
            return {"ok": False, "error": "JARVIS's settings aren't ready yet."}
        if key in KINDS:
            self.prefs.set(pref_key(key), value is True)
        elif key == "recap":
            self.prefs.set("evening_recap", value is True)
        elif key == "recap_time":
            if value not in RECAP_TIMES:
                return {"ok": False, "error": "Pick a time from the list."}
            self.prefs.set("evening_recap_time", value)
        else:
            return {"ok": False, "error": "Unknown setting."}
        return {"ok": True, **self.settings()}

    # --- finding what to nudge about ---------------------------------------------------------------
    def _since(self, now: datetime) -> datetime:
        """When JARVIS started watching: nothing that was already there then is 'new'."""
        v = parse_iso(self.store.kv_get("nudges_since"))
        if v is None:
            self.store.kv_set("nudges_since", iso(now))
            self._baseline_grades()
            return now
        return v

    def _baseline_grades(self) -> None:
        for r in self.store.db.execute("SELECT uid, grade FROM items WHERE grade IS NOT NULL AND grade != ''"):
            self._add("grade", r["uid"], f"grade:{r['uid']}:{r['grade']}", "", "", state="seen")

    def _open_items(self, where: str, params: tuple) -> list[dict]:
        rows = self.store.db.execute(
            f"SELECT * FROM items WHERE removed=0 AND kind IN ('assignment','task') "
            f"AND (status IS NULL OR status NOT IN ({','.join('?' * len(DONE_STATES))},'info')) AND {where}",
            (*DONE_STATES, *params)).fetchall()
        return [dict(r) for r in rows]

    def candidates(self, now: datetime) -> list[tuple[str, str, str, str, str]]:
        """(kind, item_uid, key, title, body) for every nudge that's due now, already-sent ones included
        (the key filters those out)."""
        out = []
        since = self._since(now)
        local = self.store.to_local(now)
        # late: went past due in the last day, still open, not snoozed
        for it in self._open_items("due_utc IS NOT NULL AND due_utc <= ? AND due_utc >= ?",
                                   (iso(now - LATE_GRACE), iso(now - LATE_WINDOW))):
            snoozed = parse_iso(it.get("snoozed_until"))
            if snoozed and snoozed > now:
                continue
            due = parse_iso(it["due_utc"])
            out.append(("late", it["uid"], f"late:{it['uid']}", "Not marked done yet",
                        f"{it['title']}{_course(it)} was due {_ago(now - due)} ago. Done, or still working on it?"))
        # tonight: once a day, after school
        if TONIGHT_FROM <= local.hour < TONIGHT_UNTIL:
            end = (local + timedelta(days=1)).replace(hour=6, minute=0, second=0, microsecond=0)
            items = self._open_items("due_utc IS NOT NULL AND due_utc > ? AND due_utc <= ?",
                                     (iso(now), iso(end.astimezone(timezone.utc))))
            items.sort(key=lambda i: i["due_utc"])
            if items:
                names = ", ".join(f"{i['title']} ({_time(self.store, i)})" for i in items[:4])
                more = f", and {len(items) - 4} more" if len(items) > 4 else ""
                n = len(items)
                out.append(("tonight", "", f"tonight:{local:%Y-%m-%d}",
                            f"{n} thing{'s' if n != 1 else ''} due tonight", names + more + "."))
        # new work and announcements: first seen after JARVIS started watching
        rows = self.store.db.execute(
            "SELECT * FROM items WHERE removed=0 AND first_seen > ? AND kind IN ('assignment','event','announcement') "
            "AND source != 'jarvis' ORDER BY first_seen", (iso(since),)).fetchall()
        for r in map(dict, rows):
            if r["kind"] == "announcement":
                text = _TAGS.sub("", r.get("description") or r.get("title") or "").strip()
                out.append(("announcement", r["uid"], f"announce:{r['uid']}",
                            f"New in {r.get('course_title') or 'a course'}", (text or r["title"])[:200]))
                continue
            due = parse_iso(r.get("due_utc"))
            if due is None or due < now or due > now + timedelta(days=60):
                continue
            verb = "on" if r["kind"] == "event" else "due"
            out.append(("new_work", r["uid"], f"new:{r['uid']}", f"New in {r.get('course_title') or 'your calendar'}",
                        f"{r['title']}, {verb} {_day(self.store, r, now)}."))
        # grades
        for r in self.store.db.execute(
                "SELECT * FROM items WHERE removed=0 AND grade IS NOT NULL AND grade != ''").fetchall():
            r = dict(r)
            score = f"{r['grade']}/{r['max_points']}" if r.get("max_points") else str(r["grade"])
            out.append(("grade", r["uid"], f"grade:{r['uid']}:{r['grade']}", "Grade posted",
                        f"{r['title']}{_course(r)}: {score}."))
        return out

    # --- the loop (called from the reminders daemon every half minute) --------------------------------
    def check(self, now: datetime | None = None) -> int:
        """Send what's new; bring back snoozed nudges whose hour is up. Returns how many went out."""
        now = now or utcnow()
        if self.quiet(self.store.to_local(now)) == "night":
            return 0                     # nothing at night: what's new now goes out in the morning
        with self._lock:
            fresh: dict[str, list[tuple]] = {}
            found: dict[str, list[tuple]] = {}
            for kind, uid, key, title, body in self.candidates(now):
                if self._known(key):
                    continue
                found.setdefault(kind, []).append((title, body))
                if not self.enabled(kind):
                    self._add(kind, uid, key, title, body, state="off", now=now)   # never sent later either
                    continue
                nid = self._add(kind, uid, key, title, body, now=now)
                fresh.setdefault(kind, []).append((nid, title, body))
            woke = self._wake(now)
        self._tell(found)
        sent = 0
        if focus_state(self.store, now)["on"]:
            return 0                                    # held: they wait in the list, counted at the end
        for kind, rows in fresh.items():
            if len(rows) > GROUP_AT:
                label = KINDS[kind][0]
                self._send(f"{label}: {len(rows)}", " · ".join(b for _, _, b in rows[:4])[:240], now)
                sent += 1
            else:
                for _, title, body in rows:
                    self._send(title, body, now)
                    sent += 1
        for title, body in woke:
            self._send(title, body, now)
            sent += 1
        return sent

    def _send(self, title: str, body: str, now: datetime) -> None:
        if self.notifier is None:
            return
        quiet = bool(self.quiet(self.store.to_local(now)))      # at school: shown, not spoken
        try:
            self.notifier.send(title, body, spoken=f"{title}. {body}", speak=not quiet)
        except Exception:
            log.exception("nudge failed to send")

    def _known(self, key: str) -> bool:
        return self.store.db.execute("SELECT 1 FROM nudges WHERE key=?", (key,)).fetchone() is not None

    def _add(self, kind, uid, key, title, body, state="open", now: datetime | None = None) -> int:
        with self.store._lock:
            cur = self.store.db.execute(
                "INSERT OR IGNORE INTO nudges(kind,item_uid,key,title,body,created,state) VALUES(?,?,?,?,?,?,?)",
                (kind, uid or "", key, title, body, iso(now or utcnow()), state))
            self.store.db.commit()
            return int(cur.lastrowid or 0)

    def _wake(self, now: datetime) -> list[tuple[str, str]]:
        rows = self.store.db.execute(
            "SELECT id, title, body FROM nudges WHERE state='snoozed' AND until <= ?", (iso(now),)).fetchall()
        with self.store._lock:
            for r in rows:
                self.store.db.execute("UPDATE nudges SET state='open', until=NULL WHERE id=?", (r["id"],))
            self.store.db.commit()
        return [(r["title"], r["body"]) for r in rows]

    # --- what the laptop and the phone show, and their buttons --------------------------------------
    def open_list(self, limit: int = 8) -> list[dict]:
        rows = self.store.db.execute(
            "SELECT * FROM nudges WHERE state='open' ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            it = self.store.get(r["item_uid"]) if r["item_uid"] else None
            out.append({"id": r["id"], "kind": r["kind"], "label": KINDS.get(r["kind"], ("", ""))[0],
                        "title": r["title"], "body": r["body"], "created": r["created"],
                        "can_done": bool(it and it.get("kind") in ("assignment", "task")
                                         and it.get("status") not in DONE_STATES)})
        return out

    def act(self, nudge_id, action: str, now: datetime | None = None) -> dict:
        """done (marks the item done) | snooze (an hour) | dismiss | never (turns this kind off)."""
        now = now or utcnow()
        try:
            nid = int(nudge_id)
        except (TypeError, ValueError):
            return {"ok": False, "error": "Unknown nudge."}
        r = self.store.db.execute("SELECT * FROM nudges WHERE id=?", (nid,)).fetchone()
        if r is None:
            return {"ok": False, "error": "That nudge is gone."}
        state, until, note = "dismissed", None, "Dismissed."
        if action == "done":
            if r["item_uid"] and self.store.get(r["item_uid"]):
                self.store.set_status(r["item_uid"], "done")
            state, note = "done", "Marked done."
        elif action == "snooze":
            state, until, note = "snoozed", iso(now + SNOOZE), "I'll bring it back in an hour."
        elif action == "never":
            if r["kind"] in KINDS and self.prefs is not None:
                self.prefs.set(pref_key(r["kind"]), False)
            with self.store._lock:
                self.store.db.execute("UPDATE nudges SET state='dismissed' WHERE kind=? AND state IN ('open','snoozed')",
                                      (r["kind"],))
                self.store.db.commit()
            note = f"No more “{KINDS.get(r['kind'], ('that',))[0]}” nudges. Turn them back on in Settings."
        elif action != "dismiss":
            return {"ok": False, "error": "Unknown action."}
        with self.store._lock:
            self.store.db.execute("UPDATE nudges SET state=?, until=? WHERE id=?", (state, until, nid))
            self.store.db.commit()
        return {"ok": True, "note": note}

    def held_since(self, start: datetime) -> int:
        return self.store.db.execute(
            "SELECT COUNT(*) FROM nudges WHERE state='open' AND created >= ?", (iso(start),)).fetchone()[0]


def install(n: "Nudges | None") -> None:
    global current
    current = n


# --- focus mode -------------------------------------------------------------------------------------
def focus_state(store: Store, now: datetime | None = None) -> dict:
    now = now or utcnow()
    until = parse_iso(store.kv_get("focus_until"))
    if until is None or until <= now:
        return {"on": False}
    return {"on": True, "subject": store.kv_get("focus_subject") or "", "ends": iso(until),
            "left": int((until - now).total_seconds()), "minutes": int(store.kv_get("focus_minutes") or 0)}


def focus_start(store: Store, minutes, subject: str = "", now: datetime | None = None) -> dict:
    now = now or utcnow()
    try:
        m = int(minutes)
    except (TypeError, ValueError):
        return {"ok": False, "error": "How many minutes?"}
    if not FOCUS_MIN <= m <= FOCUS_MAX:
        return {"ok": False, "error": f"Focus can be {FOCUS_MIN} to {FOCUS_MAX} minutes."}
    subject = " ".join(str(subject or "").split())[:60]
    store.kv_set("focus_until", iso(now + timedelta(minutes=m)))
    store.kv_set("focus_started", iso(now))
    store.kv_set("focus_minutes", str(m))
    store.kv_set("focus_subject", subject)
    store.kv_set("focus_checked", "")
    return {"ok": True, **focus_state(store, now)}


def focus_stop(store: Store, now: datetime | None = None) -> dict:
    now = now or utcnow()
    state = focus_state(store, now)
    if not state["on"]:
        return {"ok": True, "note": "Focus mode wasn't on."}
    started = parse_iso(store.kv_get("focus_started")) or now
    store.kv_set("focus_until", iso(now))
    store.kv_set("focus_checked", iso(now))        # stopped by hand: no check-in
    mins = max(1, int((now - started).total_seconds() // 60))
    return {"ok": True, "note": f"Focus ended after {mins} minute{'s' if mins != 1 else ''}."}


def focus_checkin(store: Store, now: datetime | None = None) -> tuple[str, str] | None:
    """(title, body) once, when a focus session has just run its full time."""
    now = now or utcnow()
    until = parse_iso(store.kv_get("focus_until"))
    if until is None or until > now or store.kv_get("focus_checked"):
        return None
    store.kv_set("focus_checked", iso(now))
    if now - until > timedelta(hours=2):            # the laptop was asleep: too late to cheer
        return None
    subject = store.kv_get("focus_subject") or ""
    mins = store.kv_get("focus_minutes") or "?"
    started = parse_iso(store.kv_get("focus_started")) or until
    held = 0
    n = current
    if n is not None:
        held = n.held_since(started)
    body = f"{mins} minutes{' on ' + subject if subject else ''}. Nice work. Take a short break."
    if held:
        body += f" {held} nudge{'s' if held != 1 else ''} came in while you focused."
    return "🎯 Focus done", body


# --- small helpers ----------------------------------------------------------------------------------
def _course(it: dict) -> str:
    return f" ({it['course_title']})" if it.get("course_title") else ""


def _ago(d: timedelta) -> str:
    mins = int(d.total_seconds() // 60)
    if mins < 60:
        return f"{mins} minutes"
    hours = mins // 60
    return f"{hours} hour{'s' if hours != 1 else ''}"


def _time(store: Store, it: dict) -> str:
    if it.get("all_day"):
        return "tonight"
    local = store.to_local(parse_iso(it["due_utc"]))
    return local.strftime("%I:%M %p").lstrip("0")


def _day(store: Store, it: dict, now: datetime) -> str:
    local = store.to_local(parse_iso(it["due_utc"]))
    today = store.to_local(now).date()
    if local.date() == today:
        day = "today"
    elif local.date() == today + timedelta(days=1):
        day = "tomorrow"
    elif (local.date() - today).days < 7:
        day = local.strftime("%A")
    else:
        day = local.strftime("%a %b ") + str(local.day)
    if it.get("all_day"):
        return day
    return f"{day} at {local.strftime('%I:%M %p').lstrip('0')}"
