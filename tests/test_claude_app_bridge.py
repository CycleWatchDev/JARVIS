"""The `jarvis` server for the Claude app (laptop_mcp.py) and its link to the running JARVIS (bridge.py).

The page must never get more power than JARVIS itself: every task runs through JARVIS's own policy,
taint rule and yes/no on the laptop. These tests use the real permission handler and policy, with a
script standing in for Claude.
"""
import asyncio
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from claude_agent_sdk import PermissionResultAllow

from jarvis import agent, bridge, laptop_mcp, resilience
from jarvis.policy import Turn

W = "mcp__windows__"
ROOT = Path(__file__).resolve().parent.parent


class Recorder:
    """The laptop's yes/no (voice or HUD): records what it was asked."""

    def __init__(self, answer=True):
        self.answer, self.asked = answer, []

    async def ask(self, description):
        self.asked.append(description)
        return self.answer


class ScriptedJarvis:
    """Stands in for the running JARVIS: the real permission handler, policy and taint rule; a fixed
    list of tool calls instead of Claude."""

    def __init__(self, script=(), answer=True, reply="**Done**, sir."):
        self.confirmer, self.turn = Recorder(answer), Turn()
        self.client, self.address, self.busy = object(), "sir", False
        self.script, self.reply, self.prompts, self.ran = list(script), reply, [], []
        self.release = None

    async def reconnect(self):
        return True

    async def ask(self, text):
        self.prompts.append(text)
        self.turn.reset()
        if self.release is not None:
            await asyncio.to_thread(self.release.wait, 10)
        handler = agent.make_permission_handler(self.confirmer, log=lambda *a: None, turn=self.turn)
        for tool, args in self.script:
            res = await handler(tool, args, None)
            if not isinstance(res, PermissionResultAllow):
                return f"I couldn't do that, sir. {res.message}"
            self.ran.append(tool)
            self.turn.saw(tool, args)
        return self.reply


@pytest.fixture
def bridge_path(tmp_path, monkeypatch):
    p = tmp_path / "bridge.json"
    monkeypatch.setenv("JARVIS_BRIDGE_FILE", str(p))     # never the real ~/.jarvis/bridge.json
    monkeypatch.setattr(resilience, "online", lambda *a, **k: True)
    return p


@pytest.fixture
def loop():
    lp = asyncio.new_event_loop()
    t = threading.Thread(target=lp.run_forever, daemon=True)
    t.start()
    yield lp
    lp.call_soon_threadsafe(lp.stop)
    t.join(5)
    lp.close()


@pytest.fixture
def host(bridge_path, loop):
    made = []

    def start(jarvis, hud=None):
        h = bridge.BridgeHost(jarvis, loop, hud=hud).start()
        made.append(h)
        return h
    yield start
    for h in made:
        h.stop()


# --- the task text ------------------------------------------------------------------------

def test_clean_task():
    assert bridge.clean_task("  open\n  Notepad\x07 ") == ("open Notepad", None)
    assert bridge.clean_task("")[1] == "Tell JARVIS what to do first."
    assert bridge.clean_task(None)[1] == "The task has to be plain text."
    assert bridge.clean_task("x" * 500)[1] is None
    assert "under 500 characters" in bridge.clean_task("x" * 501)[1]


def test_plain_reply_has_no_markdown_or_links():
    s = bridge.plain("**Done**, sir. See https://calendar.example/private/abcdef1234567890 `ok`")
    assert s == "Done, sir. See <calendar.example link hidden> ok"
    assert len(bridge.plain("word " * 500)) <= 800


# --- JARVIS not running -------------------------------------------------------------------

def test_offline_when_jarvis_is_not_running(bridge_path):
    st = laptop_mcp.get_status()
    assert st == {"online": False, "busy": False, "voice": False, "summary": laptop_mcp.OFFLINE}
    assert laptop_mcp.start_listening() == {"ok": False, "summary": laptop_mcp.OFFLINE}
    r = laptop_mcp.send_task("open Notepad")
    assert r["ok"] is False and "isn't running" in r["summary"] and "Nothing was done" in r["summary"]


