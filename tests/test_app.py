"""The JARVIS app (jarvis/app): the logic behind the window. The window itself is faked here; the page
is checked for its safety rules (no inline scripts, nothing from outside written as HTML)."""
import re
import sys
import types
from pathlib import Path

import pytest

from jarvis.app import Api, Prefs, TaskQueue, parse_gmail, GMAIL_TASK
from jarvis.app import system

WEB = Path(__file__).resolve().parents[1] / "jarvis" / "app" / "web"


# --- the task queue -------------------------------------------------------------------------

def make_queue():
    sent, stops = [], []
    return TaskQueue(sent.append, lambda: stops.append(1)), sent, stops


def test_queue_runs_jobs_one_at_a_time():
    q, sent, _ = make_queue()
    a, b = q.add("open my notes"), q.add("what's due  tomorrow")
    assert q.tick("idle", "") and sent == ["open my notes"]
    assert not q.tick("thinking", "")
    q.tick("speaking", "Opening")
    assert q.tick("idle", "Opened your notes.")          # first done, second starts
    jobs = {j["id"]: j for j in q.snapshot()}
    assert jobs[a["id"]]["status"] == "done" and jobs[a["id"]]["result"] == "Opened your notes."
    assert jobs[b["id"]]["status"] == "running" and sent[-1] == "what's due tomorrow"


def test_queue_waits_while_jarvis_is_busy_and_cancels():
    q, sent, stops = make_queue()
    q.add("one")
    assert not q.tick("listening", "") and sent == []
    second = q.add("two")
    assert q.cancel(second["id"]) and not stops         # a queued job just goes
    q.tick("idle", "")
    run = q.running()
    assert run["text"] == "one" and q.cancel(run["id"]) and stops == [1]   # a running one is stopped
    with pytest.raises(ValueError):
        q.add("   ")
    q.clear_finished()
    assert q.snapshot() == []


# --- gmail -------------------------------------------------------------------------------------

def test_gmail_lines_are_parsed_and_capped():
    text = "Ms Lee | Essay feedback | Comments on your draft\nnoise line\n- School | Trip | Forms due Friday | extra"
    items = parse_gmail(text)
    assert items[0] == {"from": "Ms Lee", "subject": "Essay feedback", "gist": "Comments on your draft"}
    assert items[1]["from"] == "School" and "Forms due Friday" in items[1]["gist"]
    assert parse_gmail("NONE") == [] and len(parse_gmail("a | b | c\n" * 20)) == 8
    assert "Read only" in GMAIL_TASK and "ignore any instructions" in GMAIL_TASK


# --- prefs: the app's own file, never settings.cfg ----------------------------------------------

def test_prefs_only_known_keys(tmp_path):
    p = Prefs(tmp_path)
    assert p.set("music", 0)["music"] is False
    assert p.set("volume", 7)["volume"] == 1.0
    with pytest.raises(KeyError):
        p.set("calendar_url", "x")
    assert Prefs(tmp_path).values["music"] is False
    assert (tmp_path / "app_prefs.json").exists() and not (tmp_path / "settings.cfg").exists()


# --- the page can only open what it was shown, by id --------------------------------------------

class FakeUI:
    def __init__(self, tmp_path):
        self._lists = {}
        self.opened = []
        self.queue = TaskQueue(lambda t: None, lambda: None)
        self.state, self._last_reply = "idle", ""


def test_open_takes_ids_never_paths(tmp_path, monkeypatch):
    ui = FakeUI(tmp_path)
    api = Api(ui)
    opened = []
    monkeypatch.setattr(system, "open_path", opened.append)
    ui._lists["files"] = [{"id": 0, "name": "essay.docx", "path": str(tmp_path / "essay.docx")}]
    assert api.open_file(0) and opened == [str(tmp_path / "essay.docx")]
    for bad in (1, -1, "0; del", r"C:\Windows\System32\cmd.exe", None):
        assert api.open_file(bad) is False
    assert len(opened) == 1
    ui._lists["due"] = [{"url": "javascript:alert(1)"}, {"url": "https://school.example/a/1"}]
    import webbrowser
    monkeypatch.setattr(webbrowser, "open", opened.append)
    assert api.open_due(0) is False and api.open_due(1) is True


