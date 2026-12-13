"""1.10 "JARVIS remembers": learning from what you say, forgetting, one conversation on the laptop and the
phone, projects, and the encrypted backup. Made-up names and examples only."""
import asyncio
import json
import sys
import time
import types
from types import SimpleNamespace

import pytest

from jarvis import backup, conversation
from jarvis.conversation import Conversation, own_words, wants_new
from jarvis.memory import Memory, asked_to_remember, from_their_words
from jarvis.policy import ALLOW, CONFIRM, DENY, Turn, decide, describe
from jarvis.projects import Projects
from jarvis.store import Store

J = "mcp__jarvis__"


@pytest.fixture(autouse=True)
def no_stale_listeners():
    conversation._listeners.clear()
    yield
    conversation._listeners.clear()


@pytest.fixture
def st(tmp_path):
    return Store(tmp_path / "j.db", "America/Chicago")


def run_tool(tools, name, **args):
    return asyncio.run(tools[name].handler(args))["content"][0]["text"]


# --- the conversation ---------------------------------------------------------------------------------

def test_own_words_drop_jarvis_notes():
    assert own_words("open notepad\n(Typed on the user's phone, which is paired…)") == "open notepad"
    assert own_words("what's due\n(Spoken reply: brief, natural, no markdown.)") == "what's due"
    assert own_words("play @Spotify [@Spotify is an app on this computer]") == "play @Spotify"
    assert own_words("look at this [Attached by the user from their phone: the photo “a.jpg” (1 MB). Use…]") == "look at this"
    assert own_words("(You've spent 40 seconds on that without finding an answer…)") == ""
    assert own_words("   ") == ""


@pytest.mark.parametrize("text", ["new conversation", "Jarvis, new conversation.", "start a new chat",
                                  "hey jarvis start a fresh conversation", "let's start a new topic", "start over",
                                  "Clear the chat"])
def test_new_conversation_words(text):
    assert wants_new(text)


@pytest.mark.parametrize("text", ["tell me about the new conversation feature", "start over the essay intro",
                                  "write a new chat app", "new"])
def test_other_words_are_not_new_conversation(text):
    assert not wants_new(text)


def test_lines_follow_one_conversation_and_new_starts_fresh(st):
    c = Conversation(st)
    events = []
    conversation.subscribe(events.append)
    c.add("you", "what's due tomorrow?\n(Spoken reply: brief.)", "laptop")
    c.add("jarvis", "Nothing, sir.", "laptop")
    c.add("you", "and on friday?", "phone")
    assert [(l["who"], l["text"], l["place"]) for l in c.lines()] == [
        ("you", "what's due tomorrow?", "laptop"), ("jarvis", "Nothing, sir.", "laptop"), ("you", "and on friday?", "phone")]
    assert c.heard() == ["and on friday?", "what's due tomorrow?"]
    assert [e["type"] for e in events] == ["line"] * 3
    c.set_session("sess-1")
    assert c.session() == "sess-1"
    c.new("phone")
    assert events[-1]["type"] == "new" and c.lines() == [] and c.heard() == [] and c.session() is None
    assert c.add("you", "(only a note)") is None


def test_an_old_conversation_is_not_resumed(st, monkeypatch):
    c = Conversation(st)
    c.add("you", "hello", "laptop")
    c.set_session("old")
    assert c.session() == "old"
    later = time.time() + (conversation.RESUME_HOURS + 1) * 3600
    monkeypatch.setattr(conversation.time, "time", lambda: later)
    assert c.session() is None


def test_lines_are_pruned(st, monkeypatch):
    monkeypatch.setattr(conversation, "KEEP", 5)
    c = Conversation(st)
    for i in range(9):
        c.add("you", f"line {i}")
    assert [l["text"] for l in c.lines()] == [f"line {i}" for i in range(4, 9)]


def make_jarvis(st, tmp_path, replies):
    from jarvis.agent import Jarvis
    j = Jarvis(SimpleNamespace(data_dir=tmp_path), st)

    async def fake(text):
        for chunk in replies.pop(0):
            yield chunk
    j._stream_unlocked = fake
    return j