def test_offline_when_jarvis_crashed_and_left_its_file(bridge_path):
    bridge_path.write_text(json.dumps({"address": r"\\.\pipe\JARVIS-bridge-gone" if sys.platform == "win32"
                                       else "/nonexistent/pipe", "key": "00" * 32}))
    assert laptop_mcp.get_status()["online"] is False
    assert laptop_mcp.send_task("open Notepad")["ok"] is False
    bridge_path.write_text("not json")
    assert laptop_mcp.get_status()["online"] is False


def test_bad_task_never_reaches_jarvis(bridge_path):
    assert laptop_mcp.send_task("  ") == {"ok": False, "summary": "Tell JARVIS what to do first."}
    assert laptop_mcp.send_task("x" * 501)["ok"] is False


# --- round trip to a running JARVIS ---------------------------------------------------------

def test_status_and_a_simple_task(host, bridge_path):
    j = ScriptedJarvis(script=[(W + "App", {"mode": "launch", "name": "Notepad"})])
    h = host(j)
    info = json.loads(bridge_path.read_text())
    assert set(info) == {"address", "key", "pid"}            # nothing from settings.cfg in it
    assert laptop_mcp.get_status() == {"online": True, "busy": False, "voice": False,
                                       "summary": "JARVIS is running on the laptop."}
    r = laptop_mcp.send_task("open Notepad")
    assert r == {"ok": True, "summary": "Done, sir."}
    assert j.ran == [W + "App"] and j.confirmer.asked == []
    assert j.prompts[0].startswith("open Notepad\n(Typed in the Claude app")
    h.stop()
    assert not bridge_path.exists()
    assert laptop_mcp.get_status()["online"] is False


def test_risky_step_is_confirmed_on_the_laptop_and_tagged(host):
    j = ScriptedJarvis(script=[(W + "PowerShell", {"command": "Get-Date"})])
    host(j)
    assert laptop_mcp.send_task("what's the date in PowerShell")["ok"] is True
    assert len(j.confirmer.asked) == 1
    assert j.confirmer.asked[0].endswith("(asked from the Claude app)")
    assert j.ran == [W + "PowerShell"]


def test_no_on_the_laptop_means_not_done(host):
    j = ScriptedJarvis(script=[(W + "PowerShell", {"command": "Get-Date"})], answer=False)
    host(j)
    r = laptop_mcp.send_task("run Get-Date")
    assert r["ok"] is False and "declined" in r["summary"]
    assert j.ran == []


def test_taint_rule_still_applies(host):
    """Reading the screen and then sending is refused, just as when the user talks to JARVIS."""
    j = ScriptedJarvis(script=[(W + "Snapshot", {}), (W + "PowerShell", {"command": "Get-Date"})])
    host(j)
    r = laptop_mcp.send_task("look at the screen then run Get-Date")
    assert r["ok"] is False and "own words" in r["summary"]
    assert j.ran == [W + "Snapshot"] and j.confirmer.asked == []


def test_the_watch_is_removed_afterwards(host):
    j = ScriptedJarvis(script=[(W + "PowerShell", {"command": "Get-Date"})])
    host(j)
    laptop_mcp.send_task("run Get-Date")
    assert "ask" not in vars(j.confirmer) and "decide" not in vars(j.turn)


def test_busy_jarvis_turns_the_page_away(host):
    j = ScriptedJarvis()
    host(j)
    j.busy = True                                             # e.g. in the middle of a voice request
    assert laptop_mcp.get_status()["busy"] is True
    r = laptop_mcp.send_task("open Notepad")
    assert r["ok"] is False and "busy" in r["summary"] and j.prompts == []


def test_voice_request_that_starts_while_the_bridge_waits_is_not_tagged(host):
    j = ScriptedJarvis(script=[(W + "PowerShell", {"command": "Get-Date"})])
    j.client = None

    async def reconnect():                                    # a voice request starts meanwhile
        j.client, j.busy = object(), True
        return True
    j.reconnect = reconnect
    host(j)
    r = laptop_mcp.send_task("run Get-Date")
    assert r["ok"] is False and "busy" in r["summary"] and j.prompts == []
    assert "ask" not in vars(j.confirmer) and "decide" not in vars(j.turn)


