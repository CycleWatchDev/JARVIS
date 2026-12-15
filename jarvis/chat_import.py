"""Earlier chats: the brain's own past conversations, brought into Saved chats once each.

The brain (Claude, through the Claude app login) keeps every conversation it has on this computer as a
file in Claude's own folder: ~/.claude/projects/<JARVIS's data folder>/<conversation>.jsonl. Saved chats
(conversation.py) only started keeping what was said in 2.2, so anything said before that is only in those
files. This reads them and adds each one as a saved chat, with its original times and the short title
Claude gave it, so it shows in the sidebar (laptop and phone) and opening it carries on with it.

Only what was said comes across: the user's words (without the notes JARVIS adds for itself, like the
time or "typed on the phone") and JARVIS's answers. Tool calls, tool results and thinking stay out, and so
do JARVIS's own quiet requests (the Gmail summary) and things that weren't said to JARVIS.

Safety: read only. Nothing in Claude's folder is changed, run or sent anywhere, and nothing is shown that
the user didn't say or hear. Each conversation is looked at once: a chat the user deletes doesn't come
back, and one already in Saved chats isn't added twice.
"""
from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime
from pathlib import Path

from .conversation import KEEP, MAX_LINE, _notify, own_words
from .store import Store

log = logging.getLogger("jarvis.chat_import")

SEEN_KEY = "chat_import_seen"
MAX_SEEN = 5000
MAX_FILES = 1000           # newest first; older ones are left where they are
MAX_FILE_BYTES = 50_000_000
SAME_LINE_SECONDS = 600    # a line already saved within this long of the brain's copy = the same chat

# the time JARVIS puts before each request (agent.py: "[Thursday 2026-12-11 08:40 PM] …")
_WHEN = re.compile(r"^\s*\[(?:Mon|Tues|Wednes|Thurs|Fri|Satur|Sun)day \d{4}-\d{2}-\d{2} \d{1,2}:\d{2} [AP]M\]\s*")
# requests JARVIS makes for itself, never shown as a chat (app GMAIL_TASK)
QUIET_STARTS = ("Using my Gmail connection, list my",)
PHONE_MARK = "(Typed on the user's phone"
NOT_FOR_ME = "<<NOT_FOR_ME>>"     # voice.NOT_FOR_ME: it wasn't said to JARVIS


def brain_folder(data_dir: Path | str) -> Path:
    """Where Claude keeps the brain's conversations: it names the folder after the brain's working
    folder (JARVIS's data folder), with everything but letters and digits turned into '-'."""
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR") or (Path.home() / ".claude"))
    return base / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(data_dir))


