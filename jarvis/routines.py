"""Routines and automations (stage 1.13): "when X happens, JARVIS does Y", set up with clicks, no code.

Triggers (one per routine)
  time      a time of day on chosen days ("weekdays at 3:30 PM"). Checked by the reminders daemon's
            half-minute tick (reminders.Daemon), not a loop of its own. A routine fires once a day, and
            not at all if the laptop was asleep for more than 20 minutes past its time.
  phrase    saying or typing a phrase ("Jarvis, homework time"). Matched here on the laptop, word for
            word, like "stop everything" (trust.wants_stop_all) and "new conversation": never sent to
            Claude to decide whether it matched.
  startup   JARVIS starting up.
  calendar  something JARVIS already notices on the school calendar: new work posted, or something due
            tonight. It reuses nudges.py's detection (Nudges.listen), so there is one detector, not two.

Steps (up to 8 per routine, in order)
  JARVIS's own safe things, done directly: say a line, read what's due or the morning brief aloud, open
  an app or a web page, start focus mode, play music (the media keys or a YouTube search), send a note to
  the user's own phone. Plus "Ask JARVIS to…": free text that runs through the normal brain
  (bridge.run_task), where policy.py and the Settings > Safety area rules apply to every tool call.

Safety (SAFETY.md, "Routines")
  * A routine can never do more than the user could by asking. Every direct step is the same JARVIS tool
    call the brain would make (step_tool), decided by the same rules (policy.Turn.decide, which applies
    trust.tighten), with a fresh Turn per run that also keeps the taint rule. Nothing is looser.
  * Anything that asks today still asks: on the phone when it's open there, else on the laptop. If nobody
    answers in time (ASK_SECONDS) the step is skipped, never done. Refused is refused.
  * Routines never send texts or email, delete, run commands, move money or type passwords on their own:
    there's no direct step for any of that, and the brain step goes through the same yes/no questions.
    Inside a routine the brain also can't change settings (ROUTINE_NEVER, refused outright).
  * A routine can't create or change routines or settings. JARVIS has no tool for routines at all: only
    the user's own clicks on the laptop or the paired phone (the app's Api, the phone's signed routes)
    reach save/delete/switch.
  * The emergency stop (trust.stop_all) ends a running routine and drops the queued ones.
  * Every run and each step lands in the safety log, so it shows on the Safety dashboard.
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import queue
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable

from .store import Store, iso, parse_iso, utcnow

log = logging.getLogger("jarvis.routines")

MAX_ROUTINES = 30
MAX_STEPS = 8
MAX_NAME, MAX_PHRASE, MAX_TEXT, MAX_TASK = 40, 60, 200, 300
TIME_WINDOW = timedelta(minutes=20)        # a time routine still fires this long after its time (a late tick)
CALENDAR_GAP = timedelta(minutes=10)       # a calendar routine runs at most once in this long
ASK_SECONDS = 90                           # how long a routine's question waits for an answer
BUSY_WAIT = 120                            # how long a step waits for JARVIS to finish another request
FOCUS_MIN, FOCUS_MAX = 5, 180

DAY_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
WEEKDAYS, WEEKEND, EVERY_DAY = [0, 1, 2, 3, 4], [5, 6], [0, 1, 2, 3, 4, 5, 6]
TRIGGERS = (("time", "At a time of day"), ("phrase", "When you say a phrase"),
            ("startup", "When JARVIS starts"), ("calendar", "When your school calendar changes"))
CALENDAR_EVENTS = (("new_work", "New work is posted"), ("tonight", "Something is due tonight"))
STEP_KINDS = (("say", "Say something"), ("due", "Read what's due"), ("brief", "Read the morning brief"),
              ("open_app", "Open an app or file"), ("open_link", "Open a web page"),
              ("focus", "Start focus mode"), ("music", "Play music"),
              ("phone_note", "Send a note to your phone"), ("ask", "Ask JARVIS to…"))
DUE_WHEN = (("today", "today"), ("tonight", "tonight"), ("tomorrow", "tomorrow"))
_STEP_KEYS = {k for k, _ in STEP_KINDS}
_EVENT_KEYS = {k for k, _ in CALENDAR_EVENTS}

# Inside a routine, the brain is refused these outright (stricter than policy.py, never looser):
# changing a setting is the user's own click.
ROUTINE_NEVER = {"nudge_settings"}

ROUTINE_NOTE = ("\n(This comes from the user's own routine “{name}”, set up earlier and running on its own "
                "now; they may not be at the laptop. Do just this. Anything that needs a yes is asked, and if "
                "nobody answers it's skipped. Reply in one or two short plain sentences.)")

TEMPLATES = {
    "morning": {"name": "Morning", "about": "Weekdays at 7:00 AM: the morning brief out loud, and a note on your phone.",
                "trigger": {"kind": "time", "time": "07:00", "days": WEEKDAYS},
                "steps": [{"kind": "brief"},
                          {"kind": "phone_note", "text": "Good morning! Today's list is on the Today card."}]},
    "homework": {"name": "Homework time", "about": "Say “Jarvis, homework time”: what's due tonight, 45 minutes "
                                                   "of focus, and study music.",
                 "trigger": {"kind": "phrase", "phrase": "homework time"},
                 "steps": [{"kind": "due", "when": "tonight"}, {"kind": "focus", "minutes": 45, "subject": "homework"},
                           {"kind": "music", "query": "lofi study music"}]},
    "bedtime": {"name": "Bedtime", "about": "Every night at 9:30 PM: what's due tomorrow, and time to wind down.",
                "trigger": {"kind": "time", "time": "21:30", "days": EVERY_DAY},
                "steps": [{"kind": "due", "when": "tomorrow"},
                          {"kind": "say", "text": "That's it for today. Time to wind down for the night."},
                          {"kind": "phone_note", "text": "Bedtime. Time to put the phone down."}]},
}

SCHEMA = """
CREATE TABLE IF NOT EXISTS routines (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, enabled INTEGER DEFAULT 1, trig TEXT, steps TEXT,
    template TEXT DEFAULT '', created TEXT, updated TEXT, fired TEXT DEFAULT '',
    last_run TEXT DEFAULT '', last_result TEXT DEFAULT ''
);
"""


class StepFailed(Exception):
    """A step that was allowed but couldn't be done (no phone paired, an app that won't open)."""


def _clean(text, most: int) -> str:
    return " ".join(str(text or "").split())[:most]


# --- phrases ---------------------------------------------------------------------------------------------
_FILLER_START = ("hey", "ok", "okay", "jarvis", "please")
_FILLER_END = ("please", "jarvis", "now")


def normalize_phrase(text: object) -> str:
    """'Hey Jarvis, homework time!' -> 'homework time'. Lower case, words only, without the wake words."""
    words = re.sub(r"[^a-z0-9']+", " ", str(text or "").lower().replace("’", "'")).split()
    while words and words[0] in _FILLER_START:
        words.pop(0)
    while words and words[-1] in _FILLER_END:
        words.pop()
    return " ".join(words)


def _reserved(phrase: str) -> str:
    """Why a phrase can't start a routine ('' when it can): it already means something to JARVIS."""
    from .conversation import wants_new
    from .selfcheck import is_self_check
    from .trust import wants_stop_all
    if wants_stop_all(phrase) or wants_stop_all("jarvis " + phrase):
        return "That phrase is the emergency stop."
    if wants_new(phrase) or is_self_check(phrase) or phrase in ("goodbye", "shut down", "stop listening",
                                                                "go to sleep", "stop", "cancel", "never mind"):
        return "JARVIS already uses that phrase for something else."
    return ""


