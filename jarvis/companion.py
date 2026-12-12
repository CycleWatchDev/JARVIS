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
    someone on a shared network could read the chat. Tailscale addresses are allowed anywhere
    (Tailscale encrypts everything).
  * Nothing new is allowed. A phone message goes to JARVIS through the same path as the Claude app
    (bridge.run_task): the same brain, the same safety policy. Its "Shall I?" questions go to the
    phone, with Yes and No; no answer within two minutes counts as no.
  * Photos, files and videos from the phone arrive in signed pieces (each piece is its own signed
    request) and are saved in the "JARVIS From phone" folder; nothing is opened or run. JARVIS can
    look at them only through attachments.py. "Show me the screen" sends a snapshot only to a paired
    phone, and the laptop shows that it happened. Sending a file or link to the phone is a JARVIS
    tool that asks first, every time; or a click on a file in the laptop app.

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

log = logging.getLogger(__name__)

WEB = Path(__file__).resolve().parent / "app" / "web"
PORT = 47300                         # not 8765 (another app of the user's uses that)
PAIR_MINUTES = 10                    # a QR code works this long, until the phone first uses it
MAX_PHONES = 5
ASK_SECONDS = 120                    # a question nobody answers is a no
CLOCK_SLACK = 600                    # seconds a phone's clock may differ from the laptop's
MAX_SHARE = 50 * 1024 * 1024         # one share from another app (the 📎 in the page takes more)
MAX_BODY = 96 * 1024                 # a message, or clipboard text (remote.MAX_CLIP characters)
CHUNK = 1024 * 1024                  # bytes in one upload piece (each signed on its own)
MAX_UPLOADS = 5                      # files in one message
PHONE_NOTE = ("\n(Typed on the user's phone, which is paired with this laptop; they may not be at the "
              "laptop. Reply in plain text, one to three short sentences: what you did, or why not.)")

_LAN = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
_TAILSCALE = ipaddress.ip_network("100.64.0.0/10")


def port() -> int:
    try:
        return int(os.environ.get("JARVIS_PHONE_PORT") or PORT)
    except ValueError:
        return PORT


# --- the Windows firewall ------------------------------------------------------------------------
# Windows drops a phone's requests unless a rule lets them in. If JARVIS's Python was first allowed
# on "Public" networks only, a home (Private) network stays blocked and Windows never asks again.
# JARVIS's own rule is narrow: only its phone port, and only from the home network or Tailscale.
FIREWALL_RULE = "JARVIS-phone"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def firewall_state() -> str:
    """'ok' when JARVIS's firewall rule is there, 'missing' when not, '' off Windows or unknown."""
    if sys.platform != "win32":
        return ""
    try:
        r = subprocess.run(["netsh", "advfirewall", "firewall", "show", "rule", "name=" + FIREWALL_RULE],
                           capture_output=True, timeout=5, creationflags=_NO_WINDOW)
    except Exception:
        return ""
    return "ok" if r.returncode == 0 else "missing"


def firewall_command(p: int) -> str:
    """cmd.exe arguments that replace JARVIS's rule: the home network (private), and Tailscale anywhere."""
    add = f"netsh advfirewall firewall add rule name={FIREWALL_RULE} dir=in action=allow protocol=TCP localport={int(p)}"
    return (f"/c netsh advfirewall firewall delete rule name={FIREWALL_RULE} >nul 2>&1"
            f" & {add} profile=private remoteip=localsubnet"
            f" & {add} profile=any remoteip={_TAILSCALE}")


def allow_firewall() -> str:
    """Adds JARVIS's rule through Windows' own admin prompt. '' when Windows ran it, else why not."""
    if sys.platform != "win32":
        return "Only Windows needs this."
    try:
        import ctypes
        rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", "cmd.exe", firewall_command(port()), None, 0)
    except Exception as e:
        return f"Couldn't ask Windows: {e}"
    return "" if rc > 32 else "Nothing changed: Windows' prompt was closed."


def client_kind(ip: str) -> str:
    """'local', 'tailscale' or 'lan' for an address that may use the phone page; '' to refuse it."""
    try:
        a = ipaddress.ip_address(ip.split("%")[0])
    except ValueError:
        return ""
    if getattr(a, "ipv4_mapped", None):
        a = a.ipv4_mapped
    if a.is_loopback:
        return "local"
    if a.version == 4 and a in _TAILSCALE:
        return "tailscale"
    if a.version == 4 and any(a in n for n in _LAN):
        return "lan"
    return ""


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
    """[(label, ip)]: the laptop's address on the Wi-Fi, and on Tailscale if it's running."""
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
    try:
        import psutil
        for addrs in psutil.net_if_addrs().values():
            for a in addrs:
                if a.family == socket.AF_INET and client_kind(a.address) == "tailscale":
                    out.append(("Tailscale (works anywhere)", a.address))
                    return out
    except Exception:
        pass
    return out


def _key_bytes(key: str) -> bytes:
    return base64.urlsafe_b64decode(key + "=" * (-len(key) % 4))


