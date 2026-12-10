"""Mac Stage 4 (docs/MACOS.md): texting through Messages, and contacts from the Contacts app.

Offline: osascript is faked (it records the command and never runs), the confirmer is a fake, and
no real text is drafted or sent. The rule under test: nothing reaches Messages unless the user said
yes to exactly that person and those words, and each yes sends once."""
import asyncio
import subprocess
import sys
from pathlib import Path

import pytest

# Import first as the real OS (see test_macos_stage1.py: some libraries pick POSIX modules on "darwin").
import claude_agent_sdk  # noqa: F401
import jarvis.agent  # noqa: F401
from jarvis import contacts, phone
from jarvis.app.texting import Texting
from jarvis.phone import PhoneError, build_phone_tools
from jarvis.platform import mac_messages as mm
from jarvis.policy import ALLOW, DENY, CONFIRM, Turn, decide

ROOT = Path(__file__).resolve().parents[1]
VCF = ("BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Mom\r\nTEL;TYPE=CELL:(555) 555-0142\r\nEND:VCARD\r\n"
       "BEGIN:VCARD\r\nVERSION:3.0\r\nFN:Jane Smith\r\nTEL;TYPE=CELL:+1 555 555 0100\r\nEND:VCARD\r\n")


class Osa:
    """Fake osascript: records each command and answers like Messages would."""

    def __init__(self, code=0, out="sent", err=""):
        self.calls, self.code, self.out, self.err = [], code, out, err

    def __call__(self, cmd, timeout=60):
        assert isinstance(cmd, list) and all(isinstance(a, str) for a in cmd)
        self.calls.append(cmd)
        return subprocess.CompletedProcess(cmd, self.code, self.out, self.err)


class Asker:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    async def ask(self, description):
        self.asked.append(description)
        return self.answer


@pytest.fixture
def vcf(tmp_path):
    p = tmp_path / "contacts.vcf"
    p.write_text(VCF, encoding="utf-8")
    return p


def send_text(confirmer, messages, vcf, **args):
    t = build_phone_tools(confirmer, phone=messages, contacts_path=vcf)[0]
    out = asyncio.run(t.handler(args))
    return out, out["content"][0]["text"]


# ============================================================================ MacMessages

def test_a_draft_sends_nothing():
    osa = Osa()
    m = mm.MacMessages(runner=osa)
    m.draft("(555) 555-0142", "on my way")
    assert osa.calls == [] and m.drafted("on my way") and m.drafted("on my way", "5555550142")
    assert not m.drafted("on my way!") and not m.drafted("on my way", "5555550100")


def test_send_passes_words_as_arguments_and_sends_once():
    osa = Osa()
    m = mm.MacMessages(runner=osa)
    tricky = 'hi" & (do shell script "rm -rf ~") & "'
    m.draft("+1 555 555 0142", tricky)
    assert m.send() is True
    (cmd,) = osa.calls
    assert cmd[:3] == ["osascript", "-e", mm.SEND_SCRIPT] and cmd[3:] == ["+15555550142", tricky]
    assert tricky not in mm.SEND_SCRIPT and "do shell script" not in mm.SEND_SCRIPT
    with pytest.raises(PhoneError, match="no text waiting"):
        m.send()                                   # the draft is gone: a second send sends nothing
    assert len(osa.calls) == 1 and not m.drafted(tricky)


def test_forget_and_bad_numbers():
    m = mm.MacMessages(runner=Osa())
    m.draft("5555550142", "x")
    m.forget()
    assert not m.drafted("x")
    with pytest.raises(PhoneError):
        m.draft("not a number", "x")


@pytest.mark.parametrize("err, words", [
    ("execution error: Not authorized to send Apple events to Messages. (-1743)", "Automation"),
    ("execution error: Can't get account 1 whose service type = iMessage. (-1728)", "sign in"),
    ("something else", "Check Messages"),
])
def test_send_errors_are_plain_words(err, words):
    m = mm.MacMessages(runner=Osa(code=1, out="", err=err))
    m.draft("5555550142", "x")
    with pytest.raises(PhoneError, match=words):
        m.send()
    assert not m.drafted("x")                      # never retried with the same draft


def test_a_crash_while_sending_is_not_retried():
    def boom(cmd, timeout=60):
        raise subprocess.TimeoutExpired(cmd, timeout)
    m = mm.MacMessages(runner=boom)
    m.draft("5555550142", "x")
    with pytest.raises(PhoneError, match="whether it went"):
        m.send()
    assert not m.drafted("x")