# --- what each step is, in policy.py's terms --------------------------------------------------------------
def step_tool(step: dict) -> tuple[str, dict]:
    """The JARVIS tool call a direct step is, exactly as the brain would make it. policy.py decides it."""
    k = step.get("kind")
    if k in ("say", "phone_note"):
        return "mcp__jarvis__set_reminder", {"note": step.get("text", "")}
    if k == "due":
        return "mcp__jarvis__list_work", {"range": "tomorrow" if step.get("when") == "tomorrow" else "today"}
    if k == "brief":
        return "mcp__jarvis__briefing", {}
    if k == "open_app":
        return "mcp__jarvis__open_app", {"target": step.get("target", "")}
    if k == "open_link":
        return "mcp__jarvis__open_url", {"url": step.get("url", "")}
    if k == "focus":
        return "mcp__jarvis__focus", {"minutes": step.get("minutes", 25), "subject": step.get("subject", "")}
    if k == "music":
        if step.get("query"):
            return "mcp__jarvis__play_youtube", {"query": step["query"]}
        return "mcp__jarvis__media", {"action": "play_pause"}
    raise ValueError(f"not a direct step: {k}")


def decide_step(turn, step: dict):
    """policy.py and the Settings > Safety area rules for one direct step, plus the routine-only rules.
    Never looser than turn.decide (trust.stricter keeps the stricter of two decisions)."""
    from . import trust
    from .policy import DENY, Decision
    tool, args = step_tool(step)
    d = turn.decide(tool, args)
    if step.get("kind") == "phone_note":           # reaches the user's phone: the Phone and texts area too
        d = trust.stricter(d, trust.tighten(d, "mcp__jarvis__send_to_phone", args))
    if tool.rsplit("__", 1)[-1] in ROUTINE_NEVER:
        d = Decision(DENY, "Routines can't change settings; only you can.")
    return d


def routine_rules(d, tool: str):
    """For the brain inside a routine: ROUTINE_NEVER and anything about routines are refused."""
    from .policy import DENY, Decision, _split
    server, name = _split(str(tool or ""))
    if (server == "jarvis" and name in ROUTINE_NEVER) or "routine" in name.lower():
        return Decision(DENY, "A routine can't change settings or routines; only the user can, with their "
                              "own clicks. Say it wasn't done.")
    return d


@contextlib.contextmanager
def stricter_brain(jarvis):
    """While a routine's "Ask JARVIS to…" step runs: the brain's rules plus routine_rules."""
    turn = getattr(jarvis, "turn", None)
    if turn is None:
        yield
        return
    had = "decide" in vars(turn)
    old = vars(turn).get("decide")
    inner = turn.decide

    def decide(tool, args):
        return routine_rules(inner(tool, args), tool)
    turn.decide = decide
    try:
        yield
    finally:
        if had:
            turn.decide = old
        else:
            del turn.decide


# --- words for the pages and the log -----------------------------------------------------------------------
def _clock(hhmm: str) -> str:
    h, m = (int(x) for x in hhmm.split(":"))
    return f"{(h % 12) or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def days_text(days: list[int]) -> str:
    d = sorted(set(days))
    if d == EVERY_DAY:
        return "Every day"
    if d == WEEKDAYS:
        return "Weekdays"
    if d == WEEKEND:
        return "Weekends"
    return ", ".join(DAY_NAMES[i] for i in d)


def trigger_text(t: dict) -> str:
    k = t.get("kind")
    if k == "time":
        return f"{days_text(t.get('days') or [])} at {_clock(t.get('time', '07:00'))}"
    if k == "phrase":
        return f"When you say “Jarvis, {t.get('phrase', '')}”"
    if k == "startup":
        return "When JARVIS starts"
    if k == "calendar":
        return "When new work is posted" if t.get("event") == "new_work" else "When something is due tonight"
    return "Never"