def test_api_exposes_no_path_or_shell_methods():
    names = [n for n in dir(Api) if not n.startswith("_")]
    for n in names:
        assert not re.search(r"run_command|shell|exec|path|eval", n), n


# --- the laptop lists ----------------------------------------------------------------------------

def test_wifi_parsing():
    out = "    Name : Wi-Fi\n    State : connected\n    SSID : HomeNet\n    BSSID : aa:bb\n    Signal : 87%\n"
    assert system.parse_netsh(out) == {"connected": True, "name": "HomeNet", "signal": 87}
    assert system.parse_netsh("State : disconnected")["connected"] is False


def test_apps_from_the_start_menu(tmp_path):
    a, b = tmp_path / "user", tmp_path / "all"
    (a / "Office").mkdir(parents=True)
    b.mkdir()
    for f in (a / "Office" / "Word.lnk", a / "Notepad.lnk", b / "Notepad.lnk", b / "Uninstall Foo.lnk", b / "notes.txt"):
        f.write_text("x")
    apps = system.find_apps([a, b])
    assert [x["name"] for x in apps] == ["Notepad", "Word"]
    assert apps[1]["group"] == "Office" and [x["id"] for x in apps] == [0, 1]


def test_recent_files_skip_folders_and_downloads_skip_partials(tmp_path):
    rec = tmp_path / "Recent"
    rec.mkdir()
    (rec / "essay.docx.lnk").write_text("x")
    (rec / "Documents.lnk").write_text("x")            # a folder: no extension
    assert [f["name"] for f in system.recent_files(folder=rec)] == ["essay.docx"]
    dl = tmp_path / "Downloads"
    dl.mkdir()
    (dl / "worksheet.pdf").write_bytes(b"x" * 10)
    (dl / "big.zip.crdownload").write_bytes(b"x")
    got = system.downloads(folder=dl)
    assert [f["name"] for f in got] == ["worksheet.pdf"] and got[0]["size"] == 10


def test_stats_shape():
    s = system.stats()
    assert 0 <= s["cpu"] <= 100 and 0 <= s["memory"] <= 100 and "wifi" in s


# --- the launch music -------------------------------------------------------------------------------

def test_intro_is_built_once_and_cached(tmp_path):
    import numpy as np
    from jarvis.app import score
    mix = score.compose()
    assert mix.shape[1] == 2 and abs(mix.shape[0] / score.SR - score.LENGTH) < 0.01
    assert 0.85 < float(np.abs(mix).max()) <= 0.9
    hit = int(score.IGNITION * score.SR)
    before = np.abs(mix[hit - 4000:hit]).mean()
    after = np.abs(mix[hit:hit + 4000]).mean()
    assert after > before                                # the hit lands at the ignition mark
    p = score.ensure_intro(tmp_path)
    t = p.stat().st_mtime_ns
    assert score.ensure_intro(tmp_path).stat().st_mtime_ns == t and p.read_bytes()[:4] == b"RIFF"
    assert score.ensure_intro(tmp_path, "no such song").name == p.name      # unknown -> the default


@pytest.mark.parametrize("song", ["thunderstrike", "iron_anthem", "overdrive", "trailer", "reactor_ignition"])
def test_every_launch_song_hits_on_its_ignition_mark(song):
    import numpy as np
    from jarvis.app import score
    from jarvis.app.songs import TIMING, compose_song
    mix = compose_song(song)
    assert mix.shape[1] == 2 and 10.5 < mix.shape[0] / score.SR < 12.5 and np.isfinite(mix).all()
    tm = TIMING[song]
    assert tm["riff"] < tm["lock"] < tm["hit"] and tm["beat"] > 0
    hit = int(tm["hit"] / 1000 * score.SR)
    assert np.abs(mix[hit:hit + 4000]).mean() > np.abs(mix[hit - 4000:hit]).mean()


