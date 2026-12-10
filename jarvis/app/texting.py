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
            from ..phone import default_phone
            self._phone = default_phone()
        return self._phone

    @property
    def app(self) -> str:
        import sys
        return "Messages" if sys.platform == "darwin" else "Phone Link"

    # --- contacts -----------------------------------------------------------------------------
    def contacts(self) -> dict:
        """Names with the last digits of their number (the page never gets full numbers)."""
        from ..contacts import cards_from_vcard
        p = self.path
        if not p.exists():
            return {"contacts": [], "file": False, "app": self.app}
        try:
            cards = cards_from_vcard(p.read_text(encoding="utf-8-sig", errors="replace"))
        except OSError:
            return {"contacts": [], "file": True, "app": self.app, "error": "Couldn't open the contacts file."}
        seen, out = set(), []
        for c in sorted(cards, key=lambda c: c["name"].casefold()):
            if not c["numbers"] or c["name"].casefold() in seen:
                continue
            seen.add(c["name"].casefold())
            cell = next((n for k, n in c["numbers"] if k == "cell"), c["numbers"][0][1])
            out.append({"name": c["name"], "ending": _digits(cell)[-4:]})
        return {"contacts": out[:1000], "file": True, "app": self.app}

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

    def _cards(self) -> list[dict]:
        from ..contacts import cards_from_vcard
        p = self.path
        if not p.exists():
            return []
        return [c for c in cards_from_vcard(p.read_text(encoding="utf-8-sig", errors="replace")) if c["numbers"]]

    def _write(self, cards: list[dict]) -> None:
        """Rewrites the contacts file (a backup of the old one is kept as contacts.vcf.bak)."""
        p = self.path
        p.parent.mkdir(parents=True, exist_ok=True)
        if p.exists():
            shutil.copyfile(p, p.with_suffix(".vcf.bak"))
        out = []
        for c in cards:
            safe = re.sub(r"[\r\n;,\\]", " ", c["name"]).strip()
            tels = "".join(f"TEL;TYPE={'CELL' if k == 'cell' else 'VOICE'}:{n}\r\n" for k, n in c["numbers"])
            out.append(f"BEGIN:VCARD\r\nVERSION:3.0\r\nFN:{safe}\r\n{tels}END:VCARD\r\n")
        tmp = p.with_suffix(".tmp")
        tmp.write_text("".join(out), encoding="utf-8", newline="")
        tmp.replace(p)

    def remove_contact(self, name: str) -> dict:
        key = " ".join(str(name or "").split()).casefold()
        cards = self._cards()
        keep = [c for c in cards if c["name"].casefold() != key]
        if len(keep) == len(cards):
            return {"ok": False, "error": "That contact isn't there any more."}
        self._write(keep)
        return {"ok": True}

    def edit_contact(self, name: str, new_name: str, new_number: str = "") -> dict:
        """Renames a contact and/or gives it a new mobile number (blank keeps the old number)."""
        from ..phone import normalize_number
        key = " ".join(str(name or "").split()).casefold()
        new_name = " ".join(str(new_name or "").split())[:80] or None
        num = None
        if str(new_number or "").strip():
            num = normalize_number(new_number)
            if not num:
                return {"ok": False, "error": "That doesn't look like a phone number."}
        cards = self._cards()
        hits = [c for c in cards if c["name"].casefold() == key]
        if not hits:
            return {"ok": False, "error": "That contact isn't there any more."}
        if new_name and new_name.casefold() != key and any(c["name"].casefold() == new_name.casefold() for c in cards):
            return {"ok": False, "error": f"You already have a contact called {new_name}."}
        first = hits[0]
        merged = {"name": new_name or first["name"],
                  "numbers": [("cell", num)] if num else [n for c in hits for n in c["numbers"]]}
        out, placed = [], False
        for c in cards:
            if c["name"].casefold() == key:
                if not placed:
                    out.append(merged)
                    placed = True
            else:
                out.append(c)
        self._write(out)
        return {"ok": True, "name": merged["name"]}

    def import_file(self, source: str, replace: bool = False) -> dict:
        """Adds the contacts in a .vcf the user picked (their phone's export) to JARVIS's contacts,
        or, with replace, makes them JARVIS's only contacts (the old file is kept as a backup)."""
        from ..contacts import cards_from_vcard
        src = Path(source)
        if src.suffix.lower() != ".vcf" or not src.is_file():
            return {"ok": False, "error": "Pick a contacts file that ends in .vcf."}
        new = [c for c in cards_from_vcard(src.read_text(encoding="utf-8-sig", errors="replace")) if c["numbers"]]
        if not new:
            return {"ok": False, "error": "That file has no contacts with phone numbers."}
        have = [] if replace else self._cards()
        names = {c["name"].casefold() for c in have}
        added = [c for c in new if c["name"].casefold() not in names and not names.add(c["name"].casefold())]
        self._write(have + added)
        return {"ok": True, "count": len(added), "replaced": bool(replace)}

    def import_mac(self, replace: bool = False, cards=None) -> dict:
        """Mac only: adds the people in the Contacts app (names and phone numbers, nothing else) to
        JARVIS's contacts, or with replace makes them the only ones (the old file is kept as a backup)."""
        import sys
        from ..phone import PhoneError
        if cards is None:
            if sys.platform != "darwin":
                return {"ok": False, "error": "Importing from the Contacts app is for Macs."}
            from ..platform.mac_messages import contact_cards
            try:
                cards = contact_cards()
            except PhoneError as exc:
                return {"ok": False, "error": str(exc)}
        new = [c for c in cards if c.get("numbers")]
        if not new:
            return {"ok": False, "error": "The Contacts app has nobody with a phone number."}
        have = [] if replace else self._cards()
        names = {c["name"].casefold() for c in have}
        added = [c for c in new if c["name"].casefold() not in names and not names.add(c["name"].casefold())]
        self._write(have + added)
        return {"ok": True, "count": len(added), "replaced": bool(replace)}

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
            if self.app != "Phone Link":
                return {"ok": False, "error": f"{self.app} didn't respond, so nothing was sent."}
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
            if not getattr(self.phone, "keeps_draft", True):
                self.phone.forget()
                return {"ok": True, "sent": False, "summary": "Not sent."}
            return {"ok": True, "sent": False, "summary": "Not sent. The draft is still in Phone Link."}
        try:
            same = (self.phone.drafted(job["message"]) if getattr(self.phone, "keeps_draft", True)
                    else self.phone.drafted(job["message"], job["number"]))      # Mac: the same person too
            if not same:
                return {"ok": False, "error": f"The draft in {self.app} changed, so I didn't send it."}
            sent = self.phone.send()
        except PhoneError as exc:
            return {"ok": False, "error": str(exc)}
        except Exception:
            return {"ok": False, "error": f"{self.app} didn't respond; check your phone to see whether it went."}
        if not sent:
            return {"ok": False, "error": f"I pressed Send for {name}, but {self.app} didn't confirm it. "
                                          "Check your phone."}
        return {"ok": True, "sent": True, "summary": f"Sent to {name}."}