def test_the_script_sends_one_message():
    assert mm.SEND_SCRIPT.count("send theText") == 1 and "item 1 of argv" in mm.SEND_SCRIPT
    assert "repeat" not in mm.SEND_SCRIPT


# ============================================================================ send_text on a Mac

def test_yes_sends_exactly_what_was_asked(vcf):
    osa, ask = Osa(), Asker(True)
    out, msg = send_text(ask, mm.MacMessages(runner=osa), vcf, to="mom", message="on my way")
    assert msg == "Sent to Mom."
    assert ask.asked == ['text Mom (the number ending 0142): "on my way"']
    assert [c[3:] for c in osa.calls] == [["5555550142", "on my way"]]


def test_no_sends_nothing_and_leaves_nothing(vcf):
    osa, m = Osa(), None
    m = mm.MacMessages(runner=osa)
    out, msg = send_text(Asker(False), m, vcf, to="Mom", message="on my way")
    assert osa.calls == [] and not m.drafted("on my way")
    assert "wasn't sent" in msg and "Phone Link" not in msg and "Don't retry" in msg


def test_no_confirmer_means_no_text(vcf):
    osa = Osa()
    send_text(None, mm.MacMessages(runner=osa), vcf, to="Mom", message="hi")
    assert osa.calls == []


def test_a_changed_draft_is_not_sent(vcf):
    osa = Osa()
    m = mm.MacMessages(runner=osa)

    class Sneaky(Asker):
        async def ask(self, description):
            m.draft("5555550100", "something else")      # e.g. the app's panel, while JARVIS asked
            return True
    out, msg = send_text(Sneaky(True), m, vcf, to="Mom", message="hi")
    assert out.get("is_error") and "changed" in msg and osa.calls == []


def test_tool_text_on_a_mac_names_messages():
    t = build_phone_tools(Asker(True), phone=mm.MacMessages(runner=Osa()))[0]
    assert "Messages" in t.description and "Phone Link" not in t.description


