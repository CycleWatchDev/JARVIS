"""Study copilot (stage 1.9): flashcards with spaced repetition, quizzes, and a week of study blocks.

Flashcards
  Decks of short question/answer cards, kept in JARVIS's own database. JARVIS makes them from notes, a
  photo, a PDF or a Schoology material (make_flashcards), and you review them on the phone or laptop.
  Spaced repetition is a simple Leitner system: a card you get right moves up a box and comes back
  later (1, 2, 4, 8, 16, 32 days); one you miss goes back to box 0 and comes back in ten minutes.

Quiz me
  "Jarvis, quiz me on chapter 4": JARVIS asks the due cards out loud (quiz_next), judges your answer
  and records it (quiz_answer), and keeps score for the session.

The week planner
  Made fresh from the school calendar every time it's asked for, so when something slips or gets done
  the plan moves with it: for each test or quiz, review blocks starting a week out (the test countdown), a block the day
  before each assignment is due, and a catch-up block today for late work. Today's blocks show on the
  phone's Today card and in the morning brief.

Nothing here sends, deletes or changes anything outside JARVIS: deleting a deck is the user's own
click (with a confirm), and by voice it asks first."""
from __future__ import annotations

import re
import threading
from datetime import datetime, timedelta, timezone

from .store import DONE_STATES, Store, iso, parse_iso, utcnow

BOX_DAYS = (0, 1, 2, 4, 8, 16, 32)          # box -> days until the card comes back
AGAIN = timedelta(minutes=10)
MAX_CARDS = 200                              # added at once
MAX_FRONT, MAX_BACK, MAX_NAME = 300, 600, 60
TEST_WORDS = re.compile(r"\b(test|quiz|exam|midterm|final|assessment)s?\b", re.I)
REVIEW_DAYS = ((7, 15), (5, 15), (3, 20), (2, 25), (1, 30))    # (days before the test, minutes): a week out

SCHEMA = """
CREATE TABLE IF NOT EXISTS decks (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE COLLATE NOCASE, course TEXT, created TEXT
);
CREATE TABLE IF NOT EXISTS cards (
    id INTEGER PRIMARY KEY AUTOINCREMENT, deck_id INTEGER, front TEXT, back TEXT, box INTEGER DEFAULT 0,
    due TEXT, seen INTEGER DEFAULT 0, right INTEGER DEFAULT 0, created TEXT
);
CREATE INDEX IF NOT EXISTS idx_cards_deck ON cards(deck_id, due);
"""

_lock = threading.Lock()


def _clean(text, most: int) -> str:
    return " ".join(str(text or "").split())[:most]