def step_text(s: dict) -> str:
    k = s.get("kind")
    if k == "say":
        return f"Say “{s.get('text', '')}”"
    if k == "due":
        return f"Read what's due {s.get('when', 'today')}"
    if k == "brief":
        return "Read the morning brief"
    if k == "open_app":
        return f"Open {s.get('target', '')}"
    if k == "open_link":
        return f"Open {s.get('url', '')}"
    if k == "focus":
        return f"Focus for {s.get('minutes', 25)} minutes" + (f" on {s['subject']}" if s.get("subject") else "")
    if k == "music":
        return f"Play “{s['query']}” on YouTube" if s.get("query") else "Press play (media keys)"
    if k == "phone_note":
        return f"Note to your phone: “{s.get('text', '')}”"
    if k == "ask":
        return f"Ask JARVIS: “{s.get('task', '')}”"
    return k or "?"


def _log_text(s: dict) -> str:
    """For the safety log: a note's wording stays out of it, like a text's (safety_log.py)."""
    if s.get("kind") == "phone_note":
        return "Send a note to your phone"
    if s.get("kind") == "open_link":
        from .policy import describe
        return describe("mcp__jarvis__open_url", {"url": s.get("url", "")}).capitalize()
    return step_text(s)


def question_text(s: dict) -> str:
    """How a step's yes/no question starts ("I'd like to … Do I have your permission?")."""
    from .policy import describe
    k = s.get("kind")
    if k in ("open_app", "open_link"):
        return describe(*step_tool(s))
    return {"say": "say a line out loud", "due": "read out what's due", "brief": "read out your morning brief",
            "focus": f"start focus mode for {s.get('minutes', 25)} minutes",
            "music": f"play {s['query']} on YouTube" if s.get("query") else "press play",
            "phone_note": "send a note to your phone"}.get(k, step_text(s).lower())


# --- checking what the user typed ---------------------------------------------------------------------------
def clean_trigger(t) -> tuple[dict | None, str]:
    if not isinstance(t, dict):
        return None, "Pick when the routine runs."
    k = t.get("kind")
    if k == "time":
        hhmm = str(t.get("time") or "")
        m = re.fullmatch(r"([01]?\d|2[0-3]):([0-5]\d)", hhmm)
        if not m:
            return None, "Pick a time like 15:30."
        days = t.get("days")
        if not isinstance(days, list) or not days:
            return None, "Pick at least one day."
        try:
            days = sorted({int(d) for d in days})
        except (TypeError, ValueError):
            return None, "Pick the days from the list."
        if not all(0 <= d <= 6 for d in days):
            return None, "Pick the days from the list."
        return {"kind": "time", "time": f"{int(m.group(1)):02d}:{m.group(2)}", "days": days}, ""
    if k == "phrase":
        phrase = normalize_phrase(t.get("phrase"))[:MAX_PHRASE]
        if len(phrase) < 3:
            return None, "Type the phrase you'll say, like “homework time”."
        why = _reserved(phrase)
        if why:
            return None, why
        return {"kind": "phrase", "phrase": phrase}, ""
    if k == "startup":
        return {"kind": "startup"}, ""
    if k == "calendar":
        ev = t.get("event")
        if ev not in _EVENT_KEYS:
            return None, "Pick which calendar change starts it."
        return {"kind": "calendar", "event": ev}, ""
    return None, "Pick when the routine runs."


def clean_step(s) -> tuple[dict | None, str]:
    if not isinstance(s, dict) or s.get("kind") not in _STEP_KEYS:
        return None, "Pick what each step does."
    k = s["kind"]
    if k in ("say", "phone_note"):
        text = _clean(s.get("text"), MAX_TEXT)
        return ({"kind": k, "text": text}, "") if text else (None, "Type what JARVIS should say or send.")
    if k == "due":
        when = s.get("when") if s.get("when") in ("today", "tonight", "tomorrow") else "today"
        return {"kind": k, "when": when}, ""
    if k == "brief":
        return {"kind": k}, ""
    if k == "open_app":
        target = _clean(s.get("target"), MAX_TEXT)
        return ({"kind": k, "target": target}, "") if target else (None, "Type the app, file or folder to open.")
    if k == "open_link":
        url = str(s.get("url") or "").strip()
        if re.match(r"^[a-z][a-z0-9+.\-]*:(?!\d)", url, re.I) and not re.match(r"^https?://", url, re.I):
            return None, "Type a web address, like https://example.com."      # javascript:, file:, mailto:...
        if url and "://" not in url:
            url = "https://" + url
        if not re.fullmatch(r"https?://[^\s<>\"']{3,500}", url):
            return None, "Type a web address, like https://example.com."
        return {"kind": k, "url": url}, ""
    if k == "focus":
        try:
            minutes = int(s.get("minutes") or 25)
        except (TypeError, ValueError):
            return None, "How many minutes of focus?"
        if not FOCUS_MIN <= minutes <= FOCUS_MAX:
            return None, f"Focus can be {FOCUS_MIN} to {FOCUS_MAX} minutes."
        return {"kind": k, "minutes": minutes, "subject": _clean(s.get("subject"), 60)}, ""
    if k == "music":
        return {"kind": k, "query": _clean(s.get("query"), 100)}, ""
    task = _clean(s.get("task"), MAX_TASK + 1)
    if not task:
        return None, "Type what JARVIS should do."
    if len(task) > MAX_TASK:
        return None, f"Keep “Ask JARVIS” under {MAX_TASK} characters."
    return {"kind": "ask", "task": task}, ""


