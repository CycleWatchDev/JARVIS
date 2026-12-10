"""Attacks on the Mac safety rules: every way found to text, send, delete or hide something from the
user's yes on a Mac. Each test is something that must NOT go through quietly. A real window lookup
is faked to say a harmless app (Finder or Notes) is in front, so the "can't tell, ask" net doesn't
hide a gap in the rule itself. Nothing here touches a real Mac, a real key or a real message."""
import itertools
import json
import math
import random
import string
import sys

import pytest

# Import first as the real OS (see test_macos_stage1.py).
import claude_agent_sdk  # noqa: F401
import jarvis.app  # noqa: F401
from jarvis import policy
from jarvis.platform import mac_control, mac_overlay
from jarvis.policy import ALLOW, CONFIRM, DENY, decide, describe

REAL_LOOKUP = policy.window_lookup          # before conftest swaps it for each test


@pytest.fixture
def mac(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    front = {"win": [("finder", "Downloads")]}
    monkeypatch.setattr(policy, "window_lookup", lambda loc=None: list(front["win"]))
    return front


def act(name, **args):
    return decide(f"mcp__mac__{name}", args).action


# ======================================================================= AppleScript that texts or calls

TEXTING_SCRIPTS = [
    'tell application "Messages" to send "hi" to buddy "+15550100"',
    'tell application "Messages.app" to send "hi" to participant "+15550100"',
    'tell application "/System/Applications/Messages.app" to activate',
    'tell application id "com.apple.MobileSMS" to send "hi" to buddy "x"',
    'tell application id "com.apple.iChat" to activate',
    'tell app "messages" to activate',
    'tell application  \n\t "Messages"\nsend "x" to buddy "y"\nend tell',
    'tell application "Mess" & "ages" to send "hi" to buddy "+15550100"',
    'tell application ("Mess" & "ages") to activate',
    'tell application "System Events" to tell process "Messages" to keystroke return',
    'run script "tell app \\"Messages\\" to send \\"hi\\" to buddy \\"x\\""',
    'do shell script "osascript -e \'tell app \\"Messages\\" to activate\'"',
    'do shell script "open sms:+15550100"',
    'do shell script "open \'imessage://+15550100\'"',
    'open location "sms:+15550100&body=hi"',
    'open location "imessage:+15550100"',
    'open location "facetime://+15550100"',
    'open location "facetime-audio:+15550100"',
    'open location "tel:+15550100"',
    'tell application "FaceTime" to activate',
    'tell application "Phone" to activate',
    'do shell script "open -a Messages"',
    'do shell script "open -b com.apple.MobileSMS"',
    'tell application "MESSAGES" to activate',
]


@pytest.mark.parametrize("script", TEXTING_SCRIPTS)
def test_applescript_that_texts_or_calls_is_refused(mac, script):
    assert act("AppleScript", script=script) == DENY, script


@pytest.mark.parametrize("script", [
    'display notification "Essay due" with title "JARVIS"',
    'tell application "Finder" to get name of every window',
    'tell application "Music" to playpause',
    'set volume output volume 40',
    'tell application "Safari" to get URL of front document',
    'tell application "Calendar" to get name of every calendar',
])
def test_ordinary_applescript_still_just_asks(mac, script):
    assert act("AppleScript", script=script) == CONFIRM


def test_a_long_applescript_never_hides_its_end_from_the_question(mac):
    padding = "-- tidy the desktop windows, nothing else\n" * 8
    script = padding + 'tell application "System Events" to keystroke "a" using command down'
    desc = describe("mcp__mac__AppleScript", {"script": script})
    assert "keystroke" in desc or "more" in desc, desc       # the yes is never for an unseen tail


# ======================================================================= keys that send or delete

MAC_SEND_OR_DELETE = ["return", "enter", "delete", "backspace", "forwarddelete", "del"]


def _spellings(mod):
    return [k for k, v in mac_control.MODIFIER_NAMES.items() if v == mod]


@pytest.mark.parametrize("key", MAC_SEND_OR_DELETE)
def test_every_spelling_of_send_and_delete_keys_asks(mac, key):
    mods = [[]] + [[m] for m in ("cmd", "shift", "alt", "ctrl")] + [["cmd", "shift"]]
    for combo in mods:
        for spelled in itertools.product(*[_spellings(m) for m in combo]):
            for keyname in (key, key.upper(), key.title()):
                keys = "+".join(list(spelled) + [keyname])
                mac_control.parse_combo(keys)                  # the Mac really would press it
                assert act("Shortcut", shortcut=keys) == CONFIRM, keys


def test_every_key_with_the_same_code_as_a_risky_one_asks(mac):
    risky_codes = {mac_control.KEYS[k] for k in MAC_SEND_OR_DELETE}
    for name, code in mac_control.KEYS.items():
        if code in risky_codes:
            assert act("Shortcut", shortcut=name) == CONFIRM, name
            assert act("Shortcut", shortcut="cmd+" + name) == CONFIRM, name


@pytest.mark.parametrize("keys", ["cmd+d", "command+shift+d", "⌘+d", "meta+shift+d", "super+d", "win+d"])
def test_dont_save_and_mail_send_ask(mac, keys):
    mac_control.parse_combo(keys)
    assert act("Shortcut", shortcut=keys) == CONFIRM, keys


def test_harmless_shortcuts_dont_ask(mac):
    for keys in ("cmd+c", "cmd+v", "cmd+tab", "escape", "down", "cmd+shift+t", "space", "tab"):
        assert act("Shortcut", shortcut=keys) == ALLOW, keys


# ======================================================================= typing control characters

@pytest.mark.parametrize("ch", ["\n", "\r", "\r\n", "\x03", "\u2028", "\u2029", "\x85"])
def test_typed_line_breaks_and_enter_characters_ask(mac, ch):
    assert act("Type", text=f"see you soon{ch}") == CONFIRM


@pytest.mark.parametrize("ch", ["\x7f", "\x08", "\x03", "", "", "\x1b", "\x00", "\x04", "\r"])
def test_the_mac_never_types_a_key_hidden_in_a_character(ch):
    """A Mac app reads some characters as keys: DEL (\\x7f) and BS (\\x08) are Delete (Mail: delete the
    selected message), \\x03 is Enter, \\uf7xx are arrow/function keys. Typed text never carries them."""
    posted = []

    class Q:
        def CGPreflightPostEventAccess(self):
            return True

        def CGEventCreateKeyboardEvent(self, src, code, down):
            return {"code": code, "down": down}

        def CGEventKeyboardSetUnicodeString(self, ev, n, s):
            ev["text"] = s

        def CGEventSetFlags(self, ev, flags):
            ev["flags"] = flags

        def CGEventPost(self, tap, ev):
            posted.append(ev)
    m = mac_control.MacInput(quartz=Q(), sleep=lambda s: None)
    m.type_text(f"ok{ch}go")
    typed = "".join(e.get("text", "") for e in posted)
    assert ch not in typed.replace("\r\n", "")
    assert "ok" in typed and "go" in typed
    if ch == "\r":                                       # a lone CR is a line break: Return, as asked for
        assert any(e.get("code") == 36 for e in posted)


def test_random_typing_never_slips_a_control_character_through():
    rnd = random.Random(7)
    alphabet = string.printable + "\x7f\x03\x08\x1b\u2028\u2029\x85éß漢🙂"
    posted = []

    class Q:
        CGPreflightPostEventAccess = staticmethod(lambda: True)
        CGEventCreateKeyboardEvent = staticmethod(lambda s, c, d: {"code": c})
        CGEventSetFlags = staticmethod(lambda ev, f: None)

        @staticmethod
        def CGEventKeyboardSetUnicodeString(ev, n, s):
            assert n == len(s.encode("utf-16-le")) // 2       # emoji count as two UTF-16 units
            ev["text"] = s

        CGEventPost = staticmethod(lambda tap, ev: posted.append(ev))
    m = mac_control.MacInput(quartz=Q(), sleep=lambda s: None)
    for _ in range(300):
        m.type_text("".join(rnd.choice(alphabet) for _ in range(rnd.randint(0, 60))))
    for ev in posted:
        for c in ev.get("text", ""):
            assert c == "\t" or (ord(c) >= 32 and c != "\x7f" and not 0xF700 <= ord(c) <= 0xF8FF
                                 and c not in "\u2028\u2029\x85"), repr(c)


# ======================================================================= clicks the pointer can't place

@pytest.mark.parametrize("loc", [[math.nan, 5], [5, math.inf], [-math.inf, 0], [True, 3], ["5", "6"],
                                 [1e308, 1e308], None, [], [1, 2, 3], "[nan, 1]"])
def test_a_click_at_a_strange_point_never_goes_ahead_unseen(monkeypatch, loc):
    """With the REAL Mac lookup: a point that isn't a real place on the screen never counts as known."""
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(policy, "window_lookup", REAL_LOOKUP)
    assert act("Click", loc=loc) == CONFIRM


def test_picture_to_screen_rejects_points_that_arent_numbers():
    shot = {"bbox": (0, 0, 1000, 800), "size": (1000, 800), "scale": 1.0}
    for loc in ([math.nan, 1], [1, math.inf], [True, 1], ["1", "1"], [1], None):
        assert mac_control.picture_to_screen(loc, shot) is None, loc


# ======================================================================= the hand outline never grows

def test_hand_box_never_grows_or_breaks_on_strange_points():
    rnd = random.Random(3)
    from types import SimpleNamespace as NS
    screen = NS(width=1512, height=982)
    for _ in range(2000):
        pts = [(rnd.choice([rnd.uniform(-5e3, 5e3), math.nan, math.inf, -math.inf, 0.0]),
                rnd.choice([rnd.uniform(-5e3, 5e3), math.nan, 1e300])) for _ in range(rnd.randint(0, 21))]
        box = mac_overlay.hand_box(pts, screen)
        if box is not None:
            l, t, w, h = box
            assert 0 < w and 0 < h and w * h <= mac_overlay.HAND_MAX_SHARE * 1512 * 982


# ======================================================================= texting on a Mac: the yes is for one text

def test_a_mac_text_is_sent_only_as_drafted():
    from jarvis.platform.mac_messages import MacMessages
    sent = []
    mm = MacMessages(runner=lambda cmd, **k: sent.append(cmd) or "")
    mm.draft("+15550100", "on my way")
    assert mm.drafted("on my way", "+15550100") is True
    for words, number in [("on my way!", "+15550100"), ("on my way", "+15550199"),
                          ("ON MY WAY", "+15550100"), ("on my way ", "+15550100"),
                          ("", "+15550100"), ("on my way​", "+15550100")]:
        assert mm.drafted(words, number) is False, (words, number)


def test_a_mac_text_is_sent_once():
    from jarvis.platform.mac_messages import MacMessages
    from jarvis.phone import PhoneError
    from types import SimpleNamespace as NS
    sent = []
    mm = MacMessages(runner=lambda cmd, **k: sent.append(cmd) or NS(returncode=0, stdout="sent", stderr=""))
    mm.draft("+15550100", "on my way")
    assert mm.send() is True
    with pytest.raises(PhoneError):
        mm.send()
    assert len(sent) == 1
    script = sent[0][2]
    assert sent[0][3:] == ["+15550100", "on my way"] and "on my way" not in script   # words ride in argv


def _literal_end(script: str, start: int) -> int:
    """Index just past the AppleScript string literal that starts at script[start] (a quote)."""
    assert script[start] == '"'
    i = start + 1
    while True:
        c = script[i]
        if c == "\\":
            i += 2
        elif c == '"':
            return i + 1
        else:
            i += 1


def _unescape(lit: str) -> str:
    out, i, body = [], 0, lit[1:-1]
    while i < len(body):
        if body[i] == "\\":
            out.append(body[i + 1])
            i += 2
        else:
            out.append(body[i])
            i += 1
    return "".join(out)


def test_notification_text_can_never_become_script(monkeypatch):
    """Random titles and messages full of quotes and backslashes: the script is always exactly
    `display notification "<text>" with title "<text>"`, and each text comes back out unchanged."""
    from jarvis.platform import mac
    rnd = random.Random(11)
    calls = []
    monkeypatch.setattr(mac, "run", lambda cmd, **k: calls.append(cmd))
    alphabet = string.printable + '"\\«»“”\x00\x1f\u2028'
    for _ in range(500):
        title = "".join(rnd.choice(alphabet) for _ in range(rnd.randint(0, 70)))
        body = "".join(rnd.choice(alphabet) for _ in range(rnd.randint(0, 300)))
        calls.clear()
        mac.notify(title, body)
        ((exe, flag, script),) = calls
        assert (exe, flag) == ("osascript", "-e")
        head, mid = "display notification ", " with title "
        assert script.startswith(head)
        a = _literal_end(script, len(head))
        assert script[a:a + len(mid)] == mid
        b = _literal_end(script, a + len(mid))
        assert b == len(script)                        # nothing after the title: no extra script
        assert "\n" not in script and "\r" not in script
        clean = lambda t: mac.re.sub(r"[\r\n\t\x00-\x1f]+", " ", t)      # noqa: E731
        assert _unescape(script[len(head):a]) == clean(body[:250])
        assert _unescape(script[a + len(mid):b]) == clean(title[:64])
    json.dumps(calls)
