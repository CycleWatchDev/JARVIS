"""The safety log: every time JARVIS refused something or asked before doing it, and why, plus (since
1.12) what it did on its own and every emergency stop, for the Safety dashboard's "today", and (since
1.13) each routine run, its start and end, with every step logged under "Routine: <name>".

Shown on the app's Safety page, so the rules in policy.py are something you can see working:
"read an email -> it asked to text someone -> refused". Kept on the laptop (the same database as
everything else). Nothing secret goes in: web addresses are cut to their site name and known secret
values are hidden (privacy.redact), and texts are logged as "text Mom", never their wording.
"""
from __future__ import annotations

import re

from datetime import datetime, timedelta, timezone

from .store import Store, utcnow

MAX_ROWS = 5000
KINDS = ("refused", "approved", "declined", "allowed", "stopped", "routine")   # routine: a run began or ended (1.13)
ALLOWED_DAYS = 7          # what it did on its own is kept a week; questions and refusals until MAX_ROWS
# plumbing that isn't worth a line on the dashboard (still counted in "Actions checked")
QUIET_TOOLS = {"ToolSearch", "Wait", "WaitFor", "Move", "Scroll", "now", "connections", "system_status",
               "ControlStatus", "DisplayInventory"}


_LONG_NUMBER = re.compile(r"(?:\d[ -]?){8,}\d")       # card, account and code numbers


def _clip(text: object, n: int) -> str:
    from .privacy import redact
    s = _LONG_NUMBER.sub("[number hidden]", redact(text or ""))
    return " ".join(s.split())[:n]


class SafetyLog:
    def __init__(self, store: Store):
        self.store = store
        self.request = ""        # what the user asked, set at the start of each request
        with store._lock:
            store.db.execute(
                "CREATE TABLE IF NOT EXISTS safety_log (id INTEGER PRIMARY KEY AUTOINCREMENT, t TEXT,"
                " kind TEXT, what TEXT, why TEXT, tainted TEXT, request TEXT)")
            store.db.commit()

    def record(self, kind: str, what: str, why: str = "", tainted: str = "", request: str | None = None) -> None:
        if kind not in KINDS:
            return
        row = (utcnow().isoformat(), kind, _clip(what, 200), _clip(why, 300), _clip(tainted, 120),
               _clip(self.request if request is None else request, 200))
        try:
            with self.store._lock:
                self.store.db.execute("INSERT INTO safety_log(t, kind, what, why, tainted, request) "
                                      "VALUES(?, ?, ?, ?, ?, ?)", row)
                self.store.db.execute("DELETE FROM safety_log WHERE id NOT IN "
                                      "(SELECT id FROM safety_log ORDER BY id DESC LIMIT ?)", (MAX_ROWS,))
                if kind == "allowed":
                    self.store.db.execute("DELETE FROM safety_log WHERE kind = 'allowed' AND t < ?",
                                          ((utcnow() - timedelta(days=ALLOWED_DAYS)).isoformat(),))
                self.store.db.commit()
        except Exception:
            pass                                   # the log must never break a request

    def did(self, tool: str, args: dict | None = None) -> None:
        """Something the rules let JARVIS do on its own (a short description, never the wording of a text)."""
        name = str(tool or "").rsplit("__", 1)[-1]
        if name in QUIET_TOOLS:
            return
        try:
            from .policy import describe
            what = describe(tool, args if isinstance(args, dict) else {})
        except Exception:
            what = name
        self.record("allowed", what)

    def checked(self) -> None:
        """Counts every action the rules looked at (allowed ones aren't listed, only counted)."""
        try:
            n = int(self.store.kv_get("safety_checked") or 0)
            self.store.kv_set("safety_checked", str(n + 1))
        except Exception:
            pass

    def items(self, limit: int = 300) -> list[dict]:
        """The history: questions, refusals and stops (what it did on its own is in today())."""
        with self.store._lock:
            rows = self.store.db.execute(
                "SELECT id, t, kind, what, why, tainted, request FROM safety_log WHERE kind != 'allowed' "
                "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(zip(("id", "t", "kind", "what", "why", "tainted", "request"), r)) for r in rows]

    def summary(self) -> dict:
        with self.store._lock:
            counts = dict(self.store.db.execute(
                "SELECT kind, COUNT(*) FROM safety_log GROUP BY kind").fetchall())
            taint = self.store.db.execute(
                "SELECT COUNT(*) FROM safety_log WHERE tainted != ''").fetchone()[0]
        return {"refused": counts.get("refused", 0), "approved": counts.get("approved", 0),
                "declined": counts.get("declined", 0), "allowed": counts.get("allowed", 0),
                "stopped": counts.get("stopped", 0), "after_outside": taint,
                "checked": int(self.store.kv_get("safety_checked") or 0)}

    def today(self, now: datetime | None = None, limit: int = 400) -> dict:
        """Since midnight on the laptop's clock: counts of each kind and the rows, newest first."""
        now = (now or datetime.now().astimezone())
        start = now.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(timezone.utc).isoformat()
        with self.store._lock:
            counts = dict(self.store.db.execute(
                "SELECT kind, COUNT(*) FROM safety_log WHERE t >= ? GROUP BY kind", (start,)).fetchall())
            rows = self.store.db.execute(
                "SELECT id, t, kind, what, why, tainted, request FROM safety_log WHERE t >= ? "
                "ORDER BY id DESC LIMIT ?", (start, limit)).fetchall()
        return {"counts": {k: counts.get(k, 0) for k in KINDS},
                "items": [dict(zip(("id", "t", "kind", "what", "why", "tainted", "request"), r)) for r in rows]}


def journal(confirmer) -> SafetyLog | None:
    """The log attached to a confirmer by build_options (None in tests and tools without one)."""
    return getattr(confirmer, "journal", None)