def clean_routine(data) -> tuple[dict | None, str]:
    if not isinstance(data, dict):
        return None, "Something went wrong with that routine."
    name = _clean(data.get("name"), MAX_NAME)
    if not name:
        return None, "Give the routine a name."
    trig, err = clean_trigger(data.get("trigger"))
    if err:
        return None, err
    raw = data.get("steps")
    if not isinstance(raw, list) or not raw:
        return None, "Add at least one step."
    if len(raw) > MAX_STEPS:
        return None, f"A routine can have up to {MAX_STEPS} steps."
    steps = []
    for s in raw:
        st, err = clean_step(s)
        if err:
            return None, err
        steps.append(st)
    return {"name": name, "trigger": trig, "steps": steps}, ""


# --- the routines themselves (JARVIS's sqlite store) ---------------------------------------------------------
class Routines:
    """The saved routines. Every change here is the user's own click (the app's Api, the phone's routes)."""

    def __init__(self, store: Store):
        self.store = store
        with store._lock:
            store.db.executescript(SCHEMA)
            store.db.commit()

    def _row(self, r) -> dict:
        d = dict(r)
        d["enabled"] = bool(d["enabled"])
        d["trigger"] = json.loads(d.pop("trig") or "{}")
        d["steps"] = json.loads(d["steps"] or "[]")
        return d

    def all(self) -> list[dict]:
        rows = self.store.db.execute("SELECT * FROM routines ORDER BY id").fetchall()
        return [self._row(r) for r in rows]

    def get(self, rid) -> dict | None:
        try:
            rid = int(rid)
        except (TypeError, ValueError):
            return None
        r = self.store.db.execute("SELECT * FROM routines WHERE id=?", (rid,)).fetchone()
        return self._row(r) if r else None

    def view(self, r: dict) -> dict:
        """One routine for the laptop and phone pages, with what each step will do about asking."""
        from .policy import CONFIRM, DENY, Turn
        steps = []
        for s in r["steps"]:
            note = ""
            if s["kind"] == "ask":
                note = "Asks first before anything risky"
            else:
                d = decide_step(Turn(), s)
                note = "Asks first" if d.action == CONFIRM else ("Won't run: " + d.reason) if d.action == DENY else ""
            steps.append({**s, "text": step_text(s), "note": note})
        return {"id": r["id"], "name": r["name"], "enabled": r["enabled"], "trigger": r["trigger"],
                "when": trigger_text(r["trigger"]), "steps": steps, "template": r.get("template") or "",
                "last_run": r.get("last_run") or "", "last_result": r.get("last_result") or ""}

    def dry_run(self, rid) -> dict:
        """What a run would do, step by step, under today's rules and area settings. Does nothing."""
        r = self.get(rid)
        if r is None:
            return {"ok": False, "error": "That routine is gone."}
        v = self.view(r)
        lines = [{"text": s["text"], "will": ("Won't run" if s["note"].startswith("Won't") else
                                              "Asks you first" if s["note"].startswith("Asks") else "Does it")
                  + (": " + s["note"][len("Won't run: "):] if s["note"].startswith("Won't") else "")}
                 for s in v["steps"]]
        return {"ok": True, "name": r["name"], "when": v["when"], "steps": lines}

    def listing(self, running: dict | None = None) -> dict:
        mine = self.all()
        have = {r.get("template") for r in mine}
        return {"ok": True, "routines": [self.view(r) for r in mine],
                "templates": [{"key": k, "name": t["name"], "about": t["about"], "added": k in have}
                              for k, t in TEMPLATES.items()],
                "running": running or {"running": None, "queued": 0},
                "kinds": [list(x) for x in STEP_KINDS], "triggers": [list(x) for x in TRIGGERS],
                "events": [list(x) for x in CALENDAR_EVENTS], "days": list(DAY_NAMES), "max_steps": MAX_STEPS}

    def _phrase_taken(self, phrase: str, rid: int | None) -> bool:
        return any(r["trigger"].get("kind") == "phrase" and r["trigger"].get("phrase") == phrase
                   and r["id"] != rid for r in self.all())

    def save(self, data, now: datetime | None = None, template: str = "") -> dict:
        """Add (no id) or change (id) a routine. The user's own click only."""
        clean, err = clean_routine(data)
        if err:
            return {"ok": False, "error": err}
        rid = data.get("id") if isinstance(data, dict) else None
        old = self.get(rid) if rid not in (None, "") else None
        if rid not in (None, "") and old is None:
            return {"ok": False, "error": "That routine is gone."}
        trig = clean["trigger"]
        if trig["kind"] == "phrase" and self._phrase_taken(trig["phrase"], old and old["id"]):
            return {"ok": False, "error": "Another routine already uses that phrase."}
        if old is None and len(self.all()) >= MAX_ROUTINES:
            return {"ok": False, "error": f"JARVIS keeps up to {MAX_ROUTINES} routines."}
        now = now or utcnow()
        fired = _already_fired_key(self.store, trig, now)       # set at 3:35 for 3:30: starts next time
        enabled = bool(data.get("enabled", True)) if old is None else old["enabled"]
        with self.store._lock:
            if old is None:
                cur = self.store.db.execute(
                    "INSERT INTO routines(name,enabled,trig,steps,template,created,updated,fired) VALUES(?,?,?,?,?,?,?,?)",
                    (clean["name"], int(enabled), json.dumps(trig), json.dumps(clean["steps"]), template,
                     iso(now), iso(now), fired))
                rid = cur.lastrowid
            else:
                self.store.db.execute("UPDATE routines SET name=?, trig=?, steps=?, updated=?, fired=? WHERE id=?",
                                      (clean["name"], json.dumps(trig), json.dumps(clean["steps"]), iso(now),
                                       fired, old["id"]))
                rid = old["id"]
            self.store.db.commit()
        return {"ok": True, "routine": self.view(self.get(rid))}

    def add_template(self, key: str, now: datetime | None = None) -> dict:
        t = TEMPLATES.get(str(key or ""))
        if t is None:
            return {"ok": False, "error": "Pick one of the ready-made routines."}
        if any(r.get("template") == key for r in self.all()):
            return {"ok": False, "error": f"“{t['name']}” is already in your routines."}
        data = {"name": t["name"], "trigger": dict(t["trigger"]), "steps": [dict(s) for s in t["steps"]],
                "enabled": True}
        if t["trigger"]["kind"] == "phrase" and self._phrase_taken(t["trigger"]["phrase"], None):
            data["enabled"] = False
            r = self.save({**data, "trigger": {"kind": "startup"}}, now, template=key)
            return {**r, "note": "Another routine already uses that phrase, so this one starts when JARVIS "
                                 "starts and is switched off. Edit it to pick a phrase."} if r.get("ok") else r
        return self.save(data, now, template=key)

    def set_enabled(self, rid, on) -> dict:
        r = self.get(rid)
        if r is None:
            return {"ok": False, "error": "That routine is gone."}
        with self.store._lock:
            self.store.db.execute("UPDATE routines SET enabled=? WHERE id=?", (int(on is True), r["id"]))
            self.store.db.commit()
        return {"ok": True, "routine": self.view(self.get(r["id"]))}

    def delete(self, rid, sure=False) -> dict:
        """Only after the page's own "are you sure?" (the request must say so)."""
        r = self.get(rid)
        if r is None:
            return {"ok": False, "error": "That routine is gone."}
        if sure is not True:
            return {"ok": False, "error": "Confirm first: are you sure?"}
        with self.store._lock:
            self.store.db.execute("DELETE FROM routines WHERE id=?", (r["id"],))
            self.store.db.commit()
        return {"ok": True, "name": r["name"]}

    def mark_fired(self, rid: int, key: str) -> None:
        with self.store._lock:
            self.store.db.execute("UPDATE routines SET fired=? WHERE id=?", (key, rid))
            self.store.db.commit()

    def mark_run(self, rid: int, result: str, now: datetime | None = None) -> None:
        with self.store._lock:
            self.store.db.execute("UPDATE routines SET last_run=?, last_result=? WHERE id=?",
                                  (iso(now or utcnow()), result[:200], rid))
            self.store.db.commit()

    def by_phrase(self, text: object) -> dict | None:
        said = normalize_phrase(text)
        if not said:
            return None
        for r in self.all():
            if r["enabled"] and r["trigger"].get("kind") == "phrase" and r["trigger"].get("phrase") == said:
                return r
        return None


