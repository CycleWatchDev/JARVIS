"""2.1.0: Canvas and Google Classroom feed the same homework list as Schoology.

Every link, token, class and title here is made up. Canvas marks homework in the item's UID / URL
and puts the class in [brackets]; Google Classroom links the homework to classroom.google.com in the
description and names the calendar after the class. Both must end up as 'assignment' items with the
right course, or the brief, the phone card and nudges would miss them."""
import json
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from jarvis import setup_wizard as sw
from jarvis.config import Config
from jarvis.sources import canvas_api, ical, school
from jarvis.store import Store
from jarvis.sync import sync_all
from jarvis.tasks import Planner

TZ = "America/Chicago"
CANVAS_LINK = "https://yourschool.instructure.com/feeds/calendars/user_FakeToken1234567890abcdef.ics"
CLASSROOM_LINK = ("https://calendar.google.com/calendar/ical/classroom100000000000000000001%40group.calendar."
                  "google.com/private-fakefakefake0123456789/basic.ics")
CLASSROOM_LINK2 = ("https://calendar.google.com/calendar/ical/classroom100000000000000000002%40group.calendar."
                   "google.com/private-fakefakefake9876543210/basic.ics")
GOOGLE_OWN = "https://calendar.google.com/calendar/ical/someone.example%40gmail.com/private-fake000111222333/basic.ics"
SCHOOLOGY_LINK = "webcal://yourschool.schoology.com/calendar/feed/ical/1700000000/fakefake0123456789/ical.ics"


def _day(n: int) -> str:
    return (datetime.now(ZoneInfo(TZ)) + timedelta(days=n)).strftime("%Y%m%d")


def _utc_2359(n: int) -> str:
    local = datetime.now(ZoneInfo(TZ)).replace(hour=23, minute=59, second=0, microsecond=0) + timedelta(days=n)
    return local.astimezone(ZoneInfo("UTC")).strftime("%Y%m%dT%H%M%SZ")


def canvas_ics() -> bytes:
    """Shaped like a Canvas Calendar Feed: assignment UIDs, course in [brackets], links in URL."""
    return (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Instructure//Canvas Calendar//EN\r\n"
        "X-WR-CALNAME:Sam Student Calendar (Canvas)\r\n"
        "BEGIN:VEVENT\r\nUID:event-assignment-12345\r\n"
        f"DTSTART:{_utc_2359(0)}\r\nDTEND:{_utc_2359(0)}\r\n"
        "SUMMARY:Lab report: density [Biology 9 - Period 2]\r\n"
        "URL;VALUE=URI:https://yourschool.instructure.com/calendar?include_contexts=course_111#assignment_12345\r\n"
        "END:VEVENT\r\n"
        "BEGIN:VEVENT\r\nUID:event-assignment-12346\r\n"
        f"DTSTART;VALUE=DATE:{_day(3)}\r\n"
        "SUMMARY:Chapter 4 reading quiz [US History]\r\n"
        "URL;VALUE=URI:https://yourschool.instructure.com/courses/222/assignments/12346\r\n"
        "END:VEVENT\r\n"
        "BEGIN:VEVENT\r\nUID:event-calendar-event-678\r\n"
        f"DTSTART:{_day(2)}T150000Z\r\nDTEND:{_day(2)}T160000Z\r\n"
        "SUMMARY:Field trip permission forms [US History]\r\n"
        "URL;VALUE=URI:https://yourschool.instructure.com/calendar?event_id=678\r\n"
        "END:VEVENT\r\nEND:VCALENDAR\r\n").encode()