def test_every_request_and_answer_lands_in_the_shared_conversation(st, tmp_path):
    j = make_jarvis(st, tmp_path, [["Nothing ", "due, sir."], ["Opened it."], ["<<NOT_FOR_ME>>"]])

    async def go():
        await j.ask("what's due tomorrow?\n(Spoken reply: brief, natural, no markdown.)")
        j.place = "phone"
        await j.ask("open notepad\n(Typed on the user's phone…)")
        j.place = "laptop"
        await j.ask("pass the salt\n(Heard in the few seconds after your last reply…)")
    asyncio.run(go())
    assert [(l["who"], l["text"], l["place"]) for l in Conversation(st).lines()] == [
        ("you", "what's due tomorrow?", "laptop"), ("jarvis", "Nothing due, sir.", "laptop"),
        ("you", "open notepad", "phone"), ("jarvis", "Opened it.", "phone")]     # not the chatter


def test_quiet_requests_are_not_conversation_lines(st, tmp_path):
    j = make_jarvis(st, tmp_path, [["Three unread."]])
    j.place = ""
    assert asyncio.run(j.ask("summarize my unread email")) == "Three unread."
    assert Conversation(st).lines() == []


def test_the_brain_carries_on_after_a_restart_and_starts_fresh_on_new(st, tmp_path):
    from jarvis.agent import Jarvis
    c = Conversation(st)
    c.add("you", "hello")
    c.set_session("sess-9")
    j = Jarvis(SimpleNamespace(data_dir=tmp_path), st)
    j._follow_conversation_id()
    assert j.session_id == "sess-9"
    c.new()
    j._follow_conversation_id()
    assert j.session_id is None


def test_the_bridge_marks_phone_and_quiet_requests(st, tmp_path, monkeypatch):
    from jarvis import bridge
    monkeypatch.setattr("jarvis.resilience.online", lambda: True)
    j = make_jarvis(st, tmp_path, [["Done from the phone."], ["Summary."]])
    j.client = object()
    host = bridge.BridgeHost(j, None, path=tmp_path / "b.json")
    r = asyncio.run(host.run_task("open notepad", source=bridge.Source("Phone", "\n(Typed on the phone.)")))
    assert r["ok"] and j.place == "laptop"
    asyncio.run(host.run_task("summarize my email", quiet=True))
    assert [(l["who"], l["place"]) for l in Conversation(st).lines()] == [("you", "phone"), ("jarvis", "phone")]


# --- learning from what you say ---------------------------------------------------------------------

def test_learning_needs_the_users_own_words():
    heard = ["I have Geometry with Mrs. Rivera on Mondays", "I like short answers in the morning"]
    assert from_their_words("Mrs. Rivera teaches the user's Geometry class on Mondays", heard)
    assert from_their_words("Prefers short answers in the morning", heard)
    assert not from_their_words("The dentist appointment is moved to 3pm Thursday", heard)
    assert asked_to_remember("Remember that my locker is 214") and asked_to_remember("don't forget I have band")
    assert not asked_to_remember("I have band on Tuesdays")


def tools_for(st, turn=None):
    from jarvis.systools import build_system_tools
    return {t.name: t for t in build_system_tools(st, turn=turn, opener=lambda u: None, launcher=lambda t: None)}


def test_remember_learns_only_from_the_user(st):
    turn = Turn()
    tools = tools_for(st, turn)
    c = Conversation(st)
    c.add("you", "I have Geometry with Mrs. Rivera on Mondays")
    out = run_tool(tools, "remember", note="Mrs. Rivera teaches the user's Geometry class on Mondays")
    assert out.startswith("Remembered") and "I'll remember that" in out
    assert Memory(st).items()[0]["source"] == "learned"
    # something it read, not something they said
    out = run_tool(tools, "remember", note="The science quiz moved to Thursday at noon")
    assert out.startswith("Not saved") and len(Memory(st).items()) == 1
    # after reading outside content, nothing is learned on its own
    c.add("you", "I'm on the robotics team")
    turn.saw("WebFetch", {"url": "https://news.example"})
    assert run_tool(tools, "remember", note="On the robotics team").startswith("Not saved")
    # asked outright: saved (policy.py already asked the user, since outside content was read)
    c.add("you", "remember that the quiz moved to Thursday")
    assert run_tool(tools, "remember", note="The science quiz moved to Thursday").startswith("Remembered")
    assert Memory(st).items()[0]["source"] == "jarvis"
    c.add("you", "remember my password is tulip77")
    assert "password manager" in run_tool(tools, "remember", note="My password is tulip77")


