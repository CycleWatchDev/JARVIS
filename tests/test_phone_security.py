"""The phone link's trust in the network and the life of a phone's key (jarvis/companion.py, companion.js):
only the laptop's own Tailscale address counts as Tailscale, the QR key is replaced on first use, the
"Secure address only" setting, the phone list's last-seen address, the Host check against DNS
rebinding, and polls that can't be replayed. Made-up addresses and names only; never the real tailscale
command."""
import json
import re
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from jarvis import companion, privacy
from jarvis.companion import Companion, client_kind, host_ok, signature, unwrap_key, wrap_key

WEB = Path(__file__).resolve().parent.parent / "jarvis/app/web"
HOME = ("wifi:Home", "Home")
TS = "100.101.102.1"                                # the laptop's own (made-up) Tailscale address
SECURE = "laptop.tail1234.ts.net"
REAL_ASK = companion._ask_tailscale_ip              # before the conftest swaps it out for each test


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(companion, "firewall_state", lambda: "")
    monkeypatch.setattr(companion, "local_name", lambda ip: "")
    monkeypatch.setattr(companion, "addresses", lambda: [("Home Wi-Fi", "192.168.1.23"), (companion.TAILSCALE_LABEL, TS)])
    monkeypatch.setattr(companion, "_ask_tailscale_ip", lambda: TS)


def make(tmp_path, prefs=None):
    clock = Clock()
    hud = SimpleNamespace(prefs=dict(prefs or {}), activity=lambda text: None)
    c = Companion(tmp_path, network=lambda: HOME, now=clock, hud=hud)
    return c, clock


def creds(c):
    m = re.search(r"#d=(\w+)&k=([\w-]+)$", c.pair()["codes"][0]["link"])
    return m.group(1), m.group(2)


def sign(dev, key, path, body, ts, count, rekey=True):
    h = {"X-Jarvis-Device": dev, "X-Jarvis-Time": str(int(ts)), "X-Jarvis-Count": str(count),
         "X-Jarvis-Sig": signature(key, int(ts), count, path, body)}
    if rekey:
        h["X-Jarvis-Rekey"] = "1"
    return h


def secure_ready(c):
    c.tls.context, c.tls.domain = object(), SECURE                # as if Tailscale had given a certificate


# --- 1. Tailscale is the laptop's own Tailscale address, not any 100.x address ------------------------
def test_the_tailscale_address_comes_from_the_tailscale_command(monkeypatch):
    from jarvis import phone_tls
    ran = []
    monkeypatch.setattr(phone_tls, "tailscale_cli", lambda: "/Applications/Tailscale.app/Contents/MacOS/Tailscale")
    monkeypatch.setattr(phone_tls, "_run", lambda cmd, timeout: ran.append(cmd) or SimpleNamespace(returncode=0, stdout=TS + "\n"))
    assert REAL_ASK() == TS
    assert ran == [["/Applications/Tailscale.app/Contents/MacOS/Tailscale", "ip", "-4"]]      # read-only
    monkeypatch.setattr(phone_tls, "_run", lambda cmd, timeout: SimpleNamespace(returncode=0, stdout="8.8.8.8\n"))
    monkeypatch.setattr("psutil.net_if_addrs", lambda: {})
    assert REAL_ASK() == ""                                        # not a Tailscale address: ignored


def test_no_tailscale_is_quiet_and_the_adapter_is_a_fallback(monkeypatch):
    from jarvis import phone_tls
    monkeypatch.setattr(phone_tls, "tailscale_cli", lambda: "")
    monkeypatch.setattr("psutil.net_if_addrs", lambda: {})
    assert REAL_ASK() == ""
    ip = SimpleNamespace(family=socket.AF_INET, address=TS)
    hotspot = SimpleNamespace(family=socket.AF_INET, address="100.70.0.5")
    monkeypatch.setattr("psutil.net_if_addrs", lambda: {"Wi-Fi": [hotspot], "Tailscale": [ip]})
    assert REAL_ASK() == TS                                        # the adapter named Tailscale, not the hotspot


def test_the_tailscale_address_is_kept_a_while(monkeypatch):
    calls = []
    monkeypatch.setattr(companion, "_ask_tailscale_ip", lambda: calls.append(1) or TS)
    assert companion.tailscale_ip() == TS and companion.tailscale_ip() == TS and len(calls) == 1
    assert companion.tailscale_ip(fresh=True) == TS and len(calls) == 2


