"""Local SQLite store: one table of everything you might need to do or read.

kind:   assignment | event | material | announcement | task (your own)
status: open | submitted | graded | done | info
status_source: who set the status. 'user' marks (done/snoozed) survive syncs,
               except that Schoology (or Canvas) saying 'graded' always wins.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable
from zoneinfo import ZoneInfo

SCHEMA = """
CREATE TABLE IF NOT EXISTS courses (
    id TEXT PRIMARY KEY, title TEXT, section_title TEXT, url TEXT, last_synced TEXT
);
CREATE TABLE IF NOT EXISTS items (
    uid TEXT PRIMARY KEY,
    source TEXT, kind TEXT, course_id TEXT, course_title TEXT,
    title TEXT, description TEXT,
    due_local TEXT, due_utc TEXT, all_day INTEGER DEFAULT 0,
    url TEXT, status TEXT, status_source TEXT DEFAULT 'auto',
    grade TEXT, max_points TEXT, meta TEXT,
    snoozed_until TEXT, first_seen TEXT, last_seen TEXT, removed INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_items_due ON items(due_utc);
CREATE INDEX IF NOT EXISTS idx_items_kind ON items(kind);
CREATE TABLE IF NOT EXISTS reminders_sent (
    item_uid TEXT, lead_min INTEGER, sent_at TEXT, PRIMARY KEY (item_uid, lead_min)
);
CREATE TABLE IF NOT EXISTS custom_reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT, item_uid TEXT, remind_utc TEXT, note TEXT, sent INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS sync_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, started TEXT, finished TEXT, source TEXT,
    ok INTEGER, message TEXT
);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS done_log (uid TEXT, title TEXT, at TEXT);
"""

DONE_STATES = ("submitted", "graded", "done")


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None


def parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


class Store:
    def __init__(self, path: Path | str, tz: str = "America/Chicago"):
        self.path = str(path)
        self.tz = ZoneInfo(tz)
        self._lock = threading.RLock()
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.commit()

    # -- time helpers ---------------------------------------------------------
    def local_to_utc(self, local: str | None, all_day: bool) -> datetime | None:
        if not local:
            return None
        local = local.strip()
        try:
            if len(local) == 10:
                dt = datetime.strptime(local, "%Y-%m-%d").replace(hour=23, minute=59)
            else:
                dt = datetime.strptime(local[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            try:
                dt = datetime.fromisoformat(local)
            except ValueError:
                return None
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=self.tz)
        return dt.astimezone(timezone.utc)

    def to_local(self, utc: datetime | None) -> datetime | None:
        return utc.astimezone(self.tz) if utc else None

    # -- writes -----------------------------------------------------------------
    def upsert_courses(self, courses: Iterable[dict]) -> None:
        now = iso(utcnow())
        with self._lock:
            for c in courses:
                self.db.execute(
                    "INSERT INTO courses(id,title,section_title,url,last_synced) VALUES(?,?,?,?,?) "
                    "ON CONFLICT(id) DO UPDATE SET title=excluded.title, section_title=excluded.section_title,"
                    " url=excluded.url, last_synced=excluded.last_synced",
                    (c["id"], c["title"], c.get("section_title", ""), c.get("url"), now))
            self.db.commit()

    def upsert_items(self, items: Iterable[dict], source_prefix: str | None = None) -> dict:
        """Insert/update items. If source_prefix is given, items from that source not
        seen in this batch are flagged removed (e.g. deleted by the teacher)."""
        now = iso(utcnow())
        seen: set[str] = set()
        stats = {"new": 0, "updated": 0, "removed": 0}
        with self._lock:
            for it in items:
                uid = it["uid"]
                if uid in seen:
                    continue
                seen.add(uid)
                due_utc = iso(self.local_to_utc(it.get("due_local"), bool(it.get("all_day"))))
                row = self.db.execute("SELECT status, status_source FROM items WHERE uid=?", (uid,)).fetchone()
                new_status = it.get("status", "open")
                new_src = it.get("status_source", "auto")
                if row is not None:
                    # keep the user's own marks unless Schoology now reports a grade/submission
                    if row["status_source"] == "user" and new_status not in ("graded", "submitted"):
                        new_status, new_src = row["status"], "user"
                    self.db.execute(
                        "UPDATE items SET source=?, kind=?, course_id=?, course_title=?, title=?, description=?,"
                        " due_local=?, due_utc=?, all_day=?, url=?, status=?, status_source=?,"
                        " grade=COALESCE(?, grade), max_points=?, meta=?, last_seen=?, removed=0 WHERE uid=?",
                        (it.get("source"), it.get("kind"), it.get("course_id"), it.get("course_title"),
                         it.get("title"), it.get("description"), it.get("due_local"), due_utc,
                         int(it.get("all_day") or 0), it.get("url"), new_status, new_src,
                         it.get("grade"), str(it.get("max_points") or ""), json.dumps(it.get("meta") or {}),
                         now, uid))
                    stats["updated"] += 1
                else:
                    self.db.execute(
                        "INSERT INTO items(uid,source,kind,course_id,course_title,title,description,due_local,"
                        "due_utc,all_day,url,status,status_source,grade,max_points,meta,first_seen,last_seen)"
                        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (uid, it.get("source"), it.get("kind"), it.get("course_id"), it.get("course_title"),
                         it.get("title"), it.get("description"), it.get("due_local"), due_utc,
                         int(it.get("all_day") or 0), it.get("url"), new_status, new_src, it.get("grade"),
                         str(it.get("max_points") or ""), json.dumps(it.get("meta") or {}), now, now))
                    stats["new"] += 1
            if source_prefix:
                # this source exactly (or its own 'source:...' children), so syncing "ical:Calendar"
                # never retires "ical:Calendar 2"'s items
                cur = self.db.execute(
                    "SELECT uid FROM items WHERE (source=? OR source LIKE ?) AND removed=0",
                    (source_prefix, source_prefix + ":%"))
                gone = [r["uid"] for r in cur.fetchall() if r["uid"] not in seen]
                for uid in gone:
                    self.db.execute("UPDATE items SET removed=1 WHERE uid=?", (uid,))
                stats["removed"] = len(gone)
            self.db.commit()
        return stats

    def add_task(self, title: str, due_local: str | None = None, course: str | None = None,
                 notes: str = "") -> dict:
        import uuid
        uid = f"task:{uuid.uuid4().hex[:10]}"
        self.upsert_items([{
            "uid": uid, "source": "jarvis", "kind": "task", "course_id": None,
            "course_title": course or "Personal", "title": title, "description": notes,
            "due_local": due_local, "all_day": int(bool(due_local and len(due_local) == 10)),
            "url": None, "status": "open", "status_source": "user", "meta": {},
        }])
        return self.get(uid)

    def set_status(self, uid: str, status: str) -> dict | None:
        with self._lock:
            self.db.execute("UPDATE items SET status=?, status_source='user', snoozed_until=NULL WHERE uid=?",
                            (status, uid))
            if status in DONE_STATES:            # for the evening recap: what got done today
                row = self.db.execute("SELECT title FROM items WHERE uid=?", (uid,)).fetchone()
                if row is not None:
                    self.db.execute("INSERT INTO done_log(uid,title,at) VALUES(?,?,?)",
                                    (uid, row["title"], iso(utcnow())))
            self.db.commit()
        return self.get(uid)

    def snooze(self, uid: str, until_utc: datetime) -> dict | None:
        with self._lock:
            self.db.execute("UPDATE items SET snoozed_until=? WHERE uid=?", (iso(until_utc), uid))
            self.db.commit()
        return self.get(uid)

    def add_custom_reminder(self, uid: str, when_utc: datetime, note: str = "") -> None:
        with self._lock:
            self.db.execute("INSERT INTO custom_reminders(item_uid,remind_utc,note) VALUES(?,?,?)",
                            (uid, iso(when_utc), note))
            self.db.commit()

    def log_sync(self, source: str, ok: bool, message: str, started: datetime) -> None:
        with self._lock:
            self.db.execute("INSERT INTO sync_log(started,finished,source,ok,message) VALUES(?,?,?,?,?)",
                            (iso(started), iso(utcnow()), source, int(ok), message[:2000]))
            self.db.commit()

    def kv_get(self, k: str) -> str | None:
        r = self.db.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
        return r["v"] if r else None

    def kv_set(self, k: str, v: str) -> None:
        with self._lock:
            self.db.execute("INSERT INTO kv(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))
            self.db.commit()

    # -- reads --------------------------------------------------------------------
    def _row(self, r: sqlite3.Row) -> dict:
        d = dict(r)
        d["meta"] = json.loads(d.get("meta") or "{}")
        return d

    def get(self, uid: str) -> dict | None:
        r = self.db.execute("SELECT * FROM items WHERE uid=?", (uid,)).fetchone()
        return self._row(r) if r else None

    def find(self, uid_or_title: str) -> dict | None:
        it = self.get(uid_or_title)
        if it:
            return it
        r = self.db.execute(
            "SELECT * FROM items WHERE removed=0 AND title LIKE ? ORDER BY "
            "CASE WHEN status IN ('open') THEN 0 ELSE 1 END, due_utc IS NULL, due_utc LIMIT 1",
            (f"%{uid_or_title}%",)).fetchone()
        return self._row(r) if r else None

    def query(self, sql_where: str = "1=1", params: tuple = (), order: str = "due_utc IS NULL, due_utc",
              limit: int = 500) -> list[dict]:
        rows = self.db.execute(
            f"SELECT * FROM items WHERE removed=0 AND ({sql_where}) ORDER BY {order} LIMIT ?",
            params + (limit,)).fetchall()
        return [self._row(r) for r in rows]

    def courses(self) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM courses ORDER BY title").fetchall()]

    def reminder_sent(self, uid: str, lead: int) -> bool:
        return self.db.execute("SELECT 1 FROM reminders_sent WHERE item_uid=? AND lead_min=?",
                               (uid, lead)).fetchone() is not None

    def mark_reminder_sent(self, uid: str, lead: int) -> None:
        with self._lock:
            self.db.execute("INSERT OR IGNORE INTO reminders_sent(item_uid,lead_min,sent_at) VALUES(?,?,?)",
                            (uid, lead, iso(utcnow())))
            self.db.commit()

    def due_custom_reminders(self, now: datetime) -> list[dict]:
        rows = self.db.execute("SELECT * FROM custom_reminders WHERE sent=0 AND remind_utc<=?",
                               (iso(now),)).fetchall()
        return [dict(r) for r in rows]

    def mark_custom_sent(self, rid: int) -> None:
        with self._lock:
            self.db.execute("UPDATE custom_reminders SET sent=1 WHERE id=?", (rid,))
            self.db.commit()

    def last_sync(self) -> dict | None:
        r = self.db.execute("SELECT * FROM sync_log ORDER BY id DESC LIMIT 1").fetchone()
        return dict(r) if r else None