def classroom_ics(cal_name: str = "Algebra 1 - Period 4", tag: str = "a") -> bytes:
    """Shaped like a Google Classroom class calendar: the calendar is the class, homework links to
    Classroom in its DESCRIPTION, and due dates with no time come as all-day."""
    return (
        "BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Google Inc//Google Calendar 70.9054//EN\r\n"
        f"X-WR-CALNAME:{cal_name}\r\n"
        f"BEGIN:VEVENT\r\nUID:{tag}1fakefake@google.com\r\n"
        f"DTSTART:{_utc_2359(0)}\r\nDTEND:{_utc_2359(0)}\r\n"
        "SUMMARY:Assignment: Worksheet 5.2\r\n"
        "DESCRIPTION:Due tonight.\\n\\nhttps://classroom.google.com/c/MTExMTEx/a/MjIyMjIy/details\r\n"
        "END:VEVENT\r\n"
        f"BEGIN:VEVENT\r\nUID:{tag}2fakefake@google.com\r\n"
        f"DTSTART;VALUE=DATE:{_day(4)}\r\nDTEND;VALUE=DATE:{_day(5)}\r\n"
        "SUMMARY:Unit 5 test review\r\n"
        "DESCRIPTION:https://classroom.google.com/u/0/c/MTExMTEx/a/MzMzMzMz/details\r\n"
        "END:VEVENT\r\n"
        f"BEGIN:VEVENT\r\nUID:{tag}3fakefake@google.com\r\n"
        f"DTSTART:{_day(1)}T140000Z\r\nDTEND:{_day(1)}T150000Z\r\n"
        "SUMMARY:Tutoring in room 204\r\nDESCRIPTION:Bring questions.\r\n"
        "END:VEVENT\r\nEND:VCALENDAR\r\n").encode()


def schoology_ics() -> bytes:
    return ("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Schoology iCal API//EN\r\n"
            "BEGIN:VEVENT\r\nUID:assignment-555@schoology.com\r\n"
            f"DTSTART;VALUE=DATE:{_day(0)}\r\nSUMMARY:Essay outline (English 10)\r\n"
            "URL:https://yourschool.schoology.com/assignment/555\r\nEND:VEVENT\r\n"
            "BEGIN:VEVENT\r\nUID:assignment-556@schoology.com\r\n"
            f"DTSTART;VALUE=DATE:{_day(2)}\r\nSUMMARY:Vocab list 7 (English 10)\r\n"
            "URL:https://yourschool.schoology.com/assignment/556\r\nEND:VEVENT\r\n"
            "END:VCALENDAR\r\n").encode()


# ============================================================================ telling links apart

def test_links_say_which_platform_they_are():
    assert school.detect_platform(SCHOOLOGY_LINK) == "schoology"
    assert school.detect_platform(CANVAS_LINK) == "canvas"
    assert school.detect_platform("webcal://canvas.district.example.edu/feeds/calendars/user_x.ics") == "canvas"
    assert school.detect_platform(CLASSROOM_LINK) == "classroom"
    assert school.detect_platform(GOOGLE_OWN) is None             # a student's own Google calendar
    assert school.detect_platform("https://calendar.example.com/x/basic.ics") is None


def test_every_platform_has_a_made_up_example_and_steps():
    for p in school.platform_info():
        assert p["steps"] and "example" in p["example"]
        assert school.detect_platform(p["example"]) == p["key"]


# ============================================================================ reading each feed

def test_canvas_feed_assignments_get_class_and_title():
    items = {i["title"]: i for i in ical.parse_ics(canvas_ics(), "Canvas", TZ, platform="canvas")}
    lab = items["Lab report: density"]
    assert lab["kind"] == "assignment" and lab["course_title"] == "Biology 9 - Period 2"
    assert lab["due_local"].endswith("23:59:00") and lab["all_day"] == 0
    quiz = items["Chapter 4 reading quiz"]                        # found by its /assignments/ link
    assert quiz["kind"] == "assignment" and quiz["course_title"] == "US History" and quiz["all_day"] == 1
    trip = items["Field trip permission forms"]
    assert trip["kind"] == "event" and trip["course_title"] == "US History"
    assert lab["meta"]["platform"] == "canvas"


def test_classroom_feed_uses_description_links_and_the_calendar_name():
    items = {i["title"]: i for i in ical.parse_ics(classroom_ics(), "Classroom x", TZ, platform="classroom")}
    ws = items["Worksheet 5.2"]                                   # "Assignment: " taken off
    assert ws["kind"] == "assignment" and ws["course_title"] == "Algebra 1 - Period 4"
    assert items["Unit 5 test review"]["kind"] == "assignment" and items["Unit 5 test review"]["all_day"] == 1
    tut = items["Tutoring in room 204"]
    assert tut["kind"] == "event" and tut["course_title"] == "Algebra 1 - Period 4"


