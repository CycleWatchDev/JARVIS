"""HTTPS for the phone page, from Tailscale (used by companion.py).

When Tailscale's HTTPS certificates are switched on for the user's tailnet, the laptop has a name like
laptop.tail1234.ts.net that only devices in their Tailscale account can reach, and `tailscale cert` gets a
real certificate for it (from Let's Encrypt). iPhones only allow the microphone and notifications on
https:// pages, so the phone page needs this for talking to JARVIS and for notifications.

The certificate and its private key are kept in JARVIS's data folder (phone-tls/), which JARVIS never
reads out, attaches or sends. They're renewed when fewer than 20 days are left.

The same port answers both: a connection that starts with a TLS handshake is answered over HTTPS, and
anything else over plain HTTP (phones on home Wi-Fi, which reach the laptop by its .local name)."""
from __future__ import annotations

import json
import logging
import os
import shutil
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path

log = logging.getLogger("jarvis.phone_tls")

RENEW_DAYS = 20
CHECK_EVERY = 6 * 3600


def tailscale_cli() -> str:
    """The tailscale command, or '' when Tailscale isn't installed."""
    found = shutil.which("tailscale")
    if found:
        return found
    for p in (r"C:\Program Files\Tailscale\tailscale.exe",
              "/Applications/Tailscale.app/Contents/MacOS/Tailscale"):
        if os.path.exists(p):
            return p
    return ""


def _run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return None


def cert_domain(cli: str | None = None) -> str:
    """The laptop's HTTPS name on Tailscale ('' when Tailscale is off or HTTPS isn't switched on)."""
    cli = tailscale_cli() if cli is None else cli
    if not cli:
        return ""
    r = _run([cli, "status", "--json"], 10)
    if r is None or r.returncode != 0:
        return ""
    try:
        d = json.loads(r.stdout or "{}")
    except ValueError:
        return ""
    if d.get("BackendState") != "Running":
        return ""
    domains = [x for x in (d.get("CertDomains") or []) if isinstance(x, str) and x.endswith(".ts.net")]
    return domains[0] if domains else ""


def days_left(cert: Path) -> float:
    """Days until the certificate runs out (-1 when it can't be read)."""
    try:
        data = cert.read_bytes()
    except OSError:
        return -1.0
    try:
        from cryptography import x509
        c = x509.load_pem_x509_certificate(data)
        return (c.not_valid_after_utc.timestamp() - time.time()) / 86400
    except ImportError:                   # Tailscale's certificates last 90 days
        return 90 - (time.time() - cert.stat().st_mtime) / 86400
    except Exception:
        return -1.0


class PhoneTLS:
    """Keeps a Tailscale certificate for the phone page, and the TLS setup that uses it."""

    def __init__(self, data_dir, cli: str | None = None, domain_of=None):
        self.dir = Path(data_dir) / "phone-tls"
        self.cli = tailscale_cli() if cli is None else cli
        self._domain_of = domain_of
        self.domain = ""
        self.context: ssl.SSLContext | None = None
        self.error = ""
        self._checked = 0.0
        self._lock = threading.Lock()

    @property
    def cert(self) -> Path:
        return self.dir / "cert.pem"

    @property
    def key(self) -> Path:
        return self.dir / "key.pem"

    def url(self, port: int) -> str:
        """The secure address for phones, or '' when HTTPS isn't ready."""
        return f"https://{self.domain}:{port}/" if self.context is not None and self.domain else ""

    def refresh(self, force: bool = False) -> bool:
        """Gets or renews the certificate when needed. True when HTTPS is ready. Slow (seconds): call it
        from a background thread."""
        with self._lock:
            if not force and time.monotonic() - self._checked < CHECK_EVERY and self._checked:
                return self.context is not None
            self._checked = time.monotonic()
            if not self.cli:
                self.error = "Tailscale isn't installed."
                self.context = None
                return False
            domain = (self._domain_of or cert_domain)(self.cli)
            if not domain:
                self.error = "Tailscale is off, or HTTPS certificates aren't switched on in your Tailscale account."
                self.context = None
                return False
            if domain != self.domain or days_left(self.cert) < RENEW_DAYS:
                self.dir.mkdir(parents=True, exist_ok=True)
                r = _run([self.cli, "cert", "--cert-file", str(self.cert), "--key-file", str(self.key), domain], 120)
                if r is None or r.returncode != 0 or days_left(self.cert) <= 0:
                    self.error = "Tailscale couldn't get a certificate right now."
                    log.warning("phone HTTPS: no certificate yet")
                    return self.context is not None
                if sys.platform != "win32":
                    try:
                        os.chmod(self.key, 0o600)
                    except OSError:
                        pass
            try:
                ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
                ctx.minimum_version = ssl.TLSVersion.TLSv1_2
                ctx.load_cert_chain(str(self.cert), str(self.key))
            except (OSError, ssl.SSLError):
                self.error = "The certificate couldn't be loaded."
                self.context = None
                return False
            self.domain, self.context, self.error = domain, ctx, ""
            log.info("phone page: HTTPS ready")
            return True


def wrap_if_tls(sock, context: ssl.SSLContext | None, timeout: float = 60.0):
    """Looks at the first byte of a new connection: a TLS handshake (0x16) is answered over HTTPS when a
    certificate is ready. Returns the socket to use, or None to drop the connection."""
    import socket
    try:
        sock.settimeout(timeout)
        first = sock.recv(1, socket.MSG_PEEK)
    except OSError:
        return None
    if not first:
        return None
    if first != b"\x16":
        return sock
    if context is None:
        return None                       # HTTPS asked for before it's ready
    try:
        return context.wrap_socket(sock, server_side=True)
    except (OSError, ssl.SSLError):
        return None