def test_offline_message_is_one_clean_sentence():
    assert laptop_mcp.OFFLINE == "JARVIS isn't running on the laptop. Start it with Start JARVIS, then try again."


def test_second_task_while_one_runs_is_turned_away(host):
    j = ScriptedJarvis()
    j.release = threading.Event()
    host(j)
    first = {}
    t = threading.Thread(target=lambda: first.update(laptop_mcp.send_task("open Notepad")))
    t.start()
    for _ in range(100):
        if j.prompts:
            break
        threading.Event().wait(0.05)
    assert laptop_mcp.get_status()["busy"] is True
    assert laptop_mcp.send_task("open Paint")["ok"] is False
    j.release.set()
    t.join(10)
    assert first["ok"] is True and len(j.prompts) == 1


def test_no_internet_means_not_done(host, monkeypatch):
    j = ScriptedJarvis()
    host(j)
    monkeypatch.setattr(resilience, "online", lambda *a, **k: False)
    r = laptop_mcp.send_task("open Notepad")
    assert r["ok"] is False and "internet" in r["summary"] and j.prompts == []


def test_wrong_key_is_refused(host, bridge_path):
    host(ScriptedJarvis())
    info = json.loads(bridge_path.read_text())
    info["key"] = "11" * 32
    bridge_path.write_text(json.dumps(info))
    assert laptop_mcp.get_status()["online"] is False


def test_hud_shows_the_task(host):
    class HUD:
        def __init__(self):
            self.states = []

        def set(self, state, line=""):
            self.states.append((state, line))
    hud = HUD()
    host(ScriptedJarvis(), hud=hud)
    laptop_mcp.send_task("open Notepad")
    assert hud.states == [("thinking", "Claude app: open Notepad"), ("idle", "")]


# --- one request at a time in the real Jarvis ------------------------------------------------

def test_jarvis_is_busy_while_answering_and_frees_up_after_a_barge_in(tmp_path, monkeypatch):
    from jarvis.config import Config
    from jarvis.store import Store
    cfg = Config(timezone="America/Chicago", data_dir=tmp_path)
    j = agent.Jarvis(cfg, Store(cfg.db_path, cfg.timezone), apply_allowlist=False)

    async def fake(text):
        for w in ("one ", "two ", "three"):
            yield w
    monkeypatch.setattr(j, "_stream_unlocked", fake)

    async def go():
        seen = []
        async for chunk in j.stream("hi"):
            seen.append(j.busy)
        assert seen == [True, True, True] and not j.busy
        gen = j.stream("hi again")                    # "Hey Jarvis" mid-answer: stop listening early
        async for _ in gen:
            break
        assert j.busy
        del gen
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert not j.busy
        return "".join([c async for c in j.stream("and again")])
    assert asyncio.run(go()) == "one two three"


# --- the MCP server --------------------------------------------------------------------------

def _payload(res):
    sc = getattr(res, "structured_content", None) or getattr(res, "structuredContent", None)
    if sc is not None:
        return sc.get("result", sc)
    return json.loads(res.content[0].text)


def test_server_tools(bridge_path, host):
    srv = laptop_mcp.build_server()
    tools = {t.name: t for t in asyncio.run(srv.list_tools())}
    assert set(tools) == {"status", "run_task", "list_contacts", "listen"}
    assert _payload(asyncio.run(srv.call_tool("status", {})))["online"] is False
    off = _payload(asyncio.run(srv.call_tool("run_task", {"task": "open Notepad"})))
    assert off["ok"] is False
    host(ScriptedJarvis())
    on = _payload(asyncio.run(srv.call_tool("run_task", {"task": "open Notepad"})))
    assert on == {"ok": True, "summary": "Done, sir."}


