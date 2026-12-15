"""One conversation everywhere: the laptop and the phone share it.

JARVIS has one brain conversation (agent.Jarvis): voice, the app's chat bar, the Claude app and the phone
all talk to the same one. This keeps its lines in the laptop's own database, so the history follows you:
start on the laptop, carry on from the phone (or the other way round), and after a restart the last
conversation is still there.

  add()        a line: who said it ('you' or 'jarvis'), the words, and where ('laptop' or 'phone')
  lines()      the current conversation, oldest first (the app and the phone page show these)
  new()        "New conversation": the next request starts a fresh brain conversation. Old lines
               stay on the laptop until they're pruned; they're never shown again.
  heard()      what the user said lately in their own words (memory learning checks against these)

Saved chats (2.2): every conversation is kept, like chats in the Claude app. chats() lists them newest
first (searchable), open() makes an old one current again (the brain picks that conversation back up
when it can), rename() names one, delete() removes one for good (the user's own click, after "are you
sure?"). Each chat remembers its own brain conversation, so opening it carries on where it left off.

Only the user's own words are kept for 'you' lines: the notes JARVIS adds for itself (where a message
came from, attachments, "spoken reply") are cut off first.
"""
from __future__ import annotations

import re
import threading
import time
from typing import Callable

from .store import Store

KEEP = 20000            # lines kept on the laptop, all saved chats together (oldest go first)
SHOW = 40               # lines shown on the app and the phone page
MAX_LINE = 20000        # characters in one line (a long answer is kept whole)
OPEN_SHOW = 400         # lines shown when a chat is opened or the app starts (the whole chat, mostly)
RESUME_HOURS = 12       # after a restart, carry on with a conversation this recent

_listeners: list[Callable[[dict], None]] = []
_listen_lock = threading.Lock()


def subscribe(fn: Callable[[dict], None]) -> None:
    """fn(event) for every new line ({"type": "line", ...}) and every new conversation ({"type": "new"})."""
    with _listen_lock:
        if fn not in _listeners:
            _listeners.append(fn)


def unsubscribe(fn: Callable[[dict], None]) -> None:
    with _listen_lock:
        if fn in _listeners:
            _listeners.remove(fn)


def _notify(event: dict) -> None:
    with _listen_lock:
        fns = list(_listeners)
    for fn in fns:
        try:
            fn(dict(event))
        except Exception:
            pass


# Notes JARVIS adds to a message for itself: "\n(Typed on the user's phone…)", "\n(Spoken reply…)",
# " [@Spotify is an app on this computer]", " [Attached by the user…]".
_NOTE_TAIL = re.compile(r"\n\s*[\(\[].*\Z", re.S)
_BRACKET = re.compile(r"\s*\[(?:@|Attached by the user)[^\]]*\]")


def own_words(text: object) -> str:
    """The user's own words in a message, without the notes JARVIS adds to it. '' if there are none
    (a message that is only a note to JARVIS, like 'stop searching')."""
    t = str(text or "")
    if t.lstrip().startswith(("(", "[")):
        return ""
    t = _NOTE_TAIL.sub("", t)
    t = _BRACKET.sub("", t)
    return " ".join(t.split())[:MAX_LINE]


_NEW = re.compile(
    r"^(?:(?:hey|ok|okay)\s+)?(?:jarvis\W*\s*)?(?:(?:let'?s|please|can we|could we)\s+)?"
    r"(?:(?:start|begin|have|make)\s+)?(?:a\s+)?(?:new|fresh)\s+(?:conversation|chat|topic)"
    r"(?:\s+please)?$|^(?:(?:hey\s+)?jarvis\W*\s*)?(?:start over|clear (?:the|this) (?:chat|conversation))(?:\s+please)?$",
    re.I)


def wants_new(text: object) -> bool:
    """'Jarvis, new conversation' / 'start a new chat' / 'start over': done on the laptop, not by Claude."""
    t = " ".join(re.sub(r"[.!?,]+$", "", str(text or "").strip()).split())
    return bool(_NEW.match(t))


