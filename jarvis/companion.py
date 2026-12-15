"""JARVIS on your phone (the "Your phone" box in the app): a page your phone opens over your home Wi-Fi, or over
Tailscale, to talk to the JARVIS running on this laptop.

How it stays safe:
  * Off until you turn it on. The server listens only while it is switched on.
  * Pairing by QR code. The laptop makes a random 32-byte key for each phone and shows it in a QR
    code, after the "#" of the link: browsers never send that part over the network. The phone keeps
    the key and signs every request with it (HMAC-SHA256 over the time, a counter, the path and the
    body). The key itself never crosses the Wi-Fi, so someone else on the network can't act as you.
  * Actions (send, answer, stop) must carry a counter higher than the last one, so a recorded request
    can't be played again. Checking for news (poll) only reads.
  * Only phones on your own network: addresses from the internet are refused outright. On ordinary
    Wi-Fi it only answers on networks you've marked as home, because plain Wi-Fi isn't encrypted and
    someone on a shared network could read the chat. Tailscale is allowed anywhere (Tailscale encrypts
    everything), but only a connection that arrived on the laptop's own Tailscale address counts: other
    100.x addresses are also used by some hotel, school and phone-hotspot networks.
  * The key in the QR code is used once: the phone's first request gets a new key back, wrapped with the
    old one, and the old one stops working. A photo of the code, or the link left in a browser, is then
    useless. "Secure address only" (a setting) refuses everything over plain http once HTTPS is ready.
  * Nothing new is allowed. A phone message goes to JARVIS through the same path as the Claude app
    (bridge.run_task): the same brain, the same safety policy. Its "Shall I?" questions go to the
    phone, with Yes and No; no answer within two minutes counts as no.
  * Photos, files and videos from the phone arrive in signed pieces (each piece is its own signed
    request) and are saved in the "JARVIS From phone" folder; nothing is opened or run. JARVIS can
    look at them only through attachments.py. "Show me the screen" sends a snapshot only to a paired
    phone, and the laptop shows that it happened. Sending a file or link to the phone is a JARVIS
    tool that asks first, every time; or a click on a file in the laptop app.
  * Over Tailscale with HTTPS switched on, the page has a secure address (phone_tls.py), which iPhones
    need before they allow the microphone (phone_voice.py) and notifications (phone_push.py).

State lives in companion.json in JARVIS's data folder: the paired phones (with their keys), and the
networks you've marked as home.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import socket
import struct
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .companion_memory import MEMORY_ROUTES, RemembersMixin
from .phone_tls import PhoneTLS, wrap_if_tls

log = logging.getLogger(__name__)

WEB = Path(__file__).resolve().parent / "app" / "web"
PORT = 47300                         # not 8765 (another app of the user's uses that)
PAIR_MINUTES = 10                    # a QR code works this long, until the phone first uses it
MAX_PHONES = 5
MAX_RECEIVED = 200                 # finished uploads waiting to go with a message
ASK_SECONDS = 120                    # a question nobody answers is a no
CLOCK_SLACK = 600                    # seconds a phone's clock may differ from the laptop's
MAX_SHARE = 50 * 1024 * 1024         # one share from another app (the 📎 in the page takes more)
MAX_BODY = 96 * 1024                 # a message, or clipboard text (remote.MAX_CLIP characters)
CHUNK = 1024 * 1024                  # bytes in one upload piece (each signed on its own)
MAX_UPLOADS = 5                      # files in one message
MAX_MESSAGES = 200       # messages the phone page keeps (one saved chat, mostly)
PHONE_NOTE = ("\n(Typed on the user's phone, which is paired with this laptop; they may not be at the "
              "laptop. Reply in plain text, one to three short sentences: what you did, or why not.)")

_LAN = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
_TAILSCALE = ipaddress.ip_network("100.64.0.0/10")    # Tailscale's range, and carrier-grade NAT's too
TAILSCALE_LABEL = "Tailscale (works anywhere)"
NEW_KEY_GRACE = PAIR_MINUTES * 60    # a just-paired phone's QR key: until its new key is first used
OLD_KEY_GRACE = 30 * 86400           # a phone paired before keys were replaced: its other copy may move over
HTTPS_ONLY = ("This laptop only answers on its secure address now. Tap “Switch to the secure address” (Tailscale "
              "must be on), or turn off “Secure address only” on the laptop.")


def port() -> int:
    try:
        return int(os.environ.get("JARVIS_PHONE_PORT") or PORT)
    except ValueError:
        return PORT


# --- the laptop's own Tailscale address ------------------------------------------------------------
# 100.64.0.0/10 isn't only Tailscale: hotel, school and phone-hotspot networks use it too (carrier-grade
# NAT). So a phone counts as "on Tailscale" only when its connection arrived on this laptop's own
# Tailscale address, which the tailscale command says (read-only). Kept five minutes.
_ts_ip: tuple[float, str] = (0.0, "")
_ts_lock = threading.Lock()
TS_CHECK = 300


def _in_tailscale_range(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.version == 4 and a in _TAILSCALE


def _ask_tailscale_ip() -> str:
    """`tailscale ip -4`, else the network adapter named Tailscale (Windows); '' when there's neither."""
    from . import phone_tls
    cli = phone_tls.tailscale_cli()            # on a Mac it may live inside Tailscale.app
    if cli:
        r = phone_tls._run([cli, "ip", "-4"], 5)
        if r is not None and r.returncode == 0:
            for word in (r.stdout or "").split():
                if _in_tailscale_range(word):
                    return word
    try:
        import psutil
        for name, addrs in psutil.net_if_addrs().items():
            if name.lower().startswith("tailscale"):
                for a in addrs:
                    if a.family == socket.AF_INET and _in_tailscale_range(a.address):
                        return a.address
    except Exception:
        pass
    return ""


def tailscale_ip(fresh: bool = False) -> str:
    """This laptop's address on Tailscale, or '' when Tailscale isn't installed or isn't running."""
    global _ts_ip
    with _ts_lock:
        t, ip = _ts_ip
        if fresh or not t or time.monotonic() - t > TS_CHECK:
            ip = _ask_tailscale_ip()
            _ts_ip = (time.monotonic(), ip)
        return ip


# --- the Windows firewall ------------------------------------------------------------------------
# Windows drops a phone's requests unless a rule lets them in. If JARVIS's Python was first allowed
# on "Public" networks only, a home (Private) network stays blocked and Windows never asks again.
# JARVIS's own rule is narrow: only its phone port, and only from the home network, or from Tailscale to
# the laptop's own Tailscale address (not any 100.x address: hotspots use those too).
FIREWALL_RULE = "JARVIS-phone"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def firewall_state() -> str:
    """'ok' when JARVIS's firewall rule is there, 'missing' when not, 'update' when it's an older rule that
    lets in any 100.x address (or one for another Tailscale address), '' off Windows or unknown."""
    if sys.platform != "win32":
        return ""
    try:
        r = subprocess.run(["netsh", "advfirewall", "firewall", "show", "rule", "name=" + FIREWALL_RULE],
                           capture_output=True, timeout=5, creationflags=_NO_WINDOW)
    except Exception:
        return ""
    if r.returncode != 0:
        return "missing"
    ts = tailscale_ip()                  # netsh's words depend on Windows' language; the address doesn't
    out = (r.stdout or b"").decode("utf-8", "replace") if isinstance(r.stdout, bytes) else str(r.stdout or "")
    return "update" if ts and ts not in out else "ok"


def firewall_command(p: int, ts_ip: str = "") -> str:
    """cmd.exe arguments that replace JARVIS's rule: the home network (private), and, when Tailscale is
    running, Tailscale phones reaching the laptop's own Tailscale address."""
    add = f"netsh advfirewall firewall add rule name={FIREWALL_RULE} dir=in action=allow protocol=TCP localport={int(p)}"
    cmd = (f"/c netsh advfirewall firewall delete rule name={FIREWALL_RULE} >nul 2>&1"
           f" & {add} profile=private remoteip=localsubnet")
    if _in_tailscale_range(ts_ip):       # only ever a plain address in the command
        cmd += f" & {add} profile=any localip={ipaddress.ip_address(ts_ip)} remoteip={_TAILSCALE}"
    return cmd


def allow_firewall() -> str:
    """Adds JARVIS's rule through Windows' own admin prompt. '' when Windows ran it, else why not."""
    if sys.platform != "win32":
        return "Only Windows needs this."
    try:
        import ctypes
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "cmd.exe", firewall_command(port(), tailscale_ip(fresh=True)),
                                                 None, 0)
    except Exception as e:
        return f"Couldn't ask Windows: {e}"
    return "" if rc > 32 else "Nothing changed: Windows' prompt was closed."


def _plain_ip(ip: str):
    try:
        a = ipaddress.ip_address(str(ip or "").split("%")[0])
    except ValueError:
        return None
    return a.ipv4_mapped if getattr(a, "ipv4_mapped", None) else a


def client_kind(ip: str, local: str = "") -> str:
    """'local', 'tailscale' or 'lan' for a phone at `ip` whose connection arrived on the laptop's address
    `local`; '' to refuse it. A 100.x phone counts as Tailscale only on the laptop's own Tailscale address."""
    a = _plain_ip(ip)
    if a is None:
        return ""
    if a.is_loopback:
        return "local"
    if a.version == 4 and a in _TAILSCALE:
        mine = tailscale_ip()
        here = _plain_ip(local)
        return "tailscale" if mine and here is not None and str(here) == mine else ""
    if a.version == 4 and any(a in n for n in _LAN):
        return "lan"
    return ""


_HOME_SUFFIXES = (".local", ".lan", ".home", ".localdomain", ".home.arpa", ".internal")


