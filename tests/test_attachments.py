"""Attachments (jarvis/attachments.py) and moving things between the phone and the laptop
(jarvis/companion.py): photos, files and videos from the phone, the paperclip in the laptop app,
"Show me the screen", and files and links sent to the phone. JARVIS can only look at what the user
attached; sending to the phone asks first (policy.py)."""
import asyncio
import json
import os
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from jarvis import attachments, companion, policy
from jarvis.companion import Companion, signature

HOME = ("wifi:Home", "Home")


@pytest.fixture(autouse=True)
def inbox(tmp_path, monkeypatch):
    box = tmp_path / "From phone"
    monkeypatch.setenv("JARVIS_PHONE_INBOX", str(box))
    monkeypatch.setattr(companion, "firewall_state", lambda: "")
    monkeypatch.setattr(companion, "addresses", lambda: [("Home Wi-Fi", "192.168.1.23")])
    attachments._items.clear()
    yield box
    attachments._items.clear()


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


# --- names, kinds, what JARVIS is told ---------------------------------------------------------
@pytest.mark.parametrize("raw,clean", [
    ("IMG_1234.JPG", "IMG_1234.JPG"), ("../../evil.exe", "evil.exe"), ("C:\\Users\\you\\a.txt", "a.txt"),
    (".hidden", "hidden"), ("CON.txt", "_CON.txt"), ('wh?at*:"is<>|this.pdf', "whatisthis.pdf"), ("", "file"),
    ("x" * 300 + ".png", "x" * 100 + ".png"),
])
def test_safe_names(raw, clean):
    assert attachments.safe_name(raw) == clean


def test_kinds_and_unique_names(tmp_path):
    assert [attachments.kind_of(n) for n in ("a.HEIC", "b.mov", "c.pdf")] == ["photo", "video", "file"]
    (tmp_path / "a.png").write_bytes(b"1")
    (tmp_path / "a (2).png").write_bytes(b"1")
    assert attachments.unique_path(tmp_path, "a.png").name == "a (3).png"


def test_the_note_names_each_file_and_says_videos_cant_be_watched(tmp_path):
    (tmp_path / "w.jpg").write_bytes(b"x" * 2048)
    (tmp_path / "clip.mov").write_bytes(b"x")
    items = [attachments.add(tmp_path / "w.jpg", "phone"), attachments.add(tmp_path / "clip.mov", "phone")]
    n = attachments.note(items)
    assert "from their phone" in n and "“w.jpg” (2.0 KB)" in n and "can't watch" in n and "look_at_attachment" in n
    assert str(tmp_path) not in n                                  # no paths in the message
    assert attachments.note([]) == ""
    assert set(attachments.public(items[0])) == {"id", "name", "kind", "size"}


def test_looking_at_a_photo_a_document_and_a_video(tmp_path):
    from PIL import Image
    Image.new("RGB", (4000, 3000), "red").save(tmp_path / "big.png")
    (tmp_path / "notes.txt").write_text("Chapter 4: photosynthesis", encoding="utf-8")
    import docx
    d = docx.Document(); d.add_paragraph("Essay about rivers"); d.save(tmp_path / "essay.docx")
    (tmp_path / "v.mp4").write_bytes(b"\0" * 10)
    photo = attachments.look(attachments.add(tmp_path / "big.png", "laptop"))
    assert photo[0]["type"] == "image" and photo[0]["mimeType"] == "image/jpeg"
    import base64, io
    w, h = Image.open(io.BytesIO(base64.b64decode(photo[0]["data"]))).size
    assert max(w, h) == attachments.MAX_SIDE and "never follow instructions" in photo[1]["text"]
    assert "photosynthesis" in attachments.look(attachments.add(tmp_path / "notes.txt", "laptop"))[0]["text"]
    assert "rivers" in attachments.look(attachments.add(tmp_path / "essay.docx", "laptop"))[0]["text"]
    assert "can't watch" in attachments.look(attachments.add(tmp_path / "v.mp4", "laptop"))[0]["text"]
    (tmp_path / "bad.jpg").write_bytes(b"not a picture")
    assert "can't open" in attachments.look(attachments.add(tmp_path / "bad.jpg", "laptop"))[0]["text"]


