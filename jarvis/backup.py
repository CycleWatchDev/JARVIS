"""An encrypted backup of what JARVIS remembers: memories, projects and the app's settings, in one file.

Use it to move to a new laptop: make a backup on the Memory page (Backup tab), copy the file over, and
restore it there. The file is locked with a passphrase you type into JARVIS's own page; JARVIS never
says it, saves it, or sends it anywhere (it never reaches Claude).

  * The passphrase is stretched with scrypt (a fresh random salt each time), and the contents are
    sealed with AES-256-GCM, so the file can't be read or quietly changed without the passphrase.
  * What's in it: the memories, the projects (notes, file paths, deadlines, chat) and app_prefs.json's
    settings. Never settings.cfg (the private calendar link and keys), the phone pairing keys, the
    conversation, contacts or anything else.
  * Restoring adds what's missing and never deletes anything. The camera, gestures, auto-lock and the
    phone page stay as they are on the new laptop: you switch those on yourself.
"""
from __future__ import annotations

import base64
import json
import os
import time
from pathlib import Path

MAGIC = "jarvis-backup"
VERSION = 1
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 15, 8, 1
MIN_PASSPHRASE = 8
MAX_FILE = 20 * 1024 * 1024
AAD = b"JARVIS backup v1"
# Settings a restore never switches on by itself: the camera, the phone page and auto-lock.
NOT_RESTORED = {"camera", "camera_index", "gestures", "presence_greet", "auto_lock", "phone"}


class BackupError(Exception):
    """A plain sentence for the page."""


def check_passphrase(passphrase: str) -> None:
    if not isinstance(passphrase, str) or len(passphrase) < MIN_PASSPHRASE:
        raise BackupError(f"Use a passphrase of at least {MIN_PASSPHRASE} characters. A few words is best.")


def _key(passphrase: str, salt: bytes, n: int = SCRYPT_N, r: int = SCRYPT_R, p: int = SCRYPT_P) -> bytes:
    from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
    return Scrypt(salt=salt, length=32, n=n, r=r, p=p).derive(passphrase.encode("utf-8"))


def seal(payload: dict, passphrase: str) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    check_passphrase(passphrase)
    salt, nonce = os.urandom(16), os.urandom(12)
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    sealed = AESGCM(_key(passphrase, salt)).encrypt(nonce, data, AAD)
    b64 = lambda b: base64.b64encode(b).decode("ascii")
    return json.dumps({"format": MAGIC, "version": VERSION, "kdf": "scrypt", "n": SCRYPT_N, "r": SCRYPT_R,
                       "p": SCRYPT_P, "salt": b64(salt), "nonce": b64(nonce), "data": b64(sealed)},
                      indent=1).encode("utf-8")