def _time_key(store: Store, trig: dict, now: datetime) -> str:
    """'time:2026-12-14' when a time routine is due at `now` (its day, within TIME_WINDOW), else ''."""
    if trig.get("kind") != "time":
        return ""
    local = store.to_local(now)
    if local.weekday() not in (trig.get("days") or []):
        return ""
    h, m = (int(x) for x in trig["time"].split(":"))
    at = local.replace(hour=h, minute=m, second=0, microsecond=0)
    return f"time:{local:%Y-%m-%d}" if at <= local < at + TIME_WINDOW else ""


def _already_fired_key(store: Store, trig: dict, now: datetime) -> str:
    return _time_key(store, trig, now)


# --- what JARVIS reads out -----------------------------------------------------------------------------------
def due_text(store: Store, when: str = "today", now: datetime | None = None) -> str:
    from .brief import _list
    from .tasks import Planner
    p = Planner(store)
    now = now or utcnow()
    if when == "tonight":
        local = store.to_local(now)
        end = (local + timedelta(days=1)).replace(hour=6, minute=0, second=0, microsecond=0)
        rows = p.window(now, end.astimezone(timezone.utc), now=now)
        label = "tonight"
    elif when == "tomorrow":
        rows, label = p.named_range("tomorrow", now=now), "tomorrow"
    else:
        rows, label = p.named_range("today", now=now), "today"
    if not rows:
        return f"Nothing is due {label}."
    n = len(rows)
    return f"{n} thing{'s' if n != 1 else ''} due {label}: {_list(rows, 5)}."


def brief_text(store: Store, now: datetime | None = None) -> tuple[str, str]:
    from .brief import morning_brief
    from .tasks import Planner
    weather = None
    try:
        from . import companion
        if companion.current is not None:
            weather = companion.current.weather_now()
    except Exception:
        weather = None
    return morning_brief(Planner(store), weather, now=now)


def run_own_tool(store: Store, name: str, args: dict) -> str:
    """Runs one of JARVIS's own tools exactly as the brain would (the same code), once policy said yes."""
    if name == "focus":
        from . import nudges
        r = nudges.focus_start(store, args.get("minutes"), args.get("subject") or "")
        if not r.get("ok"):
            raise StepFailed(r.get("error") or "Focus mode didn't start.")
        return f"Focus mode on for {r['minutes']} minutes."
    from .systools import build_system_tools
    tools = {t.name: t for t in build_system_tools(store)}
    if name not in tools:
        raise StepFailed("That isn't something a routine can do.")
    res = asyncio.run(tools[name].handler(args))
    text = " ".join(c.get("text", "") for c in (res or {}).get("content", []) if isinstance(c, dict))
    if (res or {}).get("is_error"):
        raise StepFailed(text or "It didn't work.")
    return text


