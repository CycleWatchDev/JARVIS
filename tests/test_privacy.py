"""The calendar link is a password: it must never appear in printed errors, logs or the database."""
import logging

import pytest
import requests

from jarvis.config import Config
from jarvis.privacy import explain_fetch_error, redact
from jarvis.store import Store
from jarvis.sync import sync_all

SECRET_LINK = "webcal://school.schoology.com/calendar/feed/ical/1700000000/0123456789abcdef0123/ical.ics"


class _Resp:
    def __init__(self, code, content=b""):
        self.status_code, self.content, self.url = code, content, SECRET_LINK

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} Client Error: Not Found for url: "
                                     f"{SECRET_LINK.replace('webcal', 'https')}", response=self)


class _Session:
    def __init__(self, resp=None, exc=None):
        self.resp, self.exc = resp, exc

    def get(self, *a, **k):
        if self.exc:
            raise self.exc
        return self.resp


def test_redact_hides_links_and_known_secrets(monkeypatch):
    monkeypatch.setenv("SCHOOLOGY_ICAL_URL", SECRET_LINK)
    out = redact(f"failed for {SECRET_LINK} and token 0123456789abcdef0123")
    assert "0123456789abcdef0123" not in out and "ical.ics" not in out
    assert "school.schoology.com" in out or "***" in out


@pytest.mark.parametrize("exc,words", [
    (requests.ConnectionError(f"Max retries exceeded with url: {SECRET_LINK}"), "internet"),
    (requests.ReadTimeout(f"Read timed out. url: {SECRET_LINK}"), "too long"),
    (ValueError(f"bad calendar at {SECRET_LINK}"), "didn't return a calendar"),
])
def test_explain_fetch_error_is_plain_and_linkless(exc, words):
    msg = explain_fetch_error(exc)
    assert words in msg and "0123456789abcdef0123" not in msg


@pytest.mark.parametrize("session,words", [
    (_Session(_Resp(404)), "refused (HTTP 404)"),
    (_Session(_Resp(200, b"<html>Please sign in</html>")), "isn't an iCalendar feed"),
    (_Session(exc=requests.ConnectionError(f"Failed to resolve for url {SECRET_LINK}")), "internet"),
])
def test_failed_sync_never_leaks_the_link(tmp_path, caplog, capsys, session, words):
    cfg = Config(schoology_ical_url=SECRET_LINK, data_dir=tmp_path, timezone="America/Chicago")
    store = Store(cfg.db_path, cfg.timezone)
    with caplog.at_level(logging.DEBUG):
        rep = sync_all(cfg, store, http_session=session)
    err = rep["sources"]["ical:Schoology"]["error"]
    assert words in err
    logged = caplog.text + capsys.readouterr().err + str(rep)
    stored = str(store.db.execute("SELECT message FROM sync_log").fetchall())
    for text in (logged, stored):
        assert "0123456789abcdef0123" not in text and "1700000000" not in text