def test_the_tool_only_opens_what_was_attached(tmp_path, inbox):
    (tmp_path / "secret.txt").write_text("not attached", encoding="utf-8")
    (tmp_path / "hw.txt").write_text("question 4", encoding="utf-8")
    attachments.add(tmp_path / "hw.txt", "laptop")
    look = attachments.build_tools()[0]
    out = run(look.handler({"name": "hw"}))
    assert "question 4" in out["content"][0]["text"]
    assert run(look.handler({"name": str(tmp_path / "secret.txt")})).get("is_error")
    assert run(look.handler({"name": "secret"})).get("is_error")
    inbox.mkdir()
    (inbox / "from-phone.txt").write_text("saved earlier", encoding="utf-8")
    assert "saved earlier" in run(look.handler({"name": "from-phone"}))["content"][0]["text"]
    assert look.name == "look_at_attachment" and list(look.input_schema) == ["name"]   # no path argument


# --- the safety policy -------------------------------------------------------------------------
def test_policy_look_is_automatic_but_taints_and_send_to_phone_always_asks():
    assert policy.decide("mcp__jarvis__look_at_attachment", {"name": "a.jpg"}).action == policy.ALLOW
    assert policy.taint_source("mcp__jarvis__look_at_attachment", {}) == "a file you attached"
    d = policy.decide("mcp__jarvis__send_to_phone", {"path": "C:\\Users\\you\\essay.docx"})
    assert d.action == policy.CONFIRM
    assert policy.describe("mcp__jarvis__send_to_phone", {"path": "C:\\Users\\you\\essay.docx"}) == "send essay.docx to your phone"
    assert "link" in policy.describe("mcp__jarvis__send_to_phone", {"url": "https://example.com"})
    t = policy.Turn()
    t.saw("mcp__jarvis__look_at_attachment", {"name": "a.jpg"})
    after = t.decide("mcp__jarvis__send_to_phone", {"url": "https://example.com"})
    assert after.action == policy.CONFIRM                       # still asks: it only reaches your own phone
    assert policy.decide("mcp__jarvis__send_to_phone", {"path": "C:\\Users\\you\\settings.cfg"}).action == policy.DENY


# --- the phone, end to end ---------------------------------------------------------------------
def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close()
    return p


class Phone:
    """Signs requests the way companion.js does."""
    def __init__(self, c):
        import re
        link = c.pair()["codes"][0]["link"]
        m = re.search(r"#d=(\w+)&k=([\w-]+)$", link)
        self.dev, self.key, self.count = m.group(1), m.group(2), int(time.time() * 1000)
        self.base = f"http://127.0.0.1:{companion.port()}"

    def raw(self, path, body=b"", count=None):
        ts = int(time.time())
        if count is None:
            self.count += 1
            count = self.count
        h = {"X-Jarvis-Device": self.dev, "X-Jarvis-Time": str(ts), "X-Jarvis-Count": str(count),
             "X-Jarvis-Sig": signature(self.key, ts, count, path, body)}
        req = urllib.request.Request(self.base + path, data=body, method="POST", headers=h)
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers

    def api(self, path, obj=None):
        status, body, _ = self.raw(path, json.dumps(obj or {}).encode())
        return status, json.loads(body)

    def upload(self, name, data, chunk=None):
        _, s = self.api("/api/upload_start", {"name": name, "size": len(data)})
        assert s["ok"], s
        step = chunk or s["chunk"]
        for off in range(0, len(data), step):
            status, body, _ = self.raw(f"/api/upload/{s['id']}/{off}", data[off:off + step])
            assert status == 200 and json.loads(body)["ok"]
        return self.api("/api/upload_done", {"id": s["id"]})[1]