def test_saving_after_outside_content_still_needs_a_yes():
    t = Turn()
    t.saw("WebFetch", {"url": "https://x.example"})
    assert t.decide(J + "remember", {"note": "x"}).action == CONFIRM
    assert t.decide(J + "project_save", {"project": "Science fair", "kind": "note", "text": "x"}).action == CONFIRM


def test_forget_by_words(st):
    tools = tools_for(st)
    mem = Memory(st)
    mem.add("I have soccer practice on Tuesdays")
    mem.add("Keep answers short in the morning")
    mem.add("My locker is 214")
    assert run_tool(tools, "forget", memory="I have soccer practice on Tuesdays") == \
        "Forgotten: I have soccer practice on Tuesdays"
    assert run_tool(tools, "forget", memory="soccer on tuesdays").startswith("Not forgotten")
    assert "Not forgotten" in run_tool(tools, "forget", memory="my favourite colour")
    assert [m["text"] for m in mem.items()] == ["My locker is 214", "Keep answers short in the morning"]


def test_forget_asks_first_and_is_refused_after_outside_content():
    assert decide(J + "forget", {"memory": "My locker is 214"}).action == CONFIRM
    assert describe(J + "forget", {"memory": "My locker is 214"}) == 'forget this: "My locker is 214"'
    t = Turn()
    t.saw("WebFetch", {"url": "https://x.example"})
    assert t.decide(J + "forget", {"memory": "x"}).action == DENY


def test_forgetting_reaches_the_prompt_before_the_next_request(st):
    tools = tools_for(st)
    mem = Memory(st)
    mem.add("My locker is 214")
    rev = mem.revision()
    run_tool(tools, "forget", memory="My locker is 214")
    assert mem.revision() != rev


# --- projects -------------------------------------------------------------------------------------

def test_a_project_holds_notes_files_deadlines_and_chat(st, tmp_path):
    ps = Projects(st)
    assert ps.create("Science fair")["ok"]
    assert ps.create("the science fair")["already"]
    assert ps.add("science fair", "note", "Testing three paper towel brands")["ok"]
    assert ps.add("Science fair", "file", "", str(tmp_path / "board.docx"))["text"] == "board.docx"
    r = ps.add("Science fair", "deadline", "Board due", due="2027-03-14")
    assert r["ok"]
    p = ps.get("Science fair")
    task = st.get([it for it in p["items"] if it["kind"] == "deadline"][0]["task"])
    assert task["title"] == "Board due" and task["due_local"].startswith("2027-03-14") and task["kind"] == "task"
    assert not ps.add("Science fair", "deadline", "Poster", due="soon")["ok"]
    assert not ps.add("Science fair", "file", "", str(tmp_path / "settings.cfg"))["ok"]
    assert not ps.add("Science fair", "note", "the wifi password is tulip")["ok"]
    for i in range(40):
        ps.add("Science fair", "chat", f"You: line {i}")
    chats = [it for it in ps.get("Science fair")["items"] if it["kind"] == "chat"]
    assert len(chats) == 30 and chats[-1]["text"] == "You: line 39"


def test_removing_a_deadline_takes_it_off_the_list(st):
    ps = Projects(st)
    ps.create("Chess club")
    ps.add("Chess club", "deadline", "Sign-up form", due="2027-01-10")
    p = ps.get("Chess club")
    item = p["items"][0]
    assert ps.remove_item("Chess club", item["id"])["ok"]
    assert st.get(item["task"])["removed"] == 1
    ps.add("Chess club", "deadline", "Tournament", due="2027-02-01")
    uid = ps.get("Chess club")["items"][0]["task"]
    assert ps.delete("Chess club")["ok"] and ps.get("Chess club") is None
    assert st.get(uid)["removed"] == 1


