"""2.2.1 earlier chats: conversations the brain had before Saved chats existed come into the Chats list
once each, with only what was said. Made-up examples only."""
import json
from datetime import datetime
from pathlib import Path

import pytest

from jarvis import chat_import, conversation
from jarvis.chat_import import brain_folder, import_past, read_chat
from jarvis.conversation import Conversation
from jarvis.store import Store


@pytest.fixture(autouse=True)
def no_stale_listeners():
    conversation._listeners.clear()
    yield
    conversation._listeners.clear()


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "j.db", "America/Chicago")


def user(text, ts):
    return {"type": "user", "timestamp": ts, "message": {"role": "user", "content": text}}


def said(text, ts):
    return {"type": "assistant", "timestamp": ts, "message": {"role": "assistant",
                                                               "content": [{"type": "text", "text": text}]}}


def write(folder: Path, sid: str, rows: list[dict]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    p = folder / f"{sid}.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return p


BIO = [
    {"type": "ai-title", "aiTitle": "Biology lab report due date", "sessionId": "s1"},
    user("[Thursday 2026-12-10 08:40 PM] What's due in Biology this week?", "2026-12-11T02:40:00Z"),
    {"type": "assistant", "timestamp": "2026-12-11T02:40:05Z",
     "message": {"content": [{"type": "thinking", "thinking": "secret thoughts"}]}},
    {"type": "assistant", "timestamp": "2026-12-11T02:40:06Z",
     "message": {"content": [{"type": "tool_use", "id": "t1", "name": "list_items", "input": {}}]}},
    {"type": "user", "timestamp": "2026-12-11T02:40:07Z",
     "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "tool output"}]}},
    said("The lab report,", "2026-12-11T02:40:09Z"),
    said("due Thursday.", "2026-12-11T02:40:10Z"),
    user("[Thursday 2026-12-10 08:41 PM] Open Spotify\n(Typed on the user's phone, which is paired.)",
         "2026-12-11T02:41:00Z"),
    said("Opening Spotify.", "2026-12-11T02:41:03Z"),
    {"type": "user", "timestamp": "2026-12-11T02:41:04Z",
     "message": {"content": [{"type": "text", "text": "[Request interrupted by user]"}]}},
    user("[Thursday 2026-12-10 08:42 PM] pass the salt", "2026-12-11T02:42:00Z"),
    said("<<NOT_FOR_ME>>", "2026-12-11T02:42:01Z"),
    {"type": "user", "isSidechain": True, "timestamp": "2026-12-11T02:43:00Z",
     "message": {"content": "a helper's own prompt"}},
]


def test_reads_only_what_was_said(tmp_path):
    title, lines = read_chat(write(tmp_path, "s1", BIO))
    assert title == "Biology lab report due date"
    assert [(ln["who"], ln["text"], ln["place"]) for ln in lines] == [
        ("you", "What's due in Biology this week?", "laptop"),
        ("jarvis", "The lab report, due Thursday.", "laptop"),
        ("you", "Open Spotify", "phone"),
        ("jarvis", "Opening Spotify.", "phone"),
    ]
    assert lines[0]["t"] < lines[1]["t"] < lines[2]["t"]
    text = json.dumps(lines)
    for hidden in ("secret thoughts", "tool output", "list_items", "pass the salt", "helper", "Thursday 2026"):
        assert hidden not in text


def test_quiet_requests_are_left_out(tmp_path):
    rows = [user("[Friday 2026-12-11 07:00 AM] Using my Gmail connection, list my 8 most recent unread emails",
                 "2026-12-11T13:00:00Z"), said("Ms. Lee | Field trip form", "2026-12-11T13:00:09Z")]
    assert read_chat(write(tmp_path, "g1", rows))[1] == []


def test_earlier_chats_come_in_once_with_their_dates(st, tmp_path):
    c = Conversation(st)
    c.add("you", "Plan a study schedule for the Unit 3 test"); c.add("jarvis", "Here's a plan.")
    folder = tmp_path / "brain"
    write(folder, "s1", BIO)
    write(folder, "e1", [user("[Friday 2026-12-11 04:00 PM] What's the weather tomorrow?", "2026-12-11T22:00:00Z"),
                         said("Sunny and 54.", "2026-12-11T22:00:04Z")])
    events = []
    conversation.subscribe(events.append)
    assert import_past(st, folder) == 2
    assert {"type": "chats"} in events
    items = c.chats()
    assert [i["title"] for i in items] == ["Plan a study schedule for the Unit 3 test",
                                           "What's the weather tomorrow?", "Biology lab report due date"]
    assert c.current() == items[0]["conv"]          # the chat you're in stays the current one
    bio = items[2]
    assert c.session_of(bio["conv"]) == "s1"        # opening it carries on with that conversation
    assert [ln["text"] for ln in c.lines(conv=bio["conv"])][0] == "What's due in Biology this week?"
    assert import_past(st, folder) == 0             # once each


def test_a_deleted_earlier_chat_stays_deleted(st, tmp_path):
    folder = tmp_path / "brain"
    write(folder, "s1", BIO)
    c = Conversation(st)
    import_past(st, folder)
    c.delete(c.chats()[0]["conv"])
    assert import_past(st, folder) == 0
    assert c.chats() == []


def test_a_chat_already_saved_is_not_added_twice(st, tmp_path):
    c = Conversation(st)
    c.add("you", "What's due in Biology this week?")
    when = datetime.fromisoformat("2026-12-11T02:40:05+00:00").timestamp()   # 5 s after the brain's copy
    st.db.execute("UPDATE chat_lines SET t=?", (when,))
    st.db.commit()
    folder = tmp_path / "brain"
    write(folder, "s1", BIO)
    assert import_past(st, folder) == 0
    assert len(c.chats()) == 1


def test_no_brain_folder_is_fine(st, tmp_path):
    assert import_past(st, tmp_path / "nothing-here") == 0


def test_brain_folder_is_named_like_claude_names_it(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    assert brain_folder(r"C:\Users\sam\.jarvis") == tmp_path / "projects" / "C--Users-sam--jarvis"
    assert brain_folder("/Users/sam/.jarvis").name == "-Users-sam--jarvis"


def test_long_answers_are_kept_whole(st):
    c = Conversation(st)
    long = "word " * 3000
    c.add("jarvis", long)
    assert len(c.lines()[0]["text"]) == len(long.strip())


def test_opening_a_chat_shows_all_of_it():
    assert conversation.OPEN_SHOW >= 300
    from jarvis import companion, companion_memory
    assert companion_memory.SHOW_LINES >= 200 and companion.MAX_MESSAGES >= companion_memory.SHOW_LINES
    src = (Path(chat_import.__file__).parent / "app" / "__init__.py").read_text(encoding="utf-8")
    assert "deque(maxlen=400)" in src and "lines(OPEN_SHOW)" in src