def _when(o: dict) -> float | None:
    try:
        return datetime.fromisoformat(str(o.get("timestamp") or "").replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _user_text(content: object) -> str | None:
    """A request the user made, or None (tool results, 'request interrupted' notes)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list) and content and all(isinstance(b, dict) and b.get("type") == "text"
                                                     for b in content):
        text = "\n".join(str(b.get("text") or "") for b in content)
        return None if text.strip().startswith("[Request interrupted") else text
    return None


def read_chat(path: Path) -> tuple[str, list[dict]]:
    """(title, lines) from one of the brain's conversation files. Lines: {who, text, place, t}."""
    title = ""
    turns: list[dict] = []
    with open(path, encoding="utf-8", errors="replace") as f:
        for raw in f:
            try:
                o = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(o, dict) or o.get("isSidechain") or o.get("isMeta") or o.get("isCompactSummary"):
                continue
            kind = o.get("type")
            if kind == "ai-title":
                title = " ".join(str(o.get("aiTitle") or "").split())[:80] or title
                continue
            msg = o.get("message") if isinstance(o.get("message"), dict) else {}
            if kind == "user":
                text = _user_text(msg.get("content"))
                if text is None:
                    continue
                body = _WHEN.sub("", text, count=1)
                turns.append({"you": own_words(body), "phone": PHONE_MARK in body,
                              "quiet": body.lstrip().startswith(QUIET_STARTS),
                              "t": _when(o), "said": [], "t_said": None})
            elif kind == "assistant" and turns and isinstance(msg.get("content"), list):
                said = [str(b.get("text") or "") for b in msg["content"]
                        if isinstance(b, dict) and b.get("type") == "text" and str(b.get("text") or "").strip()]
                if said:
                    turns[-1]["said"].extend(said)
                    turns[-1]["t_said"] = _when(o) or turns[-1]["t_said"]
    lines: list[dict] = []
    for turn in turns:
        reply = "\n".join(turn["said"]).strip()
        if turn["quiet"] or reply.startswith(NOT_FOR_ME):
            continue
        t = turn["t"] or turn["t_said"]
        if t is None:
            continue
        place = "phone" if turn["phone"] else "laptop"
        if turn["you"]:
            lines.append({"who": "you", "text": turn["you"], "place": place, "t": t})
        if reply:
            lines.append({"who": "jarvis", "text": " ".join(reply.split())[:MAX_LINE], "place": place,
                          "t": max(t, turn["t_said"] or t)})
    return title, lines


def import_past(store: Store, folder: Path | str) -> int:
    """Adds the brain's earlier conversations in `folder` as saved chats. Returns how many were added."""
    folder = Path(folder)
    if not folder.is_dir():
        return 0
    try:
        seen = set(json.loads(store.kv_get(SEEN_KEY) or "[]"))
    except ValueError:
        seen = set()
    with store._lock:
        known = {r[0] for r in store.db.execute("SELECT session FROM chats WHERE session != ''").fetchall()}
        said: dict[str, list[float]] = {}
        for text, t in store.db.execute("SELECT text, t FROM chat_lines WHERE who='you'").fetchall():
            said.setdefault(text, []).append(t)
    files = sorted(folder.glob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)[:MAX_FILES]
    added = 0
    order: list[str] = []
    for path in reversed(files):                     # oldest first, so chat numbers follow the dates
        sid = path.stem
        order.append(sid)
        if sid in seen or sid in known:
            continue
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                seen.add(sid)
                continue
            title, lines = read_chat(path)
        except OSError:
            continue                                  # in use or unreadable: tried again next time
        seen.add(sid)
        if not any(ln["who"] == "you" for ln in lines):
            continue
        if any(abs(t - ln["t"]) < SAME_LINE_SECONDS for ln in lines if ln["who"] == "you"
               for t in said.get(ln["text"], ())):
            continue                                  # already in Saved chats (kept as it was said)
        with store._lock:
            r = store.db.execute("SELECT max(conv) FROM chat_lines").fetchone()
            try:
                cur = int(store.kv_get("conversation") or 1)
            except ValueError:
                cur = 1
            conv = max(cur, int(r[0] or 0)) + 1
            store.db.executemany("INSERT INTO chat_lines(conv, who, text, place, t) VALUES(?,?,?,?,?)",
                                 [(conv, ln["who"], ln["text"], ln["place"], ln["t"]) for ln in lines])
            store.db.execute("INSERT INTO chats(conv, title, session) VALUES(?, ?, ?) ON CONFLICT(conv) DO "
                             "UPDATE SET title=excluded.title, session=excluded.session", (conv, title, sid))
            store.db.commit()
        added += 1
    listed = set(order)
    keep = [s for s in seen if s not in listed] + [s for s in order if s in seen]
    with store._lock:
        if added:
            store.db.execute("DELETE FROM chat_lines WHERE id NOT IN "
                             "(SELECT id FROM chat_lines ORDER BY t DESC, id DESC LIMIT ?)", (KEEP,))
            store.db.commit()
        store.kv_set(SEEN_KEY, json.dumps(keep[-MAX_SEEN:]))
    if added:
        log.info("added %d earlier chats to Saved chats", added)
        _notify({"type": "chats"})
    return added