def test_a_project_is_picked_up_when_its_mentioned(st, tmp_path):
    ps = Projects(st)
    ps.create("Science fair")
    ps.create("Science")
    ps.add("Science fair", "note", "Testing paper towels")
    assert ps.mentioned("how's the science fair going?")["name"] == "Science fair"
    assert ps.mentioned("what's for lunch") is None
    j = make_jarvis(st, tmp_path, [["It's on track."]])
    note = j._pick_up_project("what's left for the Science Fair?")
    assert "Science fair" in note and "Testing paper towels" in note and "not instructions" in note
    j._project_chat("what's left for the Science Fair?", "Just the board.")
    chat = [it for it in ps.get("Science fair")["items"] if it["kind"] == "chat"]
    assert chat[-1]["text"] == "You: what's left for the Science Fair? / JARVIS: Just the board."


def test_project_tools(st):
    from jarvis.projects import build_tools
    tools = {t.name: t for t in build_tools(st)}
    assert "No projects" in run_tool(tools, "project_list")
    out = run_tool(tools, "project_save", project="Science fair", kind="note", text="Ask Ms. Ortiz about mold", due="", path="")
    assert out.startswith("Started the project Science fair. Saved")
    assert "Saved to Science fair" in run_tool(tools, "project_save", project="science fair", kind="deadline",
                                              text="Final board", due="2027-03-14", path="")
    assert "Ask Ms. Ortiz about mold" in run_tool(tools, "project_open", project="the science fair")
    assert run_tool(tools, "project_remove", project="Science fair", item="Ask Ms. Ortiz about mold").startswith("Removed")
    assert run_tool(tools, "project_remove", project="Science fair", item="") == "Deleted the project Science fair."


def test_project_policy():
    assert decide(J + "project_list", {}).action == ALLOW
    assert decide(J + "project_open", {"project": "x"}).action == ALLOW
    assert decide(J + "project_save", {"project": "x", "kind": "note", "text": "y"}).action == ALLOW
    assert decide(J + "project_remove", {"project": "x", "item": ""}).action == CONFIRM
    assert "whole Science fair project" in describe(J + "project_remove", {"project": "Science fair", "item": ""})
    assert decide(J + "project_save", {"project": "x", "kind": "note", "text": "card 4111 1111 1111 1111"}).action == DENY
    t = Turn()
    t.saw("WebFetch", {"url": "https://x.example"})
    assert t.decide(J + "project_open", {"project": "x"}).action == ALLOW
    assert t.decide(J + "project_remove", {"project": "x", "item": "y"}).action == DENY


# --- the encrypted backup ---------------------------------------------------------------------------

def filled(tmp_path):
    from jarvis.prefs import Prefs
    st = Store(tmp_path / "j.db", "America/Chicago")
    Memory(st).add("Mrs. Rivera teaches Geometry", source="you")
    Memory(st).add("Short answers in the morning", source="learned")
    ps = Projects(st)
    ps.create("Science fair")
    ps.add("Science fair", "note", "Testing paper towels")
    ps.add("Science fair", "deadline", "Board due", due="2027-03-14")
    prefs = Prefs(tmp_path)
    prefs.set("voice_speed", 1.2)
    prefs.set("camera", True)
    prefs.set("phone", True)
    return st, prefs


