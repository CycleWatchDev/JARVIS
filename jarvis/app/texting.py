"""Texting from the JARVIS app: pick a contact (or type a number), write the message, and JARVIS drafts
it in Phone Link. Nothing is sent until the user presses Send in the app's own confirmation, which
shows exactly who and what. Same Phone Link steps as the voice `send_text` tool (phone.py).

Contacts are the laptop's own file, ~/.jarvis/contacts.vcf: imported from the phone, or added here
one at a time. Saving a contact here also makes "text <name>" work by voice."""
from __future__ import annotations

import re
import secrets
import shutil
import threading
import time
from pathlib import Path

PENDING_SECONDS = 180


def _digits(n: str) -> str:
    return re.sub(r"\D", "", n or "")


def _vcard(name: str, number: str) -> str:
    safe = re.sub(r"[\r\n;,\\]", " ", name).strip()
    return f"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:{safe}\r\nTEL;TYPE=CELL:{number}\r\nEND:VCARD\r\n"


class Texting:
    def __init__(self, contacts_path: Path | None = None, phone=None):
        self._path = contacts_path
        self._phone = phone
        self._pending: dict[str, dict] = {}
        self._lock = threading.Lock()

    @property
    def path(self) -> Path:
        from ..contacts import contacts_file
        return Path(self._path) if self._path else contacts_file()

    @property
    def phone(self):
        if self._phone is None:
            from ..phone import PhoneLink
            self._phone = PhoneLink()
        return self._phone

    # --- contacts -----------------------------------------------------------------------------
    def contacts(self) -> dict:
        """Names with the last digits of their number (the page never gets full numbers)."""
        from ..contacts import cards_from_vcard
        p = self.path
        if not p.exists():
            return {"contacts": [], "file": False}
        try:
            cards = cards_from_vcard(p.read_text(encoding="utf-8-sig", errors="replace"))
        except OSError:
            return {"contacts": [], "file": True, "error": "Couldn't open the contacts file."}
        seen, out = set(), []
        for c in sorted(cards, key=lambda c: c["name"].casefold()):
            if not c["numbers"] or c["name"].casefold() in seen:
                continue
            seen.add(c["name"].casefold())
            cell = next((n for k, n in c["numbers"] if k == "cell"), c["numbers"][0][1])
            out.append({"name": c["name"], "ending": _digits(cell)[-4:]})
        return {"contacts": out[:1000], "file": True}

    def add_contact(self, name: str, number: str) -> dict:
        from ..phone import normalize_number
        name = " ".join(str(name or "").split())[:80]
        num = normalize_number(number)
        if not name:
            return {"ok": False, "error": "Give the contact a name."}
        if not num:
            return {"ok": False, "error": "That doesn't look like a phone number."}
        if any(c["name"].casefold() == name.casefold() for c in self.contacts()["contacts"]):
            return {"ok": False, "error": f"You already have a contact called {name}."}
        p = self.path
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8", newline="") as f:
            f.write(_vcard(name, num))
        return {"ok": True, "name": name}

    def import_file(self, source: str) -> dict:
        """Adds the contacts in a .vcf the user picked (their phone's export) to JARVIS's contacts."""
        from ..contacts import cards_from_vcard
        src = Path(source)
        if src.suffix.lower() != ".vcf" or not src.is_file():
            return {"ok": False, "error": "Pick a contacts file that ends in .vcf."}
        text = src.read_text(encoding="utf-8-sig", errors="replace")
        n = len([c for c in cards_from_vcard(text) if c["numbers"]])
        if not n:
            return {"ok": False, "error": "That file has no contacts with phone numbers."}
        p = self.path
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists():
            shutil.copyfile(p, p.with_suffix(".vcf.bak"))
            with open(p, "a", encoding="utf-8", newline="") as f:
                f.write("\r\n" + text)
        else:
            p.write_text(text, encoding="utf-8")
        return {"ok": True, "count": n}

    # --- sending ------------------------------------------------------------------------------
    def prepare(self, to: str, message: str) -> dict:
        """Finds who, drafts the text in Phone Link, and returns a one-use token for the confirm
        step. Nothing is sent here."""
        from ..phone import MAX_MESSAGE, PhoneError, resolve
        to = " ".join(str(to or "").split())
        message = str(message or "").strip()
        if not to:
            return {"ok": False, "error": "Who should I text? Pick a contact or type a number."}
        if not message:
            return {"ok": False, "error": "Write the message first."}
        if len(message) > MAX_MESSAGE:
            return {"ok": False, "error": f"That's over {MAX_MESSAGE} characters; please shorten it."}
        try:
            who = resolve(to, self._path)
        except PhoneError as exc:
            return {"ok": False, "error": str(exc), "unknown": True}
        try:
            self.phone.draft(who["number"], message)
        except PhoneError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception:
            return {"ok": False, "error": "Phone Link didn't open the way I expected, so nothing was sent. "
                                          "Is your phone connected in Phone Link?"}
        token = secrets.token_urlsafe(16)
        with self._lock:
            now = time.time()
            self._pending = {k: v for k, v in self._pending.items() if now - v["t"] < PENDING_SECONDS}
            self._pending[token] = {"number": who["number"], "message": message, "label": who["label"], "t": now}
        return {"ok": True, "token": token, "label": who["label"], "message": message}

    def confirm(self, token: str, yes: bool) -> dict:
        """The user's answer in the app. Sends only on yes, with the same draft still in Phone Link."""
        from ..phone import PhoneError
        with self._lock:
            job = self._pending.pop(str(token or ""), None)
        if job is None or time.time() - job["t"] > PENDING_SECONDS:
            return {"ok": False, "error": "That text expired. Start it again."}
        name = job["label"].split(" (")[0]
        if not yes:
            return {"ok": True, "sent": False, "summary": "Not sent. The draft is still in Phone Link."}
        try:
            if not self.phone.drafted(job["message"]):
                return {"ok": False, "error": "The draft in Phone Link changed, so I didn't send it."}
            sent = self.phone.send()
        except PhoneError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception:
            return {"ok": False, "error": "Phone Link didn't respond; check your phone to see whether it went."}
        if not sent:
            return {"ok": False, "error": f"I pressed Send for {name}, but Phone Link didn't confirm it. "
                                          "Check your phone."}
        return {"ok": True, "sent": True, "summary": f"Sent to {name}."}
