"""Routines and automations (stage 1.13): triggers, steps, and that a routine never does more than asking would."""
import asyncio
import inspect
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from jarvis import nudges, policy, routines, trust
from jarvis.policy import ALLOW, CONFIRM, DENY, Turn
from jarvis.routines import Hooks, Routines, Runner, Scheduler
from jarvis.safety_log import SafetyLog
from jarvis.store import Store, iso

TZ = ZoneInfo("America/Chicago")
MONDAY = datetime(2026, 12, 14, tzinfo=TZ)          # a Monday


def at(day: datetime, h: int, m: int = 0) -> datetime:
    return day.replace(hour=h, minute=m).astimezone(timezone.utc)


class FakePrefs(dict):
    def __init__(self, **modes):
        super().__init__({trust.pref_key(a): m for a, m in modes.items()})

    def set(self, key, value):
        self[key] = value

    def watch(self, fn):
        pass


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "t.db", "America/Chicago")


def routine(store, name="Test", trigger=None, steps=None, enabled=True):
    r = Routines(store).save({"name": name, "trigger": trigger or {"kind": "startup"},
                              "steps": steps or [{"kind": "say", "text": "hello"}], "enabled": enabled},
                             now=at(MONDAY, 1))
    assert r["ok"], r
    return Routines(store).get(r["routine"]["id"])


class Fakes:
    """Every hook a run uses, recorded."""

    def __init__(self, answer=None):
        self.said, self.tools, self.notes, self.asked, self.tasks = [], [], [], [], []
        self.answer = answer

    def hooks(self, brain=None):
        return Hooks(notify=lambda t, b, s: self.said.append(b),
                     ask=lambda q, stop: (self.asked.append(q), self.answer)[1],
                     tool=lambda n, a: self.tools.append((n, a)),
                     brain=brain, phone_note=lambda t, x: self.notes.append(x))


def log_rows(store):
    return [(r["kind"], r["what"], r["why"]) for r in reversed(SafetyLog(store).today(limit=50)["items"])]


# --- saving: checked, and only ever by the user's own click ----------------------------------------------

@pytest.mark.parametrize("bad, words", [
    ({"name": "", "trigger": {"kind": "startup"}, "steps": [{"kind": "brief"}]}, "name"),
    ({"name": "x", "trigger": {"kind": "time", "time": "25:00", "days": [0]}, "steps": [{"kind": "brief"}]}, "time"),
    ({"name": "x", "trigger": {"kind": "time", "time": "07:00", "days": []}, "steps": [{"kind": "brief"}]}, "day"),
    ({"name": "x", "trigger": {"kind": "time", "time": "07:00", "days": [9]}, "steps": [{"kind": "brief"}]}, "days"),
    ({"name": "x", "trigger": {"kind": "calendar", "event": "grade"}, "steps": [{"kind": "brief"}]}, "calendar"),
    ({"name": "x", "trigger": {"kind": "startup"}, "steps": []}, "step"),
    ({"name": "x", "trigger": {"kind": "startup"}, "steps": [{"kind": "brief"}] * 9}, "up to 8"),
    ({"name": "x", "trigger": {"kind": "startup"}, "steps": [{"kind": "send_text", "to": "a"}]}, "each step"),
    ({"name": "x", "trigger": {"kind": "startup"}, "steps": [{"kind": "open_link", "url": "javascript:alert(1)"}]}, "web address"),
    ({"name": "x", "trigger": {"kind": "startup"}, "steps": [{"kind": "focus", "minutes": 500}]}, "5 to 180"),
    ({"name": "x", "trigger": {"kind": "startup"}, "steps": [{"kind": "ask", "task": "a" * 301}]}, "300"),
    ({"name": "x", "trigger": {"kind": "phrase", "phrase": "stop everything"}, "steps": [{"kind": "brief"}]}, "emergency stop"),
    ({"name": "x", "trigger": {"kind": "phrase", "phrase": "new conversation"}, "steps": [{"kind": "brief"}]}, "already uses"),
])
def test_routines_are_checked_when_saved(store, bad, words):
    r = Routines(store).save(bad)
    assert not r["ok"] and words in r["error"]
    assert Routines(store).all() == []


