"""Course names from a real school's Schoology feed (Stage 2): the feed has no course field, so
teachers' title prefixes are the only clue. Titles here are invented in the same styles."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from jarvis.sources.ical import course_labels, parse_ics

TZ = "America/Chicago"


def test_prefix_styles_group_into_one_course():
    titles = ["Pre-AP EN - Smith - Unit 4 Vocab Quiz", "PRE-AP EN - Smith - Summer Reading DUE",
              "Pre-AP EN - Smith - Poetry Test",
              "Adv. Geometry-Jones-Unit 5 Test", "Jones-Adv. Geometry-Unit 1 Quiz",
              "Adv. Geometry-Jones-Unit 6 Quiz"]
    got = course_labels(titles)
    assert {got[t][0] for t in titles[:3]} == {"Pre-AP EN - Smith"}
    assert {got[t][0] for t in titles[3:]} == {"Adv. Geometry - Jones"}   # either order, one course
    assert got["Pre-AP EN - Smith - Poetry Test"][1] == "Poetry Test"
    assert got["Jones-Adv. Geometry-Unit 1 Quiz"][1] == "Unit 1 Quiz"


def test_one_off_notes_are_not_courses():
    titles = ["KINESIOLOGY Test (Retake if necessary)", "Curriculum Journal", "Unit 7 Test",
              "1st Period Exam", "Nationalism: Clan Meeting", "Mid-term review"]
    assert course_labels(titles) == {}


def test_briefing_shows_last_sync_in_local_time(tmp_path):
    from datetime import timezone
    from jarvis.store import Store, iso
    from jarvis.tasks import Planner
    st = Store(tmp_path / "x.db", TZ)
    started = datetime(2026, 12, 3, 21, 17, tzinfo=timezone.utc)
    st.db.execute("INSERT INTO sync_log(started,finished,source,ok,message) VALUES(?,?,?,?,?)",
                  (iso(started), iso(started), "ical:Schoology", 1, "x"))
    st.db.commit()
    text = Planner(st).briefing(now=started)
    assert "(Last sync: today 3:17 PM, ok)" in text and "21:17" not in text


def _ics(events):
    body = "".join(f"BEGIN:VEVENT\r\nUID:calendar-event-{i}@schoology.com\r\n{dt}\r\nSUMMARY:{s}\r\n"
                   f"URL:https://x.schoology.com/event/{i}/profile\r\nEND:VEVENT\r\n"
                   for i, (s, dt) in enumerate(events))
    return f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//Schoology iCal API//EN\r\n{body}END:VCALENDAR\r\n".encode()


def test_feed_items_get_course_and_local_times():
    now = datetime.now(ZoneInfo(TZ)).replace(tzinfo=None)
    day = (now + timedelta(days=3)).strftime("%Y%m%d")
    nxt = (now + timedelta(days=4)).strftime("%Y%m%d")
    # 23:59 Central is 05:59 UTC the next day in winter / 04:59 in summer: Schoology sends UTC
    utc_due = datetime.now(ZoneInfo(TZ)).replace(hour=23, minute=59, second=0, microsecond=0) + timedelta(days=2)
    utc_str = utc_due.astimezone(ZoneInfo("UTC")).strftime("%Y%m%dT%H%M%SZ")
    raw = _ics([("Adv. Geometry-Jones-Unit 6 Test", f"DTSTART;VALUE=DATE:{day}"),
                ("Adv. Geometry-Jones-Unit 7 Quiz", f"DTSTART;VALUE=DATE:{nxt}"),
                ("Performance Review DUE (Retake if necessary)", f"DTSTART:{utc_str}")])
    items = {i["title"]: i for i in parse_ics(raw, "Schoology", TZ, is_schoology=True)}
    t = items["Unit 6 Test"]
    assert t["course_title"] == "Adv. Geometry - Jones" and t["all_day"] == 1 and t["due_local"] == day[:4] + "-" + day[4:6] + "-" + day[6:]
    due = items["Performance Review DUE (Retake if necessary)"]
    assert due["course_title"] == "Schoology"
    assert due["due_local"] == utc_due.strftime("%Y-%m-%d 23:59:00")
