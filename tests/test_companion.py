"""JARVIS on your phone (jarvis/companion.py): pairing, signed requests, home networks, the phone's own
yes/no, and the real server. A phone can never do more than typing to JARVIS on the laptop."""
import asyncio
import base64
import json
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from jarvis import bridge, companion
from jarvis.companion import Companion, client_kind, signature

WEB = Path(__file__).resolve().parent.parent / "jarvis/app/web"
HOME = ("wifi:Home", "Home")


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


@pytest.fixture(autouse=True)
def no_firewall_lookups(monkeypatch):
    monkeypatch.setattr(companion, "firewall_state", lambda: "")
    monkeypatch.setattr(companion, "local_name", lambda ip: "")      # no mDNS questions from tests


@pytest.fixture
def tailnet(monkeypatch):
    """As if this laptop's own Tailscale address were 100.101.102.1 (never the real tailscale command)."""
    monkeypatch.setattr(companion, "_ask_tailscale_ip", lambda: "100.101.102.1")
    monkeypatch.setattr(companion, "_ts_ip", (0.0, ""))
    return "100.101.102.1"


@pytest.fixture
def addrs(monkeypatch):
    monkeypatch.setattr(companion, "addresses", lambda: [("Home Wi-Fi", "192.168.1.23")])


def make(tmp_path, net=HOME, **kw):
    clock = Clock()
    c = Companion(tmp_path, network=lambda: net, now=clock, **kw)
    return c, clock


def creds(c):
    """Pair a phone; return (device id, key) the way the phone reads them from the QR link."""
    r = c.pair()
    assert r["ok"]
    m = re.search(r"#d=(\w+)&k=([\w-]+)$", r["codes"][0]["link"])
    return m.group(1), m.group(2)


def headers(dev, key, path, body, ts, count):
    return {"X-Jarvis-Device": dev, "X-Jarvis-Time": str(int(ts)), "X-Jarvis-Count": str(count),
            "X-Jarvis-Sig": signature(key, int(ts), count, path, body)}


# --- who may connect -------------------------------------------------------------------------------
@pytest.mark.parametrize("ip,kind", [
    ("127.0.0.1", "local"), ("::1", "local"), ("192.168.1.40", "lan"), ("10.0.0.5", "lan"),
    ("172.16.3.4", "lan"), ("172.31.255.1", "lan"), ("::ffff:192.168.1.40", "lan"),
    ("100.101.102.103", ""), ("172.32.0.1", ""), ("8.8.8.8", ""), ("169.254.1.1", ""),
    ("2001:4860::1", ""), ("not an ip", ""), ("", ""),
])
def test_only_your_own_network(ip, kind):
    assert client_kind(ip) == kind


def test_a_100_address_is_tailscale_only_on_the_laptops_own_tailscale_address(tailnet):
    assert client_kind("100.101.102.103", tailnet) == "tailscale"
    assert client_kind("100.101.102.103", "::ffff:" + tailnet) == "tailscale"
    assert client_kind("100.101.102.103", "100.70.0.5") == ""         # a hotspot's carrier-grade NAT
    assert client_kind("100.101.102.103", "192.168.1.23") == ""
    assert client_kind("100.101.102.103") == ""


def test_wifi_needs_a_home_network_but_tailscale_doesnt(tmp_path, tailnet):
    c, _ = make(tmp_path)
    assert "home" in c.check_client("192.168.1.40")
    assert c.check_client("100.101.102.103", tailnet) == "" and c.check_client("127.0.0.1") == ""
    assert "own network" in c.check_client("100.101.102.103", "100.70.0.5")
    assert "own network" in c.check_client("8.8.8.8")
    assert c.allow_network()["ok"] and c.on_home_network()
    assert c.check_client("192.168.1.40") == ""
    assert c.networks() == [{"id": "wifi:Home", "label": "Home"}]
    assert c.forget_network("wifi:Home") and not c.on_home_network()


def test_a_network_it_cant_name_is_never_home(tmp_path):
    c, _ = make(tmp_path, net=("", ""))
    assert not c.allow_network()["ok"]
    assert "home" in c.check_client("192.168.1.40")


def test_another_wifi_is_not_home(tmp_path):
    net = {"now": HOME}
    clock = Clock()
    c = Companion(tmp_path, network=lambda: net["now"], now=clock)
    c.allow_network()
    net["now"] = ("wifi:SchoolGuest", "SchoolGuest")
    clock.t += 60                                    # the network is looked up again after 20 s
    assert "home" in c.check_client("192.168.1.40")