def test_a_hotspot_100_address_is_not_tailscale(tmp_path):
    assert client_kind("100.80.1.2", TS) == "tailscale"
    assert client_kind("100.80.1.2", "100.70.0.5") == ""          # arrived on the hotspot's address
    c, _ = make(tmp_path)
    assert "own network" in c.check_client("100.80.1.2", "100.70.0.5")
    assert c.check_client("100.80.1.2", TS) == ""


def test_the_qr_code_labels_only_the_real_tailscale_address(tmp_path, monkeypatch):
    monkeypatch.setattr(companion, "addresses", REAL_ADDRESSES)
    monkeypatch.setattr(companion, "_ask_tailscale_ip", lambda: "")
    assert all(label != companion.TAILSCALE_LABEL for label, _ in companion.addresses())
    companion._ts_ip = (0.0, "")
    monkeypatch.setattr(companion, "_ask_tailscale_ip", lambda: TS)
    assert (companion.TAILSCALE_LABEL, TS) in companion.addresses()


REAL_ADDRESSES = companion.addresses


def test_the_secure_link_goes_only_on_the_tailscale_code(tmp_path):
    c, _ = make(tmp_path)
    secure_ready(c)
    links = {x["label"]: x["link"] for x in c.pair()["codes"]}
    assert links["Home Wi-Fi"].startswith("http://192.168.1.23:")
    assert links[companion.TAILSCALE_LABEL].startswith(f"https://{SECURE}:")


def test_firewall_says_update_for_the_old_any_100_rule(monkeypatch):
    import importlib
    real = importlib.reload(importlib.import_module("jarvis.companion"))      # the real firewall_state
    monkeypatch.setattr(real, "_ask_tailscale_ip", lambda: TS)
    monkeypatch.setattr(real, "_ts_ip", (0.0, ""))
    monkeypatch.setattr(real.sys, "platform", "win32")
    out = {"text": b"Rule Name: JARVIS-phone\r\nLocalIP: Any\r\nRemoteIP: 100.64.0.0/10\r\n", "rc": 0}
    monkeypatch.setattr(real.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=out["rc"], stdout=out["text"]))
    assert real.firewall_state() == "update"
    out["text"] = f"Rule Name: JARVIS-phone\r\nLocalIP: {TS}/32\r\nRemoteIP: 100.64.0.0/10\r\n".encode()
    assert real.firewall_state() == "ok"
    out["rc"] = 1
    assert real.firewall_state() == "missing"


# --- 3. the QR key is replaced on first use ------------------------------------------------------------
def test_the_qr_key_is_replaced_on_first_use(tmp_path):
    c, clock = make(tmp_path)
    dev, qr = creds(c)
    body = b"{}"
    phone, status, why = c.verify("/api/hello", body, sign(dev, qr, "/api/hello", body, clock.t, 1))
    assert status == 401 and phone["rekey"] and "new key" in why          # take the new key first
    new = unwrap_key(qr, phone["rekey"], dev)
    assert len(new) == 43 and new != qr
    assert unwrap_key(qr, phone["rekey"], "otherdev") == ""
    assert not c.devices()[0]["pending"]                                 # paired by that first request
    assert new in (tmp_path / "companion.json").read_text() and new in privacy._RUNTIME
    # the answer got lost: the old key asks again and gets the same new key
    again, status, _ = c.verify("/api/hello", body, sign(dev, qr, "/api/hello", body, clock.t, 2))
    assert status == 401 and unwrap_key(qr, again["rekey"], dev) == new
    phone, status, _ = c.verify("/api/hello", body, sign(dev, new, "/api/hello", body, clock.t, 3))
    assert status == 200 and phone["id"] == dev
    # the phone has its new key: the QR key, a photo of the code or the link in a history list, is dead
    for rekey in (True, False):
        assert c.verify("/api/hello", body, sign(dev, qr, "/api/hello", body, clock.t, 9, rekey))[:2] == (None, 401)
    assert "old" not in json.loads((tmp_path / "companion.json").read_text())["devices"][0]