def host_ok(host: str, local: str = "", tls_domain: str = "") -> bool:
    """The Host a browser asked for is one of this laptop's own: an address, localhost, its name (alone,
    .local and other home-router names), or its Tailscale name. Anything else is a web page elsewhere
    pointing its own name at the laptop (DNS rebinding), and is refused."""
    h = str(host or "").strip().lower()
    if not h:
        return True                                      # very old clients send none; browsers always do
    if h.startswith("["):                                # [v6]:port
        h = h[1:h.find("]")] if "]" in h else h[1:]
    elif h.count(":") == 1:
        h = h.split(":")[0]
    h = h.rstrip(".")
    if _plain_ip(h) is not None or h == "localhost" or h.endswith(".localhost"):
        return True                                      # a name is needed to rebind; an address can't be
    if tls_domain and h == tls_domain.lower().rstrip("."):
        return True
    me = socket.gethostname().split(".")[0].strip().lower()
    first, _, rest = h.partition(".")
    if me and first == me and (not rest or h.endswith(_HOME_SUFFIXES) or h.endswith(".ts.net")):
        return True
    mine = tailscale_ip()
    on_ts = bool(mine) and str(_plain_ip(local) or "") == mine
    return on_ts and (not rest or h.endswith(".ts.net"))       # MagicDNS names, over Tailscale only


# --- which network the laptop is on ---------------------------------------------------------------
def _run(cmd: list[str]) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=4,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except Exception:
        return ""


def current_network() -> tuple[str, str]:
    """(id, label) for the network the laptop is on now, or ('', '') when it can't tell (a cable, or
    no network). Windows: the Wi-Fi name. A Mac: the Wi-Fi name if macOS shares it, else the router's
    hardware address (which stays the same on the same home network)."""
    if sys.platform == "win32":
        from .app.system import wifi
        name = wifi().get("name", "")
        return ("wifi:" + name, name) if name else ("", "")
    if sys.platform == "darwin":
        m = re.search(r"Current Wi-Fi Network:\s*(.+)", _run(["networksetup", "-getairportnetwork", "en0"]))
        if m and m.group(1).strip():
            name = m.group(1).strip()
            return "wifi:" + name, name
        gw = re.search(r"gateway:\s*([\d.]+)", _run(["route", "-n", "get", "default"]))
        if gw:
            mac = re.search(r"\bat ([0-9a-f]{1,2}(?::[0-9a-f]{1,2}){5})", _run(["arp", "-n", gw.group(1)]), re.I)
            if mac:
                return "router:" + mac.group(1).lower(), "this network (router …" + mac.group(1)[-8:] + ")"
    return "", ""


_names: dict[str, tuple[float, str]] = {}


def local_name(ip: str) -> str:
    """The laptop's name on the home network ("laptop.local"), when it answers to it there, else "".
    A home-screen JARVIS opened by name keeps working when the router hands the laptop a new address.
    Asked over mDNS on that network, and remembered for ten minutes."""
    t, name = _names.get(ip, (0.0, ""))
    if time.monotonic() - t < 600 and t:
        return name
    name = ""
    host = socket.gethostname().split(".")[0].strip().lower()
    if re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", host):
        q = struct.pack(">HHHHHH", 0, 0, 1, 0, 0, 0) + bytes([len(host)]) + host.encode() + b"\x05local\x00"
        q += struct.pack(">HH", 1, 0x8001)                    # an address, answered straight back
        s = None
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
            s.bind((ip, 0))
            s.settimeout(1.0)
            s.sendto(q, ("224.0.0.251", 5353))
            end = time.monotonic() + 1.0
            while time.monotonic() < end:
                data, _ = s.recvfrom(2048)
                if socket.inet_aton(ip) in data and host.encode() in data.lower():
                    name = host + ".local"
                    break
        except OSError:
            pass
        finally:
            if s is not None:
                s.close()
    _names[ip] = (time.monotonic(), name)
    return name


def addresses() -> list[tuple[str, str]]:
    """[(label, ip)]: the laptop's address on the Wi-Fi, and on Tailscale if it's running (its own
    Tailscale address, never a hotspot's 100.x one)."""
    out = []
    try:                                  # the address the laptop would use to reach the internet;
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)    # connecting a UDP socket sends nothing
        s.connect(("192.0.2.1", 9))
        ip = s.getsockname()[0]
        s.close()
        if client_kind(ip) == "lan":
            out.append(("Home Wi-Fi", ip))
    except OSError:
        pass
    ts = tailscale_ip()
    if ts:
        out.append((TAILSCALE_LABEL, ts))
    return out


def _key_bytes(key: str) -> bytes:
    return base64.urlsafe_b64decode(key + "=" * (-len(key) % 4))


def signature(key: str, ts: int, count: int, path: str, body: bytes) -> str:
    """What the phone page computes (companion.js sign()): HMAC-SHA256, hex."""
    msg = f"{ts}\n{count}\n{path}\n".encode("utf-8") + body
    return hmac.new(_key_bytes(key), msg, hashlib.sha256).hexdigest()


# A new key for the phone travels wrapped in its old one (companion.js takeKey()). Phone browsers have no
# crypto of their own on http pages, so it's HMAC-SHA256 both ways: a one-time pad from a random nonce,
# and a tag that proves the laptop (which knows the old key) sent it. Only the phone can unwrap it.
def _pad(old: str, dev_id: str, nonce: bytes) -> bytes:
    return hmac.new(_key_bytes(old), f"jarvis-rekey\n{dev_id}\n".encode() + nonce, hashlib.sha256).digest()


def _tag(old: str, dev_id: str, nonce: bytes, ct: bytes) -> str:
    return hmac.new(_key_bytes(old), f"jarvis-rekey-tag\n{dev_id}\n".encode() + nonce + ct, hashlib.sha256).hexdigest()


def wrap_key(old: str, new: str, dev_id: str) -> str:
    nonce = secrets.token_bytes(16)
    ct = bytes(a ^ b for a, b in zip(_key_bytes(new), _pad(old, dev_id, nonce)))
    return f"{nonce.hex()}.{ct.hex()}.{_tag(old, dev_id, nonce, ct)}"


def unwrap_key(old: str, wrapped: str, dev_id: str) -> str:
    """The new key from wrap_key(), or '' when it wasn't wrapped with `old` (what companion.js does)."""
    try:
        nonce, ct, tag = (bytes.fromhex(x) if i < 2 else x for i, x in enumerate(str(wrapped).split(".")))
    except ValueError:
        return ""
    if len(ct) != 32 or not hmac.compare_digest(_tag(old, dev_id, nonce, ct), str(tag)):
        return ""
    raw = bytes(a ^ b for a, b in zip(ct, _pad(old, dev_id, nonce)))
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _drop_old(dev: dict) -> None:
    for k in ("old", "old_until", "old_stays"):
        dev.pop(k, None)