def test_templates_switch_on_once_and_phrases_stay_unique(store):
    book = Routines(store)
    for key in routines.TEMPLATES:
        assert book.add_template(key, now=at(MONDAY, 1))["ok"]
    assert not book.add_template("morning")["ok"] and not book.add_template("nope")["ok"]
    names = [r["name"] for r in book.all()]
    assert names == ["Morning", "Homework time", "Bedtime"] and all(r["enabled"] for r in book.all())
    listing = book.listing()
    assert all(t["added"] for t in listing["templates"]) and len(listing["routines"]) == 3
    dup = book.save({"name": "Copy", "trigger": {"kind": "phrase", "phrase": "Jarvis, homework time!"},
                     "steps": [{"kind": "brief"}]})
    assert not dup["ok"] and "already uses" in dup["error"]


def test_edit_switch_and_delete_needs_sure(store):
    r = routine(store)
    book = Routines(store)
    ch = book.save({"id": r["id"], "name": "Renamed", "trigger": {"kind": "startup"}, "steps": [{"kind": "brief"}]})
    assert ch["ok"] and book.get(r["id"])["name"] == "Renamed"
    assert book.set_enabled(r["id"], False)["ok"] and not book.get(r["id"])["enabled"]
    assert not book.delete(r["id"])["ok"] and book.get(r["id"])          # no "are you sure?" yet
    assert book.delete(r["id"], sure=True)["ok"] and book.get(r["id"]) is None
    assert not book.save({"id": 999, "name": "x", "trigger": {"kind": "startup"}, "steps": [{"kind": "brief"}]})["ok"]


# --- triggers -------------------------------------------------------------------------------------------

def test_time_trigger_fires_once_on_its_days(store):
    r = routine(store, trigger={"kind": "time", "time": "15:30", "days": routines.WEEKDAYS})
    s = Scheduler(store)
    started = []
    s.runner.submit = lambda rr, why: started.append((rr["name"], why)) or True
    assert s.tick(at(MONDAY, 15, 29)) == 0
    assert s.tick(at(MONDAY, 15, 31)) == 1 and started == [("Test", "Weekdays at 3:30 PM")]
    assert s.tick(at(MONDAY, 15, 45)) == 0                                  # once a day
    assert s.tick(at(MONDAY + timedelta(days=1), 16, 10)) == 0              # too late: the laptop slept
    assert s.tick(at(MONDAY + timedelta(days=5), 15, 31)) == 0              # Saturday
    assert s.tick(at(MONDAY + timedelta(days=7), 15, 30)) == 1              # next Monday
    Routines(store).set_enabled(r["id"], False)
    assert s.tick(at(MONDAY + timedelta(days=8), 15, 31)) == 0              # switched off


def test_saved_just_after_its_time_starts_next_time(store):
    book = Routines(store)
    r = book.save({"name": "Late", "trigger": {"kind": "time", "time": "15:30", "days": routines.EVERY_DAY},
                   "steps": [{"kind": "brief"}]}, now=at(MONDAY, 15, 35))
    s = Scheduler(store)
    s.runner.submit = lambda rr, why: True
    assert s.tick(at(MONDAY, 15, 36)) == 0
    assert s.tick(at(MONDAY + timedelta(days=1), 15, 31)) == 1


@pytest.mark.parametrize("said", ["Jarvis, homework time", "hey jarvis homework time!", "Homework time, please",
                                  "HOMEWORK TIME"])
def test_phrase_trigger_matches_word_for_word_on_the_laptop(store, said):
    routine(store, "Homework time", trigger={"kind": "phrase", "phrase": "homework time"})
    s = Scheduler(store)
    started = []
    s.runner.submit = lambda rr, why: started.append(why) or True
    routines.install(s)
    assert routines.heard(said) == "Starting your “Homework time” routine." and started


@pytest.mark.parametrize("said", ["is it homework time yet", "homework", "what's due tonight", "homework time is over"])
def test_other_words_go_to_jarvis_as_usual(store, said):
    routine(store, "Homework time", trigger={"kind": "phrase", "phrase": "homework time"})
    routines.install(Scheduler(store))
    assert routines.heard(said) is None


def test_a_switched_off_routine_doesnt_hear_its_phrase(store):
    routine(store, "Homework time", trigger={"kind": "phrase", "phrase": "homework time"}, enabled=False)
    routines.install(Scheduler(store))
    assert routines.heard("Jarvis, homework time") is None
    assert routines.heard("anything") is None and routines.started() == 0