def test_an_unused_new_key_doesnt_keep_the_qr_key_alive(tmp_path):
    c, clock = make(tmp_path)
    dev, qr = creds(c)
    body = b"{}"
    assert c.verify("/api/hello", body, sign(dev, qr, "/api/hello", body, clock.t, 1))[1] == 401
    clock.t += companion.NEW_KEY_GRACE + 1
    assert c.verify("/api/hello", body, sign(dev, qr, "/api/hello", body, clock.t, 2))[:2] == (None, 401)


def test_a_replayed_first_request_never_replaces_the_key_twice(tmp_path):
    c, clock = make(tmp_path)
    dev, qr = creds(c)
    body = b"{}"
    h = sign(dev, qr, "/api/hello", body, clock.t, 1)
    first = unwrap_key(qr, c.verify("/api/hello", body, h)[0]["rekey"], dev)
    second = unwrap_key(qr, c.verify("/api/hello", body, h)[0]["rekey"], dev)
    assert first == second


def test_a_phone_paired_before_keeps_working_and_moves_over(tmp_path):
    c, clock = make(tmp_path)
    dev, old = creds(c)
    body = b"{}"
    assert c.verify("/api/hello", body, sign(dev, old, "/api/hello", body, clock.t, 1, rekey=False))[1] == 200
    clock.t += 86400 * 100                                               # a phone paired long ago, still in use
    assert c.verify("/api/hello", body, sign(dev, old, "/api/hello", body, clock.t, 2, rekey=False))[1] == 200
    # its next request from the new page: a new key, not an unpaired phone
    r, status, _ = c.verify("/api/hello", body, sign(dev, old, "/api/hello", body, clock.t, 3))
    new = unwrap_key(old, r["rekey"], dev)
    assert status == 401 and new
    assert c.verify("/api/hello", body, sign(dev, new, "/api/hello", body, clock.t, 4))[1] == 200
    # the other copy (an iPhone keeps Safari's and the home-screen JARVIS's storage apart) still moves over
    r, status, _ = c.verify("/api/poll", body, sign(dev, old, "/api/poll", body, clock.t, 5))
    assert status == 401 and unwrap_key(old, r["rekey"], dev) == new
    # and a page that hasn't reloaded yet (no X-Jarvis-Rekey) keeps working meanwhile
    assert c.verify("/api/hello", body, sign(dev, old, "/api/hello", body, clock.t, 6, rekey=False))[1] == 200
    clock.t += companion.OLD_KEY_GRACE + 1
    assert c.verify("/api/hello", body, sign(dev, old, "/api/hello", body, clock.t, 7, rekey=False))[:2] == (None, 401)
    assert c.verify("/api/hello", body, sign(dev, new, "/api/hello", body, clock.t, 8))[1] == 200


def test_the_wrapped_key_needs_the_old_key():
    import secrets
    old, new = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    w = wrap_key(old, new, "dev1")
    assert unwrap_key(old, w, "dev1") == new
    assert unwrap_key(secrets.token_urlsafe(32), w, "dev1") == ""
    nonce, ct, tag = w.split(".")
    flipped = ct[:-1] + ("0" if ct[-1] != "0" else "1")
    assert unwrap_key(old, f"{nonce}.{flipped}.{tag}", "dev1") == ""
    assert unwrap_key(old, "garbage", "dev1") == "" and wrap_key(old, new, "dev1") != w     # a fresh nonce each time
    assert new not in w


def test_the_page_takes_the_new_key_and_keeps_it(tmp_path):
    js = (WEB / "companion.js").read_text(encoding="utf-8")
    assert '"X-Jarvis-Rekey": "1"' in js and 'r.headers.get("X-Jarvis-New-Key")' in js
    assert "jarvis-rekey-tag\\n" in js and "jarvis-rekey\\n" in js           # the same labels as wrap_key()
    assert "me.f === fp(h.get(\"k\"))" in js                                  # the old link doesn't undo it
    assert "function linkKey()" in js


def test_the_phone_list_shows_where_each_phone_last_asked_from(tmp_path):
    c, clock = make(tmp_path)
    dev, key = creds(c)
    body = b"{}"
    assert c.verify("/api/hello", body, sign(dev, key, "/api/hello", body, clock.t, 1, False), ip="192.168.1.40", via="lan")[1] == 200
    d = c.devices()[0]
    assert (d["ip"], d["via"]) == ("192.168.1.40", "lan") and key not in json.dumps(c.devices())
    assert c.verify("/api/hello", body, sign(dev, key, "/api/hello", body, clock.t, 2, False), ip="100.80.1.2", via="tailscale")[1] == 200
    assert (c.devices()[0]["ip"], c.devices()[0]["via"]) == ("100.80.1.2", "tailscale")
    js = (WEB / "app.js").read_text(encoding="utf-8")
    assert '" · from " + d.ip' in js