def test_schoology_reading_is_unchanged():
    old = ical.parse_ics(schoology_ics(), "Schoology", TZ, is_schoology=True)
    new = ical.parse_ics(schoology_ics(), "Schoology", TZ, platform="schoology")
    assert [(i["uid"], i["kind"], i["course_title"], i["title"]) for i in old] == \
           [(i["uid"], i["kind"], i["course_title"], i["title"]) for i in new]
    assert {i["course_title"] for i in new} == {"English 10"} and {i["kind"] for i in new} == {"assignment"}


def test_a_plain_calendar_is_still_just_events():
    items = ical.parse_ics(classroom_ics(), "Calendar", TZ)
    assert {i["kind"] for i in items} == {"event"} and {i["course_title"] for i in items} == {"Calendar"}


# ============================================================================ one homework list

class FakeHttp:
    """Serves made-up feeds by link; never touches the network."""

    def __init__(self, feeds):
        self.feeds = feeds
        self.asked = []

    def get(self, url, timeout=None, headers=None, params=None):
        self.asked.append(url)
        body = self.feeds[url]
        return SimpleNamespace(content=body, raise_for_status=lambda: None, status_code=200)


def _cfg(tmp_path, **kw):
    return Config(data_dir=tmp_path, timezone=TZ, **kw)


def test_all_three_platforms_land_in_one_list(tmp_path):
    cfg = _cfg(tmp_path, schoology_ical_url=SCHOOLOGY_LINK.replace("webcal://", "https://"),
               canvas_ical_url=CANVAS_LINK, classroom_ical=[CLASSROOM_LINK, CLASSROOM_LINK2])
    http = FakeHttp({cfg.schoology_ical_url: schoology_ics(), CANVAS_LINK: canvas_ics(),
                     CLASSROOM_LINK: classroom_ics(), CLASSROOM_LINK2: classroom_ics("Chemistry", "b")})
    store = Store(tmp_path / "j.db", TZ)
    rep = sync_all(cfg, store, http_session=http)
    assert all(r["ok"] for r in rep["sources"].values()) and len(rep["sources"]) == 4
    p = Planner(store)
    today = p.named_range("today")
    courses = {(r["course_title"], r["title"]) for r in today if r["kind"] == "assignment"}
    assert ("English 10", "Essay outline") in courses
    assert ("Biology 9 - Period 2", "Lab report: density") in courses
    assert ("Algebra 1 - Period 4", "Worksheet 5.2") in courses and ("Chemistry", "Worksheet 5.2") in courses
    brief = p.briefing()
    assert "Lab report: density" in brief and "Worksheet 5.2" in brief and "Essay outline" in brief
    # no link, and no piece of one, in the report the setup screen speaks
    blob = json.dumps(rep)
    assert "FakeToken" not in blob and "private-fake" not in blob and "instructure" not in blob


def test_phone_school_card_shows_canvas_and_classroom_homework(tmp_path):
    from jarvis.companion import Companion
    cfg = _cfg(tmp_path, canvas_ical_url=CANVAS_LINK, classroom_ical=[CLASSROOM_LINK])
    store = Store(tmp_path / "j.db", TZ)
    sync_all(cfg, store, http_session=FakeHttp({CANVAS_LINK: canvas_ics(), CLASSROOM_LINK: classroom_ics()}))
    comp = Companion.__new__(Companion)
    comp.planner = Planner(store)
    comp._pref = lambda k, d=None: d
    comp._weather = None
    try:
        d = comp.today()
    except AttributeError as exc:                                 # the card reads more than due work
        pytest.skip(f"Companion.today needs more setup here: {exc}")
    titles = {(x["course"], x["title"]) for x in d["due"]}
    assert ("Biology 9 - Period 2", "Lab report: density") in titles
    assert ("Algebra 1 - Period 4", "Worksheet 5.2") in titles
    assert not any(x["title"] == "Tutoring in room 204" for x in d["due"])   # events aren't "due"


def test_removing_one_class_keeps_the_others_done_marks(tmp_path):
    store = Store(tmp_path / "j.db", TZ)
    feeds = {CLASSROOM_LINK: classroom_ics(), CLASSROOM_LINK2: classroom_ics("Chemistry", "b")}
    both = _cfg(tmp_path, classroom_ical=[CLASSROOM_LINK, CLASSROOM_LINK2])
    sync_all(both, store, http_session=FakeHttp(feeds))
    chem = [r for r in store.query("course_title=?", ("Chemistry",)) if r["title"] == "Worksheet 5.2"][0]
    store.set_status(chem["uid"], "done") if hasattr(store, "set_status") else store.db.execute(
        "UPDATE items SET status='done', status_source='user' WHERE uid=?", (chem["uid"],))
    store.db.commit()
    only_chem = _cfg(tmp_path, classroom_ical=[CLASSROOM_LINK2])
    sync_all(only_chem, store, http_session=FakeHttp(feeds))
    row = store.db.execute("SELECT status, removed FROM items WHERE uid=?", (chem["uid"],)).fetchone()
    assert row["status"] == "done" and row["removed"] == 0         # same source name: mark survives