def test_startup_routines_run_once_per_start(store):
    routine(store, "Hi", trigger={"kind": "startup"})
    s = Scheduler(store)
    started = []
    s.runner.submit = lambda rr, why: started.append(why) or True
    routines.install(s)
    assert routines.started() == 1 and routines.started() == 0 and started == ["JARVIS started"]


def test_calendar_triggers_reuse_the_nudges_detector(store):
    """New work on the school calendar: found by nudges.py once, and a calendar routine runs."""
    store.kv_set("nudges_since", iso(at(MONDAY, 0)))
    routine(store, "New work", trigger={"kind": "calendar", "event": "new_work"})
    routine(store, "Tonight", trigger={"kind": "calendar", "event": "tonight"})
    s = Scheduler(store)
    started = []
    s.runner.submit = lambda rr, why: started.append((rr["name"], why)) or True

    class Prefs(dict):
        def set(self, k, v):
            self[k] = v
    n = nudges.Nudges(store, Prefs(nudge_new_work=False), None, quiet=lambda loc: "")
    n.listen(lambda kind, found: s.calendar(kind, found, now=at(MONDAY, 17)))
    due = at(MONDAY + timedelta(days=2), 9)
    store.upsert_items([{"uid": "sgy:1", "source": "ical:Schoology", "kind": "assignment", "course_title": "Biology",
                         "title": "Lab report", "due_local": due.astimezone(TZ).strftime("%Y-%m-%d %H:%M:%S"),
                         "all_day": 0, "status": "open"}])
    store.db.execute("UPDATE items SET first_seen=? WHERE uid='sgy:1'", (iso(at(MONDAY, 16)),))
    store.db.commit()
    n.check(at(MONDAY, 17))
    assert [x[0] for x in started] == ["New work"] and "Lab report" in started[0][1]   # even with that nudge off
    n.check(at(MONDAY, 17, 1))
    assert len(started) == 1                                           # found once: no second run


def test_calendar_routine_waits_between_runs(store):
    routine(store, "New work", trigger={"kind": "calendar", "event": "new_work"})
    s = Scheduler(store)
    started = []
    s.runner.submit = lambda rr, why: started.append(why) or True
    s.calendar("new_work", [("New", "Essay, due Friday.")], now=at(MONDAY, 17))
    s.calendar("new_work", [("New", "Quiz, due Friday.")], now=at(MONDAY, 17, 5))
    s.calendar("new_work", [("New", "Poster, due Friday.")], now=at(MONDAY, 17, 11))
    s.calendar("grade", [("x", "y")], now=at(MONDAY, 18))
    assert len(started) == 2


def test_the_daemon_runs_routines_on_its_own_tick(tmp_path, store, monkeypatch):
    from jarvis.config import Config
    from jarvis.reminders import Daemon, Notifier

    class Rec(Notifier):
        def __init__(self):
            super().__init__(Config(desktop_notifications=False))

        def send(self, *a, **k):
            pass
    d = Daemon(Config(timezone="America/Chicago", data_dir=tmp_path, desktop_notifications=False), store, Rec())
    assert routines.current is d.routines and d.nudges._listeners
    hit = []
    monkeypatch.setattr(d.routines, "tick", lambda now: hit.append(now))
    d.tick(at(MONDAY, 12))
    assert hit
    src = inspect.getsource(routines)
    assert "threading.Thread(target=self._work" in src and "while True" not in inspect.getsource(Scheduler)


# --- steps ----------------------------------------------------------------------------------------------

def test_direct_steps_run_through_the_tools_and_land_in_the_safety_log(store, monkeypatch):
    monkeypatch.setattr(routines, "brief_text", lambda st, now=None: ("Short.", "Good morning. Nothing is due today."))
    r = routine(store, "Homework", steps=[
        {"kind": "say", "text": "Let's go"}, {"kind": "due", "when": "tonight"}, {"kind": "brief"},
        {"kind": "open_app", "target": "spotify:"}, {"kind": "open_link", "url": "example.com/math"},
        {"kind": "focus", "minutes": 45, "subject": "math"}, {"kind": "music", "query": "lofi"},
        {"kind": "phone_note", "text": "secret plans"}])
    f = Fakes()
    out = Runner(store, f.hooks()).run(r, "Run now on the laptop")
    assert out == {"done": 8, "skipped": 0, "stopped": False, "result": "Done: all 8 steps."}
    assert f.said == ["Let's go", "Nothing is due tonight.", "Good morning. Nothing is due today."]
    assert f.tools == [("open_app", {"target": "spotify:"}), ("open_url", {"url": "https://example.com/math"}),
                       ("focus", {"minutes": 45, "subject": "math"}), ("play_youtube", {"query": "lofi"})]
    assert f.notes == ["secret plans"] and f.asked == []
    rows = log_rows(store)
    assert rows[0] == ("routine", "Started “Homework”", "Run now on the laptop")
    assert rows[-1][0] == "routine" and "Done: all 8 steps." in rows[-1][1]
    assert [k for k, _, _ in rows[1:-1]] == ["allowed"] * 8
    assert not any("secret plans" in w for _, w, _ in rows)            # a note's words stay out of the log
    assert all(r_["request"] == "Routine: Homework" for r_ in SafetyLog(store).today()["items"])
    assert Routines(store).get(r["id"])["last_result"] == "Done: all 8 steps."