class Study:
    def __init__(self, store: Store):
        self.store = store
        with store._lock:
            store.db.executescript(SCHEMA)
            store.db.commit()

    # --- decks ---------------------------------------------------------------------------------------
    def _deck(self, name_or_id) -> dict | None:
        db = self.store.db
        if isinstance(name_or_id, int) or str(name_or_id).isdigit():
            r = db.execute("SELECT * FROM decks WHERE id=?", (int(name_or_id),)).fetchone()
            if r:
                return dict(r)
        name = _clean(name_or_id, MAX_NAME)
        if not name:
            return None
        r = db.execute("SELECT * FROM decks WHERE name=?", (name,)).fetchone()
        if r is None:                                 # "chapter 4" finds "Biology chapter 4"
            r = db.execute("SELECT * FROM decks WHERE name LIKE ? ORDER BY id DESC",
                           (f"%{name}%",)).fetchone()
        return dict(r) if r else None

    def add_cards(self, deck: str, cards, course: str = "", now: datetime | None = None) -> dict:
        now = now or utcnow()
        name = _clean(deck, MAX_NAME)
        if not name:
            return {"ok": False, "error": "The deck needs a name."}
        clean = []
        for c in cards if isinstance(cards, list) else []:
            if not isinstance(c, dict):
                continue
            front, back = _clean(c.get("front"), MAX_FRONT), _clean(c.get("back"), MAX_BACK)
            if front and back:
                clean.append((front, back))
        if not clean:
            return {"ok": False, "error": "No cards: each needs a front and a back."}
        if len(clean) > MAX_CARDS:
            return {"ok": False, "error": f"That's more than {MAX_CARDS} cards at once. Split it into decks."}
        with _lock, self.store._lock:
            db = self.store.db
            r = db.execute("SELECT id FROM decks WHERE name=?", (name,)).fetchone()
            if r is None:
                deck_id = db.execute("INSERT INTO decks(name,course,created) VALUES(?,?,?)",
                                     (name, _clean(course, MAX_NAME), iso(now))).lastrowid
            else:
                deck_id = r["id"]
            have = {(x["front"].lower()) for x in db.execute("SELECT front FROM cards WHERE deck_id=?", (deck_id,))}
            added = 0
            for front, back in clean:
                if front.lower() in have:
                    continue
                have.add(front.lower())
                db.execute("INSERT INTO cards(deck_id,front,back,box,due,created) VALUES(?,?,?,0,?,?)",
                           (deck_id, front, back, iso(now), iso(now)))
                added += 1
            db.commit()
        return {"ok": True, "deck": name, "deck_id": deck_id, "added": added, "skipped": len(clean) - added}

    def decks(self, now: datetime | None = None) -> list[dict]:
        now = now or utcnow()
        rows = self.store.db.execute(
            "SELECT d.id, d.name, d.course, COUNT(c.id) AS cards, "
            "SUM(CASE WHEN c.due <= ? THEN 1 ELSE 0 END) AS due, "
            "SUM(CASE WHEN c.box >= 3 THEN 1 ELSE 0 END) AS known "
            "FROM decks d LEFT JOIN cards c ON c.deck_id = d.id GROUP BY d.id ORDER BY d.id DESC", (iso(now),))
        return [{"id": r["id"], "name": r["name"], "course": r["course"] or "", "cards": r["cards"] or 0,
                 "due": r["due"] or 0, "known": r["known"] or 0} for r in rows]

    def delete_deck(self, name_or_id) -> dict:
        d = self._deck(name_or_id)
        if d is None:
            return {"ok": False, "error": "No deck by that name."}
        with self.store._lock:
            self.store.db.execute("DELETE FROM cards WHERE deck_id=?", (d["id"],))
            self.store.db.execute("DELETE FROM decks WHERE id=?", (d["id"],))
            self.store.db.commit()
        return {"ok": True, "note": f"Deleted the deck {d['name']}."}

    # --- reviewing -----------------------------------------------------------------------------------
    def next_card(self, deck, now: datetime | None = None) -> dict:
        """The next card that's due in this deck, or {'done': True} when none are."""
        now = now or utcnow()
        d = self._deck(deck)
        if d is None:
            return {"ok": False, "error": "No deck by that name."}
        db = self.store.db
        left = db.execute("SELECT COUNT(*) FROM cards WHERE deck_id=? AND due <= ?", (d["id"], iso(now))).fetchone()[0]
        r = db.execute("SELECT * FROM cards WHERE deck_id=? AND due <= ? ORDER BY due, id LIMIT 1",
                       (d["id"], iso(now))).fetchone()
        if r is None:
            nxt = db.execute("SELECT MIN(due) FROM cards WHERE deck_id=?", (d["id"],)).fetchone()[0]
            return {"ok": True, "done": True, "deck": d["name"], "deck_id": d["id"], "next_due": nxt}
        return {"ok": True, "done": False, "deck": d["name"], "deck_id": d["id"], "id": r["id"],
                "front": r["front"], "back": r["back"], "box": r["box"], "left": left}

    def grade(self, card_id, result: str, now: datetime | None = None) -> dict:
        """result: again | good | easy."""
        now = now or utcnow()
        try:
            cid = int(card_id)
        except (TypeError, ValueError):
            return {"ok": False, "error": "Unknown card."}
        r = self.store.db.execute("SELECT * FROM cards WHERE id=?", (cid,)).fetchone()
        if r is None:
            return {"ok": False, "error": "That card is gone."}
        if result == "again":
            box, due, right = 0, now + AGAIN, 0
        elif result in ("good", "easy"):
            box = min(len(BOX_DAYS) - 1, r["box"] + (2 if result == "easy" else 1))
            due, right = now + timedelta(days=BOX_DAYS[box]), 1
        else:
            return {"ok": False, "error": "Unknown answer."}
        with self.store._lock:
            self.store.db.execute("UPDATE cards SET box=?, due=?, seen=seen+1, right=right+? WHERE id=?",
                                  (box, iso(due), right, cid))
            self.store.db.commit()
        return {"ok": True, "box": box, "due": iso(due)}

    # --- quiz me (by voice or text) ------------------------------------------------------------------
    def quiz_next(self, deck, now: datetime | None = None) -> dict:
        c = self.next_card(deck, now)
        if not c.get("ok") or c.get("done"):
            return c
        return {k: c[k] for k in ("ok", "done", "deck", "id", "front", "left")}     # no answer: JARVIS asks

    def quiz_answer(self, card_id, correct: bool, now: datetime | None = None) -> dict:
        r = self.store.db.execute("SELECT back FROM cards WHERE id=?", (_int(card_id),)).fetchone()
        if r is None:
            return {"ok": False, "error": "That card is gone."}
        g = self.grade(card_id, "good" if correct else "again", now)
        if not g.get("ok"):
            return g
        right = int(self.store.kv_get("quiz_right") or 0) + (1 if correct else 0)
        asked = int(self.store.kv_get("quiz_asked") or 0) + 1
        self.store.kv_set("quiz_right", str(right))
        self.store.kv_set("quiz_asked", str(asked))
        return {"ok": True, "answer": r["back"], "score": f"{right} of {asked}"}

    def quiz_reset(self) -> None:
        self.store.kv_set("quiz_right", "0")
        self.store.kv_set("quiz_asked", "0")


def _int(v) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return -1


# --- the week planner -----------------------------------------------------------------------------
def is_test(it: dict) -> bool:
    return bool(TEST_WORDS.search(str(it.get("title") or "")))