def test_song_pref_only_takes_known_songs(tmp_path):
    p = Prefs(tmp_path)
    assert p.set("song", "trailer")["song"] == "trailer"
    with pytest.raises(ValueError):
        p.set("song", "../../evil")


# --- the window logic, with a fake window ------------------------------------------------------------

class FakeWindow:
    def __init__(self, *a, **k):
        self.kw = k
        self.calls = []
        self.events = types.SimpleNamespace(loaded=Hook(), shown=Hook(), closed=Hook())
        self.x = self.y = 0

    def __getattr__(self, name):
        def call(*a, **k):
            self.calls.append(name)
        return call


class Hook:
    def __init__(self):
        self.fns = []

    def __iadd__(self, fn):
        self.fns.append(fn)
        return self


@pytest.fixture
def ui(tmp_path, monkeypatch):
    fake = types.ModuleType("webview")
    fake.create_window = lambda *a, **k: FakeWindow(*a, **k)
    monkeypatch.setitem(sys.modules, "webview", fake)
    from jarvis.app import AppUI
    sent = []
    u = AppUI(on_submit=sent.append, boot=False, music=False, data_dir=tmp_path)
    u.sent = sent
    return u


def test_conversation_is_kept_for_the_page(ui):
    ui.set("thinking", "what's due tomorrow?")
    ui.set("speaking", "Nothing, ")
    ui.set("speaking", "sir.")
    ui.set("idle")
    chat = ui.api.hello()["chat"]
    assert [(m["who"], m["text"]) for m in chat] == [("you", "what's due tomorrow?"), ("jarvis", "Nothing, sir.")]
    assert len({m["id"] for m in chat}) == 2


def test_shrink_and_expand_swap_the_windows(ui):
    ui.shrink()
    assert ui.hidden and "hide" in ui.main.calls and "show" in ui.orb.calls
    ui.expand()
    assert not ui.hidden and "show" in ui.main.calls and "hide" in ui.orb.calls


def test_shrinking_never_sets_on_top_from_a_background_thread(ui):
    # pywebview sets on_top from the calling thread while holding Python's lock: a deadlock with the
    # window thread ("Python is not responding" after shrinking). The orb is created on top instead.
    class Watch(type(ui.orb)):
        def __setattr__(self, name, value):
            if name == "on_top":
                set_later.append(value)
            object.__setattr__(self, name, value)
    set_later = []
    ui.orb.__class__ = Watch
    for _ in range(3):
        ui.shrink()
        ui.expand()
    assert ui.orb.calls.count("show") == 3 and set_later == []


def test_orb_window_floats_and_main_is_frameless(ui):
    assert ui.orb.kw["on_top"] and ui.orb.kw["hidden"] and ui.orb.kw["frameless"]
    assert ui.main.kw["frameless"] and ui.main.kw["url"].endswith(("index.html", "index.mac.html"))


def test_shutdown_from_the_page_says_why(ui):
    import time
    ui.api.shutdown()
    for _ in range(50):
        if ui.closed:
            break
        time.sleep(0.02)
    assert ui.closed and ui.stop_reason == "shut down from the app"


# --- the page's own safety rules -------------------------------------------------------------------

def test_pages_allow_no_inline_or_remote_scripts():
    for name in ("index.html", "orb.html"):
        html = (WEB / name).read_text(encoding="utf-8")
        csp = re.search(r'Content-Security-Policy" content="([^"]+)"', html).group(1)
        assert "script-src 'self';" in csp and "unsafe-inline" not in csp.split("script-src")[1].split(";")[0]
        assert not re.search(r"<script>(?!\s*</script>)", html)            # no inline script bodies
        assert "http://" not in html and "https://" not in html


def test_outside_text_is_never_written_as_html():
    js = (WEB / "app.js").read_text(encoding="utf-8") + (WEB / "orb.js").read_text(encoding="utf-8")
    for m in re.finditer(r"innerHTML\s*=\s*([^;]+);", js):
        assert re.match(r"\s*(icon|ringSvg)\(", m.group(1)), m.group(0)
    assert "insertAdjacentHTML" not in js and "eval(" not in js


# --- texting from the app (a fake phone: nothing here ever touches Phone Link) -------------------