def test_music_without_a_search_presses_play(store):
    assert routines.step_tool({"kind": "music", "query": ""}) == ("mcp__jarvis__media", {"action": "play_pause"})


def test_a_step_that_needs_a_yes_is_skipped_when_nobody_answers(store):
    r = routine(store, steps=[{"kind": "open_app", "target": "C:/tools/run.bat"}, {"kind": "say", "text": "after"}])
    f = Fakes(answer=None)                                              # nobody answered in time
    out = Runner(store, f.hooks()).run(r)
    assert f.tools == [] and f.said == ["after"] and out["skipped"] == 1 and out["done"] == 1
    assert f.asked and "run.bat" in f.asked[0] and "“Test” routine" in f.asked[0]
    declined = [x for x in log_rows(store) if x[0] == "declined"]
    assert declined and "Nobody answered in time" in declined[0][2]


def test_a_no_is_skipped_and_a_yes_is_done(store):
    r = routine(store, steps=[{"kind": "open_app", "target": "C:/tools/run.bat"}])
    f = Fakes(answer=False)
    Runner(store, f.hooks()).run(r)
    assert f.tools == [] and "You said no" in [x for x in log_rows(store) if x[0] == "declined"][0][2]
    f = Fakes(answer=True)
    Runner(store, f.hooks()).run(r)
    assert f.tools == [("open_app", {"target": "C:/tools/run.bat"})]
    assert any(k == "approved" for k, _, _ in log_rows(store))


def test_nobody_to_ask_means_skipped(store):
    r = routine(store, steps=[{"kind": "open_app", "target": "C:/tools/run.bat"}])
    f = Fakes()
    hooks = f.hooks()
    hooks.ask = None
    assert Runner(store, hooks).run(r)["skipped"] == 1 and f.tools == []


def test_area_settings_apply_to_routines(store):
    """Settings > Safety: Off refuses a routine's step; Ask every time asks; the Phone area covers notes."""
    trust.attach(FakePrefs(apps="off", browser="ask", phone="off"))
    r = routine(store, steps=[{"kind": "open_app", "target": "notepad"}, {"kind": "open_link", "url": "https://example.com"},
                              {"kind": "phone_note", "text": "hi"}, {"kind": "say", "text": "still here"}])
    f = Fakes(answer=None)
    out = Runner(store, f.hooks()).run(r)
    assert f.tools == [] and f.notes == [] and f.said == ["still here"] and out["skipped"] == 3
    kinds = [k for k, _, _ in log_rows(store)][1:-1]
    assert kinds == ["refused", "declined", "refused", "allowed"]
    assert len(f.asked) == 1 and "example.com" in f.asked[0]


def test_a_once_per_session_yes_counts_like_any_other(store):
    trust.attach(FakePrefs(browser="once"))
    r = routine(store, steps=[{"kind": "open_link", "url": "https://example.com"}])
    f = Fakes(answer=True)
    Runner(store, f.hooks()).run(r)
    Runner(store, f.hooks()).run(r)
    assert len(f.asked) == 1 and len(f.tools) == 2


@pytest.mark.parametrize("modes", [None, {"apps": "ask", "browser": "off", "calendar": "once", "phone": "ask"},
                                   {a: "off" for a in trust.AREA_KEYS}, {a: "ask" for a in trust.AREA_KEYS}])
