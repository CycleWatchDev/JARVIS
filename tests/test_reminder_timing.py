"""Stage 7: reminders at sensible times, quiet at night, and catching up after sleep or no Wi-Fi."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from jarvis.config import Config
from jarvis.reminders import (EVENING_BEFORE, MORNING_OF, Daemon, Notifier, due_reminders,
                              in_quiet_hours)
from jarvis.store import Store

TZ = ZoneInfo("America/Chicago")


def at(day, hh, mm=0):
    """A local time on `day` as UTC, the way the daemon sees it."""
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=TZ).astimezone(timezone.utc)


@pytest.fixture
def env(tmp_path):
    cfg = Config(timezone="America/Chicago", data_dir=tmp_path, desktop_notifications=False)
    store = Store(cfg.db_path, "America/Chicago")
    test_day = (datetime.now(TZ) + timedelta(days=3)).date()
    store.upsert_items([
        {"uid": "ical:rj", "source": "ical", "kind": "event", "course_title": "Pre-AP EN - Musso",
         "title": "Romeo and Juliet Test", "due_local": test_day.isoformat(), "all_day": 1},
        {"uid": "ical:late", "source": "ical", "kind": "assignment", "course_title": "Biology",
         "title": "Lab report", "due_local": f"{test_day.isoformat()} 23:59:00", "all_day": 0},
    ])
    return cfg, store, test_day


class Recorder(Notifier):
    def __init__(self, cfg):
        super().__init__(cfg)
        self.sent = []

    def send(self, title, body, spoken=None, speak=True):
        self.sent.append((title, body, speak))


def test_all_day_test_is_reminded_the_evening_before_and_the_morning_of(env):
    cfg, store, day = env
    eve = day - timedelta(days=1)
    assert not [i for i, _ in due_reminders(cfg, store, at(eve, 18, 59)) if i["uid"] == "ical:rj"]
    hits = {i["uid"]: k for i, k in due_reminders(cfg, store, at(eve, 19, 0))}
    assert hits.get("ical:rj") == EVENING_BEFORE
    store.mark_reminder_sent("ical:rj", EVENING_BEFORE)
    assert "ical:rj" not in {i["uid"] for i, _ in due_reminders(cfg, store, at(eve, 21, 0))}
    hits = {i["uid"]: k for i, k in due_reminders(cfg, store, at(day, 7, 0))}
    assert hits.get("ical:rj") == MORNING_OF
    # never the old 10:59 PM "1 hour out" for a test that has no real time
    store.mark_reminder_sent("ical:rj", MORNING_OF)
    assert "ical:rj" not in {i["uid"] for i, _ in due_reminders(cfg, store, at(day, 22, 59))}


def test_waking_up_after_the_evening_reminder_gives_only_the_morning_one(env):
    cfg, store, day = env
    hits = [(i["uid"], k) for i, k in due_reminders(cfg, store, at(day, 8, 30)) if i["uid"] == "ical:rj"]
    assert hits == [("ical:rj", MORNING_OF)]
    assert store.reminder_sent("ical:rj", EVENING_BEFORE)      # the missed one is skipped, not sent late


def test_reminder_wording(env):
    cfg, store, day = env
    rec = Recorder(cfg)
    Daemon(cfg, store, rec).tick(at(day - timedelta(days=1), 19, 5))
    rj = [s for s in rec.sent if "Romeo" in s[1]]
    assert rj and rj[0][0] == "Reminder: tomorrow"
    assert rj[0][1] == "Romeo and Juliet Test (Pre-AP EN - Musso) is tomorrow."


def test_quiet_hours_show_but_do_not_speak(env):
    cfg, store, day = env
    rec = Recorder(cfg)
    Daemon(cfg, store, rec).tick(at(day, 22, 59))               # 1 hour before an 11:59 PM deadline
    late = [s for s in rec.sent if "Lab report" in s[1]]
    assert late and late[0][2] is False                         # on screen, not out loud at 11 PM
    rec.sent.clear()
    Daemon(cfg, store, rec).tick(at(day, 20, 59))
    assert all(speak for _, _, speak in rec.sent)


@pytest.mark.parametrize("hours,hh,quiet", [("22:00-07:00", 23, True), ("22:00-07:00", 6, True),
                                            ("22:00-07:00", 7, False), ("22:00-07:00", 12, False),
                                            ("13:00-14:00", 13, True), ("", 23, False),
                                            ("nonsense", 23, False)])
def test_quiet_hours_parsing(hours, hh, quiet):
    cfg = Config(quiet_hours=hours, school_hours="")
    assert in_quiet_hours(cfg, datetime(2026, 12, 3, hh, 30, tzinfo=TZ)) is quiet


def test_no_morning_briefing_when_started_at_night(env):
    cfg, store, day = env
    rec = Recorder(cfg)
    d = Daemon(cfg, store, rec)
    d.tick(at(day, 21, 2))
    assert not [s for s in rec.sent if s[0] == "Morning briefing"]
    d.tick(at(day + timedelta(days=1), 6, 50))
    assert [s for s in rec.sent if s[0] == "Morning briefing"]


class FakeDaemon(Daemon):
    def __init__(self, cfg, store, results):
        super().__init__(cfg, store, Recorder(cfg))
        self.results, self.syncs = list(results), []

    def sync_ok(self):
        self.syncs.append(True)
        return self.results.pop(0) if self.results else True

    def tick(self, now=None):
        pass


def test_failed_sync_retries_in_minutes_not_half_an_hour(env):
    cfg, store, _ = env
    d, state = FakeDaemon(cfg, store, [False, False, True]), {}
    t = 1_000_000.0
    d.step(t, state)                       # no Wi-Fi yet
    assert state["next_sync"] == t + 2 * 60
    d.step(t + 120, state)                 # still nothing: back off to 4 minutes
    assert state["next_sync"] == t + 120 + 4 * 60
    d.step(t + 360, state)                 # back online
    assert state["next_sync"] == t + 360 + 30 * 60
    assert len(d.syncs) == 3


def test_waking_from_sleep_syncs_at_once(env):
    cfg, store, _ = env
    d, state = FakeDaemon(cfg, store, []), {}
    t = 1_000_000.0
    d.step(t, state)
    d.step(t + 30, state)
    assert len(d.syncs) == 1               # next sync is 30 minutes away
    d.step(t + 30 + 600, state)            # a 10-minute nap: earlier than the planned sync
    assert len(d.syncs) == 2


# ---- school hours (quiet.py) -------------------------------------------------------------------
from jarvis.quiet import in_hours, quiet_now   # noqa: E402

THU, SAT = datetime(2026, 12, 3, tzinfo=TZ), datetime(2026, 12, 5, tzinfo=TZ)


@pytest.mark.parametrize("day,hh,mm,why", [
    (THU, 10, 0, "school"), (THU, 7, 45, "school"), (THU, 15, 14, "school"), (THU, 15, 15, ""),
    (THU, 7, 30, ""), (THU, 23, 0, "night"), (SAT, 10, 0, ""), (SAT, 23, 30, "night"),
])
def test_quiet_at_school_on_weekdays_and_every_night(day, hh, mm, why):
    cfg = Config()                                    # defaults: 22:00-07:00, Mon-Fri 07:45-15:15
    assert quiet_now(cfg, day.replace(hour=hh, minute=mm)) == why


def test_school_hours_with_several_rules_and_bad_input():
    spec = "Mon-Thu 07:45-15:15, Fri 07:45-12:30"
    fri = datetime(2026, 12, 4, 13, 0, tzinfo=TZ)
    assert not in_hours(spec, fri) and in_hours(spec, fri.replace(hour=12))
    assert in_hours(spec, THU.replace(hour=14))
    assert not in_hours("Funday 07:00-09:00", THU.replace(hour=8))     # nonsense never silences JARVIS
    assert not in_hours("", THU.replace(hour=8))
    assert in_hours("Sat-Mon 09:00-10:00", datetime(2026, 12, 7, 9, 30, tzinfo=TZ))   # wraps the week


def test_reminder_in_class_is_shown_not_spoken(env):
    cfg, store, day = env
    rec = Recorder(cfg)
    cfg.school_hours = "Mon-Sun 07:45-15:15"          # whatever weekday the test lands on
    Daemon(cfg, store, rec).tick(at(day, 7, 50))      # the morning-of reminder, in first period
    rj = [s for s in rec.sent if "Romeo" in s[1]]
    assert rj and rj[0][2] is False


def test_boot_music_stays_off_in_quiet_hours(monkeypatch):
    import sys
    import types
    from jarvis import boot, quiet
    played = []
    monkeypatch.setitem(sys.modules, "sounddevice", types.SimpleNamespace(play=lambda *a, **k: played.append(1)))
    monkeypatch.setattr(quiet, "quiet_now", lambda *a, **k: "school")
    boot.play_score()
    assert played == []