def test_server_never_loads_settings(bridge_path):
    """The Claude app's server only needs the bridge: no settings.cfg, no Schoology."""
    code = ("import sys, jarvis.laptop_mcp as m; m.get_status(); m.send_task('open Notepad'); "
            "print(sorted(k for k in sys.modules if k in ('jarvis.config', 'jarvis.agent', 'jarvis.sync', "
            "'jarvis.sources.schoology_api')))")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60,
                         env={**os.environ, "PYTHONPATH": str(ROOT)})
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"


def test_server_starts_and_answers_over_stdio(bridge_path):
    """What the Claude app does: start `python -m jarvis.laptop_mcp` and call its tools."""
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(command=sys.executable, args=["-m", "jarvis.laptop_mcp"], cwd=str(ROOT),
                                   env={**os.environ, "PYTHONPATH": str(ROOT)})

    async def go():
        async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
            await s.initialize()
            names = {t.name for t in (await s.list_tools()).tools}
            st = _payload(await s.call_tool("status", {}))
            return names, st
    names, st = asyncio.run(asyncio.wait_for(go(), 60))
    assert names == {"status", "run_task", "list_contacts", "listen"}
    assert st["online"] is False and "isn't running" in st["summary"]


# --- contact names for the Phone panel ---------------------------------------------------------

VCF = "\r\n".join([
    'BEGIN:VCARD',
    'VERSION:2.1',
    'N:Smith;Jane;;;',
    'FN:Jane Smith',
    'TEL;CELL:+1 555 555 0100',
    'EMAIL;HOME:jane@example.com',
    'END:VCARD',
    'BEGIN:VCARD',
    'VERSION:2.1',
    'N;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:Mu=C3=B1oz;Jos=C3=A9;;;',
    'FN;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:Jos=C3=A9 Mu=C3=B1oz=',
    '=20Jr',
    'TEL;CELL:5555550101',
    'END:VCARD',
    'BEGIN:VCARD',
    'VERSION:3.0',
    'N:;Mum;;;',
    'TEL:5555550102',
    'END:VCARD',
    'BEGIN:VCARD',
    'VERSION:3.0',
    'FN:jane smith',
    'TEL:5555550103',
    'END:VCARD',
    'BEGIN:VCARD',
    'VERSION:3.0',
    'item1.FN:Coach\\, Brown',
    'END:VCARD',
    'BEGIN:VCARD',
    'VERSION:3.0',
    'FN:Alexandra Very',
    ' Long-Line',
    'END:VCARD',
    'BEGIN:VCARD',
    'VERSION:3.0',
    'TEL:5555550104',
    'END:VCARD',
]) + "\r\n"


@pytest.fixture
def contacts_path(tmp_path, monkeypatch):
    p = tmp_path / "contacts.vcf"
    monkeypatch.setenv("JARVIS_CONTACTS_FILE", str(p))
    return p


def test_contact_names_only_sorted_and_deduplicated(contacts_path):
    from jarvis.contacts import list_contacts
    contacts_path.write_text(VCF, encoding="utf-8")
    r = list_contacts()
    assert r == {"contacts": [{"name": n} for n in
                              ["Alexandra VeryLong-Line", "Coach, Brown", "Jane Smith", "José Muñoz Jr", "Mum"]]}
    flat = json.dumps(r)
    assert "555" not in flat and "@" not in flat                   # never numbers or emails


def test_contacts_capped_at_1000(contacts_path):
    from jarvis.contacts import list_contacts
    contacts_path.write_text("".join(f"BEGIN:VCARD\nFN:Person {i:04d}\nTEL:{i}\nEND:VCARD\n"
                                     for i in range(1500)), encoding="utf-8")
    names = [c["name"] for c in list_contacts()["contacts"]]
    assert len(names) == 1000 and names[0] == "Person 0000" and names == sorted(names)


def test_no_contacts_file_gives_an_empty_list_and_a_note(contacts_path):
    from jarvis.contacts import list_contacts
    r = list_contacts()
    if sys.platform == "darwin":                  # a Mac says to import from its Contacts app
        assert r["contacts"] == [] and "Import from Contacts" in r["note"]
    else:
        assert r["contacts"] == [] and "encrypted" in r["note"] and str(contacts_path) in r["note"]
    contacts_path.write_text("not a vcard", encoding="utf-8")
    r = list_contacts()
    assert r["contacts"] == [] and "no contact names" in r["note"]