def signature(key: str, ts: int, count: int, path: str, body: bytes) -> str:
    """What the phone page computes (companion.js sign()): HMAC-SHA256, hex."""
    msg = f"{ts}\n{count}\n{path}\n".encode("utf-8") + body
    return hmac.new(_key_bytes(key), msg, hashlib.sha256).hexdigest()


class Companion:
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
        self._fw = ("", 0.0)                     # (firewall_state(), when), kept 30 s
        self.uploads: dict[str, dict] = {}       # pieces arriving from the phone
        self.received: dict[str, dict] = {}      # finished uploads, by id (attachments.add)
        self.shared: dict[str, dict] = {}        # by phone: files and text shared from other apps, not yet shown
        self.outbox: dict[str, dict] = {}        # files sent to the phone, by id
        self.server: ThreadingHTTPServer | None = None
        self.error = ""

    # --- stored state --------------------------------------------------------------------------
    def _load(self) -> dict:
        try:
            d = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(d, dict):
                return {"devices": [x for x in d.get("devices", []) if isinstance(x, dict)],
                        "networks": [x for x in d.get("networks", []) if isinstance(x, dict)]}
        except (OSError, ValueError):
            pass
        return {"devices": [], "networks": []}

    def _save(self, d: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def _live(self, d: dict) -> list[dict]:
        """Phones that are paired, or waiting to be paired and not expired."""
        now = self._now()
        return [x for x in d["devices"] if not x.get("pending") or x.get("expires", 0) > now]

    def devices(self) -> list[dict]:
        """For Settings: never the keys."""
        with self.lock:
            return [{"id": x["id"], "name": x["name"], "added": x.get("added", 0), "last": x.get("last", 0),
                     "pending": bool(x.get("pending"))} for x in self._live(self._load())]

    def pair(self) -> dict:
        """A new key for one phone, shown as a QR code until the phone first uses it."""
        from .qr import matrix
        links = [(label, f"http://{(local_name(ip) if label == 'Home Wi-Fi' else '') or ip}:{port()}/")
                 for label, ip in addresses()]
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
                "connected": self.connected(), "firewall": self.firewall(), "blocked": self.blocked()}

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
    def check_client(self, ip: str) -> str:
        """'' when this address may use the page, else why not."""
        kind = client_kind(ip)
        if not kind:
            return "Only phones on your own network can use JARVIS."
        if kind == "lan" and not self.on_home_network():
            self.turned_away = self._now()
            return NOT_HOME
        return ""

    def verify(self, path: str, body: bytes, headers) -> tuple[dict | None, int, str]:
        """(phone, 200, '') for a request signed by a paired phone; else (None, status, reason)."""
        dev_id = str(headers.get("X-Jarvis-Device") or "")
        try:
            ts = int(headers.get("X-Jarvis-Time") or "")
            count = int(headers.get("X-Jarvis-Count") or "")
        except ValueError:
            return None, 401, "This phone isn't paired. Scan the code from “Your phone” on the laptop."
        sig = str(headers.get("X-Jarvis-Sig") or "")
        with self.lock:
            d = self._load()
            dev = next((x for x in self._live(d) if x.get("id") == dev_id), None)
            if dev is None:
                return None, 401, "This phone isn't paired any more. Scan a new code from “Your phone” on the laptop."
            if not hmac.compare_digest(signature(dev["key"], ts, count, path, body), sig):
                return None, 401, "This phone isn't paired any more. Scan a new code from “Your phone” on the laptop."
            if abs(self._now() - ts) > CLOCK_SLACK:
                return None, 401, "This phone's clock is too far from the laptop's. Check the time on both."
            changed = False
            if path != "/api/poll":                  # actions: each counter only once
                if count <= int(dev.get("count", 0)):
                    return None, 409, "That request was already used."
                dev["count"] = count
                changed = True
            if dev.get("pending"):
                dev.pop("pending", None)
                dev.pop("expires", None)
                changed = True
            if self._now() - dev.get("last", 0) > 60 or changed:
                dev["last"] = self._now()
                changed = True
            if changed:
                self._save(d)
            self.last_seen = self._now()
            return {"id": dev["id"], "name": dev["name"]}, 200, ""

    # --- what the phone can do -----------------------------------------------------------------
    def handle(self, path: str, req: dict, phone: dict) -> dict:
        if path == "/api/poll":
            return self.poll(req.get("since"), phone)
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
        return {"ok": False, "error": "Unknown request."}

    def poll(self, since=0, phone: dict | None = None) -> dict:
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
        if phone is not None:
            with self.lock:
                waiting = self.shared.pop(phone.get("id"), None)
        return {"ok": True, "session": self.session, "status": status, "working": self.working, "shared": waiting,
                "messages": self._since(since),
                "question": {"id": q["id"], "text": q["text"]} if q else None,
                "builds": self.builds()}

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
            del self.messages[:-60]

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
            self.received[item["id"]] = item
        self._laptop_note(f"Your phone sent {item['name']}")
        log.info("phone sent a %s (%s bytes)", item["kind"], item["size"])
        return {"ok": True, "file": attachments.public(item)}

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
    def share_setup(self, phone: dict, host: str) -> dict:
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
        return {"ok": True, "link": f"http://{host}/share/{token}"}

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
                self.received[item["id"]] = item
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

    # --- the server ----------------------------------------------------------------------------
    @property
    def running(self) -> bool:
        return self.server is not None

    def start(self) -> bool:
        if self.server is not None:
            return True
        try:
            self.server = ThreadingHTTPServer(("0.0.0.0", port()), _handler(self))
        except OSError as exc:
            self.error = f"Couldn't start on port {port()} ({exc.strerror or exc})."
            log.warning("phone page: %s", self.error)
            return False
        self.server.daemon_threads = True
        self.error = ""
        global current
        current = self
        threading.Thread(target=self.server.serve_forever, name="jarvis-phone", daemon=True).start()
        log.info("phone page on port %s", port())
        return True

    def stop(self) -> None:
        global current
        if current is self:
            current = None
        srv, self.server = self.server, None
        if srv is not None:
            srv.shutdown()
            srv.server_close()