@pytest.mark.parametrize("tainted", [False, True])
def test_no_routine_step_is_ever_looser_than_asking_jarvis(modes, tainted):
    """Every direct step is decided exactly like the same tool call from the brain, or stricter."""
    trust.attach(FakePrefs(**modes) if modes else None)
    steps = [{"kind": "say", "text": "hi"}, {"kind": "say", "text": "card 4111 1111 1111 1111"},
             {"kind": "due", "when": "today"}, {"kind": "due", "when": "tomorrow"}, {"kind": "brief"},
             {"kind": "open_app", "target": "notepad"}, {"kind": "open_app", "target": "C:/x/run.bat"},
             {"kind": "open_app", "target": "C:/x/settings.cfg"}, {"kind": "open_link", "url": "https://example.com"},
             {"kind": "open_link", "url": "https://example.com/?to=someone@example.com"},
             {"kind": "focus", "minutes": 25}, {"kind": "music", "query": "lofi"}, {"kind": "music", "query": ""},
             {"kind": "phone_note", "text": "hi"}]
    for s in steps:
        brain, mine = Turn(), Turn()
        if tainted:
            brain.saw("WebFetch", {"url": "https://example.com"})
            mine.saw("WebFetch", {"url": "https://example.com"})
        d0 = brain.decide(*routines.step_tool(s))
        d1 = routines.decide_step(mine, s)
        assert trust.RANK[d1.action] >= trust.RANK[d0.action], (s, d0, d1)
    assert routines.decide_step(Turn(), steps[1]).action == DENY                  # card numbers: never
    assert routines.decide_step(Turn(), steps[7]).action == DENY                  # private files: never


def test_routines_never_send_delete_run_commands_or_pay_on_their_own():
    """There's no direct step for any of it; the only way is the brain, which asks (or refuses) as always."""
    direct = {routines.step_tool(s)[0].rsplit("__", 1)[-1] for s in (
        {"kind": "say", "text": "x"}, {"kind": "due"}, {"kind": "brief"}, {"kind": "open_app", "target": "x"},
        {"kind": "open_link", "url": "https://x.y"}, {"kind": "focus"}, {"kind": "music", "query": "x"},
        {"kind": "music", "query": ""})}
    assert direct <= policy.SAFE_OWN | {"open_app", "open_url"}
    assert not direct & (policy.OWN_SELF_CONFIRM | policy.RUNS_CODE_OWN | {"forget", "forget_note", "delete_deck",
                                                                           "project_remove", "send_to_phone"})
    kinds = {k for k, _ in routines.STEP_KINDS}
    assert kinds == {"say", "due", "brief", "open_app", "open_link", "focus", "music", "phone_note", "ask"}


def test_inside_a_routine_the_brain_cant_change_settings_or_routines():
    for tool in ("mcp__jarvis__nudge_settings", "mcp__jarvis__save_routine", "mcp__other__delete_routine"):
        assert routines.routine_rules(policy.Decision(ALLOW), tool).action == DENY
    assert routines.routine_rules(policy.Decision(CONFIRM, "x"), "mcp__jarvis__send_text").action == CONFIRM
    j = SimpleNamespace(turn=Turn())
    with routines.stricter_brain(j):
        assert j.turn.decide("mcp__jarvis__nudge_settings", {}).action == DENY
        assert j.turn.decide("mcp__jarvis__open_app", {"target": "spotify:"}).action == ALLOW
    assert "decide" not in vars(j.turn)                                      # put back as it was
    assert j.turn.decide("mcp__jarvis__nudge_settings", {}).action == CONFIRM


def test_no_jarvis_tool_can_make_or_change_a_routine():
    root = Path(__file__).resolve().parents[1] / "jarvis"
    names = []
    for f in root.rglob("*.py"):
        names += re.findall(r'@tool\(\s*"([^"]+)"', f.read_text(encoding="utf-8"))
    assert names and not any("routine" in n.lower() for n in names)
    src = inspect.getsource(routines.route)
    assert "Never a JARVIS tool" in src


# --- the brain step -------------------------------------------------------------------------------------

class FakeBridge:
    def __init__(self, loop):
        self.loop, self.busy = loop, False
        self.jarvis = SimpleNamespace(turn=Turn(), confirmer=SimpleNamespace(ask=self._laptop_ask), busy=False)
        self.calls, self.seen = [], []
        self.laptop_answer = True

    async def _laptop_ask(self, q):
        self.seen.append(q)
        return self.laptop_answer

    async def run_task(self, task, quiet=False, source=None):
        self.calls.append((task, source))
        d = self.jarvis.turn.decide("mcp__jarvis__nudge_settings", {})
        ok = await source.ask("send an email to a teacher")
        return {"ok": ok and d.action == DENY, "summary": "Done." if ok else "You said no."}


