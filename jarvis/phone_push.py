"""Notifications on the phone (Web Push, used by companion.py).

A phone that turns notifications on in JARVIS gives the laptop an address at its push service (for an
iPhone, Apple's web.push.apple.com) and two keys. To notify it, the laptop encrypts the message for that
phone alone (RFC 8291: only the phone can read it, not Apple) and signs the request with the laptop's own
key (VAPID, RFC 8292), so the push service knows it comes from the same sender the phone agreed to.

The laptop's key lives in JARVIS's data folder (phone-push.pem). Only addresses at the known push services
are accepted, so a phone can't make the laptop send requests anywhere else."""
from __future__ import annotations

import base64
import json
import logging
import os
import struct
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

log = logging.getLogger("jarvis.phone_push")

PUSH_HOSTS = ("web.push.apple.com", ".push.apple.com", "fcm.googleapis.com", ".push.services.mozilla.com",
              ".notify.windows.com")
CONTACT = "https://github.com/CycleWatchDev/JARVIS"     # the VAPID contact: the project, never the user
RECORD = 4096


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def unb64u(s: str) -> bytes:
    s = str(s or "")
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def available() -> bool:
    try:
        import cryptography  # noqa: F401
        return True
    except ImportError:
        return False


def valid_subscription(sub) -> dict | None:
    """The parts of a browser's push subscription we keep, or None when it isn't one we'd send to."""
    if not isinstance(sub, dict):
        return None
    endpoint = str(sub.get("endpoint") or "")
    keys = sub.get("keys") if isinstance(sub.get("keys"), dict) else {}
    try:
        u = urlsplit(endpoint)
        p256dh, auth = unb64u(keys.get("p256dh")), unb64u(keys.get("auth"))
    except (ValueError, TypeError):
        return None
    host = (u.hostname or "").lower()
    if u.scheme != "https" or len(endpoint) > 1024 or u.port not in (None, 443):
        return None
    if not any(host == h or (h.startswith(".") and host.endswith(h)) for h in PUSH_HOSTS):
        return None
    if len(p256dh) != 65 or p256dh[0] != 4 or len(auth) != 16:
        return None
    return {"endpoint": endpoint, "p256dh": b64u(p256dh), "auth": b64u(auth)}


def _hkdf(salt: bytes, ikm: bytes, info: bytes, n: int) -> bytes:
    import hashlib
    import hmac
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    return hmac.new(prk, info + b"\x01", hashlib.sha256).digest()[:n]


def encrypt(payload: bytes, p256dh: str, auth: str, salt: bytes | None = None, private=None) -> bytes:
    """RFC 8291 (aes128gcm): the body only the phone with these keys can read."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    ua_public = unb64u(p256dh)
    secret = unb64u(auth)
    private = private or ec.generate_private_key(ec.SECP256R1())
    as_public = private.public_key().public_bytes(serialization.Encoding.X962,
                                                  serialization.PublicFormat.UncompressedPoint)
    peer = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public)
    shared = private.exchange(ec.ECDH(), peer)
    ikm = _hkdf(secret, shared, b"WebPush: info\x00" + ua_public + as_public, 32)
    salt = salt or os.urandom(16)
    cek = _hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = _hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    if len(payload) > RECORD - 17 - 86:
        raise ValueError("too long for one notification")
    body = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    return salt + struct.pack(">IB", RECORD, len(as_public)) + as_public + body


class Vapid:
    """The laptop's own key for push services, made once and kept in JARVIS's data folder."""

    def __init__(self, path):
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        self.path = Path(path)
        try:
            self.key = serialization.load_pem_private_key(self.path.read_bytes(), password=None)
        except (OSError, ValueError, TypeError):
            self.key = ec.generate_private_key(ec.SECP256R1())
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_bytes(self.key.private_bytes(serialization.Encoding.PEM,
                                                         serialization.PrivateFormat.PKCS8,
                                                         serialization.NoEncryption()))
            if sys.platform != "win32":
                try:
                    os.chmod(self.path, 0o600)
                except OSError:
                    pass
        self.public = b64u(self.key.public_key().public_bytes(serialization.Encoding.X962,
                                                              serialization.PublicFormat.UncompressedPoint))

    def header(self, endpoint: str, now: float | None = None) -> str:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
        u = urlsplit(endpoint)
        claims = {"aud": f"{u.scheme}://{u.netloc}", "exp": int((now or time.time()) + 12 * 3600), "sub": CONTACT}
        part = lambda o: b64u(json.dumps(o, separators=(",", ":")).encode())  # noqa: E731
        signing = part({"typ": "JWT", "alg": "ES256"}) + "." + part(claims)
        r, s = decode_dss_signature(self.key.sign(signing.encode(), ec.ECDSA(hashes.SHA256())))
        token = signing + "." + b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
        return f"vapid t={token}, k={self.public}"


def _post(url: str, body: bytes, headers: dict, timeout: float = 15) -> int:
    req = urllib.request.Request(url, data=body, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except (OSError, ValueError):
        return 0


def send(sub: dict, vapid: Vapid, message: dict, ttl: int = 86400, urgency: str = "normal") -> int:
    """Sends one notification. The HTTP status (201 = sent; 404/410 = the phone turned them off; 0 = no
    internet)."""
    if valid_subscription({"endpoint": sub.get("endpoint"),
                           "keys": {"p256dh": sub.get("p256dh"), "auth": sub.get("auth")}}) is None:
        return 400
    body = encrypt(json.dumps(message, ensure_ascii=False).encode("utf-8"), sub["p256dh"], sub["auth"])
    headers = {"Authorization": vapid.header(sub["endpoint"]), "TTL": str(int(ttl)), "Urgency": urgency,
               "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream"}
    return _post(sub["endpoint"], body, headers)