# --- pairing ---------------------------------------------------------------------------------------
def test_pairing_makes_a_key_only_the_phone_sees(tmp_path, addrs):
    c, _ = make(tmp_path)
    dev, key = creds(c)
    assert len(base64.urlsafe_b64decode(key + "=")) == 32
    shown = c.devices()
    assert shown == [{"id": dev, "name": "Phone 1", "added": shown[0]["added"], "last": 0, "pending": True,
                      "ip": "", "via": ""}]
    assert key not in json.dumps(shown)
    assert key in (tmp_path / "companion.json").read_text()      # the laptop keeps it to check signatures


def test_a_code_expires_and_a_new_one_replaces_it(tmp_path, addrs):
    c, clock = make(tmp_path)
    first, _ = creds(c)
    second, _ = creds(c)
    assert [d["id"] for d in c.devices()] == [second]
    clock.t += companion.PAIR_MINUTES * 60 + 1
    assert c.devices() == []


def test_at_most_five_phones(tmp_path, addrs):
    c, _ = make(tmp_path)
    for _ in range(companion.MAX_PHONES):
        dev, key = creds(c)
        body = b"{}"
        assert c.verify("/api/hello", body, headers(dev, key, "/api/hello", body, c._now(), 1))[0]
    r = c.pair()
    assert not r["ok"] and "Remove one" in r["error"]


def test_no_network_no_code(tmp_path, monkeypatch):
    monkeypatch.setattr(companion, "addresses", lambda: [])
    c, _ = make(tmp_path)
    assert not c.pair()["ok"]


def test_the_qr_link_carries_the_key_after_the_hash(tmp_path, monkeypatch):
    monkeypatch.setattr(companion, "addresses", lambda: [("Home Wi-Fi", "192.168.1.23"),
                                                         ("Tailscale (works anywhere)", "100.101.102.103")])
    c, _ = make(tmp_path)
    r = c.pair()
    links = [x["link"] for x in r["codes"]]
    assert links[0].startswith(f"http://192.168.1.23:{companion.port()}/#d=")
    assert links[1].startswith(f"http://100.101.102.103:{companion.port()}/#d=")
    from jarvis.qr import matrix
    for code in r["codes"]:
        assert code["rows"] == ["".join("1" if d else "0" for d in row) for row in matrix(code["link"])]


# --- signed requests -------------------------------------------------------------------------------
def test_a_signed_request_is_accepted_and_pairs_the_phone(tmp_path, addrs):
    c, clock = make(tmp_path)
    dev, key = creds(c)
    body = b'{"text": "hi"}'
    phone, status, why = c.verify("/api/send", body, headers(dev, key, "/api/send", body, clock.t, 5))
    assert phone == {"id": dev, "name": "Phone 1", "fresh": True, "tls": False} and status == 200 and why == ""
    assert c.devices()[0]["pending"] is False
    clock.t += companion.PAIR_MINUTES * 60 + 1
    assert c.devices()                               # paired phones don't expire


def test_forged_and_replayed_requests_are_refused(tmp_path, addrs):
    c, clock = make(tmp_path)
    dev, key = creds(c)
    body = b'{"text": "hi"}'
    good = headers(dev, key, "/api/send", body, clock.t, 7)
    assert c.verify("/api/send", body, good)[1] == 200
    assert c.verify("/api/send", body, good)[1] == 409                       # the same request again
    older = headers(dev, key, "/api/send", body, clock.t, 6)
    assert c.verify("/api/send", body, older)[1] == 409                      # an older counter
    assert c.verify("/api/send", b'{"text": "rm"}', headers(dev, key, "/api/send", body, clock.t, 8))[1] == 401
    assert c.verify("/api/stop_build", body, headers(dev, key, "/api/send", body, clock.t, 9))[1] == 401
    other = base64.urlsafe_b64encode(b"x" * 32).decode().rstrip("=")
    assert c.verify("/api/send", body, headers(dev, other, "/api/send", body, clock.t, 10))[1] == 401
    assert c.verify("/api/send", body, headers("nobody", key, "/api/send", body, clock.t, 11))[1] == 401
    assert c.verify("/api/send", body, {"X-Jarvis-Device": dev})[1] == 401
    late = headers(dev, key, "/api/send", body, clock.t - companion.CLOCK_SLACK - 5, 12)
    assert "clock" in c.verify("/api/send", body, late)[2]


