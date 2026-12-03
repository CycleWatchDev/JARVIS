import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from jarvis import connect
from jarvis.setup_wizard import add_to_claude_desktop, write_env

KEY, SECRET = "a1b2c3d4e5f6a7b8c9d0e1f2", "9f8e7d6c5b4a39281706f5e4"


def test_normalize_domain():
    assert connect.normalize_domain("myschool") == "myschool.schoology.com"
    assert connect.normalize_domain("https://Myschool.Schoology.com/home") == "myschool.schoology.com"
    assert connect.normalize_domain("") == "app.schoology.com"


def test_labeled_and_pairs():
    text = "Current Consumer Key: %s\nConsumer Secret: %s\nAdministrator" % (KEY, SECRET)
    assert connect.labeled_keys(text, {}) == (KEY, SECRET)
    calls = []
    verify = lambda k, s: calls.append((k, s)) or ({"id": 1} if (k, s) == (KEY, SECRET) else None)
    # unlabeled, order unknown: still found by trying both orders
    hit = connect.find_pair("", {"a": SECRET, "b": KEY}, verify, set())
    assert hit[:2] == (KEY, SECRET)


def test_find_ical():
    t = 'Use this iCal link: <input value="webcal://x.schoology.com/calendar/feed/ical/1700/abc/ical.ics">'
    assert connect.find_ical(t) == "webcal://x.schoology.com/calendar/feed/ical/1700/abc/ical.ics"


def test_write_env(tmp_path):
    p = tmp_path / ".env"
    p.write_text("SCHOOLOGY_KEY=\n# NTFY_TOPIC=x\nOTHER=1\n")
    write_env(p, {"SCHOOLOGY_KEY": "k", "NTFY_TOPIC": "t", "NEW": "n"})
    assert p.read_text().splitlines() == ["SCHOOLOGY_KEY=k", "NTFY_TOPIC=t", "OTHER=1", "NEW=n"]


def test_claude_desktop_config_merge(tmp_path):
    c = tmp_path / "claude_desktop_config.json"
    c.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}, "theme": "dark"}))
    add_to_claude_desktop(c, "C:/py.exe", tmp_path / ".env")
    d = json.loads(c.read_text())
    assert d["theme"] == "dark" and "other" in d["mcpServers"]
    assert d["mcpServers"]["jarvis-school"]["args"] == ["-m", "jarvis", "mcp"]
    assert (tmp_path / "claude_desktop_config.json.bak").exists()


# ---- full browser flow against a fake Schoology website -----------------------
ICS = b"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nEND:VCALENDAR\r\n"


def fake_site(api_allowed=True):
    state = {"logged_in": False, "revealed": False, "shared": False}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, body, code=200, ctype="text/html", loc=None):
            self.send_response(code)
            if loc:
                self.send_header("Location", loc)
            self.send_header("Content-Type", ctype)
            self.end_headers()
            self.wfile.write(body if isinstance(body, bytes) else body.encode())

        def do_GET(self):
            p = self.path.split("?")[0]
            if p == "/login":  # the "user" signs in after a moment
                return self.send("<form method=post action=/login><button>Sign in</button></form>"
                                 "<script>setTimeout(()=>document.forms[0].submit(),800)</script>")
            if p == "/home":
                return self.send("<h1>Home</h1>")
            if p == "/api":
                if not api_allowed:
                    return self.send("<p>You do not have access to the API.</p>")
                sec = SECRET if state["revealed"] else "********"
                return self.send(f"<h2>API</h2><label>Current Consumer Key</label><input name=key value={KEY}>"
                                 f"<label>Current Consumer Secret</label><input name=secret value='{sec}'>"
                                 "<form method=post action=/reveal><input type=submit value='Reveal Existing Secret'></form>")
            if p == "/settings":
                link = f"<input value='webcal://{self.headers['Host']}/calendar/feed/ical.ics'>" if state["shared"] else ""
                return self.send("<h3>Share Your Schoology Calendar</h3>"
                                 "<form method=post action=/share><button>Enable</button></form>" + link)
            if p == "/calendar/feed/ical.ics":
                return self.send(ICS, ctype="text/calendar")
            self.send("nope", 404)

        def do_POST(self):
            p = self.path
            if p == "/login":
                state["logged_in"] = True
                return self.send("", 303, loc="/home")
            if p == "/reveal":
                state["revealed"] = True
                return self.send("", 303, loc="/api")
            if p == "/share":
                state["shared"] = True
                return self.send("", 303, loc="/settings")

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, state


@pytest.mark.parametrize("api_allowed", [True, False])
def test_auto_connect_browser(tmp_path, api_allowed):
    pytest.importorskip("playwright")
    srv, state = fake_site(api_allowed)
    port = srv.server_address[1]
    msgs = []
    try:
        found = connect.auto_connect(
            tmp_path, ask=lambda q: True, say=msgs.append,
            start_url=f"http://127.0.0.1:{port}/login", headless=True,
            verify=lambda k, s: {"id": 7, "name_display": "Test Kid"} if (k, s) == (KEY, SECRET) else None,
            ical_ok=lambda u: True, host_ok=lambda h: h == "127.0.0.1",
            scheme="http", login_timeout=20, step_timeout=20)
    finally:
        srv.shutdown()
    assert found.domain == f"127.0.0.1:{port}"
    if api_allowed:
        assert (found.key, found.secret, found.user_name) == (KEY, SECRET, "Test Kid")
        assert state["revealed"]
    else:
        assert found.key is None
        assert any("doesn't allow" in m for m in msgs)
    assert found.ical_url and found.ical_url.endswith("/calendar/feed/ical.ics")
    assert state["shared"]


def test_clipboard_connect():
    clips = iter(["", "", KEY, KEY, SECRET] + [SECRET] * 50)
    found = connect.clipboard_connect(
        "x.schoology.com", say=lambda m: None, timeout=10, reader=lambda: next(clips), opener=lambda u: None,
        verify=lambda k, s: {"id": 1} if (k, s) == (KEY, SECRET) else None)
    assert (found.key, found.secret) == (KEY, SECRET)


def test_mcp_server_tools(tmp_path):
    import sys
    sys.path.insert(0, "tests")
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from fake_schoology import FakeSchoology
    from jarvis.config import Config
    from jarvis.mcp_server import build_server
    from jarvis.sources.schoology_api import SchoologyClient
    from jarvis.store import Store
    from jarvis.sync import sync_all

    cfg = Config(schoology_key="k", schoology_secret="s", timezone="America/Chicago", data_dir=tmp_path)
    cfg.materials_dir.mkdir(parents=True, exist_ok=True)
    store = Store(cfg.db_path, cfg.timezone)
    client = SchoologyClient("k", "s", session=FakeSchoology(
        datetime.now(ZoneInfo(cfg.timezone)).replace(tzinfo=None, microsecond=0)), min_interval=0)
    sync_all(cfg, store, client)
    srv = build_server(cfg, store, client, opener=lambda u: None)
    names = {t.name for t in asyncio.run(srv.list_tools())}
    assert {"school_list_work", "school_open", "school_read_material", "school_briefing"} <= names
    res = asyncio.run(srv.call_tool("school_list_work", {"range": "overdue"}))
    text = res.content[0].text if hasattr(res, "content") else res[0][0].text
    assert "Lab report: osmosis" in text
