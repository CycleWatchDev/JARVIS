"""Contact names for the JARVIS page's Phone panel: names only, never numbers or emails.

Phone Link keeps the contacts it syncs from the phone in an encrypted database that only Phone Link
can open, so JARVIS doesn't read it. Instead it reads a contacts export from the phone (a .vcf
file: Contacts > Export on Android, or Share contact on iPhone) saved on the laptop at
~/.jarvis/contacts.vcf. Only the names leave this module for the page and for Claude. The one
exception is `find_contact`, used by `send_text` (phone.py) on the laptop to put the number into
Phone Link; the number itself is never returned to Claude, only the name and its last digits.
"""
from __future__ import annotations

import os
import quopri
import re
import sys
from pathlib import Path

MAX_CONTACTS = 1000
MAX_NAME = 80


def contacts_file() -> Path:
    return Path(os.environ.get("JARVIS_CONTACTS_FILE") or Path.home() / ".jarvis" / "contacts.vcf")


def _unfold(text: str) -> list[str]:
    """vCard lines continue on the next line when it starts with a space or tab; quoted-printable
    values continue after a line ending in '='."""
    out: list[str] = []
    for raw in text.splitlines():
        if not raw.strip():
            continue                  # blank lines (some exports double up line endings)
        if out and raw[:1] in (" ", "\t"):
            out[-1] += raw[1:]
        elif out and out[-1].endswith("=") and "QUOTED-PRINTABLE" in out[-1].upper().split(":", 1)[0]:
            out[-1] = out[-1][:-1] + raw
        else:
            out.append(raw)
    return out


def _value(line: str) -> str:
    head, _, value = line.partition(":")
    params = head.upper()
    if "QUOTED-PRINTABLE" in params:
        m = re.search(r"CHARSET=([\w-]+)", params)
        raw = quopri.decodestring(value.encode("latin-1", "replace"))
        try:
            value = raw.decode(m.group(1) if m else "utf-8")
        except (LookupError, UnicodeDecodeError):
            value = raw.decode("utf-8", "replace")
    return value.replace("\\,", ",").replace("\\;", ";").replace("\\n", " ").replace("\\N", " ")


def _tidy(name: str) -> str:
    name = re.sub(r"[\x00-\x1f\x7f]", " ", name)
    name = re.sub(r"\s+", " ", name).strip(" ,;")
    return name[:MAX_NAME]


def cards_from_vcard(text: str) -> list[dict]:
    """[{name, numbers: [(kind, number)]}] for every card that has a name; kind is 'cell', 'home'..."""
    cards: list[dict] = []
    fn = n = None
    tels: list[tuple[str, str]] = []
    for line in _unfold(text):
        key = line.split(":", 1)[0].split(";", 1)[0].upper()
        key = key.split(".", 1)[-1]
        if key == "BEGIN":
            fn = n = None
            tels = []
        elif key == "FN":
            fn = _tidy(_value(line))
        elif key == "N":
            parts = [p.strip() for p in _value(line).split(";")]
            order = [parts[i] for i in (3, 1, 2, 0, 4) if i < len(parts)]
            n = _tidy(" ".join(p for p in order if p))
        elif key == "TEL":
            params = line.split(":", 1)[0].upper()
            kind = "cell" if ("CELL" in params or "MOBILE" in params) else "other"
            number = re.sub(r"[^\d+]", "", _value(line).removeprefix("tel:"))
            if len(re.sub(r"\D", "", number)) >= 7:
                tels.append((kind, number))
        elif key == "END":
            if fn or n:
                cards.append({"name": fn or n, "numbers": tels})
            fn = n = None
            tels = []
    return cards


