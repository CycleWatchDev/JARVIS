"""Settings > Report a problem (jarvis/report.py): a bug report with private details hidden, shown to
you first, pasted and submitted by you. JARVIS itself sends nothing."""
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

import jarvis
from jarvis import report

ROOT = Path(__file__).resolve().parent.parent


def write_log(data_dir: Path, lines):
    p = data_dir / "logs" / "jarvis.log"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_private_details_are_hidden():
    text = ("2026-12-11 04:23:15,440 INFO jarvis: texting (555) 123-4567 and +1 555.987.6543 for you@example.com\n"
            "2026-12-11 04:23:16,001 WARNING jarvis.cal: feed https://myschool.schoology.com/calendar/feed/ical/abc123/x.ics\n"
            "File \"C:\\Users\\sam\\Projects\\JARVIS\\jarvis\\brain.py\", line 3 and /Users/sam/Desktop and /home/sam/x\n")
    out = report.clean(text, home="C:\\Users\\sam")
    for secret in ("123-4567", "987.6543", "you@example.com", "abc123", "sam"):
        assert secret not in out
    assert "<number>" in out and "<email>" in out and "<myschool.schoology.com link hidden>" in out
    assert "~\\Projects\\JARVIS" in out and "/Users/<you>/Desktop" in out and "/home/<you>/x" in out
    assert out.startswith("2026-12-11 04:23:15,440 INFO")                      # times stay readable


def test_known_secrets_are_hidden(monkeypatch):
    monkeypatch.setenv("SCHOOLOGY_KEY", "k3yk3yk3yk3y")
    assert "k3yk3yk3yk3y" not in report.clean("signing in with k3yk3yk3yk3y", home="")


def test_the_report_has_the_version_computer_and_log_tail(tmp_path):
    write_log(tmp_path, [f"2026-12-11 04:00:{i:02d},000 INFO jarvis: line {i}" for i in range(100)])
    r = report.build(tmp_path, lines=10, home="")
    first = r["text"].splitlines()[0]
    assert first.startswith(f"JARVIS {jarvis.__version__} · {r['computer']}") and "Python" in first
    assert "line 99" in r["text"] and "line 90" in r["text"] and "line 89" not in r["text"]
    assert "Last 10 lines of jarvis.log" in r["text"]


def test_no_log_yet(tmp_path):
    assert "No log yet" in report.build(tmp_path, home="")["text"]


@pytest.mark.parametrize("pc", ["Windows 11", "Windows 10", "Mac (Apple Silicon)", "Mac (Intel)"])
def test_the_bug_form_link_carries_only_the_kind_of_computer(pc):
    u = urlparse(report.issue_url(pc))
    assert (u.scheme, u.netloc, u.path) == ("https", "github.com", "/CycleWatchDev/JARVIS/issues/new")
    assert parse_qs(u.query) == {"template": ["bug_report.yml"], "labels": ["bug"], "system": [pc]}


def test_an_unknown_computer_isnt_put_in_the_link():
    assert "system=" not in report.issue_url("Linux <script>")


def test_the_form_field_and_options_match_the_bug_form():
    form = (ROOT / ".github/ISSUE_TEMPLATE/bug_report.yml").read_text(encoding="utf-8")
    assert "id: system" in form and 'id: error' in form
    for pc in ("Windows 11", "Windows 10", "Mac (Apple Silicon)", "Mac (Intel)"):
        assert f"- {pc}" in form
    assert report.computer() in ("Windows 11", "Windows 10", "Mac (Apple Silicon)", "Mac (Intel)", "Other")


def test_app_calls_build_and_open_without_sending_anything(tmp_path, monkeypatch):
    import jarvis.app as app_mod
    write_log(tmp_path, ["2026-12-11 04:00:00,000 INFO jarvis: hello from me@example.com"])
    ui = app_mod.AppUI.__new__(app_mod.AppUI)
    ui.data_dir = tmp_path
    api = app_mod.Api(ui)
    r = api.report_preview()
    assert "<email>" in r["text"] and "me@example.com" not in r["text"]
    opened = []
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url))
    assert api.report_open() == {"ok": True}
    assert len(opened) == 1 and opened[0].startswith("https://github.com/CycleWatchDev/JARVIS/issues/new?")
    assert "example" not in opened[0] and "jarvis" not in opened[0].lower().split("issues/new")[1]


def test_the_page_shows_it_first_and_the_user_submits():
    js = (ROOT / "jarvis/app/web/app.js").read_text(encoding="utf-8")
    body = js.split("async function reportProblem()")[1].split("// ------------------------------------------------------------------ updates")[0]
    assert "api().report_preview()" in body and "ta.value = r.text" in body
    assert body.index("go.onclick") < body.index("copyText(ta.value)") < body.index("api().report_open()")
    assert "innerHTML" not in body and "press Submit yourself" in body
    assert 'settingRow(body, "Report a problem"' in js