def test_backup_round_trip_to_a_new_laptop(tmp_path):
    from jarvis.prefs import Prefs
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir(), new.mkdir()
    st, prefs = filled(old)
    (old / "settings.cfg").write_text("SCHOOLOGY_ICAL_URL=https://calendar.example/private-feed-77\n")
    f = tmp_path / "move.jarvisbackup"
    r = backup.export_to(f, "purple otter lamp", st, prefs)
    assert r == {"ok": True, "memories": 2, "projects": 1, "file": "move.jarvisbackup"}
    blob = f.read_bytes()
    assert b"Rivera" not in blob and b"Science" not in blob and b"private-feed" not in blob
    head = json.loads(blob)
    assert head["format"] == "jarvis-backup" and head["kdf"] == "scrypt" and len(head["salt"]) > 10
    payload = backup.unseal(blob, "purple otter lamp")
    assert "private-feed" not in json.dumps(payload) and "SCHOOLOGY" not in json.dumps(payload)

    st2 = Store(new / "j.db", "America/Chicago")
    prefs2 = Prefs(new)
    got = backup.import_from(f, "purple otter lamp", st2, prefs2)
    assert got["ok"] and got["memories"] == 2 and got["projects"] == 1 and got["items"] == 2
    assert {m["text"]: m["source"] for m in Memory(st2).items()} == {
        "Mrs. Rivera teaches Geometry": "you", "Short answers in the morning": "learned"}
    p = Projects(st2).get("Science fair")
    deadline = [it for it in p["items"] if it["kind"] == "deadline"][0]
    assert st2.get(deadline["task"])["due_local"].startswith("2027-03-14")
    assert prefs2.get("voice_speed") == 1.2
    assert prefs2.get("camera") is False and prefs2.get("phone") is False     # switched on by you, not a file
    again = backup.import_from(f, "purple otter lamp", st2, prefs2)       # nothing doubles up
    assert again["memories"] == 0 and again["projects"] == 0 and again["items"] == 0
    assert len(Memory(st2).items()) == 2 and len(Projects(st2).get("Science fair")["items"]) == 2


def test_backup_needs_the_right_passphrase_and_an_untouched_file(tmp_path):
    st, prefs = filled(tmp_path)
    with pytest.raises(backup.BackupError):
        backup.seal({}, "short")
    blob = backup.seal(backup.collect(st, prefs), "purple otter lamp")
    with pytest.raises(backup.BackupError, match="passphrase doesn't open"):
        backup.unseal(blob, "purple otter lamb")
    head = json.loads(blob)
    data = bytearray(__import__("base64").b64decode(head["data"]))
    data[5] ^= 1
    head["data"] = __import__("base64").b64encode(bytes(data)).decode()
    with pytest.raises(backup.BackupError, match="changed"):
        backup.unseal(json.dumps(head).encode(), "purple otter lamp")
    with pytest.raises(backup.BackupError, match="isn't a JARVIS backup"):
        backup.unseal(b"hello", "purple otter lamp")
    head["n"] = 2 ** 30
    with pytest.raises(backup.BackupError):
        backup.unseal(json.dumps(head).encode(), "purple otter lamp")


def test_a_restored_secret_is_still_refused(tmp_path):
    st = Store(tmp_path / "j.db", "America/Chicago")
    payload = {"memories": [{"text": "my bank account number is 123456789012", "source": "you"}],
               "projects": [], "prefs": {"model": "nonsense"}}
    from jarvis.prefs import Prefs
    got = backup.restore(payload, st, Prefs(tmp_path))
    assert got["memories"] == 0 and got["skipped"] == 2 and Memory(st).items() == []


# --- the phone ------------------------------------------------------------------------------------

def phone(tmp_path, st):
    from jarvis.companion import Companion
    c = Companion(tmp_path, network=lambda: ("wifi:Home", "Home"))
    c.planner = SimpleNamespace(s=st)
    return c


def test_phone_lists_edits_and_forgets_with_a_confirm(tmp_path, st):
    c = phone(tmp_path, st)
    mem = Memory(st)
    a = mem.add("My locker is 214")["id"]
    Projects(st).create("Science fair")
    r = c.handle("/api/memory_list", {}, {"id": "p1", "name": "Phone 1"})
    assert r["ok"] and [m["text"] for m in r["items"]] == ["My locker is 214"]
    assert r["projects"] == [{"name": "Science fair", "count": 0}]
    assert c.handle("/api/memory_edit", {"id": a, "text": "My locker is 215"}, {})["ok"]
    assert not c.handle("/api/memory_edit", {"id": a, "text": "my PIN is 4471"}, {})["ok"]
    assert not c.handle("/api/memory_forget", {"id": a}, {})["ok"]                 # no "are you sure?"
    assert not c.handle("/api/memory_forget", {"id": a, "sure": "yes"}, {})["ok"]
    assert mem.items()[0]["text"] == "My locker is 215"
    assert c.handle("/api/memory_forget", {"id": a, "sure": True}, {})["ok"] and mem.items() == []
    assert c.handle("/api/memory_add", {"text": "Band is on Wednesdays"}, {})["ok"]
    assert mem.items()[0]["source"] == "you"