def test_polling_only_reads_so_it_may_repeat(tmp_path, addrs):
    c, clock = make(tmp_path)
    dev, key = creds(c)
    body = b'{"since": 0}'
    h = headers(dev, key, "/api/poll", body, clock.t, 0)
    assert c.verify("/api/poll", body, h)[1] == 200 and c.verify("/api/poll", body, h)[1] == 200


def test_a_removed_phone_is_refused(tmp_path, addrs):
    c, clock = make(tmp_path)
    dev, key = creds(c)
    assert c.remove(dev) and not c.remove(dev)
    body = b"{}"
    assert c.verify("/api/hello", body, headers(dev, key, "/api/hello", body, clock.t, 1))[1] == 401


def test_the_counter_survives_a_restart(tmp_path, addrs):
    c, clock = make(tmp_path)
    dev, key = creds(c)
    body = b"{}"
    h = headers(dev, key, "/api/hello", body, clock.t, 50)
    assert c.verify("/api/hello", body, h)[1] == 200
    again = Companion(tmp_path, network=lambda: HOME, now=clock)
    assert again.verify("/api/hello", body, h)[1] == 409


# --- messages and the phone's own yes/no -----------------------------------------------------------
@pytest.fixture
def loop():
    lp = asyncio.new_event_loop()
    t = threading.Thread(target=lp.run_forever, daemon=True)
    t.start()
    yield lp
    lp.call_soon_threadsafe(lp.stop)
    t.join(5)
    lp.close()


class FakeBridge:
    def __init__(self, reply="Opened Notepad, sir.", ask=None):
        self.busy, self.tasks, self.reply, self.asked = False, [], reply, ask

    def status(self):
        return {"online": True, "busy": self.busy, "voice": True, "summary": "JARVIS is running on the laptop."}

    async def run_task(self, task, quiet=False, source=None):
        self.tasks.append((task, source.label, source.note))
        if self.asked is not None:
            ok = await source.ask(self.asked)
            return {"ok": ok, "summary": "Sent." if ok else "You said no on your phone, sir, so it wasn't done."}
        return {"ok": True, "summary": self.reply}


def wait_for(cond, secs=5):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_a_phone_message_goes_through_the_bridge(tmp_path, loop):
    b = FakeBridge()
    c = Companion(tmp_path, bridge=b, loop=loop, network=lambda: HOME)
    assert c.send("open notepad") == {"ok": True}
    assert wait_for(lambda: not c.working)
    assert b.tasks == [("open notepad", "Phone", companion.PHONE_NOTE)]
    msgs = c.poll(0)["messages"]
    assert [(m["who"], m["text"]) for m in msgs] == [("you", "open notepad"), ("jarvis", "Opened Notepad, sir.")]
    assert c.poll(msgs[0]["id"])["messages"] == msgs[1:]


def test_busy_and_bad_messages_are_turned_away(tmp_path, loop):
    b = FakeBridge()
    c = Companion(tmp_path, bridge=b, loop=loop, network=lambda: HOME)
    assert not c.send("   ")["ok"] and not c.send("x" * 501)["ok"] and not c.send(None)["ok"]
    b.busy = True
    assert "busy" in c.send("hello")["error"]
    assert b.tasks == []
    assert not Companion(tmp_path, network=lambda: HOME).send("hello")["ok"]       # JARVIS not ready


def test_questions_are_answered_on_the_phone(tmp_path, loop):
    b = FakeBridge(ask="send an email to Sam")
    c = Companion(tmp_path, bridge=b, loop=loop, network=lambda: HOME)
    c.send("email Sam")
    assert wait_for(lambda: c.poll()["question"] is not None)
    q = c.poll()["question"]
    assert q["text"] == "send an email to Sam"
    assert not c.answer("wrong-id", True)
    assert c.answer(q["id"], True)
    assert wait_for(lambda: not c.working)
    assert c.poll()["question"] is None and c.messages[-1]["text"] == "Sent."


def test_no_answer_is_a_no(tmp_path, loop, monkeypatch):
    monkeypatch.setattr(companion, "ASK_SECONDS", 0.2)
    b = FakeBridge(ask="delete the file")
    c = Companion(tmp_path, bridge=b, loop=loop, network=lambda: HOME)
    c.send("delete it")
    assert wait_for(lambda: not c.working)
    texts = [m["text"] for m in c.messages]
    assert "No answer on the phone, so I left it." in texts and texts[-1].startswith("You said no")


