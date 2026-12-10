"""send_text: texting through Phone Link without the AI clicking. Offline: a fake Phone Link and a
fake confirmer; nothing is opened or sent."""
import asyncio
import json

import pytest

from jarvis.phone import PhoneError, build_phone_tools, normalize_number, resolve, sms_link
from jarvis.policy import ALLOW, DENY, Turn, decide, describe

TOOL = "mcp__jarvis__send_text"

VCF = "\r\n".join([
    "BEGIN:VCARD", "VERSION:3.0", "FN:Mom", "TEL;TYPE=HOME:555 555 0199", "TEL;TYPE=CELL:(555) 555-0142",
    "END:VCARD",
    "BEGIN:VCARD", "VERSION:3.0", "FN:Jane Smith", "TEL;CELL:+1 555 555 0100", "END:VCARD",
    "BEGIN:VCARD", "VERSION:3.0", "FN:Jane Doe", "TEL;CELL:5555550111", "END:VCARD",
    "BEGIN:VCARD", "VERSION:3.0", "FN:Coach Brown", "TEL:5555550120", "TEL:5555550121", "END:VCARD",
    "BEGIN:VCARD", "VERSION:3.0", "FN:No Number", "EMAIL:x@example.com", "END:VCARD",
]) + "\r\n"


@pytest.fixture
def vcf(tmp_path):
    p = tmp_path / "contacts.vcf"
    p.write_text(VCF, encoding="utf-8")
    return p


class FakePhone:
    def __init__(self, fail=None, changed=False, confirms_sent=True):
        self.calls, self.box = [], ""
        self.fail, self.changed, self.confirms_sent = fail, changed, confirms_sent

    def draft(self, number, message):
        self.calls.append(("draft", number, message))
        if self.fail:
            raise PhoneError(self.fail)
        self.box = message

    def drafted(self, message):
        self.calls.append(("check",))
        return not self.changed and self.box == message

    def send(self):
        self.calls.append(("send",))
        return self.confirms_sent


class Asker:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    async def ask(self, description):
        self.asked.append(description)
        return self.answer


def run(confirmer, phone, vcf, **args):
    t = build_phone_tools(confirmer, phone=phone, contacts_path=vcf)[0]
    r = asyncio.run(t.handler(args))
    return r, r["content"][0]["text"]


# --- finding the number ----------------------------------------------------------------------

@pytest.mark.parametrize("text,number", [
    ("(555) 555-0100", "5555550100"), ("+1 555 555 0100", "+15555550100"), ("555.555.0100", "5555550100"),
    ("Mom", None), ("555", None), ("call 5555550100", None),
])
def test_spoken_numbers(text, number):
    assert normalize_number(text) == number


def test_contact_by_name_prefers_the_mobile_number(vcf):
    who = resolve("mom", vcf)
    assert who["number"] == "5555550142" and who["label"] == "Mom (the number ending 0142)"


def test_contact_by_part_of_a_name_when_only_one_matches(vcf):
    with pytest.raises(PhoneError, match="more than one number"):
        resolve("coach", vcf)                           # two numbers, neither marked mobile
    assert resolve("jane sm", vcf)["number"] == "+15555550100"


def test_never_guesses_between_two_people(vcf):
    with pytest.raises(PhoneError, match="Several contacts match jane: Jane Doe, Jane Smith"):
        resolve("jane", vcf)


@pytest.mark.parametrize("who,why", [("Grandpa", "can't find Grandpa"), ("No Number", "can't find No Number"),
                                     ("", "Who should I text")])
def test_unknown_contacts_are_explained(vcf, who, why):
    with pytest.raises(PhoneError, match=why):
        resolve(who, vcf)


def test_no_contacts_file_asks_for_the_number(tmp_path):
    with pytest.raises(PhoneError, match="need the phone number"):
        resolve("Mom", tmp_path / "missing.vcf")
    assert resolve("555-555-0100", tmp_path / "missing.vcf")["label"] == "555-555-0100"   # read back in full


