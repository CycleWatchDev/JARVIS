"""2.2 saved chats: every conversation is kept, listed in the laptop sidebar like chats in the Claude
app, and can be opened again, renamed or deleted. Made-up examples only."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from jarvis import conversation
from jarvis.conversation import Conversation
from jarvis.store import Store

WEB = Path(__file__).resolve().parent.parent / "jarvis" / "app" / "web"


@pytest.fixture(autouse=True)
def no_stale_listeners():
    conversation._listeners.clear()
    yield
    conversation._listeners.clear()


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "j.db", "America/Chicago")


def three_chats(st):
    c = Conversation(st)
    c.add("you", "What's due in Biology this week?"); c.add("jarvis", "The lab report, on Thursday.")
    c.new()
    c.add("you", "Plan a study schedule for the Unit 3 test, an hour a night until Friday please")
    c.add("jarvis", "Here's a plan.")
    c.new()
    c.add("you", "Open Spotify\n(Typed on the user's phone.)", "phone")
    return c


def test_every_conversation_is_kept_and_listed_newest_first(st):
    c = three_chats(st)
    items = c.chats()
    assert [i["title"] for i in items] == [
        "Open Spotify",
        "Plan a study schedule for the Unit 3 test, an hour a night…",
        "What's due in Biology this week?"]
    assert [i["current"] for i in items] == [True, False, False]
    assert items[0]["place"] == "phone" and items[2]["lines"] == 2


def test_search_matches_titles_and_anything_said(st):
    c = three_chats(st)
    assert [i["title"] for i in c.chats("lab report")] == ["What's due in Biology this week?"]
    assert [i["title"] for i in c.chats("SPOTIFY")] == ["Open Spotify"]
    assert c.chats("100%_") == []                       # wildcards are just text


def test_opening_a_chat_makes_it_current_and_new_still_makes_a_new_one(st):
    c = three_chats(st)
    events = []
    conversation.subscribe(events.append)
    first = c.chats()[-1]["conv"]
    assert c.open(first)
    assert c.current() == first and [l["text"] for l in c.lines()][0] == "What's due in Biology this week?"
    assert events[-1] == {"type": "open", "conv": first, "place": "laptop"}
    c.add("you", "And Chemistry?")
    assert c.chats()[0]["conv"] == first                # the chat you carried on with moves to the top
    n = c.new()
    assert n not in [i["conv"] for i in c.chats()]       # a fresh number, not a saved chat
    assert not c.open(9999)


def test_each_chat_keeps_its_own_brain_conversation(st, tmp_path):
    from jarvis.agent import Jarvis
    c = Conversation(st)
    c.add("you", "hello"); c.set_session("sess-a")
    a = c.current()
    c.new(); c.add("you", "another"); c.set_session("sess-b")
    j = Jarvis(SimpleNamespace(data_dir=tmp_path), st)
    j._follow_conversation_id()
    assert j.session_id == "sess-b"
    c.open(a)
    j._follow_conversation_id()
    assert j.session_id == "sess-a"                     # opening a saved chat carries on with it
    c.new()
    j._follow_conversation_id()
    assert j.session_id is None                         # a new chat starts fresh


def test_rename_and_delete(st):
    c = three_chats(st)
    events = []
    conversation.subscribe(events.append)
    old = c.chats()[-1]["conv"]
    assert c.rename(old, "  Biology   homework ") == "Biology homework"
    assert c.chats()[-1]["title"] == "Biology homework"
    assert c.rename(old, "") == "What's due in Biology this week?"     # empty: back to its first words
    assert c.delete(old) and old not in [i["conv"] for i in c.chats()]
    assert {"type": "chats"} in events
    cur = c.current()
    assert c.delete(cur)                                 # deleting the open chat starts a new one
    assert c.current() != cur and events[-1]["type"] == "new"
    assert not c.delete(cur)


def test_the_sidebar_lists_chats_and_the_page_can_open_rename_and_delete():
    js = (WEB / "app.js").read_text(encoding="utf-8")
    assert "async function loadChats()" in js and "api().chats_list(q)" in js
    assert "api().chat_open(c.conv)" in js and "api().chat_rename(c.conv" in js
    assert 'del.textContent = "Delete for good?"' in js and "api().chat_delete(c.conv)" in js   # asks first
    assert 'case "chatload": chatLoaded(m); break;' in js
    from jarvis.app import Api
    for name in ("chats_list", "chat_open", "chat_rename", "chat_delete"):
        assert callable(getattr(Api, name))


def test_the_phone_lists_and_opens_saved_chats(tmp_path, st):
    from jarvis.companion_memory import MEMORY_ROUTES, RemembersMixin
    assert "/api/chats_list" in MEMORY_ROUTES and "/api/chat_open" in MEMORY_ROUTES
    three_chats(st)

    class Phone(RemembersMixin):
        def __init__(self):
            import threading
            self.planner = SimpleNamespace(s=st); self.lock = threading.Lock(); self.messages = []
            self._next_msg = 0; self.working = False; self.bridge = SimpleNamespace(busy=False); self.notes = []
        def _laptop_note(self, t): self.notes.append(t)
        def _say(self, who, text, **extra): self.messages.append({"who": who, "text": text, **extra})

    ph = Phone()
    items = ph.memory_route("/api/chats_list", {})["items"]
    assert set(items[0]) == {"conv", "title", "t", "current"}            # titles only, never the lines
    old = items[-1]["conv"]
    ph.bridge.busy = True
    assert not ph.memory_route("/api/chat_open", {"conv": old})["ok"]     # not while JARVIS is busy
    ph.bridge.busy = False
    assert ph.memory_route("/api/chat_open", {"conv": old})["ok"]
    assert Conversation(st).current() == old and ph.messages[0]["fresh"] and ph.notes
    assert not ph.memory_route("/api/chat_open", {"conv": "nope"})["ok"]
    js = (WEB / "companion.js").read_text(encoding="utf-8")
    assert 'api("/api/chats_list", {})' in js and 'api("/api/chat_open", { conv: c.conv })' in js