def test_the_bridge_sends_phone_questions_to_the_phone(tmp_path, monkeypatch, loop):
    """The real BridgeHost and permission handler: a phone task's question goes to the phone's ask,
    untagged, and a no there means not done."""
    from test_claude_app_bridge import ScriptedJarvis
    from jarvis import resilience
    monkeypatch.setattr(resilience, "online", lambda *a, **k: True)
    W = "mcp__windows__"
    j = ScriptedJarvis(script=[(W + "PowerShell", {"command": "Get-Date"})])
    host = bridge.BridgeHost(j, loop, path=tmp_path / "bridge.json")
    asked = []

    async def phone_ask(d):
        asked.append(d)
        return False

    r = asyncio.run_coroutine_threadsafe(
        host.run_task("run Get-Date", source=bridge.Source("Phone", companion.PHONE_NOTE, phone_ask)), loop).result(10)
    assert asked and bridge.FROM_APP not in asked[0]
    assert j.confirmer.asked == []                       # the laptop wasn't asked
    assert r["ok"] is False and j.ran == []
    assert j.prompts[0].endswith(companion.PHONE_NOTE)


def test_a_phone_can_stop_a_build_but_nothing_else_new(tmp_path, monkeypatch):
    c = Companion(tmp_path, network=lambda: HOME)
    phone = {"id": "x", "name": "Phone 1"}
    stopped = []
    from jarvis import bigtask
    monkeypatch.setattr(bigtask, "builds_for", lambda d: SimpleNamespace(stop=lambda i: stopped.append(i) or True, all=list))
    assert c.handle("/api/stop_build", {"id": "3"}, phone) == {"ok": True} and stopped == [3]
    assert c.handle("/api/stop_build", {"id": "x"}, phone) == {"ok": False}
    assert c.handle("/api/run_command", {"command": "x"}, phone)["ok"] is False
    assert c.handle("/api/hello", {}, phone) == {"ok": True, "name": "Phone 1"}


# --- the real server -------------------------------------------------------------------------------
def free_port():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def test_the_server_end_to_end(tmp_path, monkeypatch, addrs):
    monkeypatch.setenv("JARVIS_PHONE_PORT", str(free_port()))
    c = Companion(tmp_path, network=lambda: HOME)
    assert c.start() and c.running
    base = f"http://127.0.0.1:{companion.port()}"
    try:
        with urllib.request.urlopen(base + "/") as r:
            page = r.read().decode()
            assert "companion.js" in page and "default-src 'self'" in r.headers["Content-Security-Policy"]
            assert r.headers["Referrer-Policy"] == "no-referrer"
        with urllib.request.urlopen(base + "/companion.js") as r:
            assert "__jarvisSign" in r.read().decode()
        assert 'rel="apple-touch-icon" href="/apple-touch-icon.png"' in page and 'rel="manifest"' in page
        with urllib.request.urlopen(base + "/manifest.webmanifest") as r:
            m = json.loads(r.read())
            assert m["short_name"] == "JARVIS" and "start_url" not in m and r.headers["Content-Type"] == "application/manifest+json"
        for path, size in (("/apple-touch-icon.png", 180), ("/icon-192.png", 192), ("/icon-512.png", 512)):
            with urllib.request.urlopen(base + path) as r:
                data = r.read()
                assert r.headers["Content-Type"] == "image/png" and data[:8] == b"\x89PNG\r\n\x1a\n"
                assert int.from_bytes(data[16:20], "big") == size
        for path in ("/../settings.cfg", "/app.js", "/companion.json"):
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(base + path)
            assert e.value.code == 404

        def post(path, body, hdrs):
            req = urllib.request.Request(base + path, data=body, method="POST", headers=hdrs)
            try:
                with urllib.request.urlopen(req) as r:
                    return r.status, json.loads(r.read())
            except urllib.error.HTTPError as e:
                return e.code, json.loads(e.read())

        dev, key = creds(c)
        body = b"{}"
        assert post("/api/hello", body, {})[0] == 401
        st, data = post("/api/hello", body, headers(dev, key, "/api/hello", body, time.time(), 1))
        assert st == 200 and data == {"ok": True, "name": "Phone 1"}
        big = b"x" * (companion.MAX_BODY + 1)
        assert post("/api/hello", big, headers(dev, key, "/api/hello", big, time.time(), 2))[0] == 400
        st, data = post("/api/poll", b'{"since": 0}', headers(dev, key, "/api/poll", b'{"since": 0}', time.time(), 0))
        assert st == 200 and data["status"]["online"] is False and data["messages"] == []
    finally:
        c.stop()
    assert not c.running