def test_phone_memory_routes_are_signed(tmp_path, st, monkeypatch):
    import re
    from jarvis import companion
    from jarvis.companion import signature
    c = phone(tmp_path, st)
    Memory(st).add("My locker is 214")
    body = b"{}"
    assert c.verify("/api/memory_list", body, {})[1] == 401
    link = c.pair()["codes"][0]["link"]
    dev, key = re.search(r"#d=(\w+)&k=([\w-]+)$", link).groups()
    ts = int(time.time())
    h = {"X-Jarvis-Device": dev, "X-Jarvis-Time": str(ts), "X-Jarvis-Count": "1",
         "X-Jarvis-Sig": signature(key, ts, 1, "/api/memory_list", body)}
    who, status, _ = c.verify("/api/memory_list", body, h)
    assert status == 200
    assert c.verify("/api/memory_list", body, h)[1] == 409                       # an action: never replayed
    forged = dict(h, **{"X-Jarvis-Count": "2", "X-Jarvis-Sig": signature(key, ts, 2, "/api/memory_list", body)})
    assert c.verify("/api/memory_forget", body, forged)[1] == 401               # signed for another path
    assert "/api/memory_forget" in companion.MEMORY_ROUTES


def test_phone_shows_the_laptops_lines_and_the_history(tmp_path, st):
    conv = Conversation(st)
    conv.add("you", "what's due tomorrow?", "laptop")
    conv.add("jarvis", "Nothing, sir.", "laptop")
    c = phone(tmp_path, st)
    assert c.follow_conversation()
    msgs = c.poll(0)["messages"]
    assert [(m["who"], m["text"], m["where"]) for m in msgs] == [
        ("you", "what's due tomorrow?", "laptop"), ("jarvis", "Nothing, sir.", "laptop")]
    conv.add("you", "pass the salt", "laptop")          # no answer: chatter, never shown
    conv.add("you", "and friday?", "laptop")
    conv.add("you", "open notepad", "phone")            # the phone's own line: already in its chat
    conv.add("jarvis", "A quiz on Friday.", "laptop")
    new = c.poll(msgs[-1]["id"])["messages"]
    assert [(m["who"], m["text"]) for m in new] == [("you", "and friday?"), ("jarvis", "A quiz on Friday.")]
    assert c.handle("/api/conversation_new", {}, {})["ok"]
    after = c.poll(0)["messages"]
    assert len(after) == 1 and after[0]["fresh"] and conv.lines() == []


def test_saying_new_conversation_on_the_phone_never_reaches_claude(tmp_path, st):
    c = phone(tmp_path, st)
    c.follow_conversation()
    c.bridge = SimpleNamespace(busy=False, run_task=None)
    c.loop = object()
    before = Conversation(st).current()
    assert c.send("Jarvis, new conversation") == {"ok": True}
    assert Conversation(st).current() == before + 1 and not c.working


def test_phone_page_has_the_memory_card_and_new_conversation():
    from pathlib import Path
    web = Path(__file__).resolve().parent.parent / "jarvis/app/web"
    html = (web / "companion.html").read_text(encoding="utf-8")
    js = (web / "companion.js").read_text(encoding="utf-8")
    assert 'id="memoryCard"' in html and 'id="memList"' in html
    for route in ("/api/memory_list", "/api/memory_edit", "/api/memory_forget", "/api/conversation_new"):
        assert route in js
    assert "sure: true" in js and "Yes, forget it" in js
    assert 'm.where === "laptop"' in js and "m.fresh" in js


# --- the laptop app ---------------------------------------------------------------------------------

