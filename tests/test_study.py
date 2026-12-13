"""Stage 1.9: the study copilot (flashcards, quiz me, the week plan and the test countdown)."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from jarvis import study
from jarvis.store import Store, iso

TZ = ZoneInfo("America/Chicago")
DAY = datetime(2026, 12, 14, tzinfo=TZ).date()          # a Monday


def at(hh, mm=0, day=DAY):
    return datetime(day.year, day.month, day.day, hh, mm, tzinfo=TZ).astimezone(timezone.utc)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "jarvis.db", "America/Chicago")


def item(store, uid, title, due_utc, kind="assignment", course="Biology", status="open"):
    store.upsert_items([{"uid": uid, "source": "ical:Schoology", "kind": kind, "course_title": course,
                         "title": title, "due_local": due_utc.astimezone(TZ).strftime("%Y-%m-%d %H:%M:%S"),
                         "all_day": 0, "status": status}])


CARDS = [{"front": "Mitochondria", "back": "Makes the cell's energy (ATP)"},
         {"front": "Ribosome", "back": "Builds proteins"},
         {"front": "Nucleus", "back": "Holds the DNA"}]


# --- decks -----------------------------------------------------------------------------------------
def test_cards_go_into_a_deck_without_repeats(store):
    s = study.Study(store)
    r = s.add_cards("Biology chapter 4", CARDS, "Biology", now=at(9))
    assert r["ok"] and r["added"] == 3 and r["skipped"] == 0
    r = s.add_cards("biology CHAPTER 4", CARDS[:1] + [{"front": "Golgi", "back": "Packs proteins"}], now=at(9))
    assert r["added"] == 1 and r["skipped"] == 1
    d = s.decks(at(9))
    assert d == [{"id": r["deck_id"], "name": "Biology chapter 4", "course": "Biology", "cards": 4, "due": 4, "known": 0}]


def test_bad_cards_are_refused(store):
    s = study.Study(store)
    assert not s.add_cards("", CARDS)["ok"]
    assert not s.add_cards("X", [{"front": "only a front"}, "nonsense"])["ok"]
    assert not s.add_cards("X", "not a list")["ok"]
    assert not s.add_cards("X", [{"front": f"q{i}", "back": "a"} for i in range(201)])["ok"]
    r = s.add_cards("X", [{"front": "  lots   of\nspace ", "back": "b" * 900}])
    card = s.next_card("X")
    assert card["front"] == "lots of space" and len(card["back"]) == study.MAX_BACK


def test_a_deck_is_found_by_part_of_its_name_and_deleted(store):
    s = study.Study(store)
    s.add_cards("Biology chapter 4", CARDS)
    assert s.next_card("chapter 4")["deck"] == "Biology chapter 4"
    assert not s.next_card("history")["ok"]
    assert s.delete_deck("chapter 4")["ok"]
    assert s.decks() == [] and store.db.execute("SELECT COUNT(*) FROM cards").fetchone()[0] == 0
    assert not s.delete_deck("chapter 4")["ok"]


# --- spaced repetition -----------------------------------------------------------------------------
def test_right_answers_come_back_later_and_misses_soon(store):
    s = study.Study(store)
    s.add_cards("Cells", CARDS[:2], now=at(9))
    first = s.next_card("Cells", at(9))
    assert first["front"] == "Mitochondria" and first["left"] == 2
    g = s.grade(first["id"], "good", at(9))
    assert g["box"] == 1 and g["due"] == iso(at(9) + timedelta(days=1))
    second = s.next_card("Cells", at(9))
    assert second["front"] == "Ribosome"
    s.grade(second["id"], "again", at(9))
    assert s.next_card("Cells", at(9, 5))["done"]                 # missed: back in ten minutes
    assert s.next_card("Cells", at(9, 11))["front"] == "Ribosome"
    assert s.grade(first["id"], "easy", at(9))["box"] == 3        # easy jumps two boxes
    assert not s.grade(first["id"], "maybe")["ok"]
    assert not s.grade("x", "good")["ok"] and not s.grade(999, "good")["ok"]


def test_boxes_stop_at_the_top(store):
    s = study.Study(store)
    s.add_cards("Cells", CARDS[:1], now=at(9))
    cid = s.next_card("Cells", at(9))["id"]
    for _ in range(10):
        g = s.grade(cid, "easy", at(9))
    assert g["box"] == len(study.BOX_DAYS) - 1


# --- quiz me ---------------------------------------------------------------------------------------
def test_quiz_hides_the_answer_and_keeps_score(store):
    s = study.Study(store)
    s.add_cards("Cells", CARDS, now=at(9))
    s.quiz_reset()
    q = s.quiz_next("Cells", at(9))
    assert "back" not in q and q["front"] == "Mitochondria"
    r = s.quiz_answer(q["id"], True, at(9))
    assert r["answer"].startswith("Makes the cell's energy") and r["score"] == "1 of 1"
    q = s.quiz_next("Cells", at(9))
    assert s.quiz_answer(q["id"], False, at(9))["score"] == "1 of 2"
    s.quiz_reset()
    q = s.quiz_next("Cells", at(9))
    assert s.quiz_answer(q["id"], True, at(9))["score"] == "1 of 1"
    assert not s.quiz_answer(999, True)["ok"]


# --- the week plan and the test countdown ----------------------------------------------------------
def test_a_test_gets_reviews_starting_a_week_out(store):
    item(store, "t1", "Unit 3 Test", at(9, 0, DAY + timedelta(days=7)), kind="event")
    study.Study(store).add_cards("Biology unit 3", CARDS, "Biology")
    plan = study.week_plan(store, at(8))
    days = {d["label"]: d for d in plan}
    assert plan[0]["label"] == "Today" and plan[1]["label"] == "Tomorrow" and len(plan) == 7
    assert days["Today"]["blocks"][0]["title"] == "Review for Unit 3 Test (Biology)"
    assert days["Today"]["blocks"][0]["minutes"] == 15
    assert "flashcards: Biology unit 3" in days["Today"]["blocks"][0]["why"]
    reviews = [d["label"] for d in plan if d["blocks"]]
    assert reviews == ["Today", "Wednesday", "Friday", "Saturday", "Sunday"]
    assert days["Sunday"]["blocks"][0]["why"].startswith("Unit 3 Test is tomorrow")
    c = study.countdown(store, at(8))
    assert c[0]["days_left"] == 7 and c[0]["deck"] == "Biology unit 3" and len(c[0]["plan"]) == 5


def test_the_plan_moves_when_work_is_done_or_late(store):
    item(store, "a1", "Lab report", at(23, 59, DAY + timedelta(days=2)))
    item(store, "a2", "Worksheet", at(10, 0, DAY - timedelta(days=1)), course="Math")
    plan = study.week_plan(store, at(8))
    assert [b["title"] for b in plan[0]["blocks"]] == ["Catch up: Worksheet (Math)"]
    assert plan[1]["blocks"][0]["title"] == "Finish Lab report (Biology)"
    store.set_status("a2", "done")
    store.set_status("a1", "done")
    assert all(not d["blocks"] for d in study.week_plan(store, at(8)))


def test_today_line_for_the_morning_brief(store):
    assert study.today_line(store, at(8)) == ""
    item(store, "q1", "Vocab quiz", at(9, 0, DAY + timedelta(days=1)), course="Spanish")
    assert study.today_line(store, at(8)) == "Study plan for today: Review for Vocab quiz (Spanish) (30 min)."


def test_the_morning_brief_has_the_study_line(store):
    from jarvis.brief import morning_brief
    from jarvis.tasks import Planner
    item(store, "q1", "Vocab quiz", at(9, 0, DAY + timedelta(days=1)), course="Spanish")
    _, text = morning_brief(Planner(store), None, at(7))
    assert "Study plan for today: Review for Vocab quiz (Spanish) (30 min)." in text


def test_only_tests_get_countdowns(store):
    item(store, "a1", "Essay draft", at(9, 0, DAY + timedelta(days=3)))
    item(store, "t1", "Chapter 5 quiz", at(9, 0, DAY + timedelta(days=3)), course="History")
    item(store, "t2", "Final exam", at(9, 0, DAY + timedelta(days=30)))
    assert [t["title"] for t in study.countdown(store, at(8))] == ["Chapter 5 quiz"]
    assert study.is_test({"title": "Midterm review"}) and not study.is_test({"title": "Contest entry"})


# --- the agent tools and safety --------------------------------------------------------------------
def test_policy_for_the_study_tools():
    from jarvis.policy import ALLOW, CONFIRM, decide, is_navigation, is_read
    for name in ("make_flashcards", "list_decks", "quiz_next", "quiz_answer", "study_plan"):
        assert decide("mcp__jarvis__" + name, {}).action == ALLOW, name
    assert decide("mcp__jarvis__delete_deck", {"deck": "x"}).action == CONFIRM
    assert is_read("mcp__jarvis__study_plan", {}) and is_read("mcp__jarvis__quiz_next", {})
    assert is_navigation("mcp__jarvis__make_flashcards", {})          # still works after reading a PDF


def test_the_tools_are_registered_and_persona_says_hints_not_answers():
    src = (Path(__file__).resolve().parents[1] / "jarvis" / "agent.py").read_text(encoding="utf-8")
    for name in ("make_flashcards", "list_decks", "quiz_next", "quiz_answer", "study_plan", "delete_deck"):
        assert f'@tool("{name}"' in src
    persona = (Path(__file__).resolve().parents[1] / "persona.md").read_text(encoding="utf-8")
    assert "hints, not answers" in persona and "only when" in persona


# --- the phone page --------------------------------------------------------------------------------
def test_phone_study_routes(store, monkeypatch):
    from jarvis import nudges
    from jarvis.companion import Companion
    from jarvis.tasks import Planner
    monkeypatch.setattr(nudges, "current", None)          # another test's daemon may have installed one
    item(store, "q1", "Vocab quiz", at(9) + timedelta(days=2), course="Spanish")
    c = Companion.__new__(Companion)
    c.planner, c.hud = Planner(store), None
    c._laptop_note = lambda text: None
    assert c.study({})["decks"] == []
    study.Study(store).add_cards("Spanish vocab", CARDS)
    deck = c.study({"action": "decks"})["decks"][0]
    card = c.study({"action": "next", "deck": deck["id"]})
    assert card["ok"] and card["front"] == "Mitochondria"
    assert c.study({"action": "grade", "id": card["id"], "result": "good"})["ok"]
    assert c.study({"action": "plan"})["ok"]
    assert not c.study({"action": "explode"})["ok"]
    assert c.study({"action": "delete", "deck": deck["id"]})["ok"]
    blocks, tests = c._study_now()
    assert tests and tests[0]["title"] == "Vocab quiz"


def test_phone_and_laptop_pages_have_the_study_parts():
    root = Path(__file__).resolve().parents[1] / "jarvis" / "app" / "web"
    html = (root / "companion.html").read_text(encoding="utf-8")
    js = (root / "companion.js").read_text(encoding="utf-8")
    for part in ('id="studyCard"', 'id="tStudy"', 'id="tTests"', 'id="rvShow"', 'id="rvGrade"'):
        assert part in html
    assert "/api/study" in js and "Homework help" in js and "can't be undone" in js
    laptop = (root / "index.html").read_text(encoding="utf-8")
    assert 'id="studyCard"' in laptop
    assert "delete_deck" in (root / "app.js").read_text(encoding="utf-8")