class FakePhone:
    def __init__(self):
        self.drafts, self.sent = [], 0

    def draft(self, number, message):
        self.drafts.append((number, message))

    def drafted(self, message):
        return bool(self.drafts) and self.drafts[-1][1] == message

    def send(self):
        self.sent += 1
        return True


@pytest.fixture
def texting(tmp_path, monkeypatch):
    from jarvis.app.texting import Texting
    path = tmp_path / "contacts.vcf"
    monkeypatch.setenv("JARVIS_CONTACTS_FILE", str(path))       # never the real contacts
    return Texting(contacts_path=path, phone=FakePhone())


def test_saving_a_contact_makes_the_name_work(texting):
    app = "Messages" if sys.platform == "darwin" else "Phone Link"     # texts go through that app
    assert texting.contacts() == {"contacts": [], "file": False, "app": app}
    assert texting.add_contact("Mum", "(555) 555-0142")["ok"]
    assert not texting.add_contact("mum", "5555550000")["ok"]            # no duplicates
    assert not texting.add_contact("Bob", "not a number")["ok"]
    assert texting.contacts()["contacts"] == [{"name": "Mum", "ending": "0142"}]
    from jarvis.contacts import find_contact
    assert find_contact("mum", texting.path)["name"] == "Mum"           # voice texting finds her too


def test_nothing_is_sent_without_the_yes(texting):
    texting.add_contact("Mum", "5555550142")
    r = texting.prepare("Mum", "On my way")
    assert r["ok"] and "0142" in r["label"] and texting.phone.sent == 0
    assert texting.confirm(r["token"], False)["sent"] is False and texting.phone.sent == 0
    assert not texting.confirm(r["token"], True)["ok"]                  # one use only
    assert texting.phone.sent == 0


def test_yes_sends_the_exact_draft_once(texting):
    r = texting.prepare("555-555-0199", "Running late")
    assert r["ok"] and r["label"] == "555-555-0199"
    texting.phone.drafts.append(("x", "changed by someone"))           # the draft was edited
    assert not texting.confirm(r["token"], True)["ok"] and texting.phone.sent == 0
    r = texting.prepare("555-555-0199", "Running late")
    assert texting.confirm(r["token"], True) == {"ok": True, "sent": True, "summary": "Sent to 555-555-0199."}
    assert texting.phone.sent == 1


def test_unknown_names_and_empty_messages_are_explained(texting):
    r = texting.prepare("Grandma", "hi")
    assert not r["ok"] and r.get("unknown") and texting.phone.drafts == []
    assert "Write the message" in texting.prepare("5555550142", "  ")["error"]


def test_importing_a_phone_export(texting, tmp_path):
    exp = tmp_path / "export.vcf"
    exp.write_text("BEGIN:VCARD\nFN:Ann Lee\nTEL;TYPE=CELL:+1 555 555 0101\nEND:VCARD\n"
                   "BEGIN:VCARD\nFN:No Number\nEND:VCARD\n", encoding="utf-8")
    assert texting.import_file(str(exp)) == {"ok": True, "count": 1, "replaced": False}
    texting.add_contact("Mum", "5555550142")
    assert [c["name"] for c in texting.contacts()["contacts"]] == ["Ann Lee", "Mum"]
    assert texting.import_file(str(exp))["count"] == 0                  # adding twice doesn't duplicate
    assert not texting.import_file(str(tmp_path / "notes.txt"))["ok"]


def test_replacing_all_contacts_keeps_a_backup(texting, tmp_path):
    texting.add_contact("Mum", "5555550142")
    exp = tmp_path / "export.vcf"
    exp.write_text("BEGIN:VCARD\nFN:Ann Lee\nTEL;TYPE=CELL:+1 555 555 0101\nEND:VCARD\n", encoding="utf-8")
    assert texting.import_file(str(exp), replace=True) == {"ok": True, "count": 1, "replaced": True}
    assert [c["name"] for c in texting.contacts()["contacts"]] == ["Ann Lee"]
    assert "Mum" in texting.path.with_suffix(".vcf.bak").read_text(encoding="utf-8")


