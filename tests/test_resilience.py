"""Stage 7: JARVIS keeps working when the internet or Claude doesn't."""
import asyncio
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from jarvis import agent, resilience
from jarvis.config import Config
from jarvis.store import Store
from jarvis.tasks import Planner

TZ = ZoneInfo("America/Chicago")


@pytest.fixture
def jv(tmp_path, monkeypatch):
    cfg = Config(timezone="America/Chicago", data_dir=tmp_path, desktop_notifications=False)
    store = Store(cfg.db_path, "America/Chicago")
    soon = (datetime.now(TZ) + timedelta(days=1)).date().isoformat()
    store.upsert_items([{"uid": "ical:rj", "source": "ical", "kind": "event", "course_title": "English",
                         "title": "Romeo and Juliet Test", "due_local": soon, "all_day": 1}])
    j = agent.Jarvis(cfg, store, apply_allowlist=False)
    monkeypatch.setattr(j, "revive_desktop", lambda *a, **k: asyncio.sleep(0, False))
    return j


def collect(gen):
    async def go():
        return [c async for c in gen]
    return "".join(asyncio.run(go()))


def test_offline_answers_school_questions_from_the_last_sync(jv, monkeypatch):
    monkeypatch.setattr(resilience, "online", lambda *a, **k: False)
    jv.client = object()                       # would blow up if it were used
    out = collect(jv.stream("what's due this week?"))
    assert out.startswith("I'm offline, sir, but from the last sync you have 1 item this week")
    assert "Romeo and Juliet Test tomorrow" in out
    assert "wait for the internet" in collect(jv.stream("tell me a joke"))


def test_offline_with_nothing_due():
    class P:
        def named_range(self, span): return []
        def overdue(self): return []
    assert "nothing due today" in resilience.offline_answer(P(), "anything due today?")


def test_starts_without_claude_and_connects_on_the_next_request(jv, monkeypatch):
    monkeypatch.setattr(resilience, "online", lambda *a, **k: True)
    calls = []

    async def connect_fails():
        calls.append("connect")
        raise ConnectionError("getaddrinfo failed")
    monkeypatch.setattr(jv, "_connect", connect_fails)
    asyncio.run(jv.__aenter__())               # boot with no Claude: no crash
    assert jv.client is None and not jv.online
    out = collect(jv.stream("hello"))
    assert "lost my connection to Claude" in out and calls == ["connect", "connect"]


def test_a_failed_request_is_explained_reconnected_and_not_repeated(jv, monkeypatch):
    monkeypatch.setattr(resilience, "online", lambda *a, **k: True)
    jv.client = object()
    asked, reconnects = [], []

    async def dies(text):
        asked.append(text)
        yield "Right away, sir."
        raise agent.CLIConnectionError("Claude process exited")
    monkeypatch.setattr(jv, "_stream_once", dies)

    async def reconnect():
        reconnects.append(True)
        return True
    monkeypatch.setattr(jv, "reconnect", reconnect)
    out = collect(jv.stream("delete the old drafts"))
    assert out.startswith("Right away, sir. I lost my connection to Claude")
    assert asked == ["delete the old drafts"] and reconnects == [True]   # asked once, never re-sent


def test_reconnect_resumes_the_same_conversation_or_starts_fresh(jv, monkeypatch):
    made = []

    class FakeClient:
        def __init__(self, opts):
            self.opts = opts
            made.append(opts.resume)

        async def connect(self):
            if self.opts.resume == "gone":
                raise RuntimeError("No conversation found")

        async def disconnect(self):
            pass
    monkeypatch.setattr(agent, "ClaudeSDKClient", FakeClient)
    monkeypatch.setattr(jv, "refresh_status", lambda **k: asyncio.sleep(0))
    jv.session_id = "abc"
    assert asyncio.run(jv.reconnect()) and made == ["abc"]
    jv.session_id = "gone"
    assert asyncio.run(jv.reconnect()) and made[-2:] == ["gone", None]


@pytest.mark.parametrize("problem,phrase", [
    ("OAuth token has expired. Please run /login", "sign-in needs renewing"),
    ("API Error: 429 rate limit", "busy"),
    ("Connection error.", "lost my connection"),
    ("failed https://p12.schoology.com/calendar/feed/ical/123456789abcdef/ical.ics", "lost my connection"),
])
def test_trouble_sentences_are_plain_and_never_carry_links(problem, phrase):
    s = resilience.trouble_sentence(problem)
    assert phrase in s and "http" not in s and "ical" not in s