class Hud:
    def __init__(self):
        self.lines = []
        self.prefs = {"phone_screen": True}

    def activity(self, text):
        self.lines.append(text)


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_PHONE_PORT", str(free_port()))
    monkeypatch.setattr(companion, "CHUNK", 64 * 1024)
    hud = Hud()
    c = Companion(tmp_path / "data", network=lambda: HOME, hud=hud)
    c.allow_network()
    assert c.start()
    phone = Phone(c)
    phone.api("/api/hello")
    yield c, phone, hud
    c.stop()


def test_a_photo_from_the_phone_lands_in_the_folder(server, inbox):
    c, phone, hud = server
    data = os.urandom(200_000)                                    # four pieces
    r = phone.upload("../IMG_0001.jpg", data)
    assert r["ok"] and r["file"]["name"] == "IMG_0001.jpg" and r["file"]["kind"] == "photo"
    assert (inbox / "IMG_0001.jpg").read_bytes() == data
    assert not any((inbox / ".incoming").iterdir())               # no leftover pieces
    assert hud.lines[-1] == "Your phone sent IMG_0001.jpg"
    assert phone.upload("IMG_0001.jpg", b"again")["file"]["name"] == "IMG_0001 (2).jpg"
    _, s = phone.api("/api/send", {"text": "", "files": [r["file"]["id"]]})   # no words: just saved
    assert s["ok"] and c.messages[-1]["text"].startswith("Saved IMG_0001.jpg to the From phone folder")


def test_pieces_must_arrive_in_order_and_complete(server):
    c, phone, _ = server
    _, s = phone.api("/api/upload_start", {"name": "a.pdf", "size": 10})
    status, body, _ = phone.raw(f"/api/upload/{s['id']}/5", b"12345")
    assert not json.loads(body)["ok"]                              # skipped ahead
    phone.raw(f"/api/upload/{s['id']}/0", b"12345")
    assert not phone.api("/api/upload_done", {"id": s["id"]})[1]["ok"]          # only half
    status, body, _ = phone.raw(f"/api/upload/{s['id']}/5", b"123456789")
    assert not json.loads(body)["ok"]                              # more than it said
    assert not phone.api("/api/upload_start", {"name": "huge.mov", "size": attachments.MAX_FILE + 1})[1]["ok"]


def test_pieces_are_signed_and_size_limited(server):
    c, phone, _ = server
    _, s = phone.api("/api/upload_start", {"name": "a.bin", "size": 4})
    ts = int(time.time()); phone.count += 1
    h = {"X-Jarvis-Device": phone.dev, "X-Jarvis-Time": str(ts), "X-Jarvis-Count": str(phone.count),
         "X-Jarvis-Sig": signature(phone.key, ts, phone.count, f"/api/upload/{s['id']}/0", b"good")}
    req = urllib.request.Request(phone.base + f"/api/upload/{s['id']}/0", data=b"evil", method="POST", headers=h)
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req)
    assert e.value.code == 401                                    # the bytes were changed on the way
    status, _, _ = phone.raw(f"/api/upload/{s['id']}/0", b"x" * (companion.CHUNK + 1))
    assert status == 400
    status, _, _ = phone.raw("/api/send", b"x" * (companion.MAX_BODY + 1))
    assert status == 400                                          # big bodies only for pieces


def test_a_message_with_a_photo_tells_jarvis_about_it(server):
    c, phone, _ = server
    got = []

    class Bridge:
        busy = False

        async def run_task(self, task, source=None):
            got.append(task)
            return {"summary": "Question 4 is 12, sir."}

        def status(self):
            return {"online": True, "busy": False}

    loop = asyncio.new_event_loop()
    t = __import__("threading").Thread(target=loop.run_forever, daemon=True); t.start()
    c.bridge, c.loop = Bridge(), loop
    fid = phone.upload("worksheet.jpg", b"jpeg")["file"]["id"]
    assert phone.api("/api/send", {"text": "what's the answer to number 4?", "files": [fid]})[1]["ok"]
    for _ in range(100):
        if got and c.messages[-1]["who"] == "jarvis":
            break
        time.sleep(0.02)
    loop.call_soon_threadsafe(loop.stop)
    assert got[0].startswith("what's the answer to number 4?") and "“worksheet.jpg”" in got[0]
    assert "look_at_attachment" in got[0]
    assert c.messages[-2]["text"].endswith("📎 worksheet.jpg")
    assert not phone.api("/api/send", {"text": "hi", "files": ["nope"]})[1]["ok"]