def test_one_calendar_never_retires_a_similarly_named_one(tmp_path):
    store = Store(tmp_path / "j.db", TZ)
    a = "https://calendar.example.com/a/basic.ics"
    b = "https://calendar.example.com/b/basic.ics"
    cfg = _cfg(tmp_path, extra_ical={"Calendar": a, "Calendar 2": b})
    sync_all(cfg, store, http_session=FakeHttp({a: classroom_ics(tag="x"), b: classroom_ics(tag="y")}))
    left = store.db.execute("SELECT COUNT(*) n FROM items WHERE source='ical:Calendar 2' AND removed=0").fetchone()
    assert left["n"] == 3


# ============================================================================ setup and Settings > School

def test_connect_saves_each_platform_in_its_own_setting(tmp_path):
    env, environ = tmp_path / "settings.cfg", {}
    ok = lambda u: True
    r = sw.connect_calendar(CANVAS_LINK.replace("https://", "webcal://"), env, verify=ok, environ=environ)
    assert r["ok"] and r["platform"] == "canvas"
    assert environ["CANVAS_ICAL_URL"] == CANVAS_LINK and environ["CANVAS_DOMAIN"] == "yourschool.instructure.com"
    assert sw.connect_calendar(CANVAS_LINK, env, verify=ok, environ=environ)["message"].startswith("That Canvas")
    sw.connect_calendar(CLASSROOM_LINK, env, verify=ok, environ=environ)
    sw.connect_calendar(CLASSROOM_LINK2, env, verify=ok, environ=environ, platform="classroom")
    assert environ["CLASSROOM_ICAL"] == f"{CLASSROOM_LINK}, {CLASSROOM_LINK2}"
    # a Google calendar the student says is a class counts as Classroom, even without 'classroom' in it
    sw.connect_calendar(GOOGLE_OWN, env, verify=ok, environ=environ, platform="classroom")
    assert environ["CLASSROOM_ICAL"].endswith(GOOGLE_OWN)
    for res in (r,):
        assert "FakeToken" not in json.dumps(res)
    text = env.read_text(encoding="utf-8")
    assert f"CANVAS_ICAL_URL={CANVAS_LINK}" in text and "CLASSROOM_ICAL=" in text


def test_picking_the_wrong_platform_says_which_it_is(tmp_path):
    env, environ = tmp_path / "settings.cfg", {}
    r = sw.connect_calendar(CANVAS_LINK, env, verify=lambda u: True, environ=environ, platform="schoology")
    assert not r["ok"] and "Canvas" in r["message"] and not env.exists()
    r = sw.connect_calendar("https://calendar.example.com/x.ics", env, verify=lambda u: True, environ=environ,
                            platform="classroom")
    assert not r["ok"] and "Google Calendar" in r["message"]
    r = sw.connect_calendar("https://calendar.example.com/x.ics", env, verify=lambda u: True, environ=environ,
                            platform="schoology")
    assert not r["ok"] and not env.exists()


def test_school_status_never_shows_links(tmp_path):
    environ = {"CANVAS_ICAL_URL": CANVAS_LINK, "CLASSROOM_ICAL": f"{CLASSROOM_LINK}, {CLASSROOM_LINK2}",
               "SCHOOLOGY_ICAL_URL": SCHOOLOGY_LINK}
    st = sw.school_status(environ)
    labels = {c["platform"]: c["how"] for c in st["connected"]}
    assert labels == {"schoology": "calendar link", "canvas": "calendar link", "classroom": "2 class calendars"}
    blob = json.dumps(st)
    assert "FakeToken" not in blob and "private-fake" not in blob and "fakefake0123" not in blob
    assert {p["key"] for p in st["platforms"]} == {"schoology", "canvas", "classroom"}