def test_online_check_is_cached_briefly():
    resilience.forget_online()
    tries = []

    def connect(host, timeout):
        tries.append(host)
        raise OSError("no route")
    t = [100.0]
    assert resilience.online(clock=lambda: t[0], connect=connect) is False
    assert resilience.online(clock=lambda: t[0] + 5, connect=connect) is False
    assert len(tries) == 1
    t[0] += 20
    resilience.online(clock=lambda: t[0], connect=connect)
    assert len(tries) == 2
    resilience.forget_online()


@pytest.fixture
def jarvis_logging():
    import logging
    root = logging.getLogger()
    level = root.level
    noisy = {n: logging.getLogger(n).level for n in ("httpx", "urllib3", "asyncio")}
    yield
    for h in [h for h in root.handlers if getattr(h, "_jarvis", False)]:
        root.removeHandler(h)
        h.close()
    root.setLevel(level)
    for n, lv in noisy.items():
        logging.getLogger(n).setLevel(lv)


def test_log_file_rotates_and_never_holds_the_calendar_link(tmp_path, monkeypatch, jarvis_logging):
    import logging
    import logging.handlers
    from jarvis.logs import setup_logging
    link = "https://p12.schoology.com/calendar/feed/ical/1700000000/abcdef0123456789secret/ical.ics"
    monkeypatch.setenv("SCHOOLOGY_ICAL_URL", link)
    path = setup_logging(tmp_path)
    log = logging.getLogger("jarvis.test")
    log.warning("sync failed for %s", link)
    try:
        raise ValueError(f"bad feed {link}")
    except ValueError:
        log.exception("crashed")
    mine = [h for h in logging.getLogger().handlers if getattr(h, "_jarvis", False)]
    for h in mine:
        h.flush()
    text = path.read_text(encoding="utf-8")
    assert "sync failed" in text and "Traceback" in text
    assert "abcdef0123456789secret" not in text and "1700000000" not in text and "ical.ics" not in text
    rot = [h for h in mine if isinstance(h, logging.handlers.RotatingFileHandler)]
    assert len(rot) == 1 and rot[0].maxBytes == 1_000_000 and rot[0].backupCount == 5
    setup_logging(tmp_path)                                   # calling twice doesn't double every line
    assert sum(bool(getattr(h, "_jarvis", False)) for h in logging.getLogger().handlers) == 2


def test_a_broken_log_handler_never_dumps_the_link(tmp_path, monkeypatch, capsys, jarvis_logging):
    import io
    import logging
    from jarvis.logs import setup_logging
    setup_logging(tmp_path)
    dead = io.StringIO()
    dead.close()
    monkeypatch.setattr("sys.stderr", dead)                  # console gone (closed window, pythonw)
    try:
        raise ConnectionError("Failed to resolve https://p12.schoology.com/feed/abcdef0123456789secret")
    except ConnectionError:
        logging.getLogger("jarvis.sync").warning("Calendar sync failed")    # must not raise or leak
    monkeypatch.undo()
    assert "abcdef0123456789secret" not in capsys.readouterr().err


def test_memories_edited_in_the_app_reach_jarvis_before_the_next_request(jv, monkeypatch):
    from jarvis.memory import Memory
    monkeypatch.setattr(resilience, "online", lambda *a, **k: True)
    jv.client = object()
    reconnects = []

    async def answer(text):
        yield "Yes, sir."
    monkeypatch.setattr(jv, "_stream_once", answer)

    async def reconnect():
        reconnects.append(True)
        return True
    monkeypatch.setattr(jv, "reconnect", reconnect)
    collect(jv.stream("hello"))
    assert reconnects == []                         # nothing changed
    Memory(jv.store).add("Bus 12 in the morning", source="you")
    collect(jv.stream("hello again"))
    assert reconnects == [True]                     # the prompt is rebuilt with the new memory
    jv._memory_rev = Memory(jv.store).revision()    # what _connect records after reconnecting
    collect(jv.stream("and again"))
    assert reconnects == [True]
