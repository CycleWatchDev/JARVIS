"""Texting through Phone Link without the AI clicking around the screen.

`send_text(to, message)`:
1. finds the number (a contact name from ~/.jarvis/contacts.vcf, or a number the user said),
2. opens a draft in Phone Link through its `sms:` link and checks, through Windows UI Automation,
   that the message box holds exactly that message,
3. asks the user ("I'd like to text Mom: on my way. Do I have your permission?") through the same
   confirmer as every other yes/no question (spoken in voice mode),
4. only on a yes, checks the draft again and presses Send. A no or silence leaves the draft unsent.

Nothing Phone Link shows (other people's texts, names, numbers) is passed back to Claude: the tool
answers with fixed sentences only, so texting doesn't taint the request. policy.py refuses send_text
outright once a request has read outside content (an email, a web page, the screen...), because the
message might then be someone else's words; the user asks again in their own words.
"""
from __future__ import annotations

import os
import re
import sys
import time
from typing import Annotated
from urllib.parse import quote

from claude_agent_sdk import tool

MAX_MESSAGE = 1000


class PhoneError(Exception):
    """Something went wrong; str() is a plain sentence fit to say out loud."""


def normalize_number(text: str) -> str | None:
    """'(555) 555-0100' / '+1 555 555 0100' -> '5555550100' / '+15555550100'; None if not a number."""
    t = str(text or "").strip()
    if not re.fullmatch(r"\+?[\d\s().\-]{7,24}", t):
        return None
    digits = re.sub(r"\D", "", t)
    if not 7 <= len(digits) <= 15:
        return None
    return ("+" if t.startswith("+") else "") + digits


def spoken_number(number: str) -> str:
    d = re.sub(r"\D", "", number)
    if len(d) == 10:
        return f"{d[:3]}-{d[3:6]}-{d[6:]}"
    if len(d) == 11 and d.startswith("1"):
        return f"{d[1:4]}-{d[4:7]}-{d[7:]}"
    return number


def resolve(to: str, contacts_path=None) -> dict:
    """{label, number} for the confirm question, or raises PhoneError. A spoken number is read back
    in full (a mishearing must be caught); a contact is named with the last four digits."""
    number = normalize_number(to)
    if number:
        return {"label": spoken_number(number), "number": number}
    from .contacts import find_contact
    c = find_contact(to, contacts_path)
    if c.get("error"):
        raise PhoneError(c["error"])
    digits = re.sub(r"\D", "", c["number"])
    return {"label": f"{c['name']} (the number ending {digits[-4:]})", "number": c["number"]}


def sms_link(number: str, message: str) -> str:
    return f"sms:{number}?body={quote(message, safe='')}"


def _norm_text(s: str) -> str:
    return " ".join(str(s or "").replace("\r", "\n").split())


# ---------------------------------------------------------------------------- the Phone Link driver

SEND_NAME = re.compile(r"^\s*send(\s+(message|sms|text))?\s*$", re.I)
SEND_ID = re.compile(r"send(message|sms|text)?button|^send$", re.I)
BOX_HINT = re.compile(r"message|compose|text", re.I)


def default_phone():
    """Phone Link on Windows; the Messages app on a Mac (platform/mac_messages.py, the same steps)."""
    if sys.platform == "darwin":
        from .platform.mac_messages import MacMessages
        return MacMessages()
    return PhoneLink()