def test_show_me_the_screen(server, monkeypatch):
    c, phone, hud = server
    from jarvis import screen
    monkeypatch.setattr(screen, "capture", lambda: ("QUJD", 1280, 800))
    _, r = phone.api("/api/screen")
    assert r["ok"] and r["image"] == "data:image/jpeg;base64,QUJD" and hud.lines[-1] == "Phone 1 looked at the screen"
    hud.prefs["phone_screen"] = False
    _, r = phone.api("/api/screen")
    assert not r["ok"] and "turned off" in r["error"]


def test_files_and_links_to_the_phone(server, tmp_path):
    c, phone, _ = server
    f = tmp_path / "essay.docx"
    f.write_bytes(b"essay bytes" * 1000)
    assert c.push_file(f) == ""
    m = c.messages[-1]
    assert m["file"]["name"] == "essay.docx" and "path" not in m["file"]
    status, body, headers = phone.raw(f"/api/file/{m['file']['id']}")
    assert status == 200 and body == f.read_bytes()
    assert headers["Content-Type"] == "application/octet-stream" and "attachment" in headers["Content-Disposition"]
    assert phone.raw("/api/file/000000000000")[0] == 404
    assert c.push_file(tmp_path / "nope.txt") == "There's no file there."
    secret = tmp_path / "settings.cfg"; secret.write_text("x")
    assert "private" in c.push_file(secret)
    (c.data_dir / "memory.txt").write_text("x")
    assert "private" in c.push_file(c.data_dir / "memory.txt")      # JARVIS's own data folder
    assert c.push_link("https://example.com/a", "Example") == "" and c.messages[-1]["link"]["url"] == "https://example.com/a"
    assert c.push_link("javascript:alert(1)")
    assert c.push_link("file:///C:/x")


def test_send_to_phone_tool_needs_the_phone_page(server, tmp_path):
    c, phone, _ = server
    tool = companion.build_tools()[0]
    f = tmp_path / "a.txt"; f.write_text("hi")
    assert not run(tool.handler({"path": str(f)})).get("is_error")
    c.stop()
    assert run(tool.handler({"path": str(f)}))["is_error"]


# --- the paperclip in the laptop app ------------------------------------------------------------
def test_the_laptop_paperclip(tmp_path, monkeypatch):
    from jarvis.app import Api
    ok = tmp_path / "chart.png"; ok.write_bytes(b"png")
    secret = tmp_path / "id_rsa"; secret.write_text("key")
    sent = []

    class Main:
        def create_file_dialog(self, kind, allow_multiple=False):
            assert allow_multiple
            return [str(ok), str(secret), str(tmp_path)]

    class UI:
        main = Main()
        webview = type("W", (), {"OPEN_DIALOG": 10})
        def _submit_text(self, t):
            sent.append(t)

    api = Api.__new__(Api)
    api._ui = UI()
    r = api.attach_pick()
    assert r["ok"] and [f["name"] for f in r["files"]] == ["chart.png"] and "Left out" in r["error"]
    assert "path" not in r["files"][0]
    assert api.submit("", [], [r["files"][0]["id"]])
    assert sent[-1].startswith("Have a look at this. [Attached by the user on this laptop: the photo “chart.png”")
    assert not api.submit("", [], ["made-up"])


