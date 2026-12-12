"""JARVIS 1.7 on the phone: the secure address over Tailscale (phone_tls.py), talking from the phone and
hearing the answer (phone_voice.py), notifications (phone_push.py), and the morning brief (brief.py).
Nothing here reaches the real Tailscale, Apple's push service or the internet."""
import asyncio
import base64
import datetime as dt
import hashlib
import hmac
import json
import socket
import ssl
import struct
import time
import urllib.request

import pytest

from jarvis import companion, phone_push, phone_tls, phone_voice
from jarvis.brief import TIMES, morning_brief
from jarvis.companion import Companion, signature

HOME = ("wifi:Home", "Home")
REAL_CERT_DOMAIN = phone_tls.cert_domain            # before the conftest swaps it out for each test
APPLE = "https://web.push.apple.com/QGuQyavXutnMH9RbBnNkNg"


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(companion, "firewall_state", lambda: "")
    monkeypatch.setattr(companion, "local_name", lambda ip: "")
    monkeypatch.setattr(companion, "addresses",
                        lambda: [("Home Wi-Fi", "192.168.1.23"), ("Tailscale (works anywhere)", "100.101.102.103")])


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    return p


class Hud:
    def __init__(self):
        self.lines, self.said = [], []
        self.prefs = {"phone_notifications": True}

    def activity(self, text):
        self.lines.append(text)

    def set(self, key, text):
        self.said.append((key, text))


class Phone:
    def __init__(self, c, base=None, context=None):
        import re
        link = c.pair()["codes"][0]["link"]
        m = re.search(r"#d=(\w+)&k=([\w-]+)$", link)
        self.dev, self.key, self.count = m.group(1), m.group(2), int(time.time() * 1000)
        self.base = base or f"http://127.0.0.1:{companion.port()}"
        self.context = context

    def raw(self, path, body=b"", ctype="application/json"):
        ts = int(time.time())
        self.count += 1
        count = 0 if path == "/api/poll" else self.count
        h = {"X-Jarvis-Device": self.dev, "X-Jarvis-Time": str(ts), "X-Jarvis-Count": str(count),
             "X-Jarvis-Sig": signature(self.key, ts, count, path, body), "Content-Type": ctype}
        req = urllib.request.Request(self.base + path, data=body, method="POST", headers=h)
        try:
            with urllib.request.urlopen(req, context=self.context) as r:
                return r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers

    def api(self, path, obj=None):
        status, body, _ = self.raw(path, json.dumps(obj or {}).encode())
        return status, json.loads(body)


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_PHONE_PORT", str(free_port()))
    hud = Hud()
    c = Companion(tmp_path / "data", network=lambda: HOME, hud=hud)
    c.allow_network()
    assert c.start()
    phone = Phone(c)
    phone.api("/api/hello")
    yield c, phone, hud
    c.stop()


def self_signed(tmp_path, name="laptop.tail1234.ts.net"):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - dt.timedelta(days=1))
            .not_valid_after(now + dt.timedelta(days=90))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), critical=False).sign(key, hashes.SHA256()))
    c, k = tmp_path / "cert.pem", tmp_path / "key.pem"
    c.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    k.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                    serialization.NoEncryption()))
    return c, k


# --- the secure address -------------------------------------------------------------------------
def test_tls_gets_a_certificate_from_tailscale_and_renews_only_when_old(tmp_path, monkeypatch):
    import shutil
    made = []
    (tmp_path / "src").mkdir()
    cert, key = self_signed(tmp_path / "src")

    def fake_run(cmd, timeout):
        made.append(cmd)
        shutil.copy(cert, cmd[cmd.index("--cert-file") + 1]); shutil.copy(key, cmd[cmd.index("--key-file") + 1])
        return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()
    monkeypatch.setattr(phone_tls, "_run", fake_run)
    t = phone_tls.PhoneTLS(tmp_path / "data", cli="tailscale", domain_of=lambda cli: "laptop.tail1234.ts.net")
    assert t.url(47300) == ""                                       # not ready before the first check
    assert t.refresh() and t.context is not None
    assert t.url(47300) == "https://laptop.tail1234.ts.net:47300/"
    assert made[0][:2] == ["tailscale", "cert"] and made[0][-1] == "laptop.tail1234.ts.net"
    assert t.refresh(force=True) and len(made) == 1                 # 90 days left: no new certificate