# --- running a routine -----------------------------------------------------------------------------------------
@dataclass
class Hooks:
    """How a run reaches the rest of JARVIS. Each is optional; tests pass fakes.

    notify(title, body, spoken)           show it on the laptop and phone, and say it unless it's quiet hours
    ask(question, stop) -> True/False/None a yes/no for a step that needs one; None = nobody answered in time
    tool(name, args) -> str               one of JARVIS's own tools (run_own_tool)
    brain(task, routine, stop) -> dict|None  "Ask JARVIS to…" through bridge.run_task; None = brain not running
    phone_note(title, text)               a note in the phone's JARVIS chat and a notification
    """
    notify: Callable | None = None
    ask: Callable | None = None
    tool: Callable | None = None
    brain: Callable | None = None
    phone_note: Callable | None = None


class Runner:
    """Runs routines one at a time on its own worker thread (steps may wait for a yes, so never on the
    reminders daemon's tick). stop() is the emergency stop's: it ends the run and drops the queue."""

    def __init__(self, store: Store, hooks: Hooks | None = None):
        self.store = store
        self.book = Routines(store)
        self.hooks = hooks or Hooks()
        self._q: "queue.Queue[tuple[dict, str]]" = queue.Queue()
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._stop_ev: threading.Event | None = None
        self.now_running: dict | None = None

    # --- the queue -------------------------------------------------------------------------------
    def submit(self, routine: dict, why: str) -> bool:
        if not routine or not routine.get("steps"):
            return False
        with self._lock:
            if self.now_running and self.now_running["id"] == routine["id"]:
                return False                         # already running: once is enough
            if any(r["id"] == routine["id"] for r, _ in list(self._q.queue)):
                return False
            self._q.put((routine, why))
            if self._worker is None or not self._worker.is_alive():
                self._worker = threading.Thread(target=self._work, name="jarvis-routines", daemon=True)
                self._worker.start()
        return True

    def _work(self) -> None:
        while True:
            try:
                routine, why = self._q.get(timeout=5)
            except queue.Empty:
                with self._lock:
                    if self._q.empty():
                        self._worker = None
                        return
                continue
            try:
                self.run(routine, why)
            except Exception:
                log.exception("routine crashed")

    def state(self) -> dict:
        r = self.now_running
        return {"running": dict(r) if r else None, "queued": self._q.qsize()}

    def stop(self) -> bool:
        """The emergency stop: end the running routine, forget the queued ones. True if anything was."""
        dropped = 0
        while True:
            try:
                self._q.get_nowait()
                dropped += 1
            except queue.Empty:
                break
        ev = self._stop_ev
        running = self.now_running is not None and ev is not None
        if running:
            ev.set()
        return bool(running or dropped)

    # --- one run -----------------------------------------------------------------------------------
    def _journal(self):
        from .safety_log import SafetyLog
        return SafetyLog(self.store)

    def run(self, routine: dict, why: str = "") -> dict:
        """Runs every step in order. Returns {"done", "skipped", "stopped", "result"}."""
        from .policy import Turn
        stop = threading.Event()
        name = routine["name"]
        label = f"Routine: {name}"
        steps = list(routine.get("steps") or [])
        self._stop_ev = stop
        self.now_running = {"id": routine["id"], "name": name, "step": 0, "of": len(steps)}
        journal = self._journal()
        journal.record("routine", f"Started “{name}”", why, request=label)
        turn = Turn()                       # this run's taint rule: fresh, as a request in the user's own words
        done = skipped = 0
        stopped = False
        try:
            for i, step in enumerate(steps, 1):
                if stop.is_set():
                    stopped = True
                    break
                self.now_running = {**self.now_running, "step": i}
                try:
                    ok = self._step(routine, step, turn, stop, journal, label)
                except StepFailed as exc:
                    journal.record("declined", _log_text(step), f"It couldn't be done: {exc}", request=label)
                    ok = False
                except Exception as exc:
                    log.exception("routine step failed")
                    journal.record("declined", _log_text(step), f"Something went wrong ({type(exc).__name__}), "
                                   "so it was skipped.", request=label)
                    ok = False
                if stop.is_set():
                    stopped = True
                    if ok:
                        done += 1
                    break
                done, skipped = done + bool(ok), skipped + (not ok)
        finally:
            self.now_running = None
            self._stop_ev = None
        left = len(steps) - done - skipped
        if stopped:
            result = f"Stopped by the emergency stop after {done} of {len(steps)} steps."
            journal.record("stopped", f"“{name}” stopped", "the emergency stop", request=label)
        else:
            result = (f"Done: all {done} steps." if not skipped else
                      f"{done} of {len(steps)} steps done, {skipped} skipped.")
            journal.record("routine", f"Finished “{name}”: {result}", request=label)
        try:
            self.book.mark_run(routine["id"], result)
        except Exception:
            pass
        return {"done": done, "skipped": skipped + (left if stopped else 0), "stopped": stopped, "result": result}

    def _say(self, title: str, body: str, spoken: str | None = None) -> None:
        if self.hooks.notify is not None:
            self.hooks.notify(title, body, spoken or body)

    def _step(self, routine: dict, step: dict, turn, stop: threading.Event, journal, label: str) -> bool:
        from . import trust
        from .policy import ALLOW, CONFIRM, DENY
        name = routine["name"]
        if step["kind"] == "ask":
            return self._brain_step(routine, step, stop, journal, label)
        tool, args = step_tool(step)
        d = decide_step(turn, step)
        what = _log_text(step)
        if d.action == DENY:
            journal.record("refused", what, d.reason, d.tainted, request=label)
            return False
        if d.action == CONFIRM:
            ans = self.hooks.ask(f"{question_text(step)} for your “{name}” routine", stop) if self.hooks.ask else None
            if stop.is_set():
                return False
            if ans is not True:
                why = ("You said no, so it was skipped." if ans is False
                       else "Nobody answered in time, so it was skipped.")
                journal.record("declined", what, why, d.tainted, request=label)
                return False
            journal.record("approved", what, d.reason, d.tainted, request=label)
            trust.approved(d)
        turn.saw(tool, args)
        self._do(routine, step, tool, args)
        if d.action == ALLOW:
            journal.record("allowed", what, request=label)
        return True

    def _do(self, routine: dict, step: dict, tool: str, args: dict) -> None:
        k, title = step["kind"], f"🔁 {routine['name']}"
        if k == "say":
            self._say(title, step["text"])
        elif k == "due":
            self._say(title, due_text(self.store, step.get("when", "today")))
        elif k == "brief":
            short, text = brief_text(self.store)
            self._say("☀️ " + routine["name"], text, text)
        elif k == "phone_note":
            if self.hooks.phone_note is None:
                raise StepFailed("JARVIS on your phone isn't running.")
            self.hooks.phone_note(title, step["text"])
        else:
            if self.hooks.tool is None:
                raise StepFailed("That isn't available right now.")
            self.hooks.tool(tool.rsplit("__", 1)[-1], args)

    def _brain_step(self, routine: dict, step: dict, stop: threading.Event, journal, label: str) -> bool:
        what = _log_text(step)
        r = self.hooks.brain(step["task"], routine, stop) if self.hooks.brain else None
        if stop.is_set():
            return False
        if r is None:
            journal.record("declined", what, "JARVIS's brain isn't running right now, so it was skipped.", request=label)
            return False
        summary = str(r.get("summary") or "")
        if summary:
            self._say(f"🔁 {routine['name']}", summary)
        if not r.get("ok"):
            journal.record("declined", what, summary or "It wasn't done.", request=label)
            return False
        journal.record("allowed", what, request=label)
        return True


