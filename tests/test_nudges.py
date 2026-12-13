"""Stage 1.8: nudges, the evening recap and focus mode."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from jarvis import nudges
from jarvis.brief import RECAP_TIMES, evening_recap
from jarvis.config import Config
from jarvis.reminders import Daemon, Notifier
from jarvis.store import Store, iso
from jarvis.tasks import Planner

TZ = ZoneInfo("America/Chicago")
DAY = datetime(2026, 12, 14, tzinfo=TZ).date()          # a Monday


def at(hh, mm=0, day=DAY):
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=TZ).astimezone(timezone.utc)


def local(dt_utc: datetime) -> str:
    return dt_utc.astimezone(TZ).strftime("%Y-%m-%d %H:%M:%S")


class Prefs(dict):
    def set(self, k, v):
        self[k] = v


class Recorder(Notifier):
    def __init__(self, cfg=None):
        super().__init__(cfg or Config(desktop_notifications=False))
        self.sent = []

    def send(self, title, body, spoken=None, speak=True):
        self.sent.append((title, body, speak))


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "jarvis.db", "America/Chicago")
    s.kv_set("nudges_since", iso(at(0)))        # watching since midnight
    return s


def item(store, uid, title, due_utc, kind="assignment", course="Biology", status="open", **kw):
    store.upsert_items([{"uid": uid, "source": "ical:Schoology", "kind": kind, "course_title": course,
                         "title": title, "due_local": local(due_utc), "all_day": 0, "status": status, **kw}])
    store.db.execute("UPDATE items SET first_seen=? WHERE uid=?", (iso(at(0) - timedelta(days=5)), uid))
    store.db.commit()


def make(store, quiet=""):
    n = nudges.Nudges(store, Prefs(), Recorder(), quiet=lambda loc: quiet)
    nudges.install(n)
    return n


@pytest.fixture(autouse=True)
def _reset():
    yield
    nudges.install(None)


# --- late work -------------------------------------------------------------------------------------
def test_work_that_just_went_late_is_nudged_once(store):
    item(store, "a1", "Lab report", at(10))
    n = make(store)
    assert n.check(at(10, 5)) == 0                     # within the 15-minute grace
    assert n.check(at(11)) == 1
    title, body, speak = n.notifier.sent[0]
    assert "Lab report (Biology) was due 1 hour ago" in body and speak
    assert n.check(at(12)) == 0                        # once
    assert [x["title"] for x in n.open_list()] == ["Not marked done yet"]


def test_done_and_old_work_is_not_nudged(store):
    item(store, "a1", "Done already", at(10), status="done")
    item(store, "a2", "Ancient", at(10) - timedelta(days=3))
    item(store, "a3", "Snoozed", at(10))
    store.snooze("a3", at(15))
    n = make(store)
    assert n.check(at(11)) == 0


# --- due tonight -----------------------------------------------------------------------------------
def test_due_tonight_comes_once_after_school(store):
    item(store, "a1", "Essay", at(23, 59), course="English")
    item(store, "a2", "Worksheet", at(21), course="Math")
    n = make(store)
    assert n.check(at(15, 30)) == 0                    # still school
    assert n.check(at(16, 1)) == 1
    title, body, _ = n.notifier.sent[0]
    assert title == "2 things due tonight"
    assert body.startswith("Worksheet (9:00 PM), Essay (11:59 PM)")
    assert n.check(at(18)) == 0                        # once a day


# --- watchers --------------------------------------------------------------------------------------
def test_new_work_after_watching_started_is_nudged(store):
    n = make(store)
    store.upsert_items([{"uid": "ical:new", "source": "ical:Schoology", "kind": "assignment",
                         "course_title": "Chemistry", "title": "Titration lab",
                         "due_local": local(at(9, 0, DAY + timedelta(days=3))), "all_day": 0}])
    store.db.execute("UPDATE items SET first_seen=? WHERE uid='ical:new'", (iso(at(12)),))
    store.db.commit()
    assert n.check(at(12, 1)) == 1
    title, body, _ = n.notifier.sent[0]
    assert title == "New in Chemistry" and body == "Titration lab, due Thursday at 9:00 AM."


def test_lots_of_new_work_is_one_notification(store):
    n = make(store)
    for i in range(6):
        store.upsert_items([{"uid": f"n{i}", "source": "ical:Schoology", "kind": "assignment",
                             "course_title": "Math", "title": f"Problem set {i}",
                             "due_local": local(at(9, 0, DAY + timedelta(days=2))), "all_day": 0}])
    store.db.execute("UPDATE items SET first_seen=?", (iso(at(12)),))
    store.db.commit()
    assert n.check(at(12, 1)) == 1
    assert n.notifier.sent[0][0] == "New work posted: 6"
    assert len(n.open_list(limit=20)) == 6             # each one still has its own buttons


def test_existing_grades_are_not_news_but_new_ones_are(tmp_path):
    s = Store(tmp_path / "g.db", "America/Chicago")
    s.upsert_items([{"uid": "g1", "source": "schoology", "kind": "assignment", "course_title": "Math",
                     "title": "Quiz 1", "due_local": local(at(9)), "grade": "9", "max_points": "10",
                     "status": "graded"}])
    n = make(s)
    assert n.check(at(17)) == 0                        # first look: everything already there is old
    s.db.execute("UPDATE items SET grade='10' WHERE uid='g1'")
    s.db.commit()
    assert n.check(at(17, 1)) == 1
    assert n.notifier.sent[-1][:2] == ("Grade posted", "Quiz 1 (Math): 10/10.")


def test_announcements(store):
    n = make(store)
    store.upsert_items([{"uid": "an1", "source": "schoology", "kind": "announcement", "course_title": "Biology",
                         "title": "Update", "description": "<p>No class <b>Friday</b>.</p>", "status": "info"}])
    store.db.execute("UPDATE items SET first_seen=? WHERE uid='an1'", (iso(at(12)),))
    store.db.commit()
    assert n.check(at(12, 1)) == 1
    assert n.notifier.sent[0][:2] == ("New in Biology", "No class Friday.")


# --- off switches, quiet hours ---------------------------------------------------------------------
def test_a_kind_that_is_off_is_never_sent_even_after_turning_it_back_on(store):
    item(store, "a1", "Lab report", at(10))
    n = make(store)
    n.prefs["nudge_late"] = False
    assert n.check(at(11)) == 0
    n.prefs["nudge_late"] = True
    assert n.check(at(11, 30)) == 0                    # what happened while it was off stays quiet
    assert n.open_list() == []


def test_nothing_at_night_and_silent_at_school(store):
    item(store, "a1", "Lab report", at(10))
    n = make(store, quiet="night")
    assert n.check(at(11)) == 0 and n.open_list() == []
    n.quiet = lambda loc: "school"
    assert n.check(at(11, 5)) == 1
    assert n.notifier.sent[0][2] is False              # shown, not spoken


# --- buttons ---------------------------------------------------------------------------------------
def test_done_marks_the_work_done_and_logs_it(store):
    item(store, "a1", "Lab report", at(10))
    n = make(store)
    n.check(at(11))
    nid = n.open_list()[0]["id"]
    assert n.open_list()[0]["can_done"] is True
    assert n.act(nid, "done")["ok"]
    assert store.get("a1")["status"] == "done"
    assert n.open_list() == []
    assert store.db.execute("SELECT title FROM done_log").fetchone()["title"] == "Lab report"


def test_snooze_brings_it_back_in_an_hour(store):
    item(store, "a1", "Lab report", at(10))
    n = make(store)
    n.check(at(11))
    nid = n.open_list()[0]["id"]
    n.act(nid, "snooze", now=at(11))
    assert n.open_list() == []
    assert n.check(at(11, 30)) == 0
    assert n.check(at(12, 1)) == 1
    assert len(n.open_list()) == 1


def test_not_this_kind_turns_the_kind_off(store):
    item(store, "a1", "Lab report", at(10))
    item(store, "a2", "Worksheet", at(10, 30))
    n = make(store)
    n.check(at(11))
    r = n.act(n.open_list()[0]["id"], "never")
    assert r["ok"] and "Late work" in r["note"]
    assert n.prefs["nudge_late"] is False and n.open_list() == []


def test_bad_actions_are_refused(store):
    n = make(store)
    assert not n.act("x", "done")["ok"]
    assert not n.act(999, "done")["ok"]
    item(store, "a1", "Lab report", at(10))
    n.check(at(11))
    assert not n.act(n.open_list()[0]["id"], "delete")["ok"]


def test_settings_round_trip(store):
    n = make(store)
    s = n.settings()
    assert [k["key"] for k in s["kinds"]] == list(nudges.KINDS) and all(k["on"] for k in s["kinds"])
    assert n.set_setting("grade", False)["ok"] and n.prefs["nudge_grade"] is False
    assert n.set_setting("recap", True)["ok"] and n.prefs["evening_recap"] is True
    assert not n.set_setting("recap_time", "03:00")["ok"]
    assert n.set_setting("recap_time", "21:30")["ok"]
    assert not n.set_setting("phone", True)["ok"]      # only nudge switches here


# --- focus mode ------------------------------------------------------------------------------------
def test_focus_holds_nudges_and_checks_in_at_the_end(store):
    item(store, "a1", "Lab report", at(10))
    n = make(store)
    assert not nudges.focus_start(store, 2, now=at(10, 30))["ok"]
    assert not nudges.focus_start(store, "lots", now=at(10, 30))["ok"]
    r = nudges.focus_start(store, 45, "  chemistry ", now=at(10, 30))
    assert r["ok"] and r["subject"] == "chemistry" and r["left"] == 45 * 60
    assert n.check(at(11)) == 0                        # held
    assert len(n.open_list()) == 1
    assert nudges.focus_checkin(store, at(11)) is None
    title, body = nudges.focus_checkin(store, at(11, 16))
    assert title == "🎯 Focus done" and body.startswith("45 minutes on chemistry.")
    assert "1 nudge came in while you focused." in body
    assert nudges.focus_checkin(store, at(11, 20)) is None        # once


def test_stopping_focus_by_hand_has_no_check_in(store):
    nudges.focus_start(store, 30, now=at(10))
    assert nudges.focus_stop(store, now=at(10, 12))["note"] == "Focus ended after 12 minutes."
    assert not nudges.focus_state(store, at(10, 13))["on"]
    assert nudges.focus_checkin(store, at(10, 40)) is None
    assert nudges.focus_stop(store, now=at(11))["note"] == "Focus mode wasn't on."


def test_a_check_in_long_after_waking_up_is_skipped(store):
    nudges.focus_start(store, 30, now=at(10))
    assert nudges.focus_checkin(store, at(14)) is None


# --- the evening recap -----------------------------------------------------------------------------
def test_evening_recap_says_what_got_done_and_what_is_next(store, monkeypatch):
    item(store, "a1", "Lab report", at(23, 59, DAY + timedelta(days=1)))
    item(store, "a2", "Essay", at(23, 59, DAY + timedelta(days=3)), course="English")
    item(store, "a3", "Worksheet", at(12))
    import jarvis.store as st
    monkeypatch.setattr(st, "utcnow", lambda: at(17))
    store.set_status("a3", "done")
    short, text = evening_recap(Planner(store), store, at(20))
    assert "Done today: Worksheet (Biology)." not in text      # titles only, as marked
    assert "Done today: Worksheet." in text
    assert "Due tomorrow: Lab report (Biology)." in text
    assert text.endswith("Tonight, finish Lab report (Biology) before bed.")
    assert short.startswith("1 done today, 1 due tomorrow.")


def test_quiet_evening_recap(store):
    short, text = evening_recap(Planner(store), store, at(20))
    assert "Nothing was marked done today." in text and "Nothing is due tomorrow." in text
    assert text.endswith("Nothing pressing. Enjoy your evening.")
    assert short.startswith("A quiet evening.")


def test_daemon_sends_the_recap_once_at_its_time(tmp_path, monkeypatch):
    cfg = Config(timezone="America/Chicago", data_dir=tmp_path, desktop_notifications=False)
    store = Store(cfg.db_path, "America/Chicago")
    prefs = Prefs(evening_recap=True, evening_recap_time="20:00")
    rec = Recorder(cfg)
    d = Daemon(cfg, store, rec, prefs=prefs)
    d._maybe_recap(at(19, 59), False)
    assert rec.sent == []
    d._maybe_recap(at(20, 1), False)
    d._maybe_recap(at(21), False)
    assert [t for t, _, _ in rec.sent] == ["🌙 Evening recap"]
    prefs["evening_recap"] = False
    d._maybe_recap(at(20, 1, DAY + timedelta(days=1)), False)
    assert len(rec.sent) == 1
    assert nudges.current is d.nudges


def test_recap_times_and_prefs_exist():
    from jarvis.prefs import DEFAULTS, SPEC
    assert RECAP_TIMES[0] == "17:00" and RECAP_TIMES[-1] == "22:30"
    for k in nudges.KINDS:
        assert DEFAULTS[nudges.pref_key(k)] is True
    assert DEFAULTS["evening_recap"] is False and SPEC["evening_recap_time"].check("20:30") == "20:30"


# --- safety: the timer is harmless, changing nudge settings asks ---------------------------------
def test_policy_for_the_new_tools():
    from jarvis.policy import ALLOW, CONFIRM, decide
    assert decide("mcp__jarvis__focus", {"minutes": 45, "subject": "x"}).action == ALLOW
    assert decide("mcp__jarvis__focus_stop", {}).action == ALLOW
    assert decide("mcp__jarvis__nudge_settings", {"kind": "late", "on": False}).action == CONFIRM


# --- the phone page --------------------------------------------------------------------------------
def test_phone_routes(store, tmp_path):
    from jarvis.companion import Companion
    item(store, "a1", "Lab report", at(10))
    n = make(store)
    n.check(at(11))
    c = Companion.__new__(Companion)
    c.planner, c.hud = Planner(store), None
    c._laptop_note = lambda text: None
    items, focus = c._nudges_now()
    assert items[0]["title"] == "Not marked done yet" and focus == {"on": False}
    assert c.nudge_act(items[0]["id"], "snooze")["ok"]
    assert c.focus({"action": "start", "minutes": 25, "subject": "math"})["ok"]
    assert c.focus({})["on"] is True
    assert c.focus({"action": "stop"})["ok"]
    s = c.nudge_settings(None, None)
    assert s["ok"] and len(s["kinds"]) == len(nudges.KINDS)


def test_phone_page_has_the_nudge_parts():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1] / "jarvis" / "app" / "web"
    html = (root / "companion.html").read_text(encoding="utf-8")
    js = (root / "companion.js").read_text(encoding="utf-8")
    for part in ('id="nudgesCard"', 'id="tFocus"', 'id="nudgeKinds"', 'id="recapOn"', 'id="recapTime"'):
        assert part in html
    for route in ("/api/nudge", "/api/nudge_settings", "/api/focus"):
        assert route in js
    laptop = (root / "index.html").read_text(encoding="utf-8")
    assert 'id="nudgeCard"' in laptop and 'id="focusChip"' in laptop
