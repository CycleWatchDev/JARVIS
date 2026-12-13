"""'Show me' mode (overlay.py, point_on_screen) and the safety log (safety_log.py, the Safety page).
Offline: a fake overlay and a fake screen; nothing is drawn, opened or sent."""
import asyncio

import pytest

from jarvis.overlay import MAX_LABEL, to_screen
from jarvis.policy import ALLOW, CONFIRM, DENY, Turn, decide
from jarvis.safety_log import SafetyLog
from jarvis.store import Store

J = "mcp__jarvis__"


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "x.db", "America/Chicago")


class FakeOverlay:
    def __init__(self, showing=False):
        self.shown, self.showing, self.cleared = [], showing, 0

    def show(self, bbox, marks, seconds=15):
        self.shown.append((bbox, marks, seconds))

    def clear(self):
        self.cleared += 1
        was, self.showing = self.showing, False
        return was


def tools(store, **kw):
    from jarvis.systools import build_system_tools
    return {t.name: t for t in build_system_tools(store, **kw)}


def call(t, **args):
    return asyncio.run(t.handler(args))


# --- pointing ----------------------------------------------------------------------------------

def test_a_spot_in_the_picture_becomes_a_spot_on_the_screen():
    # a 2880x1800 screen to the right of the main one, seen as a 1568x980 picture
    m = to_screen({"x": 784, "y": 490, "w": 100, "h": 50, "label": "Submit"}, (1568, 980), (1920, 0, 4800, 1800))
    assert (m["x"], m["y"]) == (1440, 900) and (m["w"], m["h"]) == (184, 92) and m["label"] == "Submit"


def test_marks_stay_on_the_picture_and_labels_stay_short():
    m = to_screen({"x": -50, "y": 99999, "label": "x" * 500}, (1568, 980), (0, 0, 1568, 980))
    assert (m["x"], m["y"]) == (0, 980) and len(m["label"]) == MAX_LABEL and m["w"] == m["h"] == 0


def test_pointing_needs_a_look_first(store):
    ov = FakeOverlay()
    out = call(tools(store, overlay=ov, last_shot={})["point_on_screen"], marks=[{"x": 1, "y": 2}])
    assert "look_at_screen" in out["content"][0]["text"] and ov.shown == []


def test_pointing_draws_where_the_picture_was(store):
    ov, shot = FakeOverlay(), {"bbox": (0, 0, 2880, 1800), "size": (1568, 980)}
    t = tools(store, overlay=ov, last_shot=shot)["point_on_screen"]
    out = call(t, marks=[{"x": 100, "y": 200, "label": "Open an app"}, {"x": 784, "y": 490}], seconds=8)
    (bbox, marks, seconds), = ov.shown
    assert bbox == (0, 0, 2880, 1800) and seconds == 8
    assert marks[0] == {"x": 184, "y": 367, "w": 0, "h": 0, "label": "Open an app"}
    assert "2 marks" in out["content"][0]["text"]


def test_pointing_accepts_marks_sent_as_text_and_ignores_broken_ones(store):
    ov, shot = FakeOverlay(), {"bbox": (0, 0, 100, 100), "size": (100, 100)}
    t = tools(store, overlay=ov, last_shot=shot)["point_on_screen"]
    call(t, marks='[{"x": 10, "y": 20, "label": "here"}, {"label": "no spot"}]')
    assert [m["label"] for m in ov.shown[0][1]] == ["here"]
    assert "at least one" in call(t, marks="not json")["content"][0]["text"]


def test_looking_again_clears_the_old_marks_first(store):
    ov = FakeOverlay(showing=True)
    t = tools(store, overlay=ov, screen=lambda: ("QUJD", 10, 10))["look_at_screen"]
    out = call(t)
    assert ov.cleared == 1 and out["content"][0]["type"] == "image"


def test_capture_remembers_where_the_picture_came_from():
    from PIL import Image
    from jarvis import screen
    screen.capture(grab=lambda bbox: Image.new("RGB", (3000, 2000)), monitor=lambda: (-3000, 0, 0, 2000))
    assert screen.last == {"bbox": (-3000, 0, 0, 2000), "size": (1568, 1045)}


def test_pointing_is_allowed_even_after_looking_at_the_screen():
    assert decide(J + "point_on_screen", {"marks": []}).action == ALLOW
    t = Turn()
    t.saw(J + "look_at_screen", {})
    assert t.decide(J + "point_on_screen", {"marks": [{"x": 1, "y": 1}]}).action == ALLOW


def test_the_screen_button_asks_jarvis_to_point():
    from jarvis.app import SCREEN_HELP
    assert "point_on_screen" in SCREEN_HELP


# --- the safety log ----------------------------------------------------------------------------