current: Companion | None = None             # the running one, for JARVIS's send_to_phone tool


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
             "/manifest.webmanifest": ("companion.webmanifest", "application/manifest+json"),   # the home-screen icon
             "/apple-touch-icon.png": ("icon-180.png", "image/png"),
             "/icon-192.png": ("icon-192.png", "image/png"),
             "/icon-512.png": ("icon-512.png", "image/png")}

    class Handler(BaseHTTPRequestHandler):
        server_version = "JARVIS"
        sys_version = ""

        def log_message(self, *args):            # no request log (and pythonw has no console)
            pass

        def _send(self, status: int, body: bytes, ctype: str) -> None:
            self.send_response(status)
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

        def _json(self, status: int, obj: dict) -> None:
            self._send(status, json.dumps(obj).encode("utf-8"), "application/json")

        def do_GET(self):
            # The page and its icons hold nothing private (they're the same for everyone), so a phone on
            # this network gets them even when it isn't marked as home: a home-screen JARVIS then opens and
            # says what's wrong. Everything it can ask for still needs a home network and the phone's key.
            if not client_kind(self.client_address[0]):
                return self._send(403, b"Only phones on your own network can use JARVIS.", "text/plain; charset=utf-8")
            f = files.get(self.path.split("?")[0])
            if not f:
                return self._send(404, b"Not found", "text/plain")
            self._send(200, (WEB / f[0]).read_bytes(), f[1])

        def do_POST(self):
            why = c.check_client(self.client_address[0])
            if why:
                return self._json(403, {"ok": False, "error": why, "why": "not_home" if why == NOT_HOME else "network"})
            path = self.path.split("?")[0]
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = -1
            shared = re.fullmatch(r"/share/([A-Za-z0-9_-]{20,64})", path)
            if shared:
                if not 0 < n <= MAX_SHARE:
                    return self._json(400, {"ok": False, "error": f"Share up to {MAX_SHARE // (1024 * 1024)} MB at once. "
                                                                  "For bigger files, use the 📎 in JARVIS."})
                phone = c.share_device(shared.group(1))
                if phone is None:
                    return self._json(401, {"ok": False, "error": "This share link isn't valid any more. Set it up again in JARVIS on your phone."})
                body = self.rfile.read(n)
                return self._json(200, c.share(phone, self.headers.get("Content-Type") or "", body))
            piece = re.fullmatch(r"/api/upload/([0-9a-f]{12})/(\d{1,10})", path)
            limit = CHUNK if piece else MAX_BODY
            if not path.startswith("/api/") or not 0 <= n <= limit:
                return self._json(400, {"ok": False, "error": "Bad request."})
            body = self.rfile.read(n)
            phone, status, why = c.verify(path, body, self.headers)
            if phone is None:
                return self._json(status, {"ok": False, "error": why})
            if piece:
                return self._json(200, c.upload_chunk(piece.group(1), piece.group(2), body))
            if path == "/api/share_setup":
                return self._json(200, c.share_setup(phone, str(self.headers.get("Host") or "")))
            fetch = re.fullmatch(r"/api/file/([0-9a-f]{12})", path)
            if fetch:
                return self._file(c.outgoing(fetch.group(1)))
            try:
                req = json.loads(body.decode("utf-8") or "{}")
            except ValueError:
                req = {}
            try:
                self._json(200, c.handle(path, req if isinstance(req, dict) else {}, phone))
            except Exception:
                log.exception("phone request failed")
                self._json(500, {"ok": False, "error": "Something went wrong on the laptop."})

    return Handler


def start_companion(jarvis, bridge, hud=None, prefs=None, data_dir=None) -> Companion | None:
    """Called inside JARVIS's event loop. Starts the server only if the phone pref is on."""
    try:
        c = Companion(data_dir or jarvis.cfg.data_dir, bridge=bridge, loop=asyncio.get_running_loop(), hud=hud)
        if prefs is not None and prefs.get("phone"):
            c.start()
        return c
    except Exception as exc:
        log.warning("phone page unavailable: %s", exc)
        return None