def test_port_in_use_is_reported(tmp_path, monkeypatch):
    import socket
    s = socket.socket()
    s.bind(("0.0.0.0", 0))
    s.listen()
    monkeypatch.setenv("JARVIS_PHONE_PORT", str(s.getsockname()[1]))
    try:
        c = Companion(tmp_path, network=lambda: HOME)
        assert not c.start() and "port" in c.error
    finally:
        s.close()


def test_never_port_8765(monkeypatch):
    monkeypatch.delenv("JARVIS_PHONE_PORT", raising=False)
    assert companion.port() == 47300 != 8765


# --- the app and the page --------------------------------------------------------------------------
def test_phone_is_off_until_turned_on(tmp_path):
    from jarvis.prefs import Prefs
    assert Prefs(tmp_path).get("phone") is False


def test_settings_turns_the_server_on_and_off(tmp_path):
    import jarvis.app as app_mod
    from jarvis.prefs import Prefs
    calls = []
    fake = SimpleNamespace(start=lambda: calls.append("start"), stop=lambda: calls.append("stop"),
                           info=lambda: {"running": calls[-1:] == ["start"]}, running=False)
    api = app_mod.Api.__new__(app_mod.Api)
    api._ui = SimpleNamespace(prefs=Prefs(tmp_path), companion=None)
    assert api.phone_info() == {"available": False, "on": False}
    api._ui.companion = fake
    assert api.phone_set(True)["on"] is True and calls == ["start"]
    assert api.phone_set(False)["on"] is False and calls == ["start", "stop"]
    assert not api.phone_pair()["ok"]                      # not while it's off


def test_the_phone_page_signs_and_never_uses_innerhtml():
    js = (WEB / "companion.js").read_text(encoding="utf-8")
    assert "innerHTML" not in js and "eval(" not in js and "crypto.subtle" not in js
    assert "X-Jarvis-Sig" in js
    # the home-screen copy needs a key in its link: the address keeps one, but only the current key
    assert "history.replaceState" in js and "function linkKey()" in js
    html = (WEB / "companion.html").read_text(encoding="utf-8")
    assert '<script src="companion.js"></script>' in html and "<script>" not in html


def test_the_app_has_settings_phone():
    js = (WEB / "app.js").read_text(encoding="utf-8")
    assert "function renderPhone(body)" in js and "api().phone_pair()" in js and "api().phone_allow_network()" in js
    assert 'section(body, "Phone"' not in js                          # one home: its own page


# --- the Windows firewall and the phone box -----------------------------------------------------

def test_the_firewall_rule_is_narrow():
    from jarvis.companion import firewall_command, FIREWALL_RULE
    cmd = firewall_command(47300)
    assert cmd.startswith("/c netsh advfirewall firewall delete rule name=" + FIREWALL_RULE)
    adds = cmd.split(" & ")[1:]
    assert len(adds) == 1 and adds[0].endswith("profile=private remoteip=localsubnet")    # no Tailscale: home only
    cmd = firewall_command(47300, "100.101.102.1")
    adds = cmd.split(" & ")[1:]
    assert len(adds) == 2 and all("dir=in action=allow protocol=TCP localport=47300" in a for a in adds)
    assert adds[0].endswith("profile=private remoteip=localsubnet")       # home networks only
    # Tailscale: only to the laptop's own Tailscale address, not any 100.x address (hotspots use those)
    assert adds[1].endswith("profile=any localip=100.101.102.1 remoteip=100.64.0.0/10")
    assert "program=" not in cmd and "localport=any" not in cmd
    for bad in ("100.1.2.3 & calc", "8.8.8.8", "localip=any"):            # never anything but a Tailscale address
        assert firewall_command(47300, bad).count(" & ") == 1


def test_firewall_state_off_windows_and_allow_needs_windows(monkeypatch):
    import importlib
    real = importlib.reload(importlib.import_module("jarvis.companion"))      # the real firewall_state, not the stand-in
    monkeypatch.setattr(real.sys, "platform", "darwin")
    assert real.firewall_state() == "" and real.allow_firewall() == "Only Windows needs this."