def week_plan(store: Store, now: datetime | None = None, days: int = 7) -> list[dict]:
    """[{date, label, blocks: [{title, minutes, why, kind}]}] for today and the next days, with study
    blocks laid around tests, quizzes and due dates. Made fresh each time from what's still open."""
    now = now or utcnow()
    today = store.to_local(now).date()
    horizon = today + timedelta(days=days + 3)              # tests just past the week still get reviews
    rows = [dict(r) for r in store.db.execute(
        "SELECT * FROM items WHERE removed=0 AND kind IN ('assignment','event','task') AND due_utc IS NOT NULL "
        f"AND (status IS NULL OR status NOT IN ({','.join('?' * len(DONE_STATES))},'info')) "
        "AND due_utc >= ? ORDER BY due_utc",
        (*DONE_STATES, iso(now - timedelta(days=14)))).fetchall()]
    plan = {today + timedelta(days=i): [] for i in range(days)}
    study = Study(store)
    decks = study.decks(now)

    def put(day, block):
        if day in plan:
            plan[day].append(block)

    for it in rows:
        due_local = store.to_local(parse_iso(it["due_utc"]))
        day = due_local.date()
        name = it["title"] + (f" ({it['course_title']})" if it.get("course_title") else "")
        if day > horizon:
            continue
        if day < today:
            if it["kind"] in ("assignment", "task"):
                put(today, {"title": f"Catch up: {name}", "minutes": 20, "why": "late", "kind": "late"})
            continue
        if is_test(it):
            deck = _deck_for(it, decks)
            for before, mins in REVIEW_DAYS:
                d = day - timedelta(days=before)
                if d >= today:
                    when = "tomorrow" if before == 1 else due_local.strftime("%A")
                    why = f"{it['title']} is {when}" + (f" · flashcards: {deck}" if deck else "")
                    put(d, {"title": f"Review for {name}", "minutes": mins, "why": why, "kind": "test"})
            continue
        if it["kind"] in ("assignment", "task") and day > today:
            put(day - timedelta(days=1), {"title": f"Finish {name}", "minutes": 30,
                                          "why": f"due {due_local.strftime('%A')}", "kind": "work"})
    out = []
    for d, blocks in plan.items():
        label = "Today" if d == today else "Tomorrow" if d == today + timedelta(days=1) else d.strftime("%A")
        out.append({"date": d.isoformat(), "label": label, "blocks": blocks,
                    "minutes": sum(b["minutes"] for b in blocks)})
    return out


def _deck_for(it: dict, decks: list[dict]) -> str:
    words = {w for w in re.findall(r"[a-z0-9]+", (str(it.get("title") or "") + " " +
                                                  str(it.get("course_title") or "")).lower()) if len(w) > 3}
    words -= {"test", "quiz", "exam", "unit", "final", "midterm", "assessment"}
    for d in decks:
        name = d["name"].lower()
        if (d.get("course") and d["course"].lower() in str(it.get("course_title") or "").lower()) or \
                any(w in name for w in words):
            return d["name"]
    return ""


def today_line(store: Store, now: datetime | None = None) -> str:
    """One line for the morning brief and the Today card: today's study blocks, or ''."""
    plan = week_plan(store, now, days=1)
    blocks = plan[0]["blocks"] if plan else []
    if not blocks:
        return ""
    names = "; ".join(f"{b['title']} ({b['minutes']} min)" for b in blocks[:3])
    more = f"; and {len(blocks) - 3} more" if len(blocks) > 3 else ""
    return f"Study plan for today: {names}{more}."


def countdown(store: Store, now: datetime | None = None, days: int = 14) -> list[dict]:
    """Each test or quiz in the next two weeks: days left and its review plan, day by day."""
    now = now or utcnow()
    today = store.to_local(now).date()
    decks = Study(store).decks(now)
    out = []
    for it in upcoming_tests(store, now, days):
        due = store.to_local(parse_iso(it["due_utc"]))
        left = (due.date() - today).days
        plan = []
        for before, mins in REVIEW_DAYS:
            d = due.date() - timedelta(days=before)
            if d >= today:
                plan.append({"date": d.isoformat(), "label": "Today" if d == today else d.strftime("%A"),
                             "minutes": mins})
        out.append({"uid": it["uid"], "title": it["title"], "course": it.get("course_title") or "",
                    "when": due.strftime("%A %b %d"), "days_left": left, "plan": plan,
                    "deck": _deck_for(it, decks)})
    return out


def upcoming_tests(store: Store, now: datetime | None = None, days: int = 7) -> list[dict]:
    now = now or utcnow()
    rows = store.db.execute(
        "SELECT * FROM items WHERE removed=0 AND due_utc > ? AND due_utc <= ? AND kind IN ('assignment','event') "
        f"AND (status IS NULL OR status NOT IN ({','.join('?' * len(DONE_STATES))})) ORDER BY due_utc",
        (iso(now), iso(now + timedelta(days=days)), *DONE_STATES)).fetchall()
    return [dict(r) for r in rows if is_test(dict(r))]