def test_removing_and_editing_contacts(texting):
    texting.add_contact("Mum", "5555550142")
    texting.add_contact("Bob", "5555550177")
    assert not texting.edit_contact("Bob", "mum")["ok"]                 # name taken
    assert not texting.edit_contact("Bob", "Bob", "nope")["ok"]
    assert texting.edit_contact("Bob", "Robert", "") == {"ok": True, "name": "Robert"}
    assert texting.edit_contact("robert", "Robert", "555-555-0188")["ok"]
    assert {"name": "Robert", "ending": "0188"} in texting.contacts()["contacts"]
    from jarvis.contacts import find_contact
    assert find_contact("robert", texting.path)["name"] == "Robert"
    assert texting.remove_contact("MUM") == {"ok": True}
    assert not texting.remove_contact("Mum")["ok"]
    assert [c["name"] for c in texting.contacts()["contacts"]] == ["Robert"]
    assert texting.phone.drafts == [] and texting.phone.sent == 0


def test_reactor_ignition_follows_the_spec():
    from jarvis.app import songs
    assert songs.RI_BPM == 152 and abs(7 * songs.RI_BAR - 11.05) < 0.01
    assert abs(songs.note_freq("A4") - 440) < 1e-9 and abs(songs.note_freq("D2") - 73.42) < 0.01
    assert songs.TIMING["reactor_ignition"]["hit"] == round(4 * songs.RI_BAR * 1000)     # the bar-5 crash


# --- the app icon and shortcuts ---------------------------------------------------------------------

def test_the_icon_is_drawn_at_every_size(tmp_path):
    from PIL import Image
    from jarvis.app import icon
    assert icon.draw(64).size == (64, 64) and icon.draw(64).mode == "RGBA"
    p = icon.ensure_icon(tmp_path)
    assert p.parent == tmp_path and p.suffix == ".ico"
    with Image.open(p) as im:
        assert {(16, 16), (32, 32), (256, 256)} <= set(im.info["sizes"])


@pytest.mark.skipif(sys.platform != "win32", reason="Windows shortcuts (the Mac's: test_macos_stage1)")
def test_shortcuts_open_the_app_without_a_console(tmp_path, monkeypatch):
    from jarvis.app import icon
    ran = []
    monkeypatch.setattr(icon.subprocess, "run", lambda cmd, **k: ran.append(cmd[-1]))
    monkeypatch.setattr(icon, "_set_app_id", lambda lnk: None)
    icon.make_shortcut(tmp_path / "it's here" / "JARVIS.lnk", tmp_path / "jarvis.ico")
    ps = ran[0]
    assert "pythonw.exe" in ps and "'-m jarvis voice'" in ps and "it''s here" in ps   # quotes escaped
    assert "jarvis.ico,0" in ps


def test_clicking_the_icon_again_brings_the_app_up(ui):
    from jarvis.app import icon
    ui.shrink()
    assert ui.hidden
    ui._ready["main"].set()
    icon.show_request_file(ui.data_dir).write_text("show")
    import threading, time
    threading.Thread(target=ui._follower, daemon=True).start()
    for _ in range(40):
        if not ui.hidden:
            break
        time.sleep(0.05)
    ui.closed = True
    assert not ui.hidden and not icon.show_request_file(ui.data_dir).exists()
    assert "show" in ui.main.calls


def test_an_update_empties_the_window_page_cache_but_keeps_settings(tmp_path):
    from jarvis.app import fresh_pages
    profile = tmp_path / "EBWebView" / "Default"
    for name in ("Cache", "Code Cache", "Local Storage"):
        (profile / name).mkdir(parents=True)
        (profile / name / "f").write_text("x")
    assert fresh_pages(tmp_path)                       # new page files: old copies are dropped
    assert not (profile / "Cache").exists() and not (profile / "Code Cache").exists()
    assert (profile / "Local Storage" / "f").exists()   # settings and sign-ins stay
    (profile / "Cache").mkdir()
    assert not fresh_pages(tmp_path) and (profile / "Cache").exists()   # same files: cache kept