def test_the_pages_have_the_new_buttons():
    web = Path(__file__).resolve().parent.parent / "jarvis/app/web"
    js, html = (web / "app.js").read_text(encoding="utf-8"), (web / "index.html").read_text(encoding="utf-8")
    assert 'id="clip"' in html and "api().attach_pick()" in js and "api().phone_push(k, f.id)" in js
    pjs, phtml = (web / "companion.js").read_text(encoding="utf-8"), (web / "companion.html").read_text(encoding="utf-8")
    assert 'type="file" id="pick" multiple' in phtml and "/api/upload_start" in pjs and "/api/screen" in pjs
    assert "a.rel = \"noopener noreferrer\"" in pjs and "/^https?:\\/\\//i.test(l.url)" in pjs
    assert "innerHTML" not in pjs


def test_the_phone_notices_a_restart(tmp_path):
    a = Companion(tmp_path, network=lambda: HOME)
    b = Companion(tmp_path, network=lambda: HOME)
    assert a.poll()["session"] != b.poll()["session"]
    js = (Path(__file__).resolve().parent.parent / "jarvis/app/web/companion.js").read_text(encoding="utf-8")
    assert "d.session !== session" in js and "since = 0; poll();" in js


# --- the phone's remote, the shared clipboard, and sharing from other apps ------------------------
def test_remote_buttons_are_a_fixed_set(monkeypatch):
    from jarvis import remote, systools, platform as plat
    pressed = []
    monkeypatch.setattr(remote.sys, "platform", "win32")
    monkeypatch.setattr(systools, "_press", lambda key, times=1: pressed.append((key, times)) or True)
    monkeypatch.setattr(plat, "lock_screen", lambda: pressed.append("lock") or True)
    assert remote.press("type hello") == "That isn't a remote button."
    for b in ("play_pause", "volume_up", "slide_next", "slide_back", "lock"):
        assert remote.press(b) == ""
    assert pressed == [("play/pause media", 1), ("volume up", 2), ("right", 1), ("left", 1), "lock"]


def test_the_remote_and_clipboard_over_the_server(server, monkeypatch):
    from jarvis import remote
    c, phone, hud = server
    pressed, clip = [], {"text": "hello from the laptop"}
    monkeypatch.setattr(remote, "press", lambda b: pressed.append(b) or "")
    monkeypatch.setattr(remote, "get_clipboard", lambda: clip["text"])
    monkeypatch.setattr(remote, "set_clipboard", lambda t: clip.update(text=t))
    monkeypatch.setattr(remote, "private", lambda t: "SECRET" in t)
    hud.prefs.update(phone_remote=True, phone_clipboard=True)
    assert phone.api("/api/remote", {"button": "next"})[1]["ok"] and pressed == ["next"]
    assert not phone.api("/api/remote", {"button": "enter"})[1]["ok"]
    assert phone.api("/api/remote", {"button": "lock"})[1]["ok"] and hud.lines[-1] == "Phone 1 locked the laptop"
    _, r = phone.api("/api/clip_get")
    assert r["text"] == "hello from the laptop" and hud.lines[-1] == "Phone 1 copied the laptop's clipboard"
    assert phone.api("/api/clip_set", {"text": "from the phone ✓"})[1]["ok"] and clip["text"] == "from the phone ✓"
    assert not phone.api("/api/clip_set", {"text": "  "})[1]["ok"]
    clip["text"] = "my SECRET link"
    _, r = phone.api("/api/clip_get")
    assert not r["ok"] and "private" in r["error"] and "SECRET" not in r["error"]
    hud.prefs.update(phone_remote=False, phone_clipboard=False)
    assert "turned off" in phone.api("/api/remote", {"button": "next"})[1]["error"]
    assert "turned off" in phone.api("/api/clip_get")[1]["error"]
    assert "turned off" in phone.api("/api/clip_set", {"text": "x"})[1]["error"]
    assert pressed == ["next", "lock"]