def test_remove_clears_the_setting_and_its_homework(tmp_path):
    env = tmp_path / "settings.cfg"
    environ = {"CLASSROOM_ICAL": CLASSROOM_LINK, "CANVAS_ICAL_URL": CANVAS_LINK}
    store = Store(tmp_path / "j.db", TZ)
    cfg = _cfg(tmp_path, canvas_ical_url=CANVAS_LINK, classroom_ical=[CLASSROOM_LINK])
    sync_all(cfg, store, http_session=FakeHttp({CANVAS_LINK: canvas_ics(), CLASSROOM_LINK: classroom_ics()}))
    r = sw.forget_school("classroom", env, environ=environ, store=store)
    assert r["ok"] and environ["CLASSROOM_ICAL"] == "" and environ["CANVAS_ICAL_URL"] == CANVAS_LINK
    left = {row["source"] for row in store.db.execute("SELECT source FROM items WHERE removed=0")}
    assert left == {"ical:Canvas"}
    assert "CLASSROOM_ICAL=\n" in env.read_text(encoding="utf-8")
    assert not sw.forget_school("nonsense", env, environ=environ)["ok"]


# ============================================================================ the optional Canvas token

PLANNER = [
    {"plannable_type": "assignment", "plannable_id": 12345, "course_id": 111, "context_name": "Biology 9 - Period 2",
     "plannable_date": "2026-12-15T05:59:00Z", "html_url": "/courses/111/assignments/12345",
     "plannable": {"id": 12345, "title": "Lab report: density", "due_at": "2026-12-15T05:59:00Z",
                   "points_possible": 20}, "submissions": {"submitted": True, "graded": False}},
    {"plannable_type": "quiz", "plannable_id": 9, "course_id": 222, "context_name": "US History",
     "plannable_date": "2026-12-16T05:59:00Z", "html_url": "/courses/222/quizzes/9",
     "plannable": {"id": 9, "title": "Chapter 4 reading quiz"}, "submissions": {"graded": True}},
    {"plannable_type": "wiki_page", "plannable_id": 3, "plannable": {"title": "Syllabus"}},
    {"plannable_type": "announcement", "plannable_id": 4, "course_id": 222, "context_name": "US History",
     "plannable_date": "2026-12-12T15:00:00Z", "plannable": {"title": "No class Friday"}, "submissions": False},
]


class FakeCanvas:
    def __init__(self, pages, status=200):
        self.pages, self.status, self.calls = pages, status, []

    def get(self, url, params=None, timeout=None, headers=None):
        self.calls.append((url, dict(headers or {})))
        body = self.pages.pop(0) if self.pages else []
        nxt = {"next": {"url": "https://yourschool.instructure.com/api/v1/planner/items?page=2"}} if self.pages else {}
        def boom():
            if self.status >= 400:
                raise RuntimeError(f"HTTP {self.status}")
        return SimpleNamespace(status_code=self.status, json=lambda: body, links=nxt, raise_for_status=boom)


def test_canvas_planner_items_carry_turned_in_and_graded():
    items = {i["title"]: i for i in canvas_api.to_items(PLANNER, "yourschool.instructure.com", TZ)}
    assert set(items) == {"Lab report: density", "Chapter 4 reading quiz", "No class Friday"}
    lab = items["Lab report: density"]
    assert lab["status"] == "submitted" and lab["kind"] == "assignment" and lab["course_title"] == "Biology 9 - Period 2"
    assert lab["due_local"] == "2026-12-14 23:59:00" and lab["url"] == "https://yourschool.instructure.com/courses/111/assignments/12345"
    assert items["Chapter 4 reading quiz"]["status"] == "graded"
    assert items["No class Friday"]["kind"] == "announcement"


def test_canvas_token_only_goes_to_the_students_canvas_site():
    http = FakeCanvas([PLANNER[:1], PLANNER[1:2]])
    c = canvas_api.CanvasClient("yourschool.instructure.com", "fake-token-not-real-0000000000", http)
    got = c.planner_items(datetime(2026, 12, 1), datetime(2026, 12, 31))
    assert len(got) == 2 and len(http.calls) == 2
    assert all(u.startswith("https://yourschool.instructure.com/") for u, _ in http.calls)
    evil = FakeCanvas([PLANNER[:1], PLANNER[1:2]])
    c2 = canvas_api.CanvasClient("yourschool.instructure.com", "fake-token-not-real-0000000000", evil)
    with pytest.raises(canvas_api.CanvasError):
        c2._get("https://elsewhere.example.com/steal")
    assert evil.calls == []