class Conversation:
    def __init__(self, store: Store):
        self.store = store
        with store._lock:
            store.db.execute("CREATE TABLE IF NOT EXISTS chat_lines (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                             " conv INTEGER, who TEXT, text TEXT, place TEXT, t REAL)")
            store.db.execute("CREATE INDEX IF NOT EXISTS idx_chat_conv ON chat_lines(conv)")
            store.db.execute("CREATE TABLE IF NOT EXISTS chats (conv INTEGER PRIMARY KEY, title TEXT DEFAULT '',"
                             " session TEXT DEFAULT '')")
            store.db.commit()

    # --- which conversation ---------------------------------------------------------------------
    def current(self) -> int:
        try:
            return int(self.store.kv_get("conversation") or 1)
        except ValueError:
            return 1

    def new(self, place: str = "laptop") -> int:
        """Starts a new conversation. The brain starts fresh before its next request (agent.Jarvis)."""
        with self.store._lock:
            r = self.store.db.execute("SELECT max(conv) FROM chat_lines").fetchone()
            n = max(self.current(), int(r[0] or 0)) + 1       # after open(), "new" still means a new number
            self.store.kv_set("conversation", str(n))
            self.store.kv_set("conversation_session", "")
        _notify({"type": "new", "conv": n, "place": place})
        return n

    def session(self) -> str | None:
        """The brain conversation to carry on with after a restart, if the last line is recent."""
        sid = self.store.kv_get("conversation_session") or ""
        if not sid:
            return None
        last = self.last_time()
        if not last or time.time() - last > RESUME_HOURS * 3600:
            return None
        return sid

    def set_session(self, sid: str | None) -> None:
        if sid and sid != self.store.kv_get("conversation_session"):
            self.store.kv_set("conversation_session", str(sid))
        if sid:
            with self.store._lock:
                self.store.db.execute("INSERT INTO chats(conv, session) VALUES(?, ?) "
                                      "ON CONFLICT(conv) DO UPDATE SET session=excluded.session",
                                      (self.current(), str(sid)))
                self.store.db.commit()

    def session_of(self, conv: int) -> str | None:
        """The brain conversation a saved chat was having (opening it carries on with that one)."""
        with self.store._lock:
            r = self.store.db.execute("SELECT session FROM chats WHERE conv=?", (int(conv),)).fetchone()
        return (r[0] or None) if r else None

    # --- saved chats ------------------------------------------------------------------------------
    TITLE_LEN = 60

    @classmethod
    def _title_from(cls, text: str) -> str:
        t = " ".join(str(text or "").split())
        if len(t) <= cls.TITLE_LEN:
            return t
        cut = t[:cls.TITLE_LEN].rsplit(" ", 1)[0] or t[:cls.TITLE_LEN]
        return cut.rstrip(",.;:") + "…"

    def chats(self, query: str = "", limit: int = 60) -> list[dict]:
        """Saved chats, newest first: {conv, title, t (last line), first (start), lines, current, place}.
        A query matches the title or anything said in the chat (case doesn't matter)."""
        q = " ".join(str(query or "").split())[:80].lower()
        cur = self.current()
        with self.store._lock:
            rows = self.store.db.execute(
                "SELECT l.conv, min(l.t), max(l.t), count(*), coalesce(c.title, ''),"
                " (SELECT text FROM chat_lines f WHERE f.conv=l.conv AND f.who='you' ORDER BY f.id LIMIT 1),"
                " (SELECT text FROM chat_lines f WHERE f.conv=l.conv ORDER BY f.id LIMIT 1),"
                " (SELECT place FROM chat_lines f WHERE f.conv=l.conv ORDER BY f.id DESC LIMIT 1)"
                " FROM chat_lines l LEFT JOIN chats c ON c.conv=l.conv"
                " GROUP BY l.conv ORDER BY max(l.t) DESC").fetchall()
            hits = None
            if q:
                like = "%" + q.replace("\\", "").replace("%", "").replace("_", "") + "%"
                hits = {r[0] for r in self.store.db.execute(
                    "SELECT DISTINCT conv FROM chat_lines WHERE lower(text) LIKE ?", (like,)).fetchall()}
        out = []
        for conv, first, last, n, title, first_you, first_any, place in rows:
            title = title or self._title_from(first_you or first_any or "") or "New chat"
            if q and conv not in hits and q not in title.lower():
                continue
            out.append({"conv": conv, "title": title, "t": last, "first": first, "lines": n,
                        "current": conv == cur, "place": place or "laptop"})
            if len(out) >= limit:
                break
        return out

    def exists(self, conv: int) -> bool:
        with self.store._lock:
            return bool(self.store.db.execute("SELECT 1 FROM chat_lines WHERE conv=? LIMIT 1",
                                              (int(conv),)).fetchone())

    def open(self, conv: int, place: str = "laptop") -> bool:
        """Makes a saved chat the current one, here and on the phone. False if there's no such chat."""
        conv = int(conv)
        if not self.exists(conv):
            return False
        if conv == self.current():
            return True
        with self.store._lock:
            self.store.kv_set("conversation", str(conv))
            self.store.kv_set("conversation_session", self.session_of(conv) or "")
        _notify({"type": "open", "conv": conv, "place": place})
        return True

    def rename(self, conv: int, title: object) -> str:
        """Names a saved chat. An empty name goes back to its first words. Returns the name shown."""
        name = " ".join(str(title or "").split())[:80]
        with self.store._lock:
            self.store.db.execute("INSERT INTO chats(conv, title) VALUES(?, ?) "
                                  "ON CONFLICT(conv) DO UPDATE SET title=excluded.title", (int(conv), name))
            self.store.db.commit()
        _notify({"type": "chats"})
        hit = [c for c in self.chats(limit=10_000) if c["conv"] == int(conv)]
        return hit[0]["title"] if hit else name

    def delete(self, conv: int, place: str = "laptop") -> bool:
        """Removes a saved chat for good. Deleting the current one starts a new conversation."""
        conv = int(conv)
        if not self.exists(conv):
            return False
        with self.store._lock:
            self.store.db.execute("DELETE FROM chat_lines WHERE conv=?", (conv,))
            self.store.db.execute("DELETE FROM chats WHERE conv=?", (conv,))
            self.store.db.commit()
        if conv == self.current():
            self.new(place)
        else:
            _notify({"type": "chats"})
        return True

    # --- lines ------------------------------------------------------------------------------------
    def add(self, who: str, text: object, place: str = "laptop") -> dict | None:
        who = "you" if who == "you" else "jarvis"
        place = "phone" if place == "phone" else "laptop"
        words = own_words(text) if who == "you" else " ".join(str(text or "").split())[:MAX_LINE]
        if not words:
            return None
        with self.store._lock:
            conv = self.current()
            now = time.time()
            cur = self.store.db.execute("INSERT INTO chat_lines(conv, who, text, place, t) VALUES(?,?,?,?,?)",
                                        (conv, who, words, place, now))
            self.store.db.execute("DELETE FROM chat_lines WHERE id NOT IN "
                                  "(SELECT id FROM chat_lines ORDER BY id DESC LIMIT ?)", (KEEP,))
            self.store.db.commit()
        line = {"id": cur.lastrowid, "conv": conv, "who": who, "text": words, "place": place, "t": now}
        _notify({"type": "line", **line})
        return line

    def remove(self, line_id: int) -> None:
        with self.store._lock:
            self.store.db.execute("DELETE FROM chat_lines WHERE id=?", (int(line_id),))
            self.store.db.commit()

    def lines(self, limit: int = SHOW, conv: int | None = None) -> list[dict]:
        with self.store._lock:
            rows = self.store.db.execute(
                "SELECT id, conv, who, text, place, t FROM chat_lines WHERE conv=? ORDER BY id DESC LIMIT ?",
                (self.current() if conv is None else int(conv), int(limit))).fetchall()
        return [{"id": r[0], "conv": r[1], "who": r[2], "text": r[3], "place": r[4], "t": r[5]}
                for r in reversed(rows)]

    def heard(self, limit: int = 6) -> list[str]:
        """The user's last few lines in this conversation, newest first."""
        with self.store._lock:
            rows = self.store.db.execute(
                "SELECT text FROM chat_lines WHERE conv=? AND who='you' ORDER BY id DESC LIMIT ?",
                (self.current(), int(limit))).fetchall()
        return [r[0] for r in rows]

    def last_time(self) -> float:
        with self.store._lock:
            r = self.store.db.execute("SELECT max(t) FROM chat_lines WHERE conv=?", (self.current(),)).fetchone()
        return float(r[0] or 0)