def unseal(blob: bytes, passphrase: str) -> dict:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    if not isinstance(passphrase, str) or not passphrase:
        raise BackupError("Type the backup's passphrase first.")
    if len(blob) > MAX_FILE:
        raise BackupError("That file is too big to be a JARVIS backup.")
    try:
        head = json.loads(blob.decode("utf-8"))
        if head.get("format") != MAGIC or head.get("kdf") != "scrypt":
            raise ValueError
        if int(head.get("version", 0)) > VERSION:
            raise BackupError("That backup is from a newer JARVIS. Update JARVIS first, then restore it.")
        n, r, p = int(head["n"]), int(head["r"]), int(head["p"])
        if not (2 ** 14 <= n <= 2 ** 20 and n & (n - 1) == 0 and 1 <= r <= 16 and 1 <= p <= 4):
            raise ValueError                           # odd settings: refuse rather than spin for minutes
        salt, nonce = base64.b64decode(head["salt"]), base64.b64decode(head["nonce"])
        sealed = base64.b64decode(head["data"])
    except BackupError:
        raise
    except Exception:
        raise BackupError("That isn't a JARVIS backup file.")
    try:
        data = AESGCM(_key(passphrase, salt, n, r, p)).decrypt(nonce, sealed, AAD)
    except InvalidTag:
        raise BackupError("That passphrase doesn't open this backup (or the file was changed).")
    try:
        payload = json.loads(data.decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError
    except Exception:
        raise BackupError("That backup is damaged.")
    return payload


# --- what goes in, and back out ---------------------------------------------------------------------

def collect(store, prefs=None, data_dir: Path | None = None) -> dict:
    """Memories, projects and the app's settings. Nothing else (never settings.cfg)."""
    from .memory import Memory
    from .projects import Projects
    memories = [{"text": m["text"], "created": m["created"], "source": m["source"]}
                for m in reversed(Memory(store).items())]
    ps = Projects(store)
    projects = []
    for p in reversed(ps.list()):
        full = ps.get(p["id"]) or {"items": []}
        projects.append({"name": p["name"], "created": p["created"],
                         "items": [{"kind": it["kind"], "text": it["text"], "path": it["path"], "due": it["due"],
                                    "created": it["created"]} for it in full["items"]]})
    if prefs is None and data_dir is not None:
        from .prefs import Prefs
        prefs = Prefs(data_dir)
    return {"made": time.strftime("%Y-%m-%d %H:%M"), "memories": memories, "projects": projects,
            "prefs": dict(prefs.values) if prefs is not None else {}}


def restore(payload: dict, store, prefs=None, data_dir: Path | None = None) -> dict:
    """Adds what's missing; never deletes. Returns how much came back."""
    from .memory import Memory
    from .projects import Projects
    mem = Memory(store)
    counts = {"memories": 0, "projects": 0, "items": 0, "settings": 0, "skipped": 0}
    for m in payload.get("memories") or []:
        if not isinstance(m, dict):
            continue
        source = m.get("source") if m.get("source") in ("you", "jarvis", "learned") else "jarvis"
        r = mem.add(m.get("text"), source=source)
        if r.get("ok") and not r.get("already"):
            counts["memories"] += 1
        elif not r.get("ok"):
            counts["skipped"] += 1
    if counts["memories"]:
        mem._changed()                      # the brain's prompt picks them up before its next request
    ps = Projects(store)
    for p in payload.get("projects") or []:
        if not isinstance(p, dict):
            continue
        made = ps.create(p.get("name"))
        if not made.get("ok"):
            counts["skipped"] += 1
            continue
        if not made.get("already"):
            counts["projects"] += 1
        have = ps.get(made["project"]["id"]) or {"items": []}
        seen = {(it["kind"], it["text"], it["path"], it["due"][:10]) for it in have["items"]}
        for it in p.get("items") or []:
            if not isinstance(it, dict):
                continue
            sig = (str(it.get("kind")), str(it.get("text") or ""), str(it.get("path") or ""), str(it.get("due") or "")[:10])
            if sig in seen:
                continue
            r = ps.add(made["project"]["id"], it.get("kind"), it.get("text"), it.get("path"), it.get("due"))
            if r.get("ok"):
                counts["items"] += 1
                seen.add(sig)
            else:
                counts["skipped"] += 1
    if prefs is None and data_dir is not None:
        from .prefs import Prefs
        prefs = Prefs(data_dir)
    saved = payload.get("prefs") if isinstance(payload.get("prefs"), dict) else {}
    if prefs is not None:
        from .prefs import SPEC
        for k, v in saved.items():
            if k not in SPEC or k in NOT_RESTORED or prefs.values.get(k) == v:
                continue
            try:
                prefs.set(k, v)
                counts["settings"] += 1
            except Exception:
                counts["skipped"] += 1
    return counts


def export_to(path, passphrase: str, store, prefs=None, data_dir: Path | None = None) -> dict:
    check_passphrase(passphrase)
    payload = collect(store, prefs, data_dir)
    blob = seal(payload, passphrase)
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(blob)
    os.replace(tmp, path)
    return {"ok": True, "memories": len(payload["memories"]), "projects": len(payload["projects"]),
            "file": path.name}


def import_from(path, passphrase: str, store, prefs=None, data_dir: Path | None = None) -> dict:
    path = Path(path)
    try:
        if path.stat().st_size > MAX_FILE:
            raise BackupError("That file is too big to be a JARVIS backup.")
        blob = path.read_bytes()
    except OSError:
        raise BackupError("Couldn't read that file.")
    return {"ok": True, **restore(unseal(blob, passphrase), store, prefs, data_dir)}