def test_tls_explains_why_it_is_off(tmp_path):
    t = phone_tls.PhoneTLS(tmp_path, cli="", domain_of=lambda cli: "x.ts.net")
    assert not t.refresh() and "isn't installed" in t.error
    t = phone_tls.PhoneTLS(tmp_path, cli="tailscale", domain_of=lambda cli: "")
    assert not t.refresh() and "HTTPS certificates" in t.error


def test_cert_domain_reads_tailscale_status(monkeypatch):
    status = {"BackendState": "Running", "CertDomains": ["laptop.tail1234.ts.net"]}
    monkeypatch.setattr(phone_tls, "_run", lambda cmd, timeout: type("R", (), {"returncode": 0, "stdout": json.dumps(status)})())
    assert REAL_CERT_DOMAIN("tailscale") == "laptop.tail1234.ts.net"
    status["BackendState"] = "Stopped"
    assert REAL_CERT_DOMAIN("tailscale") == ""
    status.update(BackendState="Running", CertDomains=[])
    assert REAL_CERT_DOMAIN("tailscale") == ""                      # HTTPS not switched on in the tailnet
    assert REAL_CERT_DOMAIN("") == ""                               # Tailscale isn't installed


def test_one_port_answers_https_and_plain_http(server, tmp_path):
    c, phone, _ = server
    cert, key = self_signed(tmp_path)
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(str(cert), str(key))
    c.tls.context, c.tls.domain = ctx, "laptop.tail1234.ts.net"
    client = ssl.create_default_context(cafile=str(cert))
    client.check_hostname = False                                  # 127.0.0.1 isn't the certificate's name
    with urllib.request.urlopen(f"https://127.0.0.1:{companion.port()}/", context=client) as r:
        assert r.status == 200 and b"J.A.R.V.I.S." in r.read()
    with urllib.request.urlopen(f"http://127.0.0.1:{companion.port()}/") as r:
        assert r.status == 200
    secure = Phone.__new__(Phone)
    secure.dev, secure.key, secure.count = phone.dev, phone.key, phone.count + 10
    secure.base, secure.context = f"https://127.0.0.1:{companion.port()}", client
    _, d = secure.api("/api/poll", {"since": 0})
    assert d["ok"] and d["secure"] == ""                            # already on it
    _, d = phone.api("/api/poll", {"since": 0})
    assert d["secure"] == f"https://laptop.tail1234.ts.net:{companion.port()}/"    # plain http: offer the switch
    _, s = secure.api("/api/share_setup", {})
    assert s["link"].startswith("https://127.0.0.1:")


def test_https_before_a_certificate_is_dropped_not_answered(server):
    c, _, _ = server
    raw = ssl.create_default_context(); raw.check_hostname = False; raw.verify_mode = ssl.CERT_NONE
    with pytest.raises(Exception):
        urllib.request.urlopen(f"https://127.0.0.1:{companion.port()}/", context=raw, timeout=5)


def test_new_pairing_codes_use_the_secure_address_over_tailscale(tmp_path):
    c = Companion(tmp_path, network=lambda: HOME)
    c.tls.context, c.tls.domain = object(), "laptop.tail1234.ts.net"
    links = {x["label"]: x["link"] for x in c.pair()["codes"]}
    assert links["Tailscale (works anywhere)"].startswith(f"https://laptop.tail1234.ts.net:{companion.port()}/#d=")
    assert links["Home Wi-Fi"].startswith("http://192.168.1.23:")
    assert c.info()["secure"].startswith("https://laptop.tail1234.ts.net")


