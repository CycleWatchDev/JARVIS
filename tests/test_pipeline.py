import asyncio
import io
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from jarvis.config import Config
from jarvis.reminders import Daemon, Notifier, due_reminders
from jarvis.sources import ical
from jarvis.sources.schoology_api import SchoologyClient
from jarvis.store import Store, utcnow
from jarvis.sync import sync_all
from jarvis.tasks import Planner

from fake_schoology import FakeSchoology

TZ = "America/Chicago"


def make_pdf(text: str) -> bytes:
    from reportlab.pdfgen import canvas
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(72, 720, text)
    c.save()
    return buf.getvalue()


@pytest.fixture
def env(tmp_path):
    now_local = datetime.now(ZoneInfo(TZ)).replace(tzinfo=None, microsecond=0)
    fake = FakeSchoology(now_local, make_pdf("Mitochondria is the powerhouse of the cell"))
    cfg = Config(schoology_key="k", schoology_secret="s&ecret", schoology_domain="x.schoology.com",
                 timezone=TZ, data_dir=tmp_path, desktop_notifications=False, speak_reminders=False)
    cfg.materials_dir.mkdir(parents=True, exist_ok=True)
    client = SchoologyClient("k", "s&ecret", session=fake, min_interval=0)
    store = Store(cfg.db_path, TZ)
    return cfg, store, client, fake


def test_auth_header_format():
    c = SchoologyClient("key1", "a&b c", min_interval=0)
    h = c.auth_header()
    names = re.findall(r'(\w+)="', h)
    assert names[0] == "realm" and names[-1] == "oauth_signature"
    assert names[1:-1] == sorted(names[1:-1])
    assert 'oauth_signature_method="PLAINTEXT"' in h
    assert 'oauth_signature="a%26b%20c%26"' in h
    assert 'oauth_token=""' in h
    assert c.auth_header() != h  # fresh nonce each time


def test_full_sync(env):
    cfg, store, client, fake = env
    rep = sync_all(cfg, store, client)
    s = rep["sources"]["schoology_api"]
    assert s["ok"] and s["courses"] == 2, rep
    # pagination: 205 bio assignments across 2 pages
    assert len(store.query("course_id='11' AND kind='assignment'")) == 205
    # folder tree materials with folder path; English fell back to sections/ folder path
    notes = store.get("sgy:document:601")
    assert notes["meta"]["folder_path"] == "Unit 3 - Cells"
    assert store.get("sgy:document:700")["course_title"] == "English 10"
    # assignment inside the folder tree isn't duplicated as a material
    assert store.get("sgy:assignment:1")["kind"] == "assignment"
    assert store.get("sgy:announcement:77") is None and store.get("sgy:update:77")["kind"] == "announcement"
    # statuses: grade -> graded; dropbox revision -> submitted; lab report open & late
    assert store.get("sgy:assignment:4")["status"] == "graded"
    assert store.get("sgy:assignment:4")["grade"] == "9/10"
    assert store.get("sgy:assignment:3")["status"] == "submitted"
    assert store.get("sgy:assignment:2")["status"] == "open"
    # every request had a unique nonce (the 303 on users/me was re-signed)
    assert len(fake.nonces) == len(set(fake.nonces))
    assert store.kv_get("student_name") == "Test Student"


def test_planner_views(env):
    cfg, store, client, _ = env
    sync_all(cfg, store, client)
    p = Planner(store)
    late = [i["title"] for i in p.overdue()]
    assert late == ["Lab report: osmosis"]                       # quiz is graded, so not late
    week = [i["title"] for i in p.named_range("week")]
    assert "Cell Biology Test" in week and "Field trip" in week
    assert "Gatsby essay draft" not in week                      # already submitted
    brief = p.briefing()
    assert "OVERDUE (1)" in brief and "BIG ITEMS" in brief and "Cell Biology Test *" in brief
    ov = p.course_overview("Bio")
    assert any(m["title"] == "Mitosis overview" for m in ov["materials"])


def test_user_marks_survive_resync(env):
    cfg, store, client, _ = env
    sync_all(cfg, store, client)
    store.set_status("sgy:assignment:2", "done")
    sync_all(cfg, store, client)
    assert store.get("sgy:assignment:2")["status"] == "done"
    assert Planner(store).overdue() == []


def test_failed_course_does_not_wipe_items(env):
    cfg, store, client, fake = env
    sync_all(cfg, store, client)
    fake.data["sections/11/assignments"] = None  # 404 for biology this time
    rep = sync_all(cfg, store, client)
    assert rep["warnings"]
    assert store.get("sgy:assignment:1")["removed"] == 0


def test_reminders_fire_once_and_tightest(env):
    cfg, store, client, _ = env
    sync_all(cfg, store, client)
    store.set_status("sgy:assignment:3", "open")  # pretend not submitted; due in 2h
    now = utcnow()
    first = due_reminders(cfg, store, now)
    hits = {it["title"]: lead for it, lead in first}
    assert hits.get("Gatsby essay draft") == 180       # 24h window skipped, 3h fires
    for it, lead in first:
        store.mark_reminder_sent(it["uid"], lead)
    assert not any(it["title"] == "Gatsby essay draft" for it, _ in due_reminders(cfg, store, now))
    later = now + timedelta(hours=1, minutes=5)
    assert any(l == 60 for it, l in due_reminders(cfg, store, later) if it["title"] == "Gatsby essay draft")