# --- the scheduler: triggers, and the parts of the running JARVIS a run needs -----------------------------------
class Scheduler:
    """Made by the reminders daemon (reminders.Daemon), which calls tick() every half minute.

    attach() hands it the running brain, the Claude app bridge, its event loop and the phone page once
    they exist (jarvis/__main__.py). Without them a routine still runs its direct steps; a step that
    needs a yes is skipped (nobody to ask) and "Ask JARVIS to…" is skipped (no brain)."""

    def __init__(self, store: Store, notifier=None, quiet: Callable[[], bool] | None = None):
        self.store = store
        self.book = Routines(store)
        self.notifier = notifier
        self.quiet = quiet or (lambda: False)
        self.jarvis = self.bridge = self.loop = self.companion = None
        self._started = False
        self._cal_last: dict[int, datetime] = {}
        self.runner = Runner(store, Hooks(notify=self._notify, ask=self._ask, tool=self._tool,
                                          brain=self._brain, phone_note=self._phone_note))

    def attach(self, jarvis=None, bridge=None, loop=None, companion=None) -> None:
        for k, v in (("jarvis", jarvis), ("bridge", bridge), ("loop", loop), ("companion", companion)):
            if v is not None:
                setattr(self, k, v)

    # --- triggers ----------------------------------------------------------------------------------
    def tick(self, now: datetime | None = None) -> int:
        """Time routines that are due. Returns how many were started."""
        now = now or utcnow()
        n = 0
        for r in self.book.all():
            if not r["enabled"]:
                continue
            key = _time_key(self.store, r["trigger"], now)
            if key and r.get("fired") != key:
                self.book.mark_fired(r["id"], key)
                n += self.runner.submit(r, trigger_text(r["trigger"]))
        return n

    def calendar(self, kind: str, found: list, now: datetime | None = None) -> int:
        """nudges.py noticed something new: (kind, title, body) for each. Calendar routines for it run once."""
        if kind not in _EVENT_KEYS or not found:
            return 0
        now = now or utcnow()
        what = "; ".join(str(b) for _, b in found[:2])[:160]
        n = 0
        for r in self.book.all():
            t = r["trigger"]
            if not r["enabled"] or t.get("kind") != "calendar" or t.get("event") != kind:
                continue
            last = self._cal_last.get(r["id"])
            if last is not None and now - last < CALENDAR_GAP:
                continue
            self._cal_last[r["id"]] = now
            n += self.runner.submit(r, f"{trigger_text(t)}: {what}")
        return n

    def started(self) -> int:
        """JARVIS is up (after the greeting). Startup routines run once per start."""
        if self._started:
            return 0
        self._started = True
        return sum(self.runner.submit(r, "JARVIS started") for r in self.book.all()
                   if r["enabled"] and r["trigger"].get("kind") == "startup")

    def heard(self, text: object, where: str = "laptop") -> str | None:
        """Words said or typed (laptop or phone). The reply when they're a routine's phrase, else None."""
        r = self.book.by_phrase(text)
        if r is None:
            return None
        if not self.runner.submit(r, f"You said “{r['trigger']['phrase']}”" + (" on your phone" if where == "phone" else "")):
            return f"“{r['name']}” is already running."
        return f"Starting your “{r['name']}” routine."

    def run_now(self, rid, where: str = "laptop") -> dict:
        r = self.book.get(rid)
        if r is None:
            return {"ok": False, "error": "That routine is gone."}
        if not self.runner.submit(r, "Run now" + (" on your phone" if where == "phone" else " on the laptop")):
            return {"ok": False, "error": f"“{r['name']}” is already running."}
        return {"ok": True, "note": f"Running “{r['name']}”."}

    # --- hooks for the runner -------------------------------------------------------------------------
    def _notify(self, title: str, body: str, spoken: str) -> None:
        if self.notifier is None:
            return
        try:
            self.notifier.send(title, body, spoken=spoken, speak=not self.quiet())
        except Exception:
            log.exception("routine message failed")

    def _tool(self, name: str, args: dict) -> str:
        return run_own_tool(self.store, name, args)

    def _phone_note(self, title: str, text: str) -> None:
        from . import companion
        if companion.current is None:
            raise StepFailed("JARVIS on your phone isn't switched on.")
        companion.say_on_phones(f"{title}: {text}")
        companion.notify_phones(title, text, "routine")

    def _busy(self) -> bool:
        b = self.bridge
        return bool(getattr(b, "busy", False)) if b is not None else bool(getattr(self.jarvis, "busy", False))

    def _wait_idle(self, stop: threading.Event) -> bool:
        end = time.monotonic() + BUSY_WAIT
        while self._busy():
            if stop.is_set() or time.monotonic() > end:
                return False
            stop.wait(1.0)
        return True

    async def _ask_async(self, question: str, laptop_ask=None):
        """On the phone when it's open there, else on the laptop. None = no answer in time."""
        c = self.companion
        if c is not None and getattr(c, "looking", lambda: False)():
            return bool(await c.ask(question))      # the phone's own wait; no answer = no
        ask = laptop_ask or getattr(getattr(self.jarvis, "confirmer", None), "ask", None)
        if ask is None:
            return None
        try:
            return bool(await asyncio.wait_for(ask(question), ASK_SECONDS))
        except asyncio.TimeoutError:
            return None

    def _ask(self, question: str, stop: threading.Event):
        loop = self.loop
        if loop is None or (self.jarvis is None and self.companion is None):
            return None                               # nobody to ask: skipped
        if not self._wait_idle(stop):
            return None
        fut = asyncio.run_coroutine_threadsafe(self._ask_async(question), loop)
        end = time.monotonic() + ASK_SECONDS + 30
        while not fut.done():
            if stop.is_set() or time.monotonic() > end:
                fut.cancel()
                return None
            stop.wait(0.25)
        try:
            return fut.result()
        except Exception:
            return None

    def _brain(self, task: str, routine: dict, stop: threading.Event) -> dict | None:
        bridge, loop = self.bridge, self.loop
        if bridge is None or loop is None:
            return None
        if not self._wait_idle(stop):
            return {"ok": False, "summary": "JARVIS was busy with something else, so this step was skipped."}
        from .bridge import Source
        jarvis = getattr(bridge, "jarvis", None) or self.jarvis
        laptop_ask = getattr(getattr(jarvis, "confirmer", None), "ask", None)   # before run_task wraps it
        name = routine["name"]

        async def ask(description: str) -> bool:
            return bool(await self._ask_async(f"{description} (your “{name}” routine)", laptop_ask))

        async def go():
            with stricter_brain(jarvis):
                return await bridge.run_task(task, source=Source("Routine", ROUTINE_NOTE.format(name=name), ask))

        fut = asyncio.run_coroutine_threadsafe(go(), loop)
        while not fut.done():
            stop.wait(0.25)                           # the emergency stop interrupts the brain itself
        try:
            return fut.result()
        except Exception:
            log.exception("routine brain step failed")
            return {"ok": False, "summary": "JARVIS hit a problem with this step, so it may not be done."}