def test_log_records_and_sums_up(store):
    log = SafetyLog(store)
    log.request = "summarize my email"
    log.record("refused", "send message to coach@school.org via Gmail", "sends after reading outside content",
               "an email")
    log.record("approved", "delete file notes.txt", "deletes need a yes")
    log.record("declined", "run PowerShell: Get-Date", request="what time is it")
    log.record("nonsense", "ignored")
    for _ in range(5):
        log.checked()
    items = log.items()
    assert [i["kind"] for i in items] == ["declined", "approved", "refused"]
    assert items[2]["request"] == "summarize my email" and items[2]["tainted"] == "an email"
    assert items[0]["request"] == "what time is it"
    assert log.summary() == {"refused": 1, "approved": 1, "declined": 1, "after_outside": 1, "checked": 5,
                             "allowed": 0, "stopped": 0}


def test_log_keeps_secrets_out(store, monkeypatch):
    monkeypatch.setenv("SCHOOLOGY_ICAL_URL", "webcal://x.schoology.com/calendar/feed/ical/1234567890/abcdefSECRET/ical.ics")
    log = SafetyLog(store)
    log.record("refused", "open https://x.schoology.com/calendar/feed/ical/1234567890/abcdefSECRET/ical.ics",
               "private calendar link", request="type my card 4111 1111 1111 1111 please")
    it = log.items()[0]
    blob = " ".join(str(v) for v in it.values())
    assert "abcdefSECRET" not in blob and "1234567890" not in blob
    assert "4111" not in blob and "[number hidden]" in it["request"]


def test_log_is_capped(store, monkeypatch):
    from jarvis import safety_log
    monkeypatch.setattr(safety_log, "MAX_ROWS", 5)
    log = SafetyLog(store)
    for i in range(9):
        log.record("refused", f"thing {i}")
    assert [i["what"] for i in log.items()] == [f"thing {i}" for i in range(8, 3, -1)]


class Asker:
    def __init__(self, answer, store):
        self.answer, self.journal = answer, SafetyLog(store)

    async def ask(self, description):
        return self.answer


def test_permission_handler_writes_the_log(store, monkeypatch):
    monkeypatch.setenv("JARVIS_CONNECTORS", "all")
    from jarvis.agent import make_permission_handler
    yes = Asker(True, store)
    yes.journal.request = "clean up my drafts"
    turn = Turn()
    h = make_permission_handler(yes, log=lambda *a: None, turn=turn)
    run = lambda tool, args: asyncio.run(h(tool, args, None))
    run(J + "now", {})                                                   # allowed: only counted
    run("mcp__windows__FileSystem", {"mode": "delete", "path": "a.txt"})  # asks -> yes
    run("mcp__claude_ai_Shop__checkout_cart", {})                        # money: refused
    turn.saw("WebFetch", {"url": "https://x.example"})
    run("mcp__claude_ai_Gmail__send_message", {"to": "a@b.c"})            # after a web page: refused
    items = SafetyLog(store).items()
    assert [i["kind"] for i in items] == ["refused", "refused", "approved"]
    assert items[0]["tainted"] == "a web page" and items[0]["request"] == "clean up my drafts"
    assert "a.txt" in items[2]["what"]
    assert SafetyLog(store).summary()["checked"] == 4

    no = Asker(False, store)
    asyncio.run(make_permission_handler(no, log=lambda *a: None, turn=Turn())(
        "mcp__windows__FileSystem", {"mode": "delete", "path": "b.txt"}, None))
    assert SafetyLog(store).items()[0]["kind"] == "declined"


def test_texts_are_logged_without_their_wording(store, tmp_path):
    from jarvis.phone import build_phone_tools
    from tests.test_phone import VCF, FakePhone
    vcf = tmp_path / "contacts.vcf"
    vcf.write_text(VCF, encoding="utf-8")
    t = build_phone_tools(Asker(False, store), phone=FakePhone(), contacts_path=vcf)[0]
    asyncio.run(t.handler({"to": "Mom", "message": "the secret plan is pizza"}))
    it = SafetyLog(store).items()[0]
    assert it["kind"] == "declined" and it["what"] == "text Mom" and "pizza" not in str(it)


def test_build_options_gives_the_confirmer_a_log(tmp_path):
    from jarvis import agent
    from jarvis.config import Config
    cfg = Config(data_dir=tmp_path, timezone="America/Chicago")
    c = agent.Confirmer()
    agent.build_options(cfg, Store(cfg.db_path, cfg.timezone), confirmer=c)
    assert isinstance(c.journal, SafetyLog)


def test_app_safety_api(store):
    from jarvis.app import Api
    from jarvis.tasks import Planner

    class UI:
        planner = Planner(store)
    api = Api.__new__(Api)
    api._ui = UI()
    SafetyLog(store).record("refused", "buy something", "money is never moved")
    r = api.safety_log()
    assert r["ok"] and r["items"][0]["what"] == "buy something" and r["summary"]["refused"] == 1
    UI.planner = None
    assert not api.safety_log()["ok"]
    from jarvis.app import WEB
    js = (WEB / "app.js").read_text(encoding="utf-8")
    assert '["safety", "Safety"' in js and "renderSafety(body)" in js
    import re
    panels = re.findall(r'\["(\w+)", "[^"]+", "[^"]*"\]', js)
    icons = set(re.findall(r"^    (\w+): '<", js, re.M))
    assert panels and not [p for p in panels if p not in icons]       # every sidebar button has an icon