class Companion(RemembersMixin):          # RemembersMixin: memories and the shared conversation (1.10)
    def __init__(self, data_dir, bridge=None, loop: asyncio.AbstractEventLoop | None = None, hud=None,
                 network=current_network, now=time.time):
        self.path = Path(data_dir) / "companion.json"
        self.bridge, self.loop, self.hud = bridge, loop, hud
        self.data_dir = Path(data_dir)
        self._network, self._now = network, now
        self._net_cache: tuple[float, tuple[str, str]] = (0.0, ("", ""))
        self.turned_away = 0.0               # when a phone last tried from a network not marked as home
        self.lock = threading.RLock()
        self.messages: list[dict] = []
        self._next_msg = 0
        self.session = secrets.token_hex(4)      # message numbers start again after a restart: tells the phone
        self.question: dict | None = None
        self._answers: dict[str, asyncio.Future] = {}
        self.working = False
        self.last_seen = 0.0
        self._polls: dict[str, int] = {}         # by phone: the last poll's counter (a replayed poll is refused)
        self._fw = ("", 0.0)                     # (firewall_state(), when), kept 30 s
        self.uploads: dict[str, dict] = {}       # pieces arriving from the phone
        self.received: dict[str, dict] = {}      # finished uploads, by id (attachments.add)
        self.shared: dict[str, dict] = {}        # by phone: files and text shared from other apps, not yet shown
        self.outbox: dict[str, dict] = {}        # files sent to the phone, by id
        self.server: ThreadingHTTPServer | None = None
        self.error = ""
        self.tls = PhoneTLS(self.data_dir)       # the secure address over Tailscale, once it's switched on
        self.whisper = None                      # () -> the speech model, for talking from the phone
        self.planner = None                      # JARVIS's calendar copy, for the morning brief
        self.address = "sir"
        self._vapid = None
        self._weather = None
        self._stop = threading.Event()

    # --- stored state --------------------------------------------------------------------------
    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                from .privacy import register_secret
                for x in d.get("devices", []):           # JARVIS's own rules never hand a phone key out
                    if isinstance(x, dict):
                        register_secret(x.get("key"))
                        register_secret(x.get("old"))
                return {"devices": [x for x in d.get("devices", []) if isinstance(x, dict)],
                        "networks": [x for x in d.get("networks", []) if isinstance(x, dict)],
                        "brief_day": str(d.get("brief_day") or "")}       # the day the morning brief last came
        except (OSError, ValueError):
            pass
        return {"devices": [], "networks": [], "brief_day": ""}

    def _save(self, d: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
        if os.name != "nt":
            os.chmod(tmp, 0o600)                         # the phones' keys: readable by this user only
        os.replace(tmp, self.path)
        from .privacy import register_secret
        for x in d.get("devices", []):
            register_secret(x.get("key"))
            register_secret(x.get("old"))

    def _live(self, d: dict) -> list[dict]:
        """Phones that are paired, or waiting to be paired and not expired."""
        now = self._now()
        return [x for x in d["devices"] if not x.get("pending") or x.get("expires", 0) > now]

    def devices(self) -> list[dict]:
        """For Settings: never the keys. `ip` and `via`: where the phone last asked from, so a stranger
        stands out."""
        with self.lock:
            return [{"id": x["id"], "name": x["name"], "added": x.get("added", 0), "last": x.get("last", 0),
                     "pending": bool(x.get("pending")), "ip": str(x.get("ip") or ""), "via": str(x.get("via") or "")}
                    for x in self._live(self._load())]

    def https_only(self) -> bool:
        """"Secure address only" is on and the secure address is ready: plain http gets nothing."""
        return bool(self._pref("phone_https_only", False)) and bool(self.tls.url(port()))

    def pair(self) -> dict:
        """A new key for one phone, shown as a QR code until the phone first uses it (it's then replaced)."""
        from .qr import matrix
        secure = self.tls.url(port())
        links = [(label, secure if secure and label == TAILSCALE_LABEL else
                  f"http://{(local_name(ip) if label == 'Home Wi-Fi' else '') or ip}:{port()}/")
                 for label, ip in addresses()]
        if self.https_only():
            links = [(label, url) for label, url in links if url == secure]
        if not links:
            return {"ok": False, "error": "This laptop isn't on a home network or Tailscale right now."}
        with self.lock:
            d = self._load()
            live = self._live(d)
            live = [x for x in live if not x.get("pending")]          # a new code replaces an unused one
            if len(live) >= MAX_PHONES:
                return {"ok": False, "error": f"{MAX_PHONES} phones are paired already. Remove one first."}
            n = 1
            while any(x["name"] == f"Phone {n}" for x in live):
                n += 1
            dev = {"id": secrets.token_hex(4), "name": f"Phone {n}", "key": secrets.token_urlsafe(32),
                   "added": self._now(), "last": 0, "count": 0, "pending": True,
                   "expires": self._now() + PAIR_MINUTES * 60}
            d["devices"] = live + [dev]
            self._save(d)
        out = []
        for label, url in links:
            link = f"{url}#d={dev['id']}&k={dev['key']}"
            rows = ["".join("1" if dark else "0" for dark in row) for row in matrix(link)]
            out.append({"label": label, "link": link, "rows": rows})      # the app draws it square by square
        return {"ok": True, "name": dev["name"], "minutes": PAIR_MINUTES, "codes": out}

    def remove(self, dev_id: str) -> bool:
        with self.lock:
            d = self._load()
            keep = [x for x in d["devices"] if x.get("id") != dev_id]
            if len(keep) == len(d["devices"]):
                return False
            d["devices"] = keep
            self._save(d)
            return True

    # --- home networks -------------------------------------------------------------------------
    def network(self) -> tuple[str, str]:
        t, net = self._net_cache
        if self._now() - t > 20:
            net = self._network()
            self._net_cache = (self._now(), net)
        return net

    def networks(self) -> list[dict]:
        return [{"id": x["id"], "label": x.get("label", "")} for x in self._load()["networks"]]

    def allow_network(self) -> dict:
        self._net_cache = (0.0, ("", ""))
        net_id, label = self.network()
        if not net_id:
            return {"ok": False, "error": "JARVIS can't tell which network this is (on a cable, or offline)."}
        with self.lock:
            d = self._load()
            if not any(x.get("id") == net_id for x in d["networks"]):
                d["networks"].append({"id": net_id, "label": label})
                self._save(d)
        return {"ok": True}

    def forget_network(self, net_id: str) -> bool:
        with self.lock:
            d = self._load()
            keep = [x for x in d["networks"] if x.get("id") != net_id]
            if len(keep) == len(d["networks"]):
                return False
            d["networks"] = keep
            self._save(d)
            return True

    def on_home_network(self) -> bool:
        net_id, _ = self.network()
        return bool(net_id) and any(x.get("id") == net_id for x in self._load()["networks"])

    def info(self) -> dict:
        """Everything the phone page in the app shows."""
        net_id, label = self.network()
        return {"running": self.running, "port": port(), "error": self.error,
                "network": {"id": net_id, "label": label, "home": self.on_home_network()},
                "networks": self.networks(), "devices": self.devices(),
                "connected": self.connected(), "firewall": self.firewall(), "blocked": self.blocked(),
                "secure": self.tls.url(port()), "secure_why": self.tls.error}

    def connected(self) -> bool:
        return self._now() - self.last_seen < 30

    def firewall(self, fresh: bool = False) -> str:
        state, at = self._fw
        if fresh or not at or time.monotonic() - at > 30:
            state = firewall_state()
            self._fw = (state, time.monotonic())
        return state

    def brief(self) -> dict:
        """For the phone box: no network or firewall lookups."""
        return {"paired": sum(1 for d in self.devices() if not d.get("pending")), "connected": self.connected(),
                "running": self.running, "blocked": self.blocked()}

    def blocked(self) -> bool:
        """A phone tried in the last ten minutes, but this network isn't marked as home."""
        return bool(self.turned_away) and self._now() - self.turned_away < 600 and not self.on_home_network()

    # --- who may ask ---------------------------------------------------------------------------
    def check_client(self, ip: str, local: str = "") -> str:
        """'' when this address may use the page, else why not. `local`: the laptop's address it arrived on."""
        kind = client_kind(ip, local)
        if not kind:
            return "Only phones on your own network can use JARVIS."
        if kind == "lan" and not self.on_home_network():
            self.turned_away = self._now()
            return NOT_HOME
        return ""

    def verify(self, path: str, body: bytes, headers, ip: str = "", via: str = "",
               secure: bool = False) -> tuple[dict | None, int, str]:
        """(phone, 200, '') for a request signed by a paired phone; else (None, status, reason), or
        ({"rekey": ...}, 401, reason) when the phone must take its new key first (and then ask again).

        Replacing keys: a phone's first request from a page that can take a new key (X-Jarvis-Rekey) gets
        one, wrapped in the old key. A just-paired phone's QR key then works only until the new key is
        first used (or ten minutes); for a phone paired before this, the old key may still be swapped
        for 30 days, so its other copy (Safari and the home-screen JARVIS keep separate storage on an
        iPhone) moves over too, and a page that hasn't reloaded yet keeps working meanwhile."""
        dev_id = str(headers.get("X-Jarvis-Device") or "")
        try:
            ts = int(headers.get("X-Jarvis-Time") or "")
            count = int(headers.get("X-Jarvis-Count") or "")
        except ValueError:
            return None, 401, "This phone isn't paired. Scan the code from “Your phone” on the laptop."
        sig = str(headers.get("X-Jarvis-Sig") or "")
        gone = "This phone isn't paired any more. Scan a new code from “Your phone” on the laptop."
        with self.lock:
            d = self._load()
            dev = next((x for x in self._live(d) if x.get("id") == dev_id), None)
            if dev is None:
                return None, 401, gone
            now = self._now()
            changed = False
            if dev.get("old") and dev.get("old_until", 0) <= now:        # the old key's time is up
                _drop_old(dev)
                changed = True
            if hmac.compare_digest(signature(dev["key"], ts, count, path, body), sig):
                used = "key"
            elif dev.get("old") and hmac.compare_digest(signature(dev["old"], ts, count, path, body), sig):
                used = "old"
            else:
                if changed:
                    self._save(d)
                return None, 401, gone
            if abs(now - ts) > CLOCK_SLACK:
                return None, 401, "This phone's clock is too far from the laptop's. Check the time on both."
            if str(headers.get("X-Jarvis-Rekey") or "") == "1" and (used == "old" or not dev.get("v")):
                if used == "key":                     # this phone's first new key
                    dev["old"], dev["key"] = dev["key"], secrets.token_urlsafe(32)
                    dev["old_stays"] = not dev.get("pending")
                    dev["old_until"] = now + (OLD_KEY_GRACE if dev["old_stays"] else NEW_KEY_GRACE)
                    dev["v"] = 2
                    dev.pop("pending", None)
                    dev.pop("expires", None)
                    self._save(d)
                    log.info("phone %s: key replaced", dev["id"])
                return {"rekey": wrap_key(dev["old"], dev["key"], dev["id"])}, 401, "This phone has a new key. Ask again."
            if used == "key" and dev.get("old") and not dev.get("old_stays"):
                _drop_old(dev)                       # the phone has its new key
                changed = True
            fresh = True
            if path == "/api/poll":                  # checking for news: a counter of its own, kept in memory
                if count:
                    if count <= self._polls.get(dev["id"], 0):
                        return None, 409, "That request was already used."
                    self._polls[dev["id"]] = count
                else:
                    fresh = False                    # an older page: it reads, but empties nothing
            else:                                    # actions: each counter only once
                if count <= int(dev.get("count", 0)):
                    return None, 409, "That request was already used."
                dev["count"] = count
                changed = True
            if dev.get("pending"):
                dev.pop("pending", None)
                dev.pop("expires", None)
                changed = True
            if fresh:
                if ip and (dev.get("ip") != ip or dev.get("via") != via):
                    dev["ip"], dev["via"] = ip, via
                    changed = True
                if secure and not dev.get("tls"):
                    dev["tls"] = True                # this phone has used the secure address
                    changed = True
                if now - dev.get("last", 0) > 60 or changed:
                    dev["last"] = now
                    changed = True
            if changed:
                self._save(d)
            if fresh:
                self.last_seen = now
            return {"id": dev["id"], "name": dev["name"], "fresh": fresh, "tls": bool(dev.get("tls"))}, 200, ""

    def poll_count(self, dev_id: str) -> int:
        return self._polls.get(str(dev_id), 0)

    # --- what the phone can do -----------------------------------------------------------------
    def handle(self, path: str, req: dict, phone: dict, secure: bool = False) -> dict:
        if path in MEMORY_ROUTES:                    # companion_memory.py
            return self.memory_route(path, req)
        if path == "/api/poll":
            return self.poll(req.get("since"), phone, secure)
        if path == "/api/send":
            return self.send(req.get("text"), req.get("files"))
        if path == "/api/upload_start":
            return self.upload_start(req.get("name"), req.get("size"))
        if path == "/api/upload_done":
            return self.upload_done(str(req.get("id") or ""))
        if path == "/api/screen":
            return self.screen(phone)
        if path == "/api/remote":
            return self.remote(str(req.get("button") or ""), phone)
        if path == "/api/clip_get":
            return self.clip_get(phone)
        if path == "/api/clip_set":
            return self.clip_set(req.get("text"), phone)
        if path == "/api/answer":
            return {"ok": self.answer(str(req.get("id") or ""), req.get("yes") is True)}
        if path == "/api/stop_build":
            from .bigtask import builds_for
            try:
                return {"ok": builds_for(self.data_dir).stop(int(req.get("id")))}
            except (TypeError, ValueError):
                return {"ok": False}
        if path == "/api/hello":
            return {"ok": True, "name": phone["name"]}
        if path == "/api/push_key":
            return self.push_key()
        if path == "/api/push_on":
            return self.push_on(phone, req.get("sub"))
        if path == "/api/push_off":
            return self.push_off(phone)
        if path == "/api/push_test":
            return self.push_test(phone)
        if path == "/api/brief_get":
            return self.brief_get(phone)
        if path == "/api/brief_set":
            return self.brief_set(req.get("on"), req.get("time"))
        if path == "/api/brief_now":
            return self.brief_now()
        if path == "/api/today":
            return self.today()
        if path == "/api/nudge":
            return self.nudge_act(req.get("id"), str(req.get("action") or ""))
        if path == "/api/nudge_settings":
            return self.nudge_settings(req.get("key"), req.get("value"))
        if path == "/api/focus":
            return self.focus(req)
        if path == "/api/study":
            return self.study(req)
        if path == "/api/stop_all":                 # the phone's Stop everything button (trust.py)
            return self.stop_everything()
        if path == "/api/safety":
            return self.safety()
        if path == "/api/trust_set":
            return self.trust_set(req.get("area"), req.get("mode"))
        if path == "/api/routines":                 # the phone's 🔁 Routines card (routines.py, 1.13)
            return self.routines_route(req)
        if path == "/api/shopping":                 # the phone's 🛒 Shopping card (shopping.py, 2.2)
            return self.shopping_route(req)
        if path == "/api/missions":                 # the phone's 🎯 Missions card (missions.py, 2.3)
            return self.missions_route(req)
        return {"ok": False, "error": "Unknown request."}

    # --- Routines (routines.py, stage 1.13): the user's own taps, never a JARVIS tool -----------------
    def routines_route(self, req: dict) -> dict:
        """list | save | template | enable | delete (needs sure, after the phone's own "are you sure?") | run | dry_run."""
        from . import routines
        action = str(req.get("action") or "list")
        r = routines.route(self._store(), action, req, "phone")
        if r.get("ok") and action not in ("list", "dry_run"):
            name = (r.get("routine") or {}).get("name") or r.get("name") or ""
            words = {"save": "saved", "template": "added", "enable": "switched " + ("on" if req.get("on") is True else "off"),
                     "delete": "deleted", "run": "started"}.get(action, action)
            self._laptop_note(f"Phone: routine {words}" + (f": {name}" if name else ""))
        return r

    # --- Shopping (shopping.py, 2.2): price watches and recent finds; the user's own taps -----------------
    def shopping_route(self, req: dict) -> dict:
        """list | add | target | enable | delete (needs sure, after the phone's "are you sure?") | check | forget_find."""
        from . import shopping
        action = str(req.get("action") or "list")
        r = shopping.route(self._store(), action, req, "phone")
        if r.get("ok") and action in ("add", "delete", "enable", "target"):
            name = (r.get("watch") or {}).get("name") or r.get("name") or ""
            words = {"add": "added", "delete": "deleted", "target": "changed",
                     "enable": "resumed" if req.get("on") is True else "paused"}[action]
            self._laptop_note(f"Phone: price watch {words}" + (f": {name}" if name else ""))
        return r

    # --- Missions (missions.py, 2.3): goals that take days; the user's own taps -----------------------------
    def missions_route(self, req: dict) -> dict:
        """list | plan | approve | pause | resume | done | pause_all | edit | drop_step | answer | run |
        delete (needs sure, after the phone's own "are you sure?")."""
        from . import missions
        action = str(req.get("action") or "list")
        r = missions.route(self._store(), action, req, "phone")
        if r.get("ok") and action not in ("list", "plan", "drop_step"):
            goal = (r.get("mission") or {}).get("goal") or r.get("goal") or ""
            words = {"approve": "started", "pause": "paused", "resume": "resumed", "done": "marked done",
                     "pause_all": "all paused", "edit": "changed", "answer": "answered", "run": "working",
                     "delete": "deleted"}.get(action, action)
            self._laptop_note(f"Phone: mission {words}" + (f": {goal}" if goal else ""))
        return r

    def said_routine_phrase(self, task) -> bool:
        """"Jarvis, homework time" typed or said on the phone: the routine starts here, not sent to Claude."""
        from . import routines
        said = routines.heard(task, "phone")
        if said is None:
            return False
        self._say("you", str(task))
        self._say("jarvis", said)
        self._laptop_note("Phone: " + said)
        return True

    # --- Trust (trust.py, stage 1.12): the Safety dashboard and the emergency stop -------------------
    def stop_everything(self) -> dict:
        from . import trust
        r = trust.stop_all("phone")
        self._say("jarvis", r["say"])
        self._laptop_note("Your phone pressed Stop everything")
        return r

    def cancel_questions(self) -> bool:
        """The emergency stop: every question waiting for the phone is answered no."""
        futs = list(self._answers.values())
        if not futs or self.loop is None:
            return False

        def settle():
            for fut in futs:
                if not fut.done():
                    fut.set_result(False)
        self.loop.call_soon_threadsafe(settle)
        return True

    def safety(self) -> dict:
        from . import trust
        out = {"ok": True, **trust.state(), "today": {"counts": {}, "items": []}}
        store = self._store()
        if store is not None:
            try:
                from .safety_log import SafetyLog
                out["today"] = SafetyLog(store).today(limit=150)
            except Exception:
                pass
        return out

    def trust_set(self, area, mode) -> dict:
        """The user's own tap in the phone's Safety card (never a JARVIS tool)."""
        from . import trust
        r = trust.set_mode(str(area or ""), str(mode or ""))
        if r.get("ok"):
            label = trust.LABELS.get(str(area), str(area))
            self._laptop_note(f"Phone: {label} set to {trust.MODE_LABELS[str(mode)]}")
        return r

    def poll(self, since=0, phone: dict | None = None, secure: bool = False) -> dict:
        try:
            since = int(since or 0)
        except (TypeError, ValueError):
            since = 0
        status = {"online": False, "busy": False, "summary": "JARVIS isn't ready yet."}
        if self.bridge is not None:
            try:
                status = self.bridge.status()
            except Exception:
                pass
        q = self.question
        waiting = None
        if phone is not None and phone.get("fresh", True):      # a replayed poll can't empty the box
            with self.lock:
                waiting = self.shared.pop(phone.get("id"), None)
        offer = "" if secure else self.tls.url(port())
        return {"ok": True, "session": self.session, "status": status, "working": self.working, "shared": waiting,
                "messages": self._since(since),
                "question": {"id": q["id"], "text": q["text"]} if q else None,
                "builds": self.builds(), "secure": offer,
                # this phone already uses the secure address: the http copy forgets its key (companion.js)
                "moved": bool(offer and phone is not None and phone.get("tls"))}

    def _since(self, since: int) -> list[dict]:
        with self.lock:
            return [dict(m) for m in self.messages if m["id"] > since]

    def builds(self) -> list[dict]:
        from .bigtask import builds_for
        from .bridge import plain
        out = []
        try:
            for b in list(reversed(builds_for(self.data_dir).all()))[:8]:
                out.append({"id": b.get("id"), "name": str(b.get("name") or "")[:80], "status": b.get("status"),
                            "step": str((b.get("steps") or [""])[-1])[:80],
                            "summary": plain(str(b.get("summary") or ""), 240)})
        except Exception:
            pass
        return out

    def _say(self, who: str, text: str, **extra) -> None:
        with self.lock:
            self._next_msg += 1
            self.messages.append({"id": self._next_msg, "who": who, "text": text, "t": self._now(), **extra})
            del self.messages[:-MAX_MESSAGES]

    def _laptop_note(self, text: str) -> None:
        """A line in the laptop app's status, so what the phone did is never invisible."""
        fn = getattr(self.hud, "activity", None)
        if fn:
            try:
                fn(text)
            except Exception:
                pass

    def send(self, text, files=None) -> dict:
        from . import attachments
        from .bridge import Source, clean_task
        ids = files if isinstance(files, list) else []
        items = [self.received[i] for i in ids[:MAX_UPLOADS] if isinstance(i, str) and i in self.received]
        if not items and ids:
            return {"ok": False, "error": "That file didn't finish sending. Try again."}
        names = "\n".join("📎 " + it["name"] for it in items)
        if items and not str(text or "").strip():      # nothing to ask: just keep it on the laptop
            self._say("you", names)
            where = f"the {attachments.inbox().name} folder on the laptop"
            self._say("jarvis", (f"Saved {items[0]['name']} to {where}, sir." if len(items) == 1
                                 else f"Saved {len(items)} files to {where}, sir."))
            return {"ok": True}
        task, problem = clean_task(text)
        if problem:
            return {"ok": False, "error": problem}
        from .trust import wants_stop_all
        if not items and wants_stop_all(task):       # "stop everything": done here, even while busy
            self._say("you", task)
            self.stop_everything()
            return {"ok": True}
        if not items and self.said_new_conversation(task):     # "new conversation" (companion_memory.py)
            return {"ok": True}
        if not items and self.said_routine_phrase(task):       # a routine's phrase (routines.py, 1.13)
            return {"ok": True}
        if self.bridge is None or self.loop is None:
            return {"ok": False, "error": "JARVIS isn't ready on the laptop yet."}
        if self.working or self.bridge.busy:
            return {"ok": False, "error": "JARVIS is busy on the laptop. Try again in a moment."}
        self.working = True
        self._say("you", task + ("\n" + names if names else ""))
        full = task + attachments.note(items)

        async def run():
            try:
                r = await self.bridge.run_task(full, source=Source("Phone", PHONE_NOTE, self.ask))
                self._say("jarvis", r.get("summary") or "Done.")
                if not self.looking():
                    self.notify("JARVIS", r.get("summary") or "Done.", "reply")
            except Exception:
                log.exception("phone task failed")
                self._say("jarvis", "Something went wrong on the laptop, so that may not be done.")
            finally:
                self.working = False

        asyncio.run_coroutine_threadsafe(run(), self.loop)
        return {"ok": True}

    # --- photos, files and videos from the phone ------------------------------------------------
    def upload_start(self, name, size) -> dict:
        from . import attachments
        try:
            size = int(size)
        except (TypeError, ValueError):
            return {"ok": False, "error": "Bad file."}
        if not 0 <= size <= attachments.MAX_FILE:
            return {"ok": False, "error": f"That's too big: up to {attachments.MAX_FILE // (1024 * 1024)} MB at once."}
        folder = attachments.inbox()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            part_dir = folder / ".incoming"
            part_dir.mkdir(exist_ok=True)
            import shutil
            if shutil.disk_usage(folder).free < size + 1024 ** 3:
                return {"ok": False, "error": "The laptop is nearly out of space."}
        except OSError as exc:
            return {"ok": False, "error": f"Couldn't save on the laptop ({exc.strerror or exc})."}
        with self.lock:
            for uid, u in list(self.uploads.items()):          # a piece unfinished for an hour is dropped
                if self._now() - u["t"] > 3600:
                    self._drop_upload(uid)
            if len(self.uploads) >= MAX_UPLOADS * 2:
                return {"ok": False, "error": "Too many files at once. Send them a few at a time."}
            uid = secrets.token_hex(6)
            part = part_dir / f"{uid}.part"
            part.write_bytes(b"")
            self.uploads[uid] = {"name": attachments.safe_name(name), "size": size, "got": 0, "part": part,
                                 "t": self._now()}
        return {"ok": True, "id": uid, "chunk": CHUNK}

    def upload_chunk(self, uid: str, offset: str, body: bytes) -> dict:
        with self.lock:
            u = self.uploads.get(uid)
            if u is None:
                return {"ok": False, "error": "That upload isn't going on any more."}
            if str(offset) != str(u["got"]) or u["got"] + len(body) > u["size"]:
                return {"ok": False, "error": "A piece arrived out of order.", "got": u["got"]}
            with open(u["part"], "ab") as f:
                f.write(body)
            u["got"] += len(body)
            u["t"] = self._now()
            return {"ok": True, "got": u["got"]}

    def upload_done(self, uid: str) -> dict:
        from . import attachments
        with self.lock:
            u = self.uploads.get(uid)
            if u is None or u["got"] != u["size"]:
                return {"ok": False, "error": "That file didn't arrive in full. Try again."}
            self.uploads.pop(uid)
            dest = attachments.unique_path(attachments.inbox(), u["name"])
            os.replace(u["part"], dest)
            item = attachments.add(dest, "phone")
            self._keep(item)
        self._laptop_note(f"Your phone sent {item['name']}")
        log.info("phone sent a %s (%s bytes)", item["kind"], item["size"])
        return {"ok": True, "file": attachments.public(item)}

    def _keep(self, item: dict) -> None:
        """A finished upload, ready to go with the next message. Only the newest 200 are kept."""
        self.received[item["id"]] = item
        while len(self.received) > MAX_RECEIVED:
            self.received.pop(next(iter(self.received)))

    def _drop_upload(self, uid: str) -> None:
        u = self.uploads.pop(uid, None)
        if u:
            try:
                Path(u["part"]).unlink()
            except OSError:
                pass

    # --- the laptop's screen, on the phone ---------------------------------------------------------
    def screen(self, phone: dict) -> dict:
        prefs = getattr(self.hud, "prefs", None)
        if prefs is not None and not prefs.get("phone_screen"):
            return {"ok": False, "error": "Showing the screen on your phone is turned off on the laptop."}
        from . import screen as screen_mod
        try:
            data, w, h = screen_mod.capture()
        except Exception as exc:
            return {"ok": False, "error": f"Couldn't see the screen ({exc})."}
        self._laptop_note(f"{phone.get('name', 'Your phone')} looked at the screen")
        log.info("phone looked at the screen")
        return {"ok": True, "image": "data:image/jpeg;base64," + data, "w": w, "h": h}

    # --- sharing from other iPhone apps (a Shortcut) --------------------------------------------------
    # The Shortcut can't sign requests, so each phone gets a separate share link. Its key can only save
    # files to the JARVIS From phone folder (and pass along a link or text to the phone page's box):
    # nothing reaches JARVIS until you ask about it on the phone. A new link replaces the old one.
    def share_setup(self, phone: dict, host: str, secure: bool = False) -> dict:
        if not re.fullmatch(r"[A-Za-z0-9.-]{1,253}(:\d{1,5})?", host or ""):
            host = f"{(addresses() or [('', '127.0.0.1')])[0][1]}:{port()}"
        token = secrets.token_urlsafe(24)
        with self.lock:
            d = self._load()
            dev = next((x for x in d["devices"] if x.get("id") == phone.get("id")), None)
            if dev is None:
                return {"ok": False, "error": "This phone isn't paired any more."}
            dev["share"] = hashlib.sha256(token.encode()).hexdigest()
            self._save(d)
        return {"ok": True, "link": f"{'https' if secure else 'http'}://{host}/share/{token}"}

    def share_device(self, token: str) -> dict | None:
        want = hashlib.sha256(str(token).encode()).hexdigest()
        with self.lock:
            for dev in self._live(self._load()):
                if not dev.get("pending") and dev.get("share") and hmac.compare_digest(dev["share"], want):
                    return {"id": dev["id"], "name": dev["name"]}
        return None

    def share(self, phone: dict, ctype: str, body: bytes) -> dict:
        """Saves what the Shortcut sent: a form with files and/or text, or one file or text on its own."""
        from . import attachments
        import mimetypes
        parts: list[tuple[str, str, bytes]] = []          # (file name, or "" for text; type; bytes)
        ctype = (ctype or "").strip()
        if ctype.lower().startswith("multipart/form-data"):
            from email.parser import BytesParser
            from email.policy import HTTP
            msg = BytesParser(policy=HTTP).parsebytes(b"Content-Type: " + ctype.encode("latin-1", "replace")
                                                      + b"\r\n\r\n" + body)
            for part in msg.iter_parts() if msg.is_multipart() else []:
                data = part.get_payload(decode=True) or b""
                parts.append((part.get_filename() or "", part.get_content_type(), data))
        else:
            kind = ctype.split(";")[0].strip().lower()
            text_like = kind.startswith("text/") or kind in ("application/json", "application/x-www-form-urlencoded", "")
            name = "" if text_like else time.strftime("Shared %Y-%m-%d %H.%M.%S") + (mimetypes.guess_extension(kind) or ".bin")
            parts.append((name, kind, body))
        files, texts = [], []
        folder = attachments.inbox()
        for name, kind, data in parts[:MAX_UPLOADS]:
            if not data:
                continue
            if not name:
                text = data.decode("utf-8", "replace").strip()
                if text:
                    texts.append(text[:2000])
                continue
            try:
                folder.mkdir(parents=True, exist_ok=True)
                path = attachments.unique_path(folder, attachments.safe_name(name))
                path.write_bytes(data)
            except OSError as exc:
                return {"ok": False, "error": f"Couldn't save it on the laptop ({exc.strerror or exc})."}
            item = attachments.add(path, "phone")
            with self.lock:
                self._keep(item)
            files.append(attachments.public(item))
            self._laptop_note(f"{phone.get('name', 'Your phone')} shared {item['name']}")
        if not files and not texts:
            return {"ok": False, "error": "Nothing came through to share."}
        with self.lock:
            box = self.shared.setdefault(phone["id"], {"files": [], "text": ""})
            box["files"] = (box["files"] + files)[-MAX_UPLOADS:]
            if texts:
                box["text"] = (box["text"] + "\n" + "\n".join(texts)).strip()[:2000]
        what = ", ".join(f["name"] for f in files) or "the text"
        return {"ok": True, "saved": [f["name"] for f in files],
                "message": f"Sent {what} to JARVIS. Open JARVIS on your phone to ask about it."}

    # --- the remote and the clipboard (remote.py) ----------------------------------------------------
    def _allowed(self, pref: str) -> bool:
        prefs = getattr(self.hud, "prefs", None)
        return prefs is None or bool(prefs.get(pref))

    def remote(self, button: str, phone: dict) -> dict:
        from . import remote
        if not self._allowed("phone_remote"):
            return {"ok": False, "error": "The remote is turned off on the laptop."}
        if button not in remote.BUTTONS:
            return {"ok": False, "error": "That isn't a remote button."}
        why = remote.press(button)
        if why:
            return {"ok": False, "error": why}
        if button == "lock":
            self._laptop_note(f"{phone.get('name', 'Your phone')} locked the laptop")
            log.info("phone locked the laptop")
        return {"ok": True}

    def clip_get(self, phone: dict) -> dict:
        from . import remote
        if not self._allowed("phone_clipboard"):
            return {"ok": False, "error": "Sharing the clipboard is turned off on the laptop."}
        try:
            text = remote.get_clipboard()
        except OSError as exc:
            return {"ok": False, "error": str(exc)}
        if remote.private(text):
            return {"ok": False, "error": "The laptop's clipboard holds one of JARVIS's private links or keys, so it stays there."}
        self._laptop_note(f"{phone.get('name', 'Your phone')} copied the laptop's clipboard")
        return {"ok": True, "text": text}

    def clip_set(self, text, phone: dict) -> dict:
        from . import remote
        if not self._allowed("phone_clipboard"):
            return {"ok": False, "error": "Sharing the clipboard is turned off on the laptop."}
        text = str(text or "")
        if not text.strip():
            return {"ok": False, "error": "There's nothing to copy."}
        if len(text) > remote.MAX_CLIP:
            return {"ok": False, "error": "That's too long for the clipboard."}
        try:
            remote.set_clipboard(text)
        except OSError as exc:
            return {"ok": False, "error": str(exc)}
        self._laptop_note(f"{phone.get('name', 'Your phone')} put text on the clipboard")
        return {"ok": True}

    # --- files and links to the phone --------------------------------------------------------------
    def paired(self) -> int:
        return self.brief()["paired"]

    def push_file(self, path) -> str:
        """Puts a laptop file in the phone chat to download. '' when done, else why not."""
        from . import attachments
        from .policy import PRIVATE_FILE
        if not self.running or not self.paired():
            return "No phone is paired, or the phone page is off."
        try:
            p = Path(str(path)).expanduser().resolve()
            if not p.is_file():
                return "There's no file there."
            size = p.stat().st_size
        except OSError:
            return "There's no file there."
        if PRIVATE_FILE.search(str(p)) or self.data_dir.resolve() in p.parents:
            return "That's a private file (keys, passwords or JARVIS's own settings); JARVIS doesn't send those."
        if size > attachments.MAX_FILE:
            return f"That's too big for the phone: up to {attachments.MAX_FILE // (1024 * 1024)} MB."
        oid = secrets.token_hex(6)
        with self.lock:
            self.outbox[oid] = {"name": p.name, "size": size, "path": p, "t": self._now()}
            for k in [k for k, v in self.outbox.items() if self._now() - v["t"] > 86400]:
                self.outbox.pop(k, None)
        self._say("jarvis", f"Here's {p.name}.", file={"id": oid, "name": p.name, "size": size})
        self._laptop_note(f"Sent {p.name} to your phone")
        return ""

    def push_link(self, url, title="") -> str:
        u = str(url or "").strip()
        if not re.fullmatch(r"https?://[^\s<>\"']{1,2000}", u):
            return "Only ordinary web links (http or https) can go to the phone."
        t = " ".join(str(title or "").split())[:120] or u[:80]
        self._say("jarvis", f"Here's the link: {t}", link={"url": u, "title": t})
        self._laptop_note("Sent a link to your phone")
        return ""

    def outgoing(self, oid: str) -> dict | None:
        with self.lock:
            v = self.outbox.get(oid)
            return dict(v) if v else None

    async def ask(self, description: str) -> bool:
        """A "Shall I?" question for a phone task: shown on the phone, answered there. No answer = no."""
        qid = secrets.token_hex(4)
        fut = asyncio.get_running_loop().create_future()
        self._answers[qid] = fut
        self.question = {"id": qid, "text": description}
        if not self.looking():
            self.notify("JARVIS needs your OK", f"Allow {description}?", "ask")
        if self.hud is not None:
            try:
                self.hud.set("confirm", f"Waiting for your phone: allow {description}?")
            except Exception:
                pass
        try:
            return bool(await asyncio.wait_for(fut, ASK_SECONDS))
        except asyncio.TimeoutError:
            self._say("jarvis", "No answer on the phone, so I left it.")
            return False
        finally:
            self.question = None
            self._answers.pop(qid, None)

    def answer(self, qid: str, yes: bool) -> bool:
        fut = self._answers.get(qid)
        if fut is None or self.loop is None:
            return False

        def settle():
            if not fut.done():
                fut.set_result(bool(yes))
        self.loop.call_soon_threadsafe(settle)
        return True

    def looking(self) -> bool:
        """The phone page is open on a phone right now (it checks in every 1.5 seconds)."""
        return self._now() - self.last_seen < 6

    def _prefs(self):
        return getattr(self.hud, "prefs", None)

    def _pref(self, key: str, default=None):
        prefs = self._prefs()
        v = prefs.get(key) if prefs is not None else None
        return default if v is None else v

    # --- talking from the phone (phone_voice.py) -----------------------------------------------------
    def voice(self, body: bytes) -> dict:
        """A recording from the phone -> its words. The phone then sends them like a typed message."""
        from . import phone_voice
        model = None
        try:
            model = self.whisper() if self.whisper else None
        except Exception as exc:
            log.warning("phone voice: no speech model (%s)", type(exc).__name__)
        if model is None:
            return {"ok": False, "error": "Talking from the phone needs the speech model, which comes with voice "
                                          "mode on the laptop. Type instead for now."}
        try:
            text = phone_voice.transcribe(body, model)
        except Exception as exc:
            log.warning("phone voice: couldn't read the recording (%s)", type(exc).__name__)
            return {"ok": False, "error": "The laptop couldn't play that recording. Try again."}
        if not text:
            return {"ok": False, "error": "I didn't catch that. Hold 🎙 while you speak, and try again."}
        return {"ok": True, "text": text[:500]}

    def speak(self, text) -> bytes:
        from . import phone_voice
        return phone_voice.speech(str(text or ""))

    def hear(self, body: bytes) -> dict:
        """Hands-free: a burst of speech the phone picked up. Only what starts with "Jarvis" comes back;
        anything else is dropped, and the phone isn't even told what it was."""
        from . import phone_voice
        r = self.voice(body)
        if not r.get("ok"):
            return {"ok": True, "wake": False} if "didn't catch" in str(r.get("error")) else r
        woke, rest = phone_voice.wake(r["text"])
        return {"ok": True, "wake": woke, "text": rest if woke else ""}

    # --- the Today card at the top of the phone page -------------------------------------------------
    def weather_now(self):
        city = self._pref("hud_city", "")
        if not city:
            return None
        try:
            if self._weather is None:
                from .hudmode import Weather
                self._weather = Weather()
            return self._weather.get(city, self._pref("hud_units", "F"))
        except Exception:
            return None

    def today(self) -> dict:
        from datetime import datetime, timedelta, timezone

        def when(r: dict) -> str:
            if r.get("all_day"):
                return "All day"
            m = re.search(r"(\d{1,2}:\d{2}\s*[AaPp][Mm]|\d{1,2}:\d{2})", str(r.get("due_local") or ""))
            if not m:
                return ""
            t = m.group(1)
            if re.fullmatch(r"\d{1,2}:\d{2}", t):                 # 23:59 -> 11:59 PM
                h, mi = (int(x) for x in t.split(":"))
                t = f"{(h + 11) % 12 + 1}:{mi:02d} {'AM' if h < 12 else 'PM'}"
            return t

        def item(r: dict) -> dict:
            return {"title": str(r.get("title") or "")[:90], "course": str(r.get("course_title") or "")[:50],
                    "when": when(r)}
        out: dict = {"ok": True, "due": [], "more": 0, "late": 0, "next": None, "weather": None,
                     "calendar": self.planner is not None}
        if self.planner is not None:
            try:
                late = self.planner.overdue(days_back=14)
                rows = [r for r in self.planner.named_range("today") if r not in late and r.get("kind") != "event"]
                out["late"] = len(late)
                out["due"] = [item(r) for r in rows[:4]]
                out["more"] = max(0, len(rows) - 4)
                now = datetime.now(timezone.utc)
                events = [r for r in self.planner.window(now, now + timedelta(days=7)) if r.get("kind") == "event"]
                if events:
                    nxt = item(events[0])
                    day = str(events[0].get("due_local") or "")[:10]
                    try:
                        d = datetime.strptime(day, "%Y-%m-%d").date()
                        today = datetime.now().date()
                        nxt["day"] = ("Today" if d == today else "Tomorrow" if d == today + timedelta(days=1)
                                      else d.strftime("%A"))
                    except ValueError:
                        nxt["day"] = ""
                    out["next"] = nxt
            except Exception as exc:
                log.warning("phone today card: calendar unavailable (%s)", type(exc).__name__)
                out["error"] = "Couldn't read your calendar just now."
        w = self.weather_now()
        if w and w.get("ok"):
            out["weather"] = {k: w.get(k) for k in ("temp", "high", "low", "units", "text", "icon", "place", "rain")}
        out["nudges"], out["focus"] = self._nudges_now()
        out["study"], out["tests"] = self._study_now()
        return out

    # --- nudges and focus mode (nudges.py, stage 1.8) -------------------------------------------------
    def _store(self):
        """JARVIS's database: the calendar's (as RemembersMixin._store), else the running nudges'. One
        method for 1.8's nudges, 1.9's flashcards and 1.10's memories."""
        from . import nudges
        store = getattr(getattr(self, "planner", None), "s", None)
        if store is None and nudges.current is not None:
            store = nudges.current.store
        return store

    def _nudges_now(self) -> tuple[list, dict]:
        from . import nudges
        items, focus = [], {"on": False}
        try:
            if nudges.current is not None:
                items = nudges.current.open_list()
            store = self._store()
            if store is not None:
                focus = nudges.focus_state(store)
        except Exception as exc:
            log.warning("phone nudges unavailable (%s)", type(exc).__name__)
        return items, focus

    def nudge_act(self, nudge_id, action: str) -> dict:
        from . import nudges
        if nudges.current is None:
            return {"ok": False, "error": "Nudges start with voice mode on the laptop."}
        r = nudges.current.act(nudge_id, action)
        if r.get("ok"):
            self._laptop_note(f"Phone: nudge {action}")
        return r

    def nudge_settings(self, key, value) -> dict:
        """No key: the switches. A key: the phone's own click on one of them."""
        from . import nudges
        n = nudges.current
        if n is None and self._store() is not None:
            n = nudges.Nudges(self._store(), self._prefs())
        if n is None:
            return {"ok": False, "error": "Nudges start with voice mode on the laptop."}
        if key is None:
            return {"ok": True, **n.settings()}
        r = n.set_setting(str(key), value)
        if r.get("ok"):
            self._laptop_note("Phone: nudge settings changed")
        return r

    def focus(self, req: dict) -> dict:
        from . import nudges
        store = self._store()
        if store is None:
            return {"ok": False, "error": "Focus mode needs JARVIS's calendar on the laptop."}
        action = str(req.get("action") or "")
        if action == "start":
            r = nudges.focus_start(store, req.get("minutes"), str(req.get("subject") or ""))
            if r.get("ok"):
                self._laptop_note(f"Phone: focus for {r.get('minutes')} minutes")
            return r
        if action == "stop":
            return nudges.focus_stop(store)
        return {"ok": True, **nudges.focus_state(store)}

    # --- study copilot (study.py, stage 1.9) ----------------------------------------------------------
    def _study_now(self) -> tuple[list, list]:
        from . import study
        store = self._store()
        if store is None:
            return [], []
        try:
            plan = study.week_plan(store, days=1)
            blocks = [{"title": b["title"][:90], "minutes": b["minutes"], "why": b["why"][:90]}
                      for b in (plan[0]["blocks"] if plan else [])[:4]]
            tests = [{"title": t["title"][:90], "course": t["course"][:50], "when": t["when"],
                      "days_left": t["days_left"]} for t in study.countdown(store)[:3]]
            return blocks, tests
        except Exception as exc:
            log.warning("phone study plan unavailable (%s)", type(exc).__name__)
            return [], []

    def study(self, req: dict) -> dict:
        """The phone's flashcards: decks, the next card, grading it, the week plan, deleting a deck (the
        page confirms that first: it's the user's own click)."""
        from . import study
        store = self._store()
        if store is None:
            return {"ok": False, "error": "Flashcards need JARVIS's calendar on the laptop."}
        st = study.Study(store)
        action = str(req.get("action") or "decks")
        if action == "decks":
            return {"ok": True, "decks": st.decks()}
        if action == "next":
            return st.next_card(req.get("deck"))
        if action == "grade":
            return st.grade(req.get("id"), str(req.get("result") or ""))
        if action == "plan":
            return {"ok": True, "days": study.week_plan(store), "tests": study.countdown(store)}
        if action == "delete":
            r = st.delete_deck(req.get("deck"))
            if r.get("ok"):
                self._laptop_note("Phone: flashcard deck deleted")
            return r
        return {"ok": False, "error": "Unknown request."}

    # --- notifications (phone_push.py) ---------------------------------------------------------------
    def vapid(self):
        from . import phone_push
        if self._vapid is None and phone_push.available():
            with self.lock:
                if self._vapid is None:
                    self._vapid = phone_push.Vapid(self.data_dir / "phone-push.pem")
        return self._vapid

    def push_key(self) -> dict:
        v = self.vapid()
        if v is None:
            return {"ok": False, "error": "Notifications need the cryptography package on the laptop "
                                          "(run Setup JARVIS again)."}
        return {"ok": True, "key": v.public}

    def push_on(self, phone: dict, sub) -> dict:
        from . import phone_push
        clean = phone_push.valid_subscription(sub)
        if clean is None:
            return {"ok": False, "error": "This phone's notification address isn't one JARVIS knows."}
        with self.lock:
            d = self._load()
            dev = next((x for x in d["devices"] if x.get("id") == phone.get("id")), None)
            if dev is None:
                return {"ok": False, "error": "This phone isn't paired any more."}
            dev["push"] = clean
            self._save(d)
        self._laptop_note(f"{phone.get('name', 'Your phone')} turned on notifications")
        return {"ok": True}

    def push_off(self, phone: dict) -> dict:
        with self.lock:
            d = self._load()
            for x in d["devices"]:
                if x.get("id") == phone.get("id"):
                    x.pop("push", None)
            self._save(d)
        return {"ok": True}

    def push_test(self, phone: dict) -> dict:
        sent = self._push([phone.get("id")], "JARVIS", "Notifications are on, sir. This is how they'll look.",
                          "test", wait=True)
        if not sent:
            return {"ok": False, "error": "That notification didn't go out. Is the laptop online?"}
        return {"ok": True}

    def notify(self, title: str, body: str, tag: str = "") -> None:
        """A notification on every phone that turned them on (unless the laptop's setting is off)."""
        if not self._pref("phone_notifications", True):
            return
        with self.lock:
            ids = [x["id"] for x in self._live(self._load()) if x.get("push")]
        if ids:
            self._push(ids, title, body, tag)

    def _push(self, ids: list, title: str, body: str, tag: str, wait: bool = False) -> int:
        from . import phone_push
        v = self.vapid()
        if v is None:
            return 0
        with self.lock:
            subs = [(x["id"], x["push"]) for x in self._live(self._load()) if x.get("id") in ids and x.get("push")]
        msg = {"title": str(title)[:60], "body": str(body)[:240], "tag": str(tag)[:20]}
        done = []

        def go():
            for dev_id, sub in subs:
                status = phone_push.send(sub, v, msg, urgency="high" if tag == "ask" else "normal")
                if status in (404, 410):            # the phone turned them off, or JARVIS was removed
                    with self.lock:
                        d = self._load()
                        for x in d["devices"]:
                            if x.get("id") == dev_id:
                                x.pop("push", None)
                        self._save(d)
                elif 200 <= status < 300:
                    done.append(dev_id)
                else:
                    log.info("phone notification not sent (%s)", status)
        if wait:
            go()
            return len(done)
        threading.Thread(target=go, name="jarvis-push", daemon=True).start()
        return len(subs)

    # --- the morning brief (brief.py) ----------------------------------------------------------------
    def brief_get(self, phone: dict) -> dict:
        from .brief import TIMES
        with self.lock:
            dev = next((x for x in self._load()["devices"] if x.get("id") == phone.get("id")), {})
        return {"ok": True, "on": bool(self._pref("morning_brief", False)),
                "time": self._pref("morning_brief_time", "07:00"), "times": list(TIMES),
                "push": bool(dev.get("push")), "push_ready": self.vapid() is not None,
                "allowed": bool(self._pref("phone_notifications", True))}

    def brief_set(self, on, when) -> dict:
        from .brief import TIMES
        prefs = self._prefs()
        if prefs is None:
            return {"ok": False, "error": "JARVIS's settings aren't ready yet."}
        changes = {"morning_brief": on is True}
        if when is not None:
            if when not in TIMES:
                return {"ok": False, "error": "Pick a time from the list."}
            changes["morning_brief_time"] = when
        for k, v in changes.items():
            if hasattr(prefs, "set"):
                prefs.set(k, v)
            else:
                prefs[k] = v
        return {"ok": True}

    def make_brief(self) -> tuple[str, str]:
        from .brief import morning_brief
        return morning_brief(self.planner, self.weather_now(), address=self.address)

    def brief_now(self) -> dict:
        short, text = self.make_brief()
        self._say("jarvis", "☀️ " + text)
        return {"ok": True}

    def brief_due(self, now=None) -> bool:
        """Time for today's brief: switched on, past its time (by under three hours), not sent today."""
        from datetime import datetime, timedelta
        if not self._pref("morning_brief", False):
            return False
        now = now or datetime.now()
        try:
            h, m = (int(x) for x in str(self._pref("morning_brief_time", "07:00")).split(":"))
        except ValueError:
            return False
        at = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if not at <= now < at + timedelta(hours=3):
            return False
        with self.lock:
            return self._load().get("brief_day") != now.strftime("%Y-%m-%d")

    def send_brief(self, now=None) -> None:
        from datetime import datetime
        day = (now or datetime.now()).strftime("%Y-%m-%d")
        with self.lock:
            d = self._load()
            d["brief_day"] = day
            self._save(d)
        short, text = self.make_brief()
        self._say("jarvis", "☀️ " + text)
        self.notify("☀️ Good morning", short + " Tap to read or hear it.", "brief")
        log.info("morning brief sent")

    def _upkeep(self) -> None:
        """Every half minute while the page is on: the HTTPS certificate (checked every 6 hours) and the
        morning brief."""
        while not self._stop.is_set():
            try:
                self.tls.refresh()
            except Exception:
                log.exception("phone HTTPS check failed")
            try:
                tailscale_ip()                       # asked again every five minutes, off the request path
            except Exception:
                pass
            try:
                if self.brief_due():
                    self.send_brief()
            except Exception:
                log.exception("morning brief failed")
            self._stop.wait(30)

    # --- the server ----------------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return self.server is not None

    def start(self) -> bool:
        if self.server is not None:
            return True
        try:
            self.server = _Server(("0.0.0.0", port()), _handler(self), self.tls)
        except OSError as exc:
            self.error = f"Couldn't start on port {port()} ({exc.strerror or exc})."
            log.warning("phone page: %s", self.error)
            return False
        self.server.daemon_threads = True
        self.error = ""
        global current
        current = self
        threading.Thread(target=self.server.serve_forever, name="jarvis-phone", daemon=True).start()
        self._stop.clear()
        threading.Thread(target=self._upkeep, name="jarvis-phone-upkeep", daemon=True).start()
        log.info("phone page on port %s", port())
        return True

    def stop(self) -> None:
        global current
        if current is self:
            current = None
        self._stop.set()
        srv, self.server = self.server, None
        if srv is not None:
            srv.shutdown()
            srv.server_close()


current: Companion | None = None             # the running one, for JARVIS's send_to_phone tool


def say_on_phones(text: str) -> None:
    """A JARVIS message in the phone chat (the evening recap). Never raises."""
    c = current
    if c is not None:
        try:
            c._say("jarvis", str(text)[:2000])
        except Exception:
            log.exception("phone message failed")


def notify_phones(title: str, body: str, tag: str = "") -> None:
    """A notification on the paired phones that turned them on (reminders, builds). Never raises."""
    c = current
    if c is not None:
        try:
            c.notify(title, body, tag)
        except Exception:
            log.exception("phone notification failed")


class _Server(ThreadingHTTPServer):
    """One port for both: HTTPS when a connection starts with a TLS handshake, else plain HTTP."""
    daemon_threads = True

    def __init__(self, addr, handler, tls: PhoneTLS):
        self.tls = tls
        super().__init__(addr, handler)

    def process_request_thread(self, request, client_address):
        sock = wrap_if_tls(request, self.tls.context)
        if sock is None:
            self.shutdown_request(request)
            return
        super().process_request_thread(sock, client_address)


def build_tools() -> list:
    """send_to_phone: a laptop file or a web link into the phone chat. policy.py asks first, every time."""
    import asyncio
    from claude_agent_sdk import tool

    @tool("send_to_phone", "Send a file from this laptop (full path), or a web link (url), to the user's "
          "paired phone, where it shows up in JARVIS on the phone to download or open. Give path or url.",
          {"path": str, "url": str})
    async def send_to_phone(args):
        args = args or {}
        c = current
        if c is None:
            err = "The phone page is off on the laptop (the Pair your phone box turns it on)."
        elif str(args.get("path") or "").strip():
            err = await asyncio.to_thread(c.push_file, args["path"])
        elif str(args.get("url") or "").strip():
            err = c.push_link(args["url"])
        else:
            err = "Give a file path or a link."
        if err:
            return {"content": [{"type": "text", "text": err}], "is_error": True}
        return {"content": [{"type": "text", "text": "Sent. It's in JARVIS on the phone now."}]}

    return [send_to_phone]


NOT_HOME = ("The laptop is on a Wi-Fi network that isn't marked as home. On the laptop, click “Pair your "
            "phone” under the gauges, then Mark as home. This page reconnects by itself.")


def _handler(c: Companion):
    files = {"/": ("companion.html", "text/html; charset=utf-8"),
             "/companion.js": ("companion.js", "text/javascript; charset=utf-8"),
             "/sw.js": ("companion-sw.js", "text/javascript; charset=utf-8"),   # shows notifications
             "/manifest.webmanifest": ("companion.webmanifest", "application/manifest+json"),   # the home-screen icon
             "/apple-touch-icon.png": ("icon-180.png", "image/png"),
             "/icon-192.png": ("icon-192.png", "image/png"),
             "/icon-512.png": ("icon-512.png", "image/png")}

    class Handler(BaseHTTPRequestHandler):
        server_version = "JARVIS"
        sys_version = ""

        def log_message(self, *args):            # no request log (and pythonw has no console)
            pass

        def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
            self.send_response(status)
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                             "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(body)

        def _file(self, item: dict | None) -> None:
            """A file sent to the phone, in pieces, as a download (never shown as a page)."""
            from urllib.parse import quote
            try:
                f = open(item["path"], "rb") if item else None
            except OSError:
                f = None
            if f is None:
                return self._json(404, {"ok": False, "error": "That file isn't on the laptop any more."})
            with f:
                size = os.fstat(f.fileno()).st_size
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(size))
                self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + quote(item["name"]))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                while True:
                    block = f.read(256 * 1024)
                    if not block:
                        break
                    self.wfile.write(block)

        def _json(self, status: int, obj: dict, extra: dict | None = None) -> None:
            self._send(status, json.dumps(obj).encode("utf-8"), "application/json", extra)

        @property
        def secure(self) -> bool:
            import ssl
            return isinstance(self.connection, ssl.SSLSocket)

        @property
        def local(self) -> str:
            """The laptop's address this connection arrived on (its Wi-Fi or its Tailscale address)."""
            try:
                return str(self.connection.getsockname()[0])
            except (OSError, IndexError, AttributeError):
                return ""

        def _host_ok(self) -> bool:
            return host_ok(str(self.headers.get("Host") or ""), self.local, c.tls.domain)

        def _refuse(self, n: int, status: int, obj: dict) -> None:
            """Says no to a body that's too big. A small one is read first: closing with it unread makes
            some systems (macOS) cut the connection before the answer arrives."""
            if 0 < n <= 4 * 1024 * 1024:
                left = n
                while left > 0:
                    block = self.rfile.read(min(left, 256 * 1024))
                    if not block:
                        break
                    left -= len(block)
            else:
                self.close_connection = True
            self._json(status, obj)

        def do_GET(self):
            # The page and its icons hold nothing private (they're the same for everyone), so a phone on
            # this network gets them even when it isn't marked as home: a home-screen JARVIS then opens and
            # says what's wrong. Everything it can ask for still needs a home network and the phone's key.
            if not client_kind(self.client_address[0], self.local):
                return self._send(403, b"Only phones on your own network can use JARVIS.", "text/plain; charset=utf-8")
            if not self._host_ok():
                return self._send(421, b"That isn't this laptop's address.", "text/plain; charset=utf-8")
            f = files.get(self.path.split("?")[0])
            if not f:
                return self._send(404, b"Not found", "text/plain")
            self._send(200, (WEB / f[0]).read_bytes(), f[1])

        def do_POST(self):
            ip, local = self.client_address[0], self.local
            why = c.check_client(ip, local)
            if why:
                return self._json(403, {"ok": False, "error": why, "why": "not_home" if why == NOT_HOME else "network"})
            if not self._host_ok():
                return self._json(421, {"ok": False, "error": "That isn't this laptop's address."})
            path = self.path.split("?")[0]
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            shared = re.fullmatch(r"/share/([A-Za-z0-9_-]{20,64})", path)
            if shared:
                if not 0 < n <= MAX_SHARE:
                    return self._refuse(n, 400, {"ok": False, "error": f"Share up to {MAX_SHARE // (1024 * 1024)} MB at once. "
                                                                       "For bigger files, use the 📎 in JARVIS."})
                if not self.secure and c.https_only():
                    return self._refuse(n, 403, {"ok": False, "why": "https", "error": "This laptop only takes shares on its "
                                                 "secure address now. Set sharing up again in JARVIS on your phone."})
                phone = c.share_device(shared.group(1))
                if phone is None:
                    return self._json(401, {"ok": False, "error": "This share link isn't valid any more. Set it up again in JARVIS on your phone."})
                body = self.rfile.read(n)
                return self._json(200, c.share(phone, self.headers.get("Content-Type") or "", body))
            piece = re.fullmatch(r"/api/upload/([0-9a-f]{12})/(\d{1,10})", path)
            from .phone_voice import MAX_CLIP
            limit = CHUNK if piece else MAX_CLIP if path in ("/api/voice", "/api/hear") else MAX_BODY
            if not path.startswith("/api/") or not 0 <= n <= limit:
                return self._refuse(n, 400, {"ok": False, "error": "Bad request."})
            body = self.rfile.read(n)
            phone, status, why = c.verify(path, body, self.headers, ip=ip, via=client_kind(ip, local), secure=self.secure)
            if status != 200:
                obj = {"ok": False, "error": why}
                if status == 409 and path == "/api/poll":
                    obj["count"] = c.poll_count(str(self.headers.get("X-Jarvis-Device") or ""))
                if phone and phone.get("rekey"):
                    return self._json(status, obj, {"X-Jarvis-New-Key": phone["rekey"]})
                return self._json(status, obj)
            if not self.secure and c.https_only():
                return self._json(403, {"ok": False, "why": "https", "error": HTTPS_ONLY, "secure": c.tls.url(port()),
                                        "moved": bool(phone.get("tls"))})
            if piece:
                return self._json(200, c.upload_chunk(piece.group(1), piece.group(2), body))
            if path == "/api/share_setup":
                return self._json(200, c.share_setup(phone, str(self.headers.get("Host") or ""), self.secure))
            if path == "/api/voice":
                return self._json(200, c.voice(body))
            if path == "/api/hear":
                return self._json(200, c.hear(body))
            if path == "/api/speak":
                try:
                    said = c.speak(json.loads(body.decode("utf-8") or "{}").get("text"))
                except (ValueError, AttributeError):
                    said = b""
                if not said:
                    return self._json(503, {"ok": False, "error": "JARVIS's voice isn't available right now (no internet?)."})
                return self._send(200, said, "audio/mpeg")
            fetch = re.fullmatch(r"/api/file/([0-9a-f]{12})", path)
            if fetch:
                return self._file(c.outgoing(fetch.group(1)))
            try:
                req = json.loads(body.decode("utf-8") or "{}")
            except ValueError:
                req = {}
            try:
                self._json(200, c.handle(path, req if isinstance(req, dict) else {}, phone, self.secure))
            except Exception:
                log.exception("phone request failed")
                self._json(500, {"ok": False, "error": "Something went wrong on the laptop."})

    return Handler


def start_companion(jarvis, bridge, hud=None, prefs=None, data_dir=None, ears=None, whisper="base.en",
                    planner=None, address="sir") -> Companion | None:
    """Called inside JARVIS's event loop. Starts the server only if the phone pref is on."""
    try:
        c = Companion(data_dir or jarvis.cfg.data_dir, bridge=bridge, loop=asyncio.get_running_loop(), hud=hud)
        c.planner, c.address = planner, address
        c.whisper = _speech_model(ears, whisper)
        c.follow_conversation()                 # the laptop's lines too, and after a restart (1.10)
        if prefs is not None and prefs.get("phone"):
            c.start()
        return c
    except Exception as exc:
        log.warning("phone page unavailable: %s", exc)
        return None


def _speech_model(ears, name: str):
    """Voice mode's speech model when it's running, else loaded (once) the first time a phone talks."""
    held: list = []
    lock = threading.Lock()

    def get():
        stt = getattr(ears, "stt", None)
        if stt is not None:
            return stt
        with lock:
            if not held:
                from .voice import load_whisper
                held.append(load_whisper(name))
            return held[0]
    return get