def test_sms_link_carries_the_exact_message():
    assert sms_link("+15555550100", "On my way & 5 min?") == "sms:+15555550100?body=On%20my%20way%20%26%205%20min%3F"


# --- the tool: draft, ask, then send only on a yes --------------------------------------------

def test_yes_sends_after_drafting_and_rechecking(vcf):
    phone, c = FakePhone(), Asker(True)
    r, text = run(c, phone, vcf, to="Mom", message="On my way")
    assert [x[0] for x in phone.calls] == ["draft", "check", "send"]
    assert phone.calls[0] == ("draft", "5555550142", "On my way")
    assert c.asked == ['text Mom (the number ending 0142): "On my way"']
    assert text == "Sent to Mom." and not r.get("is_error")
    assert "0142" not in text and "555" not in text       # the number never goes back to Claude


@pytest.mark.parametrize("answer", [False, None])
def test_no_or_silence_leaves_the_draft_unsent(vcf, answer):
    phone = FakePhone()
    r, text = run(Asker(answer), phone, vcf, to="Mom", message="On my way")
    assert ("send",) not in phone.calls and "wasn't sent" in text and "another way" in text


def test_without_a_confirmer_nothing_is_sent(vcf):
    phone = FakePhone()
    r, text = run(None, phone, vcf, to="Mom", message="hi")
    assert ("send",) not in phone.calls and "wasn't sent" in text


def test_a_draft_changed_before_sending_is_not_sent(vcf):
    phone = FakePhone(changed=True)
    r, text = run(Asker(True), phone, vcf, to="Mom", message="hi")
    assert ("send",) not in phone.calls and r.get("is_error") and "changed" in text


def test_phone_link_trouble_is_explained_and_never_asks(vcf):
    c = Asker(True)
    r, text = run(c, FakePhone(fail="Phone Link opened but I couldn't find its message box."), vcf,
                  to="Mom", message="hi")
    assert r.get("is_error") and "message box" in text and c.asked == []


def test_unknown_contact_never_opens_phone_link(vcf):
    phone, c = FakePhone(), Asker(True)
    r, text = run(c, phone, vcf, to="Grandpa", message="hi")
    assert r.get("is_error") and phone.calls == [] and c.asked == []


@pytest.mark.parametrize("args,why", [({"to": "Mom", "message": ""}, "What should the message say"),
                                      ({"to": "", "message": "hi"}, "Who should I text"),
                                      ({"to": "Mom", "message": "x" * 1001}, "over 1000 characters")])
def test_empty_or_huge_messages_are_refused(vcf, args, why):
    phone = FakePhone()
    r, text = run(Asker(True), phone, vcf, **args)
    assert why in text and phone.calls == []


def test_unconfirmed_send_is_reported_honestly(vcf):
    r, text = run(Asker(True), FakePhone(confirms_sent=False), vcf, to="Mom", message="hi")
    assert "didn't confirm" in text and "check your phone" in text


def test_the_question_goes_through_whatever_ask_is_current(vcf):
    """The Claude app bridge swaps confirmer.ask while a page task runs; send_text must use the swap."""
    c = Asker(True)
    t = build_phone_tools(c, phone=FakePhone(), contacts_path=vcf)[0]
    heard = []

    async def tagged(d):
        heard.append(d)
        return False
    c.ask = tagged
    asyncio.run(t.handler({"to": "Mom", "message": "hi"}))
    assert heard and c.asked == []


# --- policy -------------------------------------------------------------------------------------

def test_policy_lets_send_text_start_because_it_asks_itself():
    assert decide(TOOL, {"to": "Mom", "message": "On my way"}).action == ALLOW
    assert describe(TOOL, {"to": "Mom", "message": "On my way"}) == 'text Mom: "On my way"'


@pytest.mark.parametrize("source", [("mcp__claude_ai_Gmail__get_message", {}), ("WebFetch", {"url": "https://x.example"}),
                                    ("mcp__windows__Snapshot", {}),
                                    ("mcp__windows__FileSystem", {"mode": "read", "path": "a.txt"})])
