"""Contact names for the JARVIS page's Phone panel: names only, never numbers or emails.

Phone Link keeps the contacts it syncs from the phone in an encrypted database that only Phone Link
can open, so JARVIS doesn't read it. Instead it reads a contacts export from the phone (a .vcf
file: Contacts > Export on Android, or Share contact on iPhone) saved on the laptop at
~/.jarvis/contacts.vcf. Only the names leave this module. Texting still goes through JARVIS and
Phone Link, which find the number themselves.
"""
from __future__ import annotations

import os
import quopri
import re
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
        return {"contacts": [], "note": (
            "Phone Link keeps your contacts encrypted, so JARVIS can't list them. To see names here, "
            f"export your contacts from your phone as a .vcf file and save it as {p}. You can still "
            "type a name: JARVIS finds the number in Phone Link when it texts.")}
    try:
        names = names_from_vcard(p.read_text(encoding="utf-8-sig", errors="replace"))
    except OSError:
        return {"contacts": [], "note": f"JARVIS couldn't open {p.name}. Close any app using it and try again."}
    if not names:
        return {"contacts": [], "note": f"{p.name} has no contact names in it. Export it from your phone again."}
    return {"contacts": [{"name": n} for n in names]}