# --- the running one -------------------------------------------------------------------------------------------
current: Scheduler | None = None


def install(s: Scheduler | None) -> None:
    global current
    current = s


def attach(**parts) -> None:
    if current is not None:
        current.attach(**parts)


def heard(text: object, where: str = "laptop") -> str | None:
    """For the laptop's and phone's local commands: a routine's phrase starts it, never sent to Claude."""
    if current is None:
        return None
    try:
        return current.heard(text, where)
    except Exception:
        log.exception("routine phrase check failed")
        return None


def started() -> int:
    if current is None:
        return 0
    try:
        return current.started()
    except Exception:
        log.exception("startup routines failed")
        return 0


def stop_all() -> bool:
    """Registered with trust.on_stop_all: the emergency stop ends a running routine."""
    return current.runner.stop() if current is not None else False


def book_for(store: Store | None) -> Routines | None:
    """The routines in a store (the running scheduler's when there is one)."""
    if current is not None and (store is None or store is current.store):
        return current.book
    return Routines(store) if store is not None else None


def listing(store: Store | None) -> dict:
    book = book_for(store)
    if book is None:
        return {"ok": False, "error": "Routines need JARVIS's calendar on the laptop.", "routines": [], "templates": []}
    return book.listing(current.runner.state() if current is not None else None)


def route(store: Store | None, action: str, req: dict, where: str = "laptop") -> dict:
    """The user's own clicks, from the laptop's Api or the phone's signed routes. Never a JARVIS tool."""
    book = book_for(store)
    if book is None:
        return {"ok": False, "error": "Routines need JARVIS's calendar on the laptop."}
    req = req if isinstance(req, dict) else {}
    if action == "list":
        return listing(store)
    if action == "save":
        return book.save(req.get("routine"))
    if action == "template":
        return book.add_template(req.get("key"))
    if action == "enable":
        return book.set_enabled(req.get("id"), req.get("on"))
    if action == "delete":
        return book.delete(req.get("id"), req.get("sure"))
    if action == "dry_run":
        return book.dry_run(req.get("id"))
    if action == "run":
        if current is None:
            return {"ok": False, "error": "Routines run while JARVIS is running in voice mode."}
        return current.run_now(req.get("id"), where)
    return {"ok": False, "error": "Unknown request."}