def test_refused_after_outside_content(source, monkeypatch):
    monkeypatch.setenv("JARVIS_CONNECTORS", "all")
    t = Turn()
    t.saw(*source)
    d = t.decide(TOOL, {"to": "Mom", "message": "On my way"})
    assert d.action == DENY and "own words" in d.reason


def test_card_numbers_and_private_links_are_never_texted(monkeypatch):
    assert decide(TOOL, {"to": "Mom", "message": "card 4111 1111 1111 1111"}).action == DENY
    secret = "webcal://school.schoology.com/calendar/feed/ical/1700000000/0123456789abcdef0123/ical.ics"
    monkeypatch.setenv("SCHOOLOGY_ICAL_URL", secret)
    assert decide(TOOL, {"to": "Mom", "message": secret}).action == DENY


def test_permission_handler_never_asks_twice_and_refuses_when_tainted():
    from jarvis.agent import make_permission_handler
    c, turn = Asker(True), Turn()
    h = make_permission_handler(c, log=lambda *a: None, turn=turn)
    assert asyncio.run(h(TOOL, {"to": "Mom", "message": "hi"}, None)).behavior == "allow"
    assert c.asked == []                      # the tool itself asks, after drafting
    turn.saw("mcp__windows__Snapshot", {})
    r = asyncio.run(h(TOOL, {"to": "Mom", "message": "hi"}, None))
    assert r.behavior == "deny" and c.asked == []


def test_texting_itself_does_not_taint_the_request():
    t = Turn()
    t.saw(TOOL, {"to": "Mom", "message": "hi"})
    assert not t.tainted


def _options_spy(tmp_path, monkeypatch, confirmer=None):
    from jarvis import agent, phone
    from jarvis.config import Config
    from jarvis.store import Store
    seen = {}
    real_tools, real_handler, real_server = (phone.build_phone_tools, agent.make_permission_handler,
                                             agent.create_sdk_mcp_server)

    def tools(conf, **k):
        seen["tool_confirmer"] = conf
        return real_tools(conf, **k)

    def handler(conf, log=print, turn=None):
        seen["handler_confirmer"] = conf
        return real_handler(conf, log=log, turn=turn)

    def server(name, version, tools):
        if name == agent.SERVER:                  # JARVIS's own tools (on a Mac, the `mac` server is built too)
            seen["tool_names"] = [t.name for t in tools]
        return real_server(name=name, version=version, tools=tools)
    monkeypatch.setattr(phone, "build_phone_tools", tools)
    monkeypatch.setattr(agent, "make_permission_handler", handler)
    monkeypatch.setattr(agent, "create_sdk_mcp_server", server)
    cfg = Config(timezone="America/Chicago", data_dir=tmp_path)
    cfg.materials_dir.mkdir(parents=True, exist_ok=True)
    opts = agent.build_options(cfg, Store(cfg.db_path, cfg.timezone), confirmer=confirmer)
    return seen, opts


def test_jarvis_gives_send_text_the_same_confirmer_as_the_permission_handler(tmp_path, monkeypatch):
    seen, _ = _options_spy(tmp_path, monkeypatch)                      # no confirmer given
    assert seen["tool_confirmer"] is seen["handler_confirmer"] is not None
    c = Asker(True)
    seen, _ = _options_spy(tmp_path, monkeypatch, confirmer=c)
    assert seen["tool_confirmer"] is c and seen["handler_confirmer"] is c


def test_send_text_is_offered_to_claude(tmp_path, monkeypatch):
    seen, opts = _options_spy(tmp_path, monkeypatch)
    assert "send_text" in seen["tool_names"]
    assert "send_text" in opts.system_prompt                          # persona says to use it


def test_contacts_page_still_gets_names_only(vcf, monkeypatch):
    from jarvis.contacts import list_contacts
    flat = json.dumps(list_contacts(vcf))
    assert "555" not in flat and "Mom" in flat


def test_no_contacts_note_matches_what_send_text_can_do(tmp_path):
    from jarvis import contacts
    note = contacts.list_contacts(tmp_path / "missing.vcf")["note"]
    assert "phone number" in note and "finds the number in Phone Link" not in note