@pytest.fixture
def loop():
    lp = asyncio.new_event_loop()
    t = threading.Thread(target=lp.run_forever, daemon=True)
    t.start()
    yield lp
    lp.call_soon_threadsafe(lp.stop)
    t.join(2)
    lp.close()


def test_ask_jarvis_step_goes_through_the_normal_brain(store, loop):
    r = routine(store, "Evening", steps=[{"kind": "ask", "task": "Summarize my unread email"}])
    s = Scheduler(store)
    b = FakeBridge(loop)
    s.attach(jarvis=b.jarvis, bridge=b, loop=loop)
    out = s.runner.run(r, "test")
    task, source = b.calls[0]
    assert task == "Summarize my unread email" and source.label == "Routine" and "“Evening”" in source.note
    assert b.seen == ["send an email to a teacher (your “Evening” routine)"]
    assert out["done"] == 1 and "decide" not in vars(b.jarvis.turn)
    b.laptop_answer = False
    assert s.runner.run(r, "test")["skipped"] == 1


def test_brain_questions_go_to_the_phone_when_youre_on_it(store, loop):
    r = routine(store, "Evening", steps=[{"kind": "ask", "task": "Check my email"}])
    s = Scheduler(store)
    b = FakeBridge(loop)
    asked = []

    async def phone_ask(q):
        asked.append(q)
        return False                                     # the phone's own wait ran out: no
    s.attach(jarvis=b.jarvis, bridge=b, loop=loop, companion=SimpleNamespace(looking=lambda: True, ask=phone_ask))
    assert s.runner.run(r, "test")["skipped"] == 1 and asked and b.seen == []


def test_laptop_question_with_no_answer_in_time_is_skipped(store, loop, monkeypatch):
    monkeypatch.setattr(routines, "ASK_SECONDS", 0.2)
    r = routine(store, steps=[{"kind": "open_app", "target": "C:/x/run.bat"}])
    s = Scheduler(store)
    opened = []
    monkeypatch.setattr(s, "_tool", lambda n, a: opened.append(a))

    async def never(q):
        await asyncio.sleep(30)
    s.attach(jarvis=SimpleNamespace(confirmer=SimpleNamespace(ask=never), busy=False), loop=loop)
    out = s.runner.run(r, "test")
    assert out["skipped"] == 1 and opened == []
    assert "Nobody answered" in [x for x in log_rows(store) if x[0] == "declined"][0][2]


def test_without_the_brain_the_ask_step_is_skipped(store):
    r = routine(store, steps=[{"kind": "ask", "task": "anything"}])
    assert Scheduler(store).runner.run(r)["skipped"] == 1
    assert "brain isn't running" in [x for x in log_rows(store) if x[0] == "declined"][0][2]


# --- the emergency stop ---------------------------------------------------------------------------------

def test_the_emergency_stop_ends_a_running_routine(store):
    r = routine(store, "Long", steps=[{"kind": "open_app", "target": "spotify:"}, {"kind": "say", "text": "two"},
                                      {"kind": "say", "text": "three"}])
    s = Scheduler(store)
    routines.install(s)
    trust.on_stop_all("routines", routines.stop_all)
    in_step, release, said = threading.Event(), threading.Event(), []

    def slow_tool(name, args):
        in_step.set()
        release.wait(5)
    s.runner.hooks.tool = slow_tool
    s.runner.hooks.notify = lambda t, b, sp: said.append(b)
    queued = routine(store, "Queued")
    assert s.runner.submit(r, "test") and in_step.wait(5)
    assert s.runner.submit(queued, "test")
    assert s.runner.state()["running"]["name"] == "Long" and s.runner.state()["queued"] == 1
    out = trust.stop_all("test")
    release.set()
    for _ in range(100):
        if s.runner.state()["running"] is None:
            break
        threading.Event().wait(0.05)
    assert "routines" in out["stopped"] and said == [] and s.runner.state() == {"running": None, "queued": 0}
    rows = log_rows(store)
    assert any(k == "stopped" and "Long" in w for k, w, _ in rows)
    assert not any("Queued" in w for _, w, _ in rows)
    assert "Stopped by the emergency stop" in Routines(store).get(r["id"])["last_result"]
    assert routines.stop_all() is False                                     # nothing running now