def test_morning_briefing_once_per_day(env):
    cfg, store, client, _ = env
    sync_all(cfg, store, client)
    sent = []

    class N(Notifier):
        def send(self, title, body, spoken=None, speak=True):
            sent.append(title)

    cfg.briefing_time = "06:45"
    d = Daemon(cfg, store, N(cfg))
    morning = datetime.now(ZoneInfo(TZ)).replace(hour=7, minute=5, second=0, microsecond=0)
    d.tick(morning.astimezone(timezone.utc))
    d.tick((morning + timedelta(minutes=1)).astimezone(timezone.utc))
    assert sent.count("Morning briefing") == 1


def test_read_material_downloads_and_extracts(env):
    cfg, store, client, fake = env
    sync_all(cfg, store, client)
    from jarvis.materials import read_material
    res = read_material(store.get("sgy:document:601"), client, cfg.materials_dir)
    assert "powerhouse" in res["text"]
    assert res["links"][0]["url"].startswith("https://khanacademy")
    assert Path(res["files"][0]).exists()


ICS = b"""BEGIN:VCALENDAR
VERSION:2.0
PRODID:-//test//EN
BEGIN:VEVENT
UID:sgy-assignment-555@schoology.com
DTSTART;VALUE=DATE:%(d1)s
SUMMARY:Read chapter 4 (Biology: Period 2)
URL:https://x.schoology.com/assignment/555
END:VEVENT
BEGIN:VEVENT
UID:sgy-assignment-556@schoology.com
DTSTART;VALUE=DATE:%(d1)s
SUMMARY:Lab worksheet (Biology: Period 2)
URL:https://x.schoology.com/assignment/556
END:VEVENT
BEGIN:VEVENT
UID:abc@google.com
DTSTART:%(d2)sT140000Z
DTEND:%(d2)sT150000Z
RRULE:FREQ=WEEKLY;COUNT=3
SUMMARY:Piano lesson
END:VEVENT
END:VCALENDAR
"""


def test_ical_parse_and_recurrence():
    now = datetime.now(ZoneInfo(TZ)).replace(tzinfo=None)
    d1 = (now + timedelta(days=3)).strftime("%Y%m%d").encode()
    d2 = (now + timedelta(days=1)).strftime("%Y%m%d").encode()
    raw = ICS % {b"d1": d1, b"d2": d2}
    sgy = ical.parse_ics(raw, "Schoology", TZ, is_schoology=True)
    hw = [i for i in sgy if i["title"].startswith("Read chapter 4")][0]
    assert hw["kind"] == "assignment" and hw["all_day"] == 1 and hw["course_title"] == "Biology: Period 2"
    assert hw["title"] == "Read chapter 4" and hw["meta"]["original_title"] == "Read chapter 4 (Biology: Period 2)"
    other = ical.parse_ics(raw, "Family", TZ)
    piano = [i for i in other if i["title"] == "Piano lesson"]
    assert len(piano) == 3 and piano[0]["due_local"].endswith(":00:00")
    assert len({i["uid"] for i in piano}) == 3


def test_agent_tools(env, monkeypatch):
    cfg, store, client, _ = env
    sync_all(cfg, store, client)
    from jarvis.agent import build_tools
    opened = []
    tools = {t.name: t for t in build_tools(cfg, store, client, opener=opened.append)}
    run = lambda name, **a: asyncio.run(tools[name].handler(a))["content"][0]["text"]

    assert "Lab report: osmosis" in run("list_work", range="overdue", course="")
    assert "Unit 3 - Cells / Cell notes" in run("course_overview", course="Biology")
    assert "Chapters 3-4" in run("get_item", id="Cell Biology Test")
    assert "powerhouse" in run("read_material", id="sgy:document:601")
    run("open_item", id="sgy:assignment:1", target="page")
    assert opened and "schoology.com" in opened[-1]
    assert "Marked done" in run("mark_done", id="Lab report")
    assert "None." in run("course_overview", course="Biology").split("OVERDUE:")[1][:20]
    out = run("add_task", title="Buy poster board", due="2030-01-05", course="Biology", notes="")
    assert "Buy poster board" in out
    assert "Reminder set" in run("set_reminder", id="", when="in 2 hours", note="Call Sam about project")
    assert len(store.db.execute("SELECT * FROM custom_reminders").fetchall()) == 1


def test_agent_options_build(env):
    cfg, store, client, _ = env
    from jarvis.agent import build_options
    opts = build_options(cfg, store, client)
    assert "jarvis" in opts.mcp_servers
    assert opts.tools == ["WebSearch", "WebFetch", "ToolSearch"] and opts.can_use_tool is not None
