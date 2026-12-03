"""Reminders and the always-on loop: sync on a timer, nag before deadlines,
deliver a morning briefing."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta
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

    def send(self, title: str, body: str, spoken: str | None = None) -> None:
        print(f"\n[JARVIS] {title}\n{body}\n", flush=True)
        if self.cfg.desktop_notifications:
            try:
                from plyer import notification
                notification.notify(title=title[:64], message=body[:250], app_name="JARVIS", timeout=15)
            except Exception as exc:  # no desktop backend available
                log.debug("desktop notification unavailable: %s", exc)
        if self.cfg.ntfy_topic:
            try:
                requests.post(f"https://ntfy.sh/{self.cfg.ntfy_topic}", data=body.encode(),
                              headers={"Title": title[:120]}, timeout=10)
            except requests.RequestException as exc:
                log.warning("ntfy push failed: %s", exc)
        if self.cfg.speak_reminders and self.speak:
            try:
                self.speak(spoken or f"{title}. {body}")
            except Exception as exc:
                log.warning("speech failed: %s", exc)


def lead_label(minutes: int) -> str:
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
    horizon = now + timedelta(minutes=max(cfg.reminder_leads_min + cfg.event_reminder_leads_min + [0]))
    planner = Planner(store)
    items = planner.window(now, horizon, now=now)
    out = []
    for it in items:
        due = parse_iso(it["due_utc"])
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
    def __init__(self, cfg: Config, store: Store, notifier: Notifier):
        self.cfg, self.store, self.notifier = cfg, store, notifier
        self.planner = Planner(store)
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
        for it, lead in due_reminders(self.cfg, self.store, now):
            when = self.planner.when(it, now)
            body = f"{it['title']} ({it.get('course_title') or ''}) is due {when}."
            if it["kind"] == "event":
                body = f"{it['title']} ({it.get('course_title') or ''}) starts {when}."
            self.notifier.send(f"Reminder: {lead_label(lead)} out", body,
                               spoken=f"Heads up. {body}")
            self.store.mark_reminder_sent(it["uid"], lead)
        for r in self.store.due_custom_reminders(now):
            it = self.store.get(r["item_uid"]) or {"title": r["note"] or "Reminder", "course_title": ""}
            body = r["note"] or f"{it['title']} ({it.get('course_title') or ''})"
            self.notifier.send("Reminder", body, spoken=f"Reminder. {body}")
            self.store.mark_custom_sent(r["id"])
        self._maybe_briefing(now)

    def _maybe_briefing(self, now: datetime) -> None:
        if not self.cfg.briefing_time:
            return
        local = now.astimezone(self.store.tz)
        hh, mm = (int(x) for x in self.cfg.briefing_time.split(":"))
        target = local.replace(hour=hh, minute=mm, second=0, microsecond=0)
        today_key = local.strftime("%Y-%m-%d")
        if local >= target and self.store.kv_get("last_briefing_day") != today_key:
            text = self.planner.briefing(now)
            late = len(self.planner.overdue(now=now))
            a, b = self.planner._local_day_bounds(0, 1, now)
            today = len(self.planner.window(a, b, now=now))
            spoken = (f"Good morning. You have {today} item{'s' if today != 1 else ''} due today"
                      f" and {late} overdue. Full briefing is on screen.")
            self.notifier.send("Morning briefing", text, spoken=spoken)
            self.store.kv_set("last_briefing_day", today_key)
            self.store.kv_set("last_briefing_utc", iso(now))

    def run_forever(self) -> None:
        next_sync = 0.0
        while not self._stop.is_set():
            if time.monotonic() >= next_sync:
                try:
                    self.sync()
                except Exception:
                    log.exception("sync crashed")
                next_sync = time.monotonic() + self.cfg.sync_interval_min * 60
            try:
                self.tick()
            except Exception:
                log.exception("reminder tick crashed")
            self._stop.wait(60)

    def start_background(self) -> threading.Thread:
        t = threading.Thread(target=self.run_forever, name="jarvis-daemon", daemon=True)
        t.start()
        return t

    def stop(self) -> None:
        self._stop.set()
