"""Reminders and the always-on loop: sync on a timer, nag before deadlines,
deliver a morning briefing."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, time as dtime, timedelta, timezone
from typing import Callable

import requests

from .config import Config
from .store import Store, iso, parse_iso, utcnow
from .sync import sync_all
from .tasks import Planner

log = logging.getLogger(__name__)


class Notifier:
    def __init__(self, cfg: Config, speak: Callable[[str], None] | None = None):
        self.cfg = cfg
        self.speak = speak

    def send(self, title: str, body: str, spoken: str | None = None, speak: bool = True) -> None:
        """speak=False (quiet hours): on screen, desktop and phone only."""
        print(f"\n[JARVIS] {title}\n{body}\n", flush=True)
        if self.cfg.desktop_notifications:
            try:
                from . import platform              # Windows: a toast (plyer); Mac: Notification Center
                platform.notify(title[:64], body[:250])
            except Exception as exc:  # no desktop backend available
                log.debug("desktop notification unavailable: %s", exc)
        try:
            from .companion import notify_phones      # the paired phones that turned notifications on
            notify_phones(title, body, "reminder")
        except Exception as exc:
            log.debug("phone notification unavailable: %s", exc)
        if self.cfg.ntfy_topic:
            try:
                requests.post(f"https://ntfy.sh/{self.cfg.ntfy_topic}", data=body.encode(),
                              headers={"Title": title[:120]}, timeout=10)
            except requests.RequestException as exc:
                log.warning("ntfy push failed: %s", exc)
        if speak and self.cfg.speak_reminders and self.speak:
            try:
                self.speak(spoken or f"{title}. {body}")
            except Exception as exc:
                log.warning("speech failed: %s", exc)


# All-day items (a test "on Thursday") have no real time: Schoology's feed gives only the date and
# JARVIS stores them as due at 11:59 PM. Counting back from that put the reminders at 10:59 PM and
# 8:59 PM. Instead they get the evening before and the morning of. Stored like lead minutes, as
# negative numbers so they can never clash with a real lead.
EVENING_BEFORE, MORNING_OF = -1900, -700
ALL_DAY_TIMES = {EVENING_BEFORE: (-1, dtime(19, 0)), MORNING_OF: (0, dtime(7, 0))}


def all_day_fire_times(store: Store, it: dict) -> dict[int, datetime]:
    """{key: UTC time} for an all-day item's evening-before and morning-of reminders."""
    day = store.to_local(parse_iso(it["due_utc"])).date()
    return {k: datetime.combine(day + timedelta(days=off), at, tzinfo=store.tz).astimezone(timezone.utc)
            for k, (off, at) in ALL_DAY_TIMES.items()}


def in_quiet_hours(cfg: Config, local: datetime) -> bool:
    """Night or school (quiet.py): reminders are shown, not spoken."""
    from .quiet import quiet_now
    return bool(quiet_now(cfg, local))


def lead_label(minutes: int) -> str:
    if minutes == EVENING_BEFORE:
        return "tomorrow"
    if minutes == MORNING_OF:
        return "today"
    if minutes >= 1440 and minutes % 1440 == 0:
        d = minutes // 1440
        return f"{d} day{'s' if d > 1 else ''}"
    if minutes >= 60 and minutes % 60 == 0:
        h = minutes // 60
        return f"{h} hour{'s' if h > 1 else ''}"
    return f"{minutes} minutes"


def due_reminders(cfg: Config, store: Store, now: datetime | None = None) -> list[tuple[dict, int]]:
    """(item, lead_min) pairs whose reminder window has opened and that weren't sent yet.
    Only the tightest open window fires, so a late sync doesn't send three alerts at once."""
    now = now or utcnow()
    # all-day items are looked at from the evening before (up to ~29 h ahead of their 11:59 PM)
    horizon = now + timedelta(minutes=max(cfg.reminder_leads_min + cfg.event_reminder_leads_min + [36 * 60]))
    planner = Planner(store)
    items = planner.window(now, horizon, now=now)
    out = []
    for it in items:
        due = parse_iso(it["due_utc"])
        if it.get("all_day"):
            fire = all_day_fire_times(store, it)
            open_leads = [k for k, t in fire.items() if t <= now]
            if not open_leads:
                continue
            tightest = max(open_leads, key=lambda k: fire[k])      # the most recent one that's due
            if store.reminder_sent(it["uid"], tightest):
                continue
            out.append((it, tightest))
            for k in open_leads:
                if k != tightest:
                    store.mark_reminder_sent(it["uid"], k)
            continue
        leads = cfg.event_reminder_leads_min if it["kind"] == "event" else cfg.reminder_leads_min
        open_leads = [l for l in leads if due - timedelta(minutes=l) <= now]
        if not open_leads:
            continue
        tightest = min(open_leads)
        if store.reminder_sent(it["uid"], tightest):
            continue
        out.append((it, tightest))
        for l in open_leads:  # suppress the looser ones we skipped past
            if l != tightest:
                store.mark_reminder_sent(it["uid"], l)
    return out