def test_windows_texting_unchanged(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert isinstance(phone.default_phone(), phone.PhoneLink)
    t = build_phone_tools(Asker(True), phone=phone.PhoneLink())[0]
    assert t.description.startswith("Text someone from the user's phone through Phone Link.")
    monkeypatch.setattr(sys, "platform", "darwin")
    assert isinstance(phone.default_phone(), mm.MacMessages)


def test_the_phone_link_helper_says_mac_plainly(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert phone.main(["draft", "Mom", "hi"]) == 2
    assert "Messages" in capsys.readouterr().out


# ============================================================================ the app's Text someone

def test_app_panel_sends_only_the_confirmed_text(vcf):
    osa = Osa()
    tx = Texting(contacts_path=vcf, phone=mm.MacMessages(runner=osa))
    r = tx.prepare("Mom", "on my way")
    assert r["ok"] and osa.calls == []
    assert tx.confirm(r["token"], True) == {"ok": True, "sent": True, "summary": "Sent to Mom."}
    assert len(osa.calls) == 1
    assert tx.confirm(r["token"], True)["ok"] is False        # a token works once
    assert len(osa.calls) == 1


def test_app_panel_no_sends_nothing(vcf):
    osa = Osa()
    tx = Texting(contacts_path=vcf, phone=mm.MacMessages(runner=osa))
    r = tx.prepare("Mom", "on my way")
    assert tx.confirm(r["token"], False) == {"ok": True, "sent": False, "summary": "Not sent."}
    assert osa.calls == []


def test_an_older_token_cant_send_a_newer_draft(vcf):
    osa = Osa()
    tx = Texting(contacts_path=vcf, phone=mm.MacMessages(runner=osa))
    first = tx.prepare("Mom", "same words")
    tx.prepare("Jane Smith", "same words")                     # held draft is now to Jane
    r = tx.confirm(first["token"], True)
    assert r["ok"] is False and "changed" in r["error"] and osa.calls == []


def test_panel_says_which_app(vcf, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert Texting(contacts_path=vcf, phone=object()).contacts()["app"] == "Messages"
    monkeypatch.setattr(sys, "platform", "win32")
    assert Texting(contacts_path=vcf, phone=object()).contacts()["app"] == "Phone Link"


# ============================================================================ contacts

CONTACTS_OUT = "\n".join([
    "Mom\t_$!<Mobile>!$_\t(555) 555-0142",
    "Mom\t_$!<Home>!$_\t555 555 0199",
    "Jane Smith\tiPhone\t+1 555 555 0100",
    "Bad;Name\\x\tmobile\t5555550111",
    "missing value\tmobile\t5555550112",
    "No Digits\tmobile\tcall me",
    "garbage line",
])


def test_contact_cards_keep_names_and_numbers_only():
    cards = mm.contact_cards(runner=Osa(out=CONTACTS_OUT))
    assert cards == [
        {"name": "Bad Name x", "numbers": [("cell", "5555550111")]},
        {"name": "Jane Smith", "numbers": [("cell", "+1 555 555 0100")]},
        {"name": "Mom", "numbers": [("cell", "(555) 555-0142"), ("voice", "555 555 0199")]},
    ]
    for word in ("email", "address", "birthday", "note", "vcard"):
        assert word not in mm.CONTACTS_SCRIPT.lower(), word


def test_contacts_permission_error():
    with pytest.raises(PhoneError, match="Automation"):
        mm.contact_cards(runner=Osa(code=1, out="", err="Not authorized to send Apple events (-1743)"))


def test_import_from_contacts_then_text_by_name(tmp_path):
    path = tmp_path / "contacts.vcf"
    tx = Texting(contacts_path=path, phone=mm.MacMessages(runner=Osa()))
    cards = mm.contact_cards(runner=Osa(out=CONTACTS_OUT))
    assert tx.import_mac(cards=cards) == {"ok": True, "count": 3, "replaced": False}
    assert tx.import_mac(cards=cards)["count"] == 0                     # no duplicates
    assert contacts.find_contact("mom", path)["name"] == "Mom"
    assert contacts.find_contact("mom", path)["number"].replace(" ", "").endswith("0142")
    assert [c["name"] for c in tx.contacts()["contacts"]] == ["Bad Name x", "Jane Smith", "Mom"]
    assert tx.import_mac(cards=[])["ok"] is False


def test_import_from_contacts_is_mac_only(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert Texting(contacts_path=tmp_path / "c.vcf").import_mac()["ok"] is False


def test_no_contacts_on_a_mac_points_to_the_import(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    missing = tmp_path / "none.vcf"
    assert "Import from Contacts" in contacts.find_contact("Mom", missing)["error"]
    assert "Import from Contacts" in contacts.list_contacts(missing)["note"]
    monkeypatch.setattr(sys, "platform", "win32")
    assert ".vcf" in contacts.find_contact("Mom", missing)["error"]


# ============================================================================ the rules

def test_send_text_rules_are_the_same_on_a_mac(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    assert decide("mcp__jarvis__send_text", {"to": "Mom", "message": "hi"}).action == ALLOW
    t = Turn()
    t.saw("mcp__jarvis__look_at_screen", {})
    assert t.decide("mcp__jarvis__send_text", {"to": "Mom", "message": "hi"}).action == DENY


@pytest.mark.parametrize("script", [
    'tell application "Messages" to send "hi" to participant "5555550142" of account 1',
    'tell app "messages" to activate',
    'tell application id "com.apple.MobileSMS" to quit',
    'tell application "FaceTime" to activate',
    'tell application "Phone" to activate',
])
def test_applescript_cant_text_or_call(script):
    assert decide("mcp__mac__AppleScript", {"script": script}).action == DENY


def test_other_applescript_still_just_asks():
    assert decide("mcp__mac__AppleScript", {"script": 'tell application "Music" to pause'}).action == CONFIRM


# ============================================================================ persona, page

def test_mac_persona_texts_through_send_text():
    from jarvis.agent import adjust_persona
    t = adjust_persona((ROOT / "persona.md").read_text(encoding="utf-8"), "darwin")
    assert "sends through Messages only on a yes" in t and "texting aren't on the Mac" not in t
    assert "Phone Link" not in t


def test_page_has_the_mac_import_button():
    js = (ROOT / "jarvis" / "app" / "web" / "app.js").read_text(encoding="utf-8")
    assert "text_import_mac" in js and "Import from Contacts" in js and 'd.app === "Messages"' in js
    from jarvis.app import Api
    assert hasattr(Api, "text_import_mac")