def test_firewall_state_is_kept_a_while(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(companion, "firewall_state", lambda: calls.append(1) or "missing")
    c, _ = make(tmp_path)
    assert c.firewall() == "missing" and c.firewall() == "missing" and len(calls) == 1
    assert c.firewall(fresh=True) == "missing" and len(calls) == 2


def test_the_phone_box_brief_counts_only_paired_phones(tmp_path, addrs):
    c, _ = make(tmp_path)
    assert c.brief() == {"paired": 0, "connected": False, "running": False, "blocked": False}
    c.pair()
    assert c.brief()["paired"] == 0                       # still waiting for the scan


# --- a laptop on a Wi-Fi network that isn't marked as home -----------------------------------------
def test_a_phone_turned_away_is_flagged_on_the_laptop(tmp_path, tailnet):
    c, clock = make(tmp_path, net=("wifi:Other", "Other"))
    assert not c.blocked()
    assert c.check_client("192.168.4.20") == companion.NOT_HOME
    assert c.brief()["blocked"] and c.info()["blocked"]
    clock.t += 601
    assert not c.blocked()                                   # only while it's recent
    c.check_client("192.168.4.20")
    c.allow_network()
    assert not c.blocked()                                   # marked as home: nothing to fix
    assert c.check_client("100.101.1.2", tailnet) == "" and c.check_client("8.8.8.8")


def test_the_page_opens_but_the_api_waits_for_a_home_network(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_PHONE_PORT", str(free_port()))
    monkeypatch.setattr(companion, "client_kind", lambda ip, local="": "lan")    # as if from a phone on the Wi-Fi
    c = Companion(tmp_path, network=lambda: ("wifi:Other", "Other"))
    assert c.start()
    base = f"http://127.0.0.1:{companion.port()}"
    try:
        with urllib.request.urlopen(base + "/") as r:
            assert r.status == 200 and b"companion.js" in r.read()
        req = urllib.request.Request(base + "/api/poll", data=b"{}", method="POST")
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        assert e.value.code == 403
        body = json.loads(e.value.read())
        assert body["why"] == "not_home" and "Mark as home" in body["error"]
        assert c.blocked()
    finally:
        c.stop()


def test_the_page_refuses_the_internet(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_PHONE_PORT", str(free_port()))
    monkeypatch.setattr(companion, "client_kind", lambda ip, local="": "")
    c = Companion(tmp_path, network=lambda: HOME)
    c.allow_network()
    assert c.start()
    try:
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(f"http://127.0.0.1:{companion.port()}/")
        assert e.value.code == 403
    finally:
        c.stop()


def test_codes_use_the_laptops_name_on_home_wifi(tmp_path, monkeypatch):
    monkeypatch.setattr(companion, "addresses", lambda: [("Home Wi-Fi", "192.168.4.30"), ("Tailscale (works anywhere)", "100.90.1.2")])
    monkeypatch.setattr(companion, "local_name", lambda ip: "laptop.local" if ip == "192.168.4.30" else "")
    c, _ = make(tmp_path)
    links = [x["link"] for x in c.pair()["codes"]]
    assert links[0].startswith("http://laptop.local:") and links[1].startswith("http://100.90.1.2:")
    monkeypatch.setattr(companion, "local_name", lambda ip: "")
    assert c.pair()["codes"][0]["link"].startswith("http://192.168.4.30:")     # no answer: the number


def test_local_name_only_uses_plain_names(monkeypatch):
    monkeypatch.undo()
    lookups = []

    class Sock:
        def __init__(self, *a): lookups.append("open")
        def setsockopt(self, *a): pass
        def bind(self, *a): raise OSError("not on this network")
        def close(self): pass

    monkeypatch.setattr(companion.socket, "socket", Sock)
    companion._names.clear()
    monkeypatch.setattr(companion.socket, "gethostname", lambda: "Bad Name!")
    assert companion.local_name("192.168.4.30") == "" and lookups == []
    monkeypatch.setattr(companion.socket, "gethostname", lambda: "My-Laptop.local")
    assert companion.local_name("192.168.4.31") == "" and lookups == ["open"]
    assert companion.local_name("192.168.4.31") == "" and lookups == ["open"]     # remembered
    companion._names.clear()


def test_the_phone_page_explains_and_counts_by_the_clock():
    js = (WEB / "companion.js").read_text(encoding="utf-8")
    assert "me.c = Math.max(me.c + 1, Date.now())" in js
    assert 'e.why === "not_home" ? "Not home Wi-Fi"' in js
