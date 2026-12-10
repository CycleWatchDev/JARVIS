"""Texting on a Mac (Stage 4): through the Messages app, with the same steps as Phone Link.

Messages' AppleScript `send` sends at once; there is no draft to put on screen and check. So the
"draft" here is held by JARVIS itself, and the flow stays the one phone.py and app/texting.py use:

1. draft(number, message): remembers exactly who and what. Nothing is sent, nothing is opened.
2. The caller asks the user, showing or saying the exact text (send_text's spoken question, or the
   app's "Send this text?" box). A no or silence: forget() and nothing goes out.
3. drafted(message): the held draft is still exactly that message.
4. send(): one osascript run that sends the held draft once, then forgets it. Number and message are
   passed as arguments (argv), never written into the script, so no text can change what runs.

Nothing Messages shows comes back: send() returns True/False and errors are fixed sentences.
Contacts: contact_cards() reads names and phone numbers (nothing else) from the Contacts app, for
the one-time import into JARVIS's own contacts file (app/texting.py, import_mac)."""
from __future__ import annotations

import re
import threading

from . import mac

# Sends `item 2 of argv` to `item 1 of argv`: iMessage first, else the SMS service (an iPhone with
# Text Message Forwarding). Returns "sent" only after `send` ran without an error.
SEND_SCRIPT = """on run argv
    set theNumber to item 1 of argv
    set theText to item 2 of argv
    tell application "Messages"
        set theTarget to missing value
        try
            set theService to first account whose service type = iMessage and enabled is true
            set theTarget to participant theNumber of theService
        end try
        if theTarget is missing value then
            set theService to first account whose service type = SMS and enabled is true
            set theTarget to participant theNumber of theService
        end if
        send theText to theTarget
    end tell
    return "sent"
end run"""

# Name, label, number: one phone number per line, tab-separated. Nothing else is read.
CONTACTS_SCRIPT = """set out to ""
tell application "Contacts"
    repeat with p in people
        set theName to name of p
        repeat with ph in phones of p
            set out to out & theName & tab & (label of ph as text) & tab & (value of ph) & linefeed
        end repeat
    end repeat
end tell
return out"""

NOT_ALLOWED = ("macOS hasn't let JARVIS use {app} yet. Open System Settings > Privacy & Security > "
               "Automation, find Terminal (or Python), and switch on {app}. Then try again.")
NO_ACCOUNT = ("Messages isn't set up to send on this Mac. Open Messages and sign in with your Apple "
              "Account (and, for texts to Android phones, turn on Text Message Forwarding on your "
              "iPhone: Settings > Apps > Messages > Text Message Forwarding).")


def _refused(stderr: str) -> bool:
    return "-1743" in stderr or "not authorized" in stderr.lower() or "not allowed" in stderr.lower()


class MacMessages:
    """The Mac's stand-in for phone.PhoneLink: draft / drafted / send / forget."""

    app = "Messages"
    keeps_draft = False          # unlike Phone Link, a "no" leaves nothing behind in any app

    def __init__(self, runner=None):
        self._run = runner or (lambda cmd, timeout=60: mac.run(cmd, timeout))
        self._held: dict | None = None
        self._lock = threading.Lock()

    def draft(self, number: str, message: str) -> None:
        from ..phone import PhoneError, normalize_number
        num = normalize_number(number)
        if not num:
            raise PhoneError("That doesn't look like a phone number.")
        with self._lock:
            self._held = {"number": num, "message": str(message)}

    def drafted(self, message: str, number: str | None = None) -> bool:
        """The held draft is exactly this message (and, when given, to this number)."""
        from ..phone import normalize_number
        with self._lock:
            if self._held is None or self._held["message"] != str(message):
                return False
            return number is None or self._held["number"] == normalize_number(number)

    def forget(self) -> None:
        with self._lock:
            self._held = None

    def send(self) -> bool:
        """Sends the held draft once. Raises PhoneError (plain words) when macOS or Messages refuse."""
        from ..phone import PhoneError
        with self._lock:
            held, self._held = self._held, None          # one send per draft, whatever happens next
        if held is None:
            raise PhoneError("There's no text waiting to be sent.")
        try:
            r = self._run(["osascript", "-e", SEND_SCRIPT, held["number"], held["message"]], timeout=60)
        except Exception:
            raise PhoneError("Messages didn't respond; check Messages to see whether it went.") from None
        err = r.stderr or ""
        if r.returncode != 0:
            if _refused(err):
                raise PhoneError(NOT_ALLOWED.format(app="Messages"))
            if "account" in err.lower() or "-1728" in err:
                raise PhoneError(NO_ACCOUNT)
            raise PhoneError("Messages couldn't send it. Check Messages to see whether it went.")
        return (r.stdout or "").strip() == "sent"


# ------------------------------------------------------------------------------------- contacts

MOBILE = re.compile(r"mobile|iphone|cell", re.I)


def _label(raw: str) -> str:
    """'_$!<Mobile>!$_' / 'iPhone' / 'home' -> 'cell' or 'voice'."""
    return "cell" if MOBILE.search(raw or "") else "voice"


def contact_cards(runner=None) -> list[dict]:
    """[{name, numbers: [(kind, number)]}] from the Contacts app. Raises PhoneError in plain words."""
    from ..phone import PhoneError
    run = runner or (lambda cmd, timeout=120: mac.run(cmd, timeout))
    try:
        r = run(["osascript", "-e", CONTACTS_SCRIPT], timeout=120)
    except Exception:
        raise PhoneError("The Contacts app didn't respond. Try again in a moment.") from None
    if r.returncode != 0:
        if _refused(r.stderr or ""):
            raise PhoneError(NOT_ALLOWED.format(app="Contacts"))
        raise PhoneError("JARVIS couldn't read the Contacts app.")
    cards: dict[str, dict] = {}
    for line in (r.stdout or "").splitlines():
        parts = line.split("\t")
        if len(parts) != 3:
            continue
        name = " ".join(re.sub(r"[\x00-\x1f;,\\]", " ", parts[0]).split())[:80]
        number = " ".join(parts[2].split())
        if not name or not re.search(r"\d{3}", number) or name.lower() == "missing value":
            continue
        card = cards.setdefault(name.casefold(), {"name": name, "numbers": []})
        if (_label(parts[1]), number) not in card["numbers"]:
            card["numbers"].append((_label(parts[1]), number))
    return sorted(cards.values(), key=lambda c: c["name"].casefold())