def find_contact(query: str, path: Path | None = None) -> dict:
    """The one contact `query` names: {name, number} (a mobile number first), or {error} in plain
    words. Exact name first (ignoring case), then a unique contact whose name words start with every
    word of the query ('mom', 'jane' for 'Jane Smith'). Never guesses between two people."""
    p = path or contacts_file()
    q = _tidy(query).casefold()
    if not q:
        return {"error": "Who should I text?"}
    if not p.exists():
        if sys.platform == "darwin":
            return {"error": "I don't have your contacts yet, so I need the phone number. (To text by name, "
                             "open Text someone in the JARVIS app and press Import from Contacts.)"}
        return {"error": "I don't have your contacts on this laptop, so I need the phone number. (To text "
                         f"by name, export your contacts from your phone as a .vcf file and save it as {p}.)"}
    try:
        cards = [c for c in cards_from_vcard(p.read_text(encoding="utf-8-sig", errors="replace"))
                 if c["numbers"]]
    except OSError:
        return {"error": f"I couldn't open {p.name}. Close any app using it and try again."}
    hits = [c for c in cards if c["name"].casefold() == q]
    if not hits:
        words = q.split()
        hits = [c for c in cards
                if all(any(w.startswith(qw) for w in c["name"].casefold().split()) for qw in words)]
    numbers = {re.sub(r"\D", "", n)[-10:] for c in hits for _, n in c["numbers"]}
    if not hits:
        return {"error": f"I can't find {query.strip()} with a phone number in your contacts. Who did you "
                         "mean, or what's the number?"}
    names = sorted({c["name"] for c in hits}, key=str.casefold)
    if len(names) > 1:
        return {"error": f"Several contacts match {query.strip()}: {', '.join(names[:5])}. Which one?"}
    if len(numbers) > 1 and not any(k == "cell" for c in hits for k, _ in c["numbers"]):
        return {"error": f"{names[0]} has more than one number and none is marked mobile. What's the number?"}
    cells = [n for c in hits for k, n in c["numbers"] if k == "cell"]
    if len({re.sub(r"\D", "", n)[-10:] for n in cells}) > 1:
        return {"error": f"{names[0]} has more than one mobile number. What's the number?"}
    return {"name": names[0], "number": (cells or [n for c in hits for _, n in c["numbers"]])[0]}


def names_from_vcard(text: str) -> list[str]:
    """Every contact's display name (FN, or N when there's no FN), de-duplicated and sorted."""
    names: dict[str, str] = {}
    fn = n = None
    for line in _unfold(text):
        key = line.split(":", 1)[0].split(";", 1)[0].upper()
        key = key.split(".", 1)[-1]                       # "item1.FN" -> "FN"
        if key == "BEGIN":
            fn = n = None
        elif key == "FN":
            fn = _tidy(_value(line))
        elif key == "N":
            parts = [p.strip() for p in _value(line).split(";")]
            # N = family; given; additional; prefix; suffix
            order = [parts[i] for i in (3, 1, 2, 0, 4) if i < len(parts)]
            n = _tidy(" ".join(p for p in order if p))
        elif key == "END":
            name = fn or n
            if name:
                names.setdefault(name.casefold(), name)
            fn = n = None
    return sorted(names.values(), key=str.casefold)[:MAX_CONTACTS]


def list_contacts(path: Path | None = None) -> dict:
    """{contacts: [{name}]} and, when there are none, a plain `note` saying why."""
    p = path or contacts_file()
    if not p.exists():
        if sys.platform == "darwin":
            return {"contacts": [], "note": (
                "JARVIS has no contacts yet. Open Text someone in the JARVIS app and press Import from "
                "Contacts to bring in the names and numbers from this Mac's Contacts app. Until then, "
                "type the phone number instead of a name.")}
        return {"contacts": [], "note": (
            "Phone Link keeps your contacts encrypted, so JARVIS can't read them. To text by name, "
            f"export your contacts from your phone as a .vcf file and save it as {p}. Until then, "
            "type the phone number instead of a name.")}
    try:
        names = names_from_vcard(p.read_text(encoding="utf-8-sig", errors="replace"))
    except OSError:
        return {"contacts": [], "note": f"JARVIS couldn't open {p.name}. Close any app using it and try again."}
    if not names:
        return {"contacts": [], "note": f"{p.name} has no contact names in it. Export it from your phone again."}
    return {"contacts": [{"name": n} for n in names]}