# --- 2. "Secure address only" ------------------------------------------------------------------------
def test_secure_address_only_is_off_until_you_turn_it_on():
    from jarvis.prefs import DEFAULTS
    assert DEFAULTS["phone_https_only"] is False
    assert 'toggleCtl(box, "phone_https_only"' in (WEB / "app.js").read_text(encoding="utf-8")


def test_secure_address_only_waits_for_the_secure_address(tmp_path):
    c, _ = make(tmp_path, {"phone_https_only": True})
    assert not c.https_only()                                            # no certificate yet: nothing changes
    assert len(c.pair()["codes"]) == 2
    secure_ready(c)
    assert c.https_only()
    codes = c.pair()["codes"]
    assert [x["label"] for x in codes] == [companion.TAILSCALE_LABEL] and codes[0]["link"].startswith("https://")


def test_poll_over_http_says_when_the_phone_has_moved(tmp_path):
    c, clock = make(tmp_path)
    secure_ready(c)
    dev, key = creds(c)
    body = b"{}"
    phone = c.verify("/api/hello", body, sign(dev, key, "/api/hello", body, clock.t, 1, False))[0]
    assert c.poll(0, phone, secure=False)["moved"] is False             # never used the secure address yet
    phone = c.verify("/api/hello", body, sign(dev, key, "/api/hello", body, clock.t, 2, False), secure=True)[0]
    assert phone["tls"]
    assert c.poll(0, phone, secure=False)["moved"] is True               # the http copy forgets its key
    assert c.poll(0, phone, secure=True)["moved"] is False
    js = (WEB / "companion.js").read_text(encoding="utf-8")
    assert "function forgetHere(" in js and "if (d.moved)" in js and 'e.why === "https"' in js


# --- low: replayed polls, and Host headers -----------------------------------------------------------
def test_a_replayed_poll_is_refused_and_empties_nothing(tmp_path):
    c, clock = make(tmp_path)
    dev, key = creds(c)
    body = b'{"since": 0}'
    c.verify("/api/hello", b"{}", sign(dev, key, "/api/hello", b"{}", clock.t, 1, False))
    h = sign(dev, key, "/api/poll", body, clock.t, 1_800_000_000_001, False)
    assert c.verify("/api/poll", body, h)[1] == 200
    assert c.verify("/api/poll", body, h)[1] == 409 and c.poll_count(dev) == 1_800_000_000_001
    # an older page's poll (counter 0) still reads, but can't empty the shared box or say "connected"
    c.shared[dev] = {"files": [], "text": "from the share sheet"}
    c.last_seen = 0
    phone, status, _ = c.verify("/api/poll", body, sign(dev, key, "/api/poll", body, clock.t, 0, False))
    assert status == 200 and phone["fresh"] is False
    assert c.poll(0, phone)["shared"] is None and dev in c.shared and c.last_seen == 0
    phone = c.verify("/api/poll", body, sign(dev, key, "/api/poll", body, clock.t, 1_800_000_000_002, False))[0]
    assert c.poll(0, phone)["shared"]["text"] == "from the share sheet" and c.last_seen == clock.t


@pytest.mark.parametrize("host,ok", [
    ("", True), ("192.168.1.23:47300", True), ("[::1]:47300", True), ("127.0.0.1", True), ("localhost:47300", True),
    ("mylaptop:47300", True), ("mylaptop.local:47300", True), ("MyLaptop.lan", True), ("mylaptop.home.arpa", True),
    (f"{SECURE}:47300", True), ("mylaptop.tail9999.ts.net", True),
    ("evil.example:47300", False), ("mylaptop.evil.example", False), ("other.tail9999.ts.net", False),
    ("rebind.attacker.test", False), ("phone", False),
])
def test_only_the_laptops_own_names(monkeypatch, host, ok):
    monkeypatch.setattr(companion.socket, "gethostname", lambda: "MyLaptop")
    assert host_ok(host, "192.168.1.23", SECURE) is ok