# --- talking from the phone ----------------------------------------------------------------------
def test_a_recording_becomes_words_then_an_ordinary_message(server, monkeypatch):
    c, phone, _ = server
    status, body, _ = phone.raw("/api/voice", b"\x00" * 4000, "application/octet-stream")
    assert status == 200 and "speech model" in json.loads(body)["error"]       # no model: type instead
    seen = []
    monkeypatch.setattr(phone_voice, "transcribe", lambda data, model: seen.append((len(data), model)) or "What's due this week?")
    c.whisper = lambda: "model"
    status, body, _ = phone.raw("/api/voice", b"\x00" * 4000, "application/octet-stream")
    assert json.loads(body) == {"ok": True, "text": "What's due this week?"} and seen == [(4000, "model")]
    monkeypatch.setattr(phone_voice, "transcribe", lambda data, model: "")
    assert "didn't catch" in json.loads(phone.raw("/api/voice", b"\x00" * 4000, "application/octet-stream")[1])["error"]
    assert c.messages == []                                       # words only: nothing reached JARVIS yet
    status, _, _ = phone.raw("/api/voice", b"\x00" * (phone_voice.MAX_CLIP + 1), "application/octet-stream")
    assert status == 400


def test_a_recording_with_a_bad_signature_is_refused(server, monkeypatch):
    c, phone, _ = server
    c.whisper = lambda: "model"
    monkeypatch.setattr(phone_voice, "transcribe", lambda data, model: "hello")
    ts = int(time.time())
    h = {"X-Jarvis-Device": phone.dev, "X-Jarvis-Time": str(ts), "X-Jarvis-Count": str(phone.count + 5),
         "X-Jarvis-Sig": signature(phone.key, ts, phone.count + 5, "/api/voice", b"good")}
    req = urllib.request.Request(phone.base + "/api/voice", data=b"evil", method="POST", headers=h)
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req)
    assert e.value.code == 401


def test_jarvis_reads_the_answer_out_in_his_voice(server, monkeypatch):
    c, phone, _ = server
    monkeypatch.setattr(phone_voice, "speech", lambda text: b"ID3fake-mp3:" + text.encode())
    status, body, headers = phone.raw("/api/speak", json.dumps({"text": "Two things are due."}).encode())
    assert status == 200 and headers["Content-Type"] == "audio/mpeg" and body == b"ID3fake-mp3:Two things are due."
    monkeypatch.setattr(phone_voice, "speech", lambda text: b"")
    status, body, _ = phone.raw("/api/speak", json.dumps({"text": "x"}).encode())
    assert status == 503 and "voice" in json.loads(body)["error"]


def test_speech_cleans_text_and_uses_the_ryan_voice(monkeypatch):
    import edge_tts
    got = {}

    class Fake:
        def __init__(self, text, voice):
            got.update(text=text, voice=voice)

        async def stream(self):
            yield {"type": "audio", "data": b"mp3"}
    monkeypatch.setattr(edge_tts, "Communicate", Fake)
    assert phone_voice.speech("**Done.** See https://example.com/x") == b"mp3"
    assert got == {"text": "Done. See the link", "voice": "en-GB-RyanNeural"}
    assert phone_voice.speech("   ") == b""


def test_transcribe_reads_phone_audio(monkeypatch):
    import numpy as np
    monkeypatch.setattr(phone_voice, "decode", lambda data: np.zeros(16000, dtype=np.float32))

    class Model:
        def transcribe(self, audio, **kw):
            assert kw["language"] == "en" and kw["vad_filter"]
            return [type("S", (), {"text": " Hello"})(), type("S", (), {"text": " Jarvis."})()], None
    assert phone_voice.transcribe(b"mp4", Model()) == "Hello Jarvis."
    monkeypatch.setattr(phone_voice, "decode", lambda data: np.zeros(100, dtype=np.float32))
    assert phone_voice.transcribe(b"mp4", Model()) == ""            # a tap, not speech