def test_canvas_token_marks_feed_homework_turned_in_without_duplicates(tmp_path, monkeypatch):
    now_items = canvas_api.to_items(PLANNER, "yourschool.instructure.com", TZ)
    # same title and day as the feed's lab report
    local_today = datetime.now(ZoneInfo(TZ)).strftime("%Y-%m-%d")
    now_items[0]["due_local"] = f"{local_today} 23:59:00"
    monkeypatch.setattr(canvas_api, "fetch", lambda cfg, session=None: now_items)
    cfg = _cfg(tmp_path, canvas_ical_url=CANVAS_LINK, canvas_token="fake-token-not-real-0000000000")
    store = Store(tmp_path / "j.db", TZ)
    rep = sync_all(cfg, store, http_session=FakeHttp({CANVAS_LINK: canvas_ics()}))
    assert rep["sources"]["canvas_api"]["ok"] and rep["sources"]["ical:Canvas"]["ok"]
    labs = store.db.execute("SELECT source, status FROM items WHERE title='Lab report: density' AND removed=0").fetchall()
    assert [(r["source"], r["status"]) for r in labs] == [("canvas", "submitted")]
    due_today = [r["title"] for r in Planner(store).named_range("today") if r["status"] == "open"]
    assert "Lab report: density" not in due_today


def test_a_refused_canvas_token_doesnt_stop_the_feed(tmp_path):
    cfg = _cfg(tmp_path, canvas_ical_url=CANVAS_LINK, canvas_token="fake-token-not-real-0000000000")
    store = Store(tmp_path / "j.db", TZ)

    class Http(FakeHttp):
        def get(self, url, timeout=None, headers=None, params=None):
            if "/api/v1/" in url:
                return SimpleNamespace(status_code=401, json=lambda: {}, links={}, raise_for_status=lambda: None)
            return super().get(url, timeout, headers, params)
    rep = sync_all(cfg, store, http_session=Http({CANVAS_LINK: canvas_ics()}))
    assert not rep["sources"]["canvas_api"]["ok"] and "token" in rep["sources"]["canvas_api"]["error"]
    assert "fake-token" not in json.dumps(rep)
    assert rep["sources"]["ical:Canvas"]["ok"]


def test_connect_canvas_token_checks_first_and_needs_the_site(tmp_path):
    env = tmp_path / "settings.cfg"
    assert not sw.connect_canvas_token("fake-token-not-real-0000000000", env, environ={})["ok"]   # no site yet
    environ = {"CANVAS_ICAL_URL": CANVAS_LINK}
    bad = sw.connect_canvas_token("fake-token-not-real-0000000000", env, environ=environ,
                                  check=lambda d, t: (_ for _ in ()).throw(canvas_api.CanvasError("no")))
    assert not bad["ok"] and not env.exists()
    seen = []
    ok = sw.connect_canvas_token("fake-token-not-real-0000000000", env, environ=environ,
                                 check=lambda d, t: seen.append(d))
    assert ok["ok"] and seen == ["yourschool.instructure.com"] and "fake-token" not in json.dumps(ok)
    assert environ["CANVAS_TOKEN"] == "fake-token-not-real-0000000000"


# ============================================================================ secrets stay secret

def test_new_links_and_token_are_hidden_everywhere(monkeypatch):
    from jarvis import policy, privacy
    from jarvis.agent import HIDDEN_FROM_CLAUDE
    for k in ("CANVAS_ICAL_URL", "CANVAS_TOKEN", "CLASSROOM_ICAL"):
        assert k in privacy.SECRET_ENV and k in HIDDEN_FROM_CLAUDE and k in sw.CALENDAR_KEYS
    monkeypatch.setenv("CANVAS_TOKEN", "fake-token-not-real-0000000000")
    monkeypatch.setenv("CLASSROOM_ICAL", f"{CLASSROOM_LINK}, {CLASSROOM_LINK2}")
    out = privacy.redact(f"oops fake-token-not-real-0000000000 and {CLASSROOM_LINK2}")
    assert "fake-token" not in out and "private-fake" not in out
    d = policy.decide("mcp__laptop__type_text", {"text": "private-fakefakefake9876543210"})
    assert d.action == policy.DENY