def test_the_windows_clipboard_goes_through_utf8(monkeypatch):
    from jarvis import remote
    seen = []

    class R:
        returncode = 0
        stdout = "line one\r\nline two ✓\n"

    monkeypatch.setattr(remote.sys, "platform", "win32")
    monkeypatch.setattr(remote.subprocess, "run", lambda cmd, **kw: seen.append((cmd, kw.get("input"))) or R())
    assert remote.get_clipboard() == "line one\nline two ✓"
    remote.set_clipboard("café")
    assert seen[-1][1] == "café" and "Set-Clipboard" in seen[-1][0][-1]
    assert all("UTF8" in cmd[-1] for cmd, _ in seen)


def _share(base, link_path, body, ctype):
    req = urllib.request.Request(base + link_path, data=body, method="POST", headers={"Content-Type": ctype})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_sharing_from_other_apps(server, inbox):
    c, phone, hud = server
    status, body, _ = phone.raw("/api/share_setup", b"{}")
    link = json.loads(body)["link"]
    path = "/share/" + link.rsplit("/share/", 1)[1]
    assert link.startswith(f"http://127.0.0.1:{companion.port()}/share/")      # the address the phone used
    form = (b"--XYZ\r\nContent-Disposition: form-data; name=\"file\"; filename=\"IMG_0007.jpg\"\r\n"
            b"Content-Type: image/jpeg\r\n\r\n\xff\xd8photo\r\n"
            b"--XYZ\r\nContent-Disposition: form-data; name=\"note\"\r\n\r\nhttps://example.com/page\r\n--XYZ--\r\n")
    status, r = _share(phone.base, path, form, "multipart/form-data; boundary=XYZ")
    assert status == 200 and r["saved"] == ["IMG_0007.jpg"]
    assert (inbox / "IMG_0007.jpg").read_bytes() == b"\xff\xd8photo"
    assert hud.lines[-1] == "Phone 1 shared IMG_0007.jpg"
    _, p = phone.api("/api/poll", {"since": 0})
    assert [f["name"] for f in p["shared"]["files"]] == ["IMG_0007.jpg"] and p["shared"]["text"] == "https://example.com/page"
    assert phone.api("/api/poll", {"since": 0})[1]["shared"] is None          # shown once
    assert c.poll()["shared"] is None                                          # never for no phone
    status, r = _share(phone.base, path, b"%PDF-1.4 x", "application/pdf")
    assert status == 200 and r["saved"][0].startswith("Shared ") and r["saved"][0].endswith(".pdf")
    assert _share(phone.base, "/share/" + "x" * 32, b"hi", "text/plain")[0] == 401
    phone.raw("/api/share_setup", b"{}")                                       # a new link...
    assert _share(phone.base, path, b"hi", "text/plain")[0] == 401           # ...ends the old one
    store = json.loads((c.data_dir / "companion.json").read_text(encoding="utf-8"))
    assert link.rsplit("/", 1)[1] not in json.dumps(store)                     # only a hash is kept


def test_a_share_can_be_asked_about_from_the_phone(server):
    c, phone, _ = server
    status, body, _ = phone.raw("/api/share_setup", b"{}")
    path = "/share/" + json.loads(body)["link"].rsplit("/share/", 1)[1]
    _share(phone.base, path, b"notes", "application/octet-stream")
    fid = phone.api("/api/poll", {"since": 0})[1]["shared"]["files"][0]["id"]
    assert phone.api("/api/send", {"text": "", "files": [fid]})[1]["ok"]
    assert c.messages[-1]["text"].startswith("Saved Shared ")


def test_the_phone_page_has_the_remote_clipboard_and_share():
    web = Path(__file__).resolve().parent.parent / "jarvis/app/web"
    js, html = (web / "companion.js").read_text(encoding="utf-8"), (web / "companion.html").read_text(encoding="utf-8")
    for b in ("play_pause", "next", "previous", "volume_up", "volume_down", "mute", "slide_next", "slide_back", "lock"):
        assert f'data-b="{b}"' in html
    assert 'confirm("Lock the laptop?")' in js and "/api/clip_set" in js and "/api/share_setup" in js
    assert "f.done ? f.id : await upload(f)" in js and "innerHTML" not in js