class PhoneLink:
    """Drives the Phone Link window through UI Automation (no mouse, no screenshots). Every method
    runs in a worker thread; each initialises COM for itself."""

    app = "Phone Link"
    keeps_draft = True           # a "no" leaves the draft in Phone Link, unsent

    def __init__(self, launcher=None, timeout: float = 20.0):
        self.launch = launcher or (getattr(os, "startfile", None) if sys.platform == "win32" else None)
        self.timeout = timeout

    # -- UI Automation plumbing
    def _uia(self):
        if sys.platform != "win32":
            raise PhoneError("Texting through Phone Link only works on Windows.")
        import comtypes
        import comtypes.client
        try:
            comtypes.CoInitialize()
        except OSError:
            pass
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as UIA
        return UIA, comtypes.client.CreateObject(UIA.CUIAutomation, interface=UIA.IUIAutomation)

    def _window(self, UIA, uia):
        root = uia.GetRootElement()
        kids = root.FindAll(UIA.TreeScope_Children, uia.CreateTrueCondition())
        for i in range(kids.Length):
            el = kids.GetElement(i)
            if (el.CurrentName or "").strip().lower() == "phone link":
                return el
        return None

    def _controls(self, UIA, uia, win, control_type):
        cond = uia.CreatePropertyCondition(UIA.UIA_ControlTypePropertyId, control_type)
        found = win.FindAll(UIA.TreeScope_Descendants, cond)
        return [found.GetElement(i) for i in range(found.Length)]

    def _message_box(self, UIA, uia, win):
        boxes = [b for b in self._controls(UIA, uia, win, UIA.UIA_EditControlTypeId)
                 if b.CurrentIsEnabled and not b.CurrentIsOffscreen]
        hinted = [b for b in boxes if BOX_HINT.search(f"{b.CurrentName} {b.CurrentAutomationId}")]
        return (hinted or boxes or [None])[-1]       # the compose box sits at the bottom

    def _send_button(self, UIA, uia, win):
        buttons = [b for b in self._controls(UIA, uia, win, UIA.UIA_ButtonControlTypeId)
                   if not b.CurrentIsOffscreen]
        for b in buttons:                          # by its name "Send" first, then by its id
            if SEND_NAME.match(b.CurrentName or ""):
                return b
        for b in buttons:
            if SEND_ID.search(b.CurrentAutomationId or ""):
                return b
        return None

    def _text_of(self, UIA, box) -> str | None:
        try:
            v = box.GetCurrentPattern(UIA.UIA_ValuePatternId)
            if v:
                return v.QueryInterface(UIA.IUIAutomationValuePattern).CurrentValue
        except Exception:
            pass
        try:
            t = box.GetCurrentPattern(UIA.UIA_TextPatternId)
            if t:
                return t.QueryInterface(UIA.IUIAutomationTextPattern).DocumentRange.GetText(-1)
        except Exception:
            pass
        return None

    def _set_text(self, UIA, box, message: str) -> None:
        try:
            v = box.GetCurrentPattern(UIA.UIA_ValuePatternId)
            if v:
                v.QueryInterface(UIA.IUIAutomationValuePattern).SetValue(message)
                return
        except Exception:
            pass
        raise PhoneError("I couldn't put the message into Phone Link's text box.")

    # -- the three steps
    def draft(self, number: str, message: str) -> None:
        """Open the conversation with `number` and leave exactly `message` in the text box."""
        UIA, uia = self._uia()
        if self.launch is None:
            raise PhoneError("Texting through Phone Link only works on Windows.")
        try:
            self.launch(sms_link(number, message))
        except OSError as exc:
            raise PhoneError("Phone Link didn't open. Is it installed and linked to your phone?") from exc
        deadline = time.monotonic() + self.timeout
        box = None
        while time.monotonic() < deadline:
            win = self._window(UIA, uia)
            box = self._message_box(UIA, uia, win) if win else None
            if box is not None and self._send_button(UIA, uia, win) is not None:
                break
            time.sleep(0.5)
        if box is None:
            raise PhoneError("Phone Link opened but I couldn't find its message box. Is your phone "
                             "connected in Phone Link?")
        if _norm_text(self._text_of(UIA, box)) != _norm_text(message):
            self._set_text(UIA, box, message)
            time.sleep(0.3)
        if not self.drafted(message):
            raise PhoneError("I couldn't check the message in Phone Link, so I won't send it.")

    def drafted(self, message: str) -> bool:
        """True if Phone Link's text box holds exactly `message` and a Send button is there."""
        UIA, uia = self._uia()
        win = self._window(UIA, uia)
        if win is None:
            return False
        box = self._message_box(UIA, uia, win)
        return (box is not None and self._send_button(UIA, uia, win) is not None
                and _norm_text(self._text_of(UIA, box)) == _norm_text(message))

    def send(self) -> bool:
        """Press Send (UI Automation Invoke, not a mouse click). True once the text box empties."""
        UIA, uia = self._uia()
        win = self._window(UIA, uia)
        button = self._send_button(UIA, uia, win) if win else None
        if button is None or not button.CurrentIsEnabled:
            raise PhoneError("Phone Link's Send button isn't available, so nothing was sent.")
        button.GetCurrentPattern(UIA.UIA_InvokePatternId).QueryInterface(
            UIA.IUIAutomationInvokePattern).Invoke()
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            box = self._message_box(UIA, uia, win)
            if box is None or not _norm_text(self._text_of(UIA, box)):
                return True
            time.sleep(0.4)
        return False

    def inspect(self) -> list[str]:
        """For setting up: the text boxes and send-like buttons Phone Link shows (types and ids,
        never the text of messages)."""
        UIA, uia = self._uia()
        win = self._window(UIA, uia)
        if win is None:
            return ["Phone Link window not found (open Phone Link first)."]
        out = []
        for b in self._controls(UIA, uia, win, UIA.UIA_EditControlTypeId):
            out.append(f"text box id={b.CurrentAutomationId!r} hint={bool(BOX_HINT.search(b.CurrentName or ''))} "
                       f"enabled={bool(b.CurrentIsEnabled)}")
        for b in self._controls(UIA, uia, win, UIA.UIA_ButtonControlTypeId):
            if SEND_NAME.match(b.CurrentName or "") or SEND_ID.search(b.CurrentAutomationId or ""):
                out.append(f"send button id={b.CurrentAutomationId!r} name={b.CurrentName!r} "
                           f"enabled={bool(b.CurrentIsEnabled)}")
        return out or ["No text boxes or Send buttons visible."]