def test_stop_also_cancels_a_question_that_is_waiting(store, loop, monkeypatch):
    r = routine(store, steps=[{"kind": "open_app", "target": "C:/x/run.bat"}, {"kind": "say", "text": "after"}])
    s = Scheduler(store)
    asking = threading.Event()

    async def slow(q):
        asking.set()
        await asyncio.sleep(30)
        return True
    s.attach(jarvis=SimpleNamespace(confirmer=SimpleNamespace(ask=slow), busy=False), loop=loop)
    said = []
    s.runner.hooks.notify = lambda t, b, sp: said.append(b)
    result = {}
    th = threading.Thread(target=lambda: result.update(s.runner.run(r, "test")))
    th.start()
    assert asking.wait(5)
    assert s.runner.stop()
    th.join(5)
    assert result["stopped"] and said == []


def test_main_registers_the_stop_and_hooks_up_the_brain():
    from jarvis import __main__ as m
    src = inspect.getsource(m.run_voice)
    assert 'trust.on_stop_all("routines", routines.stop_all)' in src
    assert "routines.attach(jarvis=j" in src and "routines.started()" in src
    assert "routines.heard(text)" in src                                   # typed, without a microphone


def test_voice_and_typed_phrases_never_reach_claude():
    from jarvis import voice
    body = inspect.getsource(voice.converse)
    body = body[body.index("def local("):]
    assert body.index("wants_stop_all(text)") < body.index("routines.heard(text)") < body.index("on_command(text)")


# --- the phone and the laptop ---------------------------------------------------------------------------

def _companion(store):
    from jarvis.companion import Companion
    from jarvis.tasks import Planner
    c = Companion.__new__(Companion)
    c.planner, c.hud, c._answers, c.loop = Planner(store), None, {}, None
    c.notes, c.said = [], []
    c._laptop_note = c.notes.append
    c._say = lambda who, text, **kw: c.said.append((who, text))
    return c


PHONE = {"id": "p1", "name": "Phone 1"}


def test_phone_routes(store):
    c = _companion(store)
    d = c.handle("/api/routines", {"action": "list"}, PHONE)
    assert d["ok"] and d["routines"] == [] and len(d["templates"]) == 3 and d["kinds"]
    assert c.handle("/api/routines", {"action": "template", "key": "homework"}, PHONE)["ok"]
    rid = Routines(store).all()[0]["id"]
    assert any("routine added: Homework time" in n for n in c.notes)
    assert c.handle("/api/routines", {"action": "enable", "id": rid, "on": False}, PHONE)["ok"]
    assert not Routines(store).get(rid)["enabled"] and any("switched off" in n for n in c.notes)
    new = {"name": "After school", "trigger": {"kind": "time", "time": "15:30", "days": [0, 1, 2, 3, 4]},
           "steps": [{"kind": "due", "when": "today"}, {"kind": "focus", "minutes": 30}]}
    assert c.handle("/api/routines", {"action": "save", "routine": new}, PHONE)["ok"]
    r = c.handle("/api/routines", {"action": "run", "id": rid}, PHONE)
    assert not r["ok"] and "voice mode" in r["error"]                       # nothing running the routines
    assert not c.handle("/api/routines", {"action": "delete", "id": rid}, PHONE)["ok"]
    assert c.handle("/api/routines", {"action": "delete", "id": rid, "sure": True}, PHONE)["ok"]
    assert [x["name"] for x in Routines(store).all()] == ["After school"]
    assert not c.handle("/api/routines", {"action": "hack"}, PHONE)["ok"]


def test_phone_run_now_and_phrase(store):
    c = _companion(store)
    s = Scheduler(store)
    routines.install(s)
    started = []
    s.runner.submit = lambda rr, why: started.append(why) or True
    r = routine(store, "Homework time", trigger={"kind": "phrase", "phrase": "homework time"})
    assert c.handle("/api/routines", {"action": "run", "id": r["id"]}, PHONE)["ok"]
    assert started == ["Run now on your phone"]
    c.received, c.bridge, c.working = {}, None, False
    assert c.send("Jarvis, homework time")["ok"]                           # bridge is None: not sent to Claude
    assert started[-1] == "You said “homework time” on your phone"
    assert ("jarvis", "Starting your “Homework time” routine.") in c.said