def test_magicdns_names_only_over_tailscale(monkeypatch):
    monkeypatch.setattr(companion.socket, "gethostname", lambda: "MyLaptop")
    assert host_ok("laptop-renamed.tail9999.ts.net", TS) and host_ok("laptop-renamed", TS)
    assert not host_ok("laptop-renamed.tail9999.ts.net", "192.168.1.23") and not host_ok("laptop-renamed", "192.168.1.23")


# --- the real server ---------------------------------------------------------------------------------
def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    return p


def post(base, path, body, headers, host=None):
    h = dict(headers)
    if host:
        h["Host"] = host
    req = urllib.request.Request(base + path, data=body, method="POST", headers=h)
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read()), r.headers
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}"), e.headers


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_PHONE_PORT", str(free_port()))
    hud = SimpleNamespace(prefs={}, activity=lambda text: None)
    c = Companion(tmp_path / "data", network=lambda: HOME, hud=hud)
    c.allow_network()
    assert c.start()
    yield c, hud, f"http://127.0.0.1:{companion.port()}"
    c.stop()


def test_the_server_hands_over_the_new_key_in_a_header(server):
    c, _, base = server
    dev, qr = creds(c)
    body = b"{}"
    st, data, h = post(base, "/api/hello", body, sign(dev, qr, "/api/hello", body, time.time(), int(time.time() * 1000)))
    assert st == 401 and "paired" not in data["error"]                    # never read as "unpaired" by the page
    new = unwrap_key(qr, h["X-Jarvis-New-Key"], dev)
    st, data, _ = post(base, "/api/hello", body, sign(dev, new, "/api/hello", body, time.time(), int(time.time() * 1000) + 1))
    assert st == 200 and data["name"] == "Phone 1"
    assert c.devices()[0]["ip"] == "127.0.0.1" and c.devices()[0]["via"] == "local"


def test_the_server_refuses_plain_http_when_secure_address_only(server):
    c, hud, base = server
    dev, key = creds(c)
    body = b"{}"
    n = int(time.time() * 1000)
    assert post(base, "/api/hello", body, sign(dev, key, "/api/hello", body, time.time(), n, False))[0] == 200
    hud.prefs["phone_https_only"] = True
    assert post(base, "/api/hello", body, sign(dev, key, "/api/hello", body, time.time(), n + 1, False))[0] == 200   # not ready yet
    secure_ready(c)
    st, data, _ = post(base, "/api/hello", body, sign(dev, key, "/api/hello", body, time.time(), n + 2, False))
    assert st == 403 and data["why"] == "https" and data["secure"] == f"https://{SECURE}:{companion.port()}/"
    assert data["moved"] is False
    with urllib.request.urlopen(base + "/") as r:                         # the page itself still opens, to explain
        assert r.status == 200
    st, data, _ = post(base, "/share/" + "x" * 32, b"hello", {"Content-Type": "text/plain"})
    assert st == 403 and data["why"] == "https"
    st, data, _ = post(base, "/api/hello", body, {"X-Jarvis-Device": dev})
    assert st == 401 and "secure" not in data                              # strangers learn nothing


def test_the_server_refuses_other_sites_names(server, monkeypatch):
    c, _, base = server
    monkeypatch.setattr(companion.socket, "gethostname", lambda: "MyLaptop")
    req = urllib.request.Request(base + "/", headers={"Host": "rebind.attacker.test"})
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req)
    assert e.value.code == 421
    dev, key = creds(c)
    body = b"{}"
    st, data, _ = post(base, "/api/hello", body, sign(dev, key, "/api/hello", body, time.time(), 5, False), host="rebind.attacker.test")
    assert st == 421
    st, _, _ = post(base, "/api/hello", body, sign(dev, key, "/api/hello", body, time.time(), 6, False), host="mylaptop.local:1")
    assert st == 200


def test_a_replayed_poll_gets_the_last_count_back(server):
    c, _, base = server
    dev, key = creds(c)
    body = b'{"since": 0}'
    n = int(time.time() * 1000)
    h = sign(dev, key, "/api/poll", body, time.time(), n, False)
    assert post(base, "/api/poll", body, h)[0] == 200
    st, data, _ = post(base, "/api/poll", body, h)
    assert st == 409 and data["count"] == n                               # the page catches up from there