# ---------------------------------------------------------------------------- the tool

def _text(s: str) -> dict:
    return {"content": [{"type": "text", "text": s}]}


def _err(s: str) -> dict:
    return {"content": [{"type": "text", "text": s}], "is_error": True}


def build_phone_tools(confirmer, phone=None, contacts_path=None):
    """`confirmer` is looked up on every call (the Claude app bridge swaps its .ask while a page task
    runs). Without one, nothing is ever sent."""
    import asyncio
    phone = phone or default_phone()
    app = getattr(phone, "app", "Phone Link")
    if getattr(phone, "keeps_draft", True):
        how = (f"Text someone from the user's phone through {app}. `to`: a contact name or a phone number. "
               f"`message`: the exact text, in the user's own words. JARVIS drafts it in {app}, asks the "
               f"user out loud, and sends only on a yes. Always use this to text; never click through "
               f"{app} yourself.")
    else:
        how = (f"Text someone through the {app} app. `to`: a contact name or a phone number. `message`: the "
               "exact text, in the user's own words. JARVIS asks the user with the exact words first and "
               f"sends only on a yes. Always use this to text; never click through {app} yourself.")

    @tool("send_text", how, {
              "to": Annotated[str, "contact name or phone number"],
              "message": Annotated[str, "the exact message"]})
    async def send_text(args):
        to = " ".join(str(args.get("to") or "").split())
        message = str(args.get("message") or "").strip()
        if not to:
            return _err("Who should I text?")
        if not message:
            return _err("What should the message say?")
        if len(message) > MAX_MESSAGE:
            return _err(f"That message is over {MAX_MESSAGE} characters; please shorten it.")
        try:
            who = resolve(to, contacts_path)
            await asyncio.to_thread(phone.draft, who["number"], message)
        except PhoneError as exc:
            return _err(str(exc))
        except Exception:
            return _err(f"{app} didn't respond the way I expected, so nothing was sent.")
        ok = bool(confirmer) and await confirmer.ask(f'text {who["label"]}: "{message}"')
        audit = getattr(confirmer, "journal", None)
        if audit:                                     # the wording stays out of the log
            audit.record("approved" if ok else "declined", f'text {who["label"].split(" (")[0]}',
                         "texts always need your yes")
        if not ok:
            if not getattr(phone, "keeps_draft", True):
                phone.forget()
                return _text("The user didn't say yes, so the text wasn't sent. Don't retry or send it "
                             "another way.")
            return _text(f"The user didn't say yes, so the text wasn't sent; the draft is still in {app}. "
                         "Don't retry or send it another way.")
        try:
            check = (phone.drafted, message) if getattr(phone, "keeps_draft", True) else (
                phone.drafted, message, who["number"])               # Mac: the same person too
            if not await asyncio.to_thread(*check):
                return _err(f"The draft in {app} changed before I could send it, so I didn't send it.")
            sent = await asyncio.to_thread(phone.send)
        except PhoneError as exc:
            return _err(str(exc))
        except Exception:
            return _err(f"{app} didn't respond the way I expected; check your phone to see whether "
                        "it went.")
        if not sent:
            return _text(f"I pressed Send for {who['label'].split(' (')[0]}, but {app} didn't confirm "
                         "it; check your phone.")
        return _text(f"Sent to {who['label'].split(' (')[0]}.")

    return [send_text]


def main(argv: list[str] | None = None) -> int:
    """Setting-up helper, run with the user watching. Never sends.
    python -m jarvis.phone check                     what Phone Link shows (ids, never message text)
    python -m jarvis.phone draft "<to>" "<message>"  open the draft only, to see it's right"""
    argv = sys.argv[1:] if argv is None else argv
    if sys.platform == "darwin":
        print("This helper is for Phone Link on Windows. On a Mac, JARVIS texts through Messages: "
              "ask it to text someone, or use Text someone in the app. It always asks first.")
        return 2
    p = PhoneLink()
    if argv[:1] == ["check"]:
        for line in p.inspect():
            print(line)
        return 0
    if argv[:1] == ["draft"] and len(argv) == 3:
        try:
            who = resolve(argv[1])
            p.draft(who["number"], argv[2])
        except PhoneError as exc:
            print(exc)
            return 1
        print(f"Draft to {who['label']} is ready in Phone Link and was NOT sent. Delete it there if you like.")
        return 0
    print(main.__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