def test_server_lists_contacts(contacts_path, bridge_path):
    srv = laptop_mcp.build_server()
    assert "list_contacts" in {t.name for t in asyncio.run(srv.list_tools())}
    empty = _payload(asyncio.run(srv.call_tool("list_contacts", {})))
    assert empty["contacts"] == [] and empty["note"]
    contacts_path.write_text(VCF, encoding="utf-8")
    full = _payload(asyncio.run(srv.call_tool("list_contacts", {})))
    assert [c["name"] for c in full["contacts"]][:2] == ["Alexandra VeryLong-Line", "Coach, Brown"]
    assert "note" not in full


# --- the Talk button: the laptop JARVIS listens with its own mic ---------------------------

class FakeEars:
    def __init__(self, blocked=False):
        self.wake, self.mic_blocked = threading.Event(), blocked


def test_talk_button_wakes_jarvis_like_hey_jarvis(bridge_path, loop):
    ears = FakeEars()
    h = bridge.BridgeHost(ScriptedJarvis(), loop, ears=ears).start()
    try:
        assert laptop_mcp.get_status()["voice"] is True
        r = laptop_mcp.start_listening()
        assert r == {"ok": True, "summary": "JARVIS is listening on the laptop. Speak now."}
        assert ears.wake.is_set()                             # the same switch "Hey Jarvis" flips
    finally:
        h.stop()


def test_talk_button_explains_when_jarvis_cannot_listen(bridge_path, loop):
    j = ScriptedJarvis()
    blocked = "macOS is blocking" if sys.platform == "darwin" else "Windows is blocking"
    for ears, word in ((None, "microphone"), (FakeEars(blocked=True), blocked)):
        h = bridge.BridgeHost(j, loop, ears=ears).start()
        try:
            assert laptop_mcp.get_status()["voice"] is False
            r = laptop_mcp.start_listening()
            assert r["ok"] is False and word in r["summary"]
        finally:
            h.stop()
    ears = FakeEars()
    j.busy = True                                             # in the middle of another request
    h = bridge.BridgeHost(j, loop, ears=ears).start()
    try:
        r = laptop_mcp.start_listening()
        assert r["ok"] is False and "busy" in r["summary"] and not ears.wake.is_set()
    finally:
        h.stop()


def test_listen_tool_is_offered_to_the_page():
    import asyncio as _a
    tools = {t.name: t for t in _a.run(laptop_mcp.build_server().list_tools())}
    assert {"status", "run_task", "list_contacts", "listen"} <= set(tools)
    assert tools["listen"].annotations.destructive_hint is False


def test_the_apps_own_quiet_task_keeps_its_format(host, loop):
    """The JARVIS app's Gmail summary: no Claude-app note, lines kept, not shown as a chat line."""
    class Hud:
        def __init__(self):
            self.seen = []

        def set(self, state, line=""):
            self.seen.append((state, line))
    hud = Hud()
    j = ScriptedJarvis(reply="Ann | Lunch | About lunch\nBob | Test | About Friday's test")
    h = host(j, hud=hud)
    r = asyncio.run_coroutine_threadsafe(h.run_task("list my unread email", quiet=True), loop).result(10)
    assert r["ok"] and r["summary"].count("\n") == 1
    assert j.prompts == ["list my unread email"]
    assert ("thinking", "") in hud.seen and not any("Claude app" in line for _, line in hud.seen)


def test_stopping_never_hangs_even_right_after_starting(bridge_path, loop):
    """stop() used to wait forever for a handshake when the accept thread had already ended."""
    import threading as _t

    def churn():
        for _ in range(30):
            bridge.BridgeHost(ScriptedJarvis(), loop).start().stop()
    th = _t.Thread(target=churn, daemon=True)
    th.start()
    th.join(20)
    assert not th.is_alive(), "BridgeHost.stop() hung"