def test_phone_routes_need_the_signed_request():
    from jarvis import companion
    src = inspect.getsource(companion._handler)
    assert "verify(" in src or "c.verify" in src


def test_laptop_api(store, monkeypatch):
    from jarvis.app import Api
    from jarvis.tasks import Planner
    ui = SimpleNamespace(planner=Planner(store), activities=[], activity=lambda t: ui.activities.append(t))
    api = Api(ui)
    d = api.routines_list()
    assert d["ok"] and len(d["templates"]) == 3
    assert api.routine_template("morning")["ok"]
    rid = Routines(store).all()[0]["id"]
    res = api.routine_save({"id": rid, "name": "Mornings", "trigger": {"kind": "time", "time": "06:45", "days": [0, 1]},
                            "steps": [{"kind": "brief"}]})
    assert res["ok"] and res["routine"]["when"] == "Mon, Tue at 6:45 AM" and ui.activities
    assert api.routine_enable(rid, False)["ok"]
    assert not api.routine_run(rid)["ok"]
    assert not api.routine_delete(rid)["ok"] and api.routine_delete(rid, True)["ok"]
    ui.planner = None
    assert not api.routines_list()["ok"]


def test_pages_have_the_routines_parts():
    root = Path(__file__).resolve().parents[1] / "jarvis" / "app" / "web"
    html = (root / "companion.html").read_text(encoding="utf-8")
    js = (root / "companion.js").read_text(encoding="utf-8")
    for part in ('id="routinesCard"', 'id="rtList"', 'id="rtTemplates"', 'id="rtNew"', 'id="rtRunning"'):
        assert part in html, part
    assert "/api/routines" in js and "🔁 Routines" in js and "sure: true" in js and 'routine: "Routine"' in js
    app = (root / "app.js").read_text(encoding="utf-8")
    for call in ("routines_list()", "routine_save(", "routine_template(", "routine_enable(", "routine_delete(r.id, true)",
                 "routine_run("):
        assert call in app, call
    assert "FEATURE_PAGES.routines" in app and 'routine: ["Routine"' in app and "Are you sure?" in app
    from jarvis.app import Api
    for name in ("routines_list", "routine_save", "routine_template", "routine_enable", "routine_delete", "routine_run"):
        assert callable(getattr(Api, name))


def test_dry_run_says_what_would_happen_and_does_nothing(store):
    trust.attach(FakePrefs(apps="off"))
    r = routine(store, steps=[{"kind": "open_app", "target": "spotify:"}, {"kind": "open_link", "url": "https://example.com"},
                              {"kind": "say", "text": "x"}])
    d = Routines(store).dry_run(r["id"])
    assert d["ok"] and [s["will"].split(":")[0] for s in d["steps"]] == ["Won't run", "Does it", "Does it"]
    assert SafetyLog(store).today()["items"] == [] and not Routines(store).dry_run(999)["ok"]
    c = _companion(store)
    assert c.handle("/api/routines", {"action": "dry_run", "id": r["id"]}, PHONE)["ok"] and not c.notes
    from jarvis.app import Api
    from jarvis.tasks import Planner
    assert Api(SimpleNamespace(planner=Planner(store))).routine_dry_run(r["id"])["ok"]


def test_listing_says_which_steps_will_ask(store):
    trust.attach(FakePrefs(apps="ask"))
    routine(store, steps=[{"kind": "open_app", "target": "notepad"}, {"kind": "say", "text": "x"},
                          {"kind": "ask", "task": "check email"}])
    steps = Routines(store).listing()["routines"][0]["steps"]
    assert [s["note"] for s in steps] == ["Asks first", "", "Asks first before anything risky"]


def test_words_for_triggers_and_steps():
    assert routines.trigger_text({"kind": "time", "time": "15:30", "days": [0, 1, 2, 3, 4]}) == "Weekdays at 3:30 PM"
    assert routines.trigger_text({"kind": "time", "time": "00:05", "days": [5, 6]}) == "Weekends at 12:05 AM"
    assert routines.trigger_text({"kind": "phrase", "phrase": "homework time"}) == "When you say “Jarvis, homework time”"
    assert routines.trigger_text({"kind": "calendar", "event": "tonight"}) == "When something is due tonight"
    assert routines.normalize_phrase("Hey, Jarvis — Homework Time, please!") == "homework time"