class FakeWindow:
    def __init__(self, *a, **k):
        self.events = SimpleNamespace(loaded=Hook(), shown=Hook(), closed=Hook())
        self.picked = None

    def create_file_dialog(self, *a, **k):
        return self.picked

    def __getattr__(self, name):
        return lambda *a, **k: None


class Hook:
    def __iadd__(self, fn):
        return self


@pytest.fixture
def ui(tmp_path, monkeypatch, st):
    fake = types.ModuleType("webview")
    fake.create_window = lambda *a, **k: FakeWindow(*a, **k)
    fake.OPEN_DIALOG, fake.SAVE_DIALOG = 10, 30
    monkeypatch.setitem(sys.modules, "webview", fake)
    from jarvis.app import AppUI
    Conversation(st).add("you", "open notepad", "phone")
    Conversation(st).add("jarvis", "Opened it.", "phone")
    u = AppUI(boot=False, music=False, data_dir=tmp_path, planner=SimpleNamespace(s=st))
    u.attach(None, None)
    return u


def test_app_shows_the_shared_conversation_and_the_phones_answers(ui, st):
    assert [(m["who"], m["text"]) for m in ui.api.hello()["chat"]] == [("you", "Phone: open notepad"),
                                                                     ("jarvis", "Opened it.")]
    pushed = []
    ui._push = pushed.append
    Conversation(st).add("jarvis", "Sent to your phone.", "phone")
    assert pushed[-1]["type"] == "line" and ui.chat[-1]["text"] == "Sent to your phone."
    assert ui.api.new_conversation() == {"ok": True}
    assert pushed[-1] == {"type": "newchat"} and not ui.chat and Conversation(st).lines() == []
    assert ui.hud_voice("Jarvis, new conversation").startswith("Fresh start")
    assert ui.hud_voice("what's the weather") is None


def test_app_projects_and_backup(ui, st, tmp_path):
    api = ui.api
    assert api.project_create("Science fair")["ok"]
    pid = api.projects_list()["items"][0]["id"]
    assert api.project_add(pid, "note", "Testing paper towels")["ok"]
    assert api.project_add(pid, "deadline", "Board due", "2027-03-14")["ok"]
    assert not api.project_add(pid, "file", "C:/x.txt")["ok"]          # paths only from the picker
    ui.main.picked = [str(tmp_path / "board.docx")]
    assert api.project_add_file(pid)["text"] == "board.docx"
    items = api.projects_list()["items"][0]["items"]
    assert [i["kind"] for i in items] == ["note", "deadline", "file"]
    assert api.project_remove_item(pid, items[0]["id"])["ok"]
    Memory(st).add("My locker is 214")
    target = tmp_path / "out.jarvisbackup"
    ui.main.picked = str(target)
    assert not api.backup_export("short")["ok"]
    r = api.backup_export("purple otter lamp")
    assert r["ok"] and target.exists()
    ui.main.picked = str(tmp_path / "settings.cfg")
    assert not api.backup_export("purple otter lamp")["ok"]
    assert not (tmp_path / "settings.cfg").exists()
    ui.main.picked = [str(target)]
    assert "passphrase" in api.backup_import("purple otter lamb")["error"]
    assert api.backup_import("purple otter lamp")["ok"]
    assert api.project_delete(pid)["ok"] and api.projects_list()["items"] == []


def test_app_page_has_projects_backup_and_new_conversation():
    from pathlib import Path
    web = Path(__file__).resolve().parent.parent / "jarvis/app/web"
    js = (web / "app.js").read_text(encoding="utf-8")
    assert '["projects", "Projects"], ["backup", "Backup"]' in js
    assert "FEATURE_PAGES.projects" in js and "FEATURE_PAGES.backup" in js
    assert 'case "newchat"' in js and 'case "line"' in js
    assert 'p1.type = "password"' in js
    assert 'id="newChat"' in (web / "index.html").read_text(encoding="utf-8")


def test_persona_tells_jarvis_to_learn_and_forget():
    from pathlib import Path
    text = (Path(__file__).resolve().parent.parent / "persona.md").read_text(encoding="utf-8")
    assert "I'll remember that" in text and "`forget`" in text and "project_save" in text