# --- notifications --------------------------------------------------------------------------------
def phone_keys():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    private = ec.generate_private_key(ec.SECP256R1())
    public = private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    auth = b"0123456789abcdef"
    return private, {"endpoint": APPLE, "keys": {"p256dh": phone_push.b64u(public), "auth": phone_push.b64u(auth)}}


def decrypt(body: bytes, private, sub) -> bytes:
    """What the phone does (RFC 8291), to check the laptop's side."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt, rs, idlen = body[:16], struct.unpack(">I", body[16:20])[0], body[20]
    as_public, cipher = body[21:21 + idlen], body[21 + idlen:]
    assert rs == 4096 and idlen == 65
    ua_public = private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    shared = private.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), as_public))

    def hkdf(s, ikm, info, n):
        prk = hmac.new(s, ikm, hashlib.sha256).digest()
        return hmac.new(prk, info + b"\x01", hashlib.sha256).digest()[:n]
    ikm = hkdf(phone_push.unb64u(sub["keys"]["auth"]), shared, b"WebPush: info\x00" + ua_public + as_public, 32)
    cek = hkdf(salt, ikm, b"Content-Encoding: aes128gcm\x00", 16)
    nonce = hkdf(salt, ikm, b"Content-Encoding: nonce\x00", 12)
    plain = AESGCM(cek).decrypt(nonce, cipher, None)
    assert plain.endswith(b"\x02")
    return plain[:-1]


def test_only_the_phone_can_read_a_notification():
    private, sub = phone_keys()
    body = phone_push.encrypt(b'{"title":"JARVIS"}', sub["keys"]["p256dh"], sub["keys"]["auth"])
    assert b"JARVIS" not in body
    assert decrypt(body, private, sub) == b'{"title":"JARVIS"}'


def test_vapid_signs_for_the_push_service(tmp_path):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
    v = phone_push.Vapid(tmp_path / "phone-push.pem")
    assert phone_push.Vapid(tmp_path / "phone-push.pem").public == v.public        # made once, kept
    head = v.header(APPLE, now=1000)
    token, key = head[len("vapid t="):].split(", k=")
    assert key == v.public
    h, claims, sig = token.split(".")
    assert json.loads(phone_push.unb64u(claims)) == {"aud": "https://web.push.apple.com", "exp": 1000 + 43200,
                                                     "sub": "https://github.com/CycleWatchDev/JARVIS"}
    raw = phone_push.unb64u(sig)
    pub = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), phone_push.unb64u(v.public))
    pub.verify(encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
               f"{h}.{claims}".encode(), ec.ECDSA(hashes.SHA256()))


def test_only_real_push_services_are_accepted():
    _, sub = phone_keys()
    assert phone_push.valid_subscription(sub)["endpoint"] == APPLE
    for bad in ("http://web.push.apple.com/x", "https://evil.example/x", "https://web.push.apple.com.evil.example/x",
                "https://192.168.1.1/x", "https://web.push.apple.com:8443/x"):
        assert phone_push.valid_subscription(dict(sub, endpoint=bad)) is None, bad
    assert phone_push.valid_subscription(dict(sub, keys={"p256dh": "abc", "auth": "def"})) is None
    assert phone_push.valid_subscription("nope") is None
    assert phone_push.valid_subscription(dict(sub, endpoint="https://fcm.googleapis.com/fcm/send/x"))


def test_turning_notifications_on_sends_a_test_and_reminders_follow(server, monkeypatch):
    c, phone, hud = server
    private, sub = phone_keys()
    sent = []
    monkeypatch.setattr(phone_push, "_post", lambda url, body, headers, timeout=15: sent.append((url, body, headers)) or 201)
    _, k = phone.api("/api/push_key")
    assert k["ok"] and len(phone_push.unb64u(k["key"])) == 65
    assert not phone.api("/api/push_on", {"sub": dict(sub, endpoint="https://evil.example/x")})[1]["ok"]
    assert phone.api("/api/push_on", {"sub": sub})[1]["ok"]
    assert "turned on notifications" in hud.lines[-1]
    stored = json.loads(c.path.read_text())["devices"][0]["push"]
    assert stored == {"endpoint": APPLE, "p256dh": sub["keys"]["p256dh"], "auth": sub["keys"]["auth"]}
    assert phone.api("/api/push_test")[1]["ok"]
    url, body, headers = sent[-1]
    assert url == APPLE and headers["Content-Encoding"] == "aes128gcm" and headers["Authorization"].startswith("vapid t=")
    assert json.loads(decrypt(body, private, sub))["title"] == "JARVIS"
    companion.notify_phones("Chem lab due tomorrow", "Chemistry, 11:59 PM", "reminder")
    for _ in range(50):
        if len(sent) == 2:
            break
        time.sleep(0.05)
    assert json.loads(decrypt(sent[-1][1], private, sub)) == {"title": "Chem lab due tomorrow",
                                                              "body": "Chemistry, 11:59 PM", "tag": "reminder"}
    hud.prefs["phone_notifications"] = False                        # the laptop's setting wins
    companion.notify_phones("x", "y")
    time.sleep(0.2)
    assert len(sent) == 2
    assert phone.api("/api/push_off")[1]["ok"]
    assert "push" not in json.loads(c.path.read_text())["devices"][0]


def test_a_phone_that_turned_notifications_off_is_forgotten(server, monkeypatch):
    c, phone, _ = server
    _, sub = phone_keys()
    phone.api("/api/push_on", {"sub": sub})
    monkeypatch.setattr(phone_push, "_post", lambda *a, **k: 410)
    assert not phone.api("/api/push_test")[1]["ok"]
    assert "push" not in json.loads(c.path.read_text())["devices"][0]


def test_questions_and_answers_reach_a_phone_that_isnt_looking(tmp_path, monkeypatch):
    c = Companion(tmp_path, network=lambda: HOME, hud=Hud())
    pushed = []
    monkeypatch.setattr(c, "notify", lambda title, body, tag="": pushed.append((title, body, tag)))
    c.loop = asyncio.new_event_loop()
    try:
        c.last_seen = time.time()                                  # looking at the page: no notification
        task = c.loop.create_task(c.ask("send the essay to Dana"))
        c.loop.run_until_complete(asyncio.sleep(0.01))
        c._answers[c.question["id"]].set_result(False)
        c.loop.run_until_complete(task)
        assert pushed == []
        c.last_seen = 0
        task = c.loop.create_task(c.ask("send the essay to Dana"))
        c.loop.run_until_complete(asyncio.sleep(0.01))
        assert pushed == [("JARVIS needs your OK", "Allow send the essay to Dana?", "ask")]
        c._answers[c.question["id"]].set_result(True)
        assert c.loop.run_until_complete(task) is True
    finally:
        c.loop.close()


def test_the_service_worker_only_shows_notifications(server):
    status = urllib.request.urlopen(f"http://127.0.0.1:{companion.port()}/sw.js")
    js = status.read().decode()
    assert status.headers["Content-Type"].startswith("text/javascript")
    assert "showNotification" in js and "fetch(" not in js and "caches" not in js


# --- the morning brief ------------------------------------------------------------------------------
class Planner:
    def __init__(self, today=(), late=(), tomorrow=(), week=()):
        self.d = {"today": list(late) + list(today), "tomorrow": list(tomorrow), "week": list(week)}
        self.late = list(late)

    def overdue(self, days_back=30):
        return self.late

    def named_range(self, name):
        return self.d[name]


def row(title, course=""):
    return {"title": title, "course_title": course}


def test_the_brief_says_whats_due_and_the_weather():
    lab, essay, quiz = row("Lab report", "Chemistry"), row("Essay draft", "English"), row("Quiz 4", "Math")
    p = Planner(today=[lab], late=[essay], tomorrow=[quiz], week=[lab, quiz, row("A"), row("B")])
    short, text = morning_brief(p, {"ok": True, "place": "Springfield", "units": "F", "temp": 41, "high": 48, "low": 33})
    assert text == ("Good morning, sir. Due today: Lab report (Chemistry). Still overdue: Essay draft (English). "
                    "Tomorrow: Quiz 4 (Math). 4 things are due in the next 7 days. "
                    "Weather in Springfield: 41°F now, high 48, low 33.")
    assert short == "1 due today, 1 overdue, 41°F."
    short, text = morning_brief(Planner(), None, address="")
    assert text == "Good morning. Nothing is due today." and short == "Nothing due today."
    many = Planner(today=[row(f"Item {i}") for i in range(7)])
    assert "and 3 more" in morning_brief(many)[1]


def test_the_brief_comes_once_a_morning_at_the_chosen_time(tmp_path):
    hud = Hud()
    c = Companion(tmp_path, network=lambda: HOME, hud=hud)
    c.planner = Planner(today=[row("Lab report", "Chemistry")])
    pushed = []
    c.notify = lambda title, body, tag="": pushed.append((title, body, tag))
    at = dt.datetime(2026, 12, 14, 7, 5)
    assert not c.brief_due(at)                                     # off until you turn it on
    hud.prefs.update(morning_brief=True, morning_brief_time="07:00")
    assert not c.brief_due(at.replace(hour=6, minute=59))
    assert not c.brief_due(at.replace(hour=10, minute=30))         # hours late (laptop was asleep): skip it
    assert c.brief_due(at)
    c.send_brief(at)
    assert c.messages[-1]["text"].startswith("☀️ Good morning, sir. Due today: Lab report (Chemistry).")
    assert pushed == [("☀️ Good morning", "1 due today. Tap to read or hear it.", "brief")]
    assert not c.brief_due(at.replace(minute=30))                  # once a day
    assert c.brief_due(at + dt.timedelta(days=1))


def test_the_phone_sets_the_brief_and_asks_for_one_now(server):
    c, phone, hud = server
    _, d = phone.api("/api/brief_get")
    assert d["ok"] and d["on"] is False and d["time"] == "07:00" and d["times"] == list(TIMES) and d["push"] is False
    assert not phone.api("/api/brief_set", {"on": True, "time": "03:00"})[1]["ok"]     # not on the list
    assert phone.api("/api/brief_set", {"on": True, "time": "06:30"})[1]["ok"]
    assert hud.prefs["morning_brief"] is True and hud.prefs["morning_brief_time"] == "06:30"
    assert phone.api("/api/brief_now")[1]["ok"]
    assert c.messages[-1]["text"].startswith("☀️ Good morning")


def test_brief_settings_are_real_settings():
    from jarvis.prefs import DEFAULTS, SPEC
    assert DEFAULTS["morning_brief"] is False and DEFAULTS["phone_notifications"] is True
    assert SPEC["morning_brief_time"].check("06:30") == "06:30"
    with pytest.raises(ValueError):
        SPEC["morning_brief_time"].check("3am")


# --- the page --------------------------------------------------------------------------------------
def test_the_page_has_the_mic_the_secure_switch_and_notifications():
    from jarvis.companion import WEB
    html = (WEB / "companion.html").read_text(encoding="utf-8")
    js = (WEB / "companion.js").read_text(encoding="utf-8")
    for needle in ('id="mic"', 'id="secureCard"', 'id="secureGo"', 'id="notifyCard"', 'id="notifyBtn"',
                   'id="briefOn"', 'id="briefTime"', 'id="briefNow"'):
        assert needle in html, needle
    assert "isSecureContext" in js and "MediaRecorder" in js and "pushManager.subscribe" in js
    assert "Notification.requestPermission()" in js and "decodeAudioData" in js
    assert '"/api/voice"' in js and '"/api/speak"' in js and "createImageBitmap" in js
    # the switch carries this phone's own key after the "#", never in the part the browser sends
    assert 'secureUrl + "#d=" + encodeURIComponent(me.d) + "&k=" + encodeURIComponent(me.k)' in js


def test_refused_bodies_are_read_first_so_the_answer_arrives(server):
    c, phone, _ = server
    status, body, _ = phone.raw("/api/send", b"x" * (companion.MAX_BODY + 1))
    assert status == 400 and json.loads(body)["error"] == "Bad request."


# --- hands-free, the Today card, and HEIC photos (1.7) --------------------------------------------------
def test_wake_words_only_at_the_start():
    assert phone_voice.wake("Hey Jarvis, what's due this week?") == (True, "What's due this week?")
    assert phone_voice.wake("OK Jervis play music") == (True, "Play music")
    assert phone_voice.wake("Jarvis.") == (True, "")
    assert phone_voice.wake("I told Jarvis yesterday") == (False, "")      # not addressed to JARVIS
    assert phone_voice.wake("jarvisfoo") == (False, "")
    assert phone_voice.wake("") == (False, "")


def test_hands_free_drops_everything_not_for_jarvis(server, monkeypatch):
    c, phone, _ = server
    c.whisper = lambda: "model"
    said = {"t": "so anyway the bus was late"}
    monkeypatch.setattr(phone_voice, "transcribe", lambda data, model: said["t"])
    _, body, _ = phone.raw("/api/hear", b"\x00" * 4000, "application/octet-stream")
    assert json.loads(body) == {"ok": True, "wake": False, "text": ""}          # the phone isn't told what it was
    said["t"] = "Hey Jarvis, what's due tomorrow?"
    _, body, _ = phone.raw("/api/hear", b"\x00" * 4000, "application/octet-stream")
    assert json.loads(body) == {"ok": True, "wake": True, "text": "What's due tomorrow?"}
    said["t"] = ""
    _, body, _ = phone.raw("/api/hear", b"\x00" * 4000, "application/octet-stream")
    assert json.loads(body) == {"ok": True, "wake": False}                       # silence
    assert c.messages == []                                       # nothing reached JARVIS from here
    c.whisper = None
    _, body, _ = phone.raw("/api/hear", b"\x00" * 4000, "application/octet-stream")
    assert "speech model" in json.loads(body)["error"]


class Calendar(Planner):
    def __init__(self, **kw):
        self.events = kw.pop("events", [])
        super().__init__(**kw)

    def window(self, a, b):
        return self.events


def test_today_card_shows_due_late_next_and_weather(tmp_path, monkeypatch):
    c = Companion(tmp_path, network=lambda: HOME, hud=Hud())
    assert c.today()["calendar"] is False and c.today()["weather"] is None
    tomorrow = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    c.planner = Calendar(
        today=[dict(row("Lab report", "Chemistry"), due_local="2026-12-14 23:59"),
               dict(row("Quiz", "Math"), all_day=1),
               dict(row("Assembly"), kind="event")] + [row(f"Item {i}") for i in range(4)],
        late=[row("Essay draft", "English")],
        events=[dict(row("Biology test", "Biology"), kind="event", due_local=tomorrow + " 9:30 AM")])
    c.hud.prefs["hud_city"] = "Springfield"
    monkeypatch.setattr(c, "weather_now", lambda: {"ok": True, "temp": 41, "high": 48, "low": 33, "units": "F",
                                                   "text": "Cloudy", "icon": "cloud", "place": "Springfield", "rain": 10})
    d = c.today()
    assert d["due"][0] == {"title": "Lab report", "course": "Chemistry", "when": "11:59 PM"}
    assert d["due"][1]["when"] == "All day" and len(d["due"]) == 4 and d["more"] == 2      # events aren't "due"
    assert d["late"] == 1
    assert d["next"] == {"title": "Biology test", "course": "Biology", "when": "9:30 AM", "day": "Tomorrow"}
    assert d["weather"]["temp"] == 41 and d["weather"]["text"] == "Cloudy"


def test_today_card_over_the_server(server):
    c, phone, _ = server
    c.planner = Calendar(today=[row("Lab report", "Chemistry")])
    _, d = phone.api("/api/today")
    assert d["ok"] and d["due"][0]["title"] == "Lab report" and d["calendar"] is True


def test_the_page_has_hands_free_and_the_today_card():
    from jarvis.companion import WEB
    html = (WEB / "companion.html").read_text(encoding="utf-8")
    js = (WEB / "companion.js").read_text(encoding="utf-8")
    assert 'id="today"' in html and 'id="tDue"' in html and 'id="tWx"' in html
    assert "👂 Hands-free" in js and '"/api/hear"' in js and '"/api/today"' in js
    assert "if (document.hidden) handsOff()" in js and "HANDS_IDLE = 5 * 60000" in js


def test_heic_photos_open_on_the_laptop(tmp_path):
    pillow_heif = pytest.importorskip("pillow_heif")
    from PIL import Image
    from jarvis import attachments
    pillow_heif.register_heif_opener()
    p = tmp_path / "IMG_0001.HEIC"
    Image.new("RGB", (64, 48), (200, 30, 30)).save(p, format="HEIF")
    out = attachments.look(attachments.add(p, "phone"))
    assert out[0]["type"] == "image" and out[0]["mimeType"] == "image/jpeg"


# --- real phone recordings (no stand-in decoder: this is what failed on PyAV 19) -------------------------
def _clip(fmt: str, codec: str, seconds: float = 1.5, options=None) -> bytes:
    av = pytest.importorskip("av")
    np = pytest.importorskip("numpy")
    import io
    buf = io.BytesIO()
    out = av.open(buf, "w", format=fmt, options=options or {})
    stream = out.add_stream(codec, rate=48000)
    stream.layout = "mono"
    t = np.arange(int(48000 * seconds)) / 48000
    pcm = (0.3 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    for i in range(0, len(pcm), 960):
        frame = av.AudioFrame.from_ndarray(pcm[i:i + 960].reshape(1, -1), format="flt", layout="mono")
        frame.sample_rate = 48000
        for packet in stream.encode(frame):
            out.mux(packet)
    for packet in stream.encode(None):
        out.mux(packet)
    out.close()
    return buf.getvalue()


@pytest.mark.parametrize("fmt,codec,options", [
    ("mp4", "aac", None),                                                            # iPhone
    ("mp4", "aac", {"movflags": "frag_keyframe+empty_moov+default_base_moof"}),     # iPhone, streamed
    ("webm", "libopus", None),                                                       # Android / Chrome
])
def test_real_phone_recordings_decode(fmt, codec, options):
    try:
        data = _clip(fmt, codec, options=options)
    except Exception as exc:                       # this PyAV build has no such encoder
        pytest.skip(f"can't make a {fmt}/{codec} clip here: {exc}")
    audio = phone_voice.decode(data)
    assert audio.dtype.name == "float32"
    assert 16000 * 1.3 < audio.size < 16000 * 1.7      # about 1.5 s at 16 kHz
    assert 0.1 < float(abs(audio).max()) <= 1.0


def test_a_real_clip_reaches_the_speech_model():
    data = _clip("mp4", "aac", seconds=1.0)
    seen = {}

    class Model:
        def transcribe(self, audio, **kw):
            seen["n"] = audio.size
            return iter([type("S", (), {"text": " hello "})()]), None
    assert phone_voice.transcribe(data, Model()) == "hello"
    assert seen["n"] > 15000


def test_garbage_is_an_error_not_a_crash():
    with pytest.raises(Exception):
        phone_voice.decode(b"not audio at all")