class Daemon:
    def __init__(self, cfg: Config, store: Store, notifier: Notifier, prefs=None):
        self.cfg, self.store, self.notifier, self.prefs = cfg, store, notifier, prefs
        self.planner = Planner(store)
        from . import nudges
        from .quiet import quiet_now
        self.nudges = nudges.Nudges(store, prefs, notifier, quiet=lambda local: quiet_now(cfg, local))
        nudges.install(self.nudges)
        # routines (1.13): time triggers on this tick, calendar triggers from the nudges' own detector
        from . import routines
        self.routines = routines.Scheduler(store, notifier, quiet=lambda: in_quiet_hours(cfg, utcnow().astimezone(store.tz)))
        self.nudges.listen(lambda kind, found: self.routines.calendar(kind, found))
        routines.install(self.routines)
        # price watches (shopping.py, 2.2): due store pages are read on this tick, on their own thread
        from . import shopping
        self.shopping = shopping.Watcher(store, notifier, quiet=lambda: in_quiet_hours(cfg, utcnow().astimezone(store.tz)))
        shopping.install(self.shopping)
        # missions (missions.py, 2.3): a goal that takes days; its next step and its nudges on this tick
        from . import missions
        self.missions = missions.Worker(store, notifier, quiet=lambda: in_quiet_hours(cfg, utcnow().astimezone(store.tz)))
        missions.install(self.missions)
        self._stop = threading.Event()
        self._sync_lock = threading.Lock()

    def sync(self) -> dict:
        with self._sync_lock:
            rep = sync_all(self.cfg, self.store)
        bad = {k: v for k, v in rep["sources"].items() if not v.get("ok")}
        if bad:
            log.warning("sync problems: %s", bad)
        return rep

    def tick(self, now: datetime | None = None) -> None:
        now = now or utcnow()
        quiet = in_quiet_hours(self.cfg, now.astimezone(self.store.tz))
        for it, lead in due_reminders(self.cfg, self.store, now):
            when = self.planner.when(it, now)
            course = f" ({it['course_title']})" if it.get("course_title") else ""
            if lead in (EVENING_BEFORE, MORNING_OF):
                body = f"{it['title']}{course} is {lead_label(lead)}."
                title = f"Reminder: {lead_label(lead)}"
            else:
                verb = "starts" if it["kind"] == "event" else "is due"
                body = f"{it['title']}{course} {verb} {when}."
                title = f"Reminder: {lead_label(lead)} out"
            self.notifier.send(title, body, spoken=f"Heads up. {body}", speak=not quiet)
            self.store.mark_reminder_sent(it["uid"], lead)
        for r in self.store.due_custom_reminders(now):
            it = self.store.get(r["item_uid"]) or {"title": r["note"] or "Reminder", "course_title": ""}
            body = r["note"] or f"{it['title']} ({it.get('course_title') or ''})"
            self.notifier.send("Reminder", body, spoken=f"Reminder. {body}")
            self.store.mark_custom_sent(r["id"])
        self._maybe_briefing(now)
        self._stage18(now, quiet)

    def _stage18(self, now: datetime, quiet: bool) -> None:
        """Nudges, the focus check-in and the evening recap (stage 1.8). Each failure stays its own."""
        from . import nudges
        try:
            done = nudges.focus_checkin(self.store, now)
            if done:
                self.notifier.send(done[0], done[1], speak=not quiet)
        except Exception:
            log.exception("focus check-in failed")
        try:
            self.nudges.check(now)
        except Exception:
            log.exception("nudges failed")
        try:
            self._maybe_recap(now, quiet)
        except Exception:
            log.exception("evening recap failed")
        try:
            self.routines.tick(now)               # routines at a time of day (routines.py, 1.13)
        except Exception:
            log.exception("routines failed")
        try:
            self.shopping.tick(now)               # price watches that are due (shopping.py, 2.2)
        except Exception:
            log.exception("price watches failed")
        try:
            self.missions.tick(now)               # missions: nudges, and their next step (missions.py, 2.3)
        except Exception:
            log.exception("missions failed")

    def _pref(self, key: str, default=None):
        v = self.prefs.get(key) if self.prefs is not None else None
        return default if v is None else v

    def _maybe_recap(self, now: datetime, quiet: bool) -> None:
        """The evening recap: switched on, past its time (by under three hours), not sent today."""
        if not self._pref("evening_recap", False):
            return
        local = now.astimezone(self.store.tz)
        try:
            hh, mm = (int(x) for x in str(self._pref("evening_recap_time", "20:00")).split(":"))
        except ValueError:
            return
        at = local.replace(hour=hh, minute=mm, second=0, microsecond=0)
        day = local.strftime("%Y-%m-%d")
        if not at <= local < at + timedelta(hours=3) or self.store.kv_get("last_recap_day") == day:
            return
        self.store.kv_set("last_recap_day", day)
        from .brief import evening_recap
        short, text = evening_recap(self.planner, self.store, now)
        self.notifier.send("🌙 Evening recap", short, spoken=text, speak=not quiet)
        try:
            from .companion import say_on_phones      # also a message in the phone chat, with 🔊
            say_on_phones("🌙 " + text)
        except Exception:
            log.debug("recap not added to the phone chat")
        log.info("evening recap sent")

    def _maybe_briefing(self, now: datetime) -> None:
        if not self.cfg.briefing_time:
            return
        local = now.astimezone(self.store.tz)
        hh, mm = (int(x) for x in self.cfg.briefing_time.split(":"))
        target = local.replace(hour=hh, minute=mm, second=0, microsecond=0)
        # a morning briefing belongs to the morning: starting JARVIS at 9 PM doesn't deliver one
        until = max(target + timedelta(hours=2), local.replace(hour=12, minute=0, second=0, microsecond=0))
        today_key = local.strftime("%Y-%m-%d")
        if target <= local < until and self.store.kv_get("last_briefing_day") != today_key:
            text = self.planner.briefing(now)
            late = len(self.planner.overdue(now=now))
            a, b = self.planner._local_day_bounds(0, 1, now)
            today = len(self.planner.window(a, b, now=now))
            spoken = (f"Good morning. You have {today} item{'s' if today != 1 else ''} due today"
                      f" and {late} overdue. Full briefing is on screen.")
            self.notifier.send("Morning briefing", text, spoken=spoken)
            self.store.kv_set("last_briefing_day", today_key)
            self.store.kv_set("last_briefing_utc", iso(now))

    RETRY_MIN = 2            # after a failed sync (no Wi-Fi yet, site down): try again soon
    WAKE_GAP = 180           # seconds between loop turns that mean the laptop slept

    def sync_ok(self) -> bool:
        try:
            rep = self.sync()
        except Exception:
            log.exception("sync crashed")
            return False
        return all(v.get("ok") for v in rep.get("sources", {}).values())

    def step(self, wall: float, state: dict) -> None:
        """One turn of the loop at wall-clock time `wall` (time.time()). Wall time, not a monotonic
        clock: after sleep or hibernation the sync and reminders catch up at once."""
        last = state.get("last")
        if last is not None and wall - last > self.WAKE_GAP:
            log.info("woke up after %.0f minutes: syncing now", (wall - last) / 60)
            state["next_sync"] = 0.0
            state["failures"] = 0
        state["last"] = wall
        if wall >= state.get("next_sync", 0.0):
            if self.sync_ok():
                state["failures"] = 0
                state["next_sync"] = wall + self.cfg.sync_interval_min * 60
            else:
                state["failures"] = state.get("failures", 0) + 1
                wait = min(self.RETRY_MIN * 2 ** (state["failures"] - 1), self.cfg.sync_interval_min)
                state["next_sync"] = wall + wait * 60
        try:
            self.tick()
        except Exception:
            log.exception("reminder tick crashed")

    def run_forever(self) -> None:
        state: dict = {}
        while not self._stop.is_set():
            self.step(time.time(), state)
            self._stop.wait(30)

    def start_background(self) -> threading.Thread:
        t = threading.Thread(target=self.run_forever, name="jarvis-daemon", daemon=True)
        t.start()
        return t

    def stop(self) -> None:
        self._stop.set()
