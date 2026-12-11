"""The update notifier (jarvis/updates.py): it asks GitHub once a day, tells you once per version, and
installs only after a yes in the app, never over your own changes."""
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import jarvis
from jarvis import updates
from jarvis.updates import Checker, apply_update, fetch_latest, is_newer, parse_version

ROOT = Path(__file__).resolve().parent.parent


# ------------------------------------------------------------------ versions

def test_versions():
    assert parse_version("v1.2.3") == (1, 2, 3) and parse_version("1.4") == (1, 4, 0)
    for junk in ("", None, "latest", "v1.2.3-beta", "1"):
        assert parse_version(junk) is None
    assert is_newer("v1.0.2", "1.0.1") and is_newer("2.0", "1.9.9") and is_newer("1.10.0", "1.9.0")
    assert not is_newer("v1.0.1", "1.0.1") and not is_newer("1.0.0", "1.0.1") and not is_newer("junk", "1.0")


def test_the_version_is_set():
    assert parse_version(jarvis.__version__) is not None


# ------------------------------------------------------------------ asking GitHub

def reply(data, status=200):
    return lambda url, **kw: SimpleNamespace(status_code=status, json=lambda: data, url=url, kw=kw)


def test_fetch_reads_the_latest_release_and_only_sends_a_plain_request():
    seen = {}

    def get(url, **kw):
        seen.update(url=url, **kw)
        return SimpleNamespace(status_code=200, json=lambda: {
            "tag_name": "v1.0.2", "name": "JARVIS 1.0.2: **faster** replies",
            "body": "## What's new\n- [Faster](https://x.example/1) replies\n- Fixes", "draft": False,
            "prerelease": False, "html_url": "https://github.com/CycleWatchDev/JARVIS/releases/tag/v1.0.2"})
    r = fetch_latest(get)
    assert r == {"version": "1.0.2", "title": "JARVIS 1.0.2: faster replies",
                 "notes": "What's new\n• Faster replies\n• Fixes",
                 "url": "https://github.com/CycleWatchDev/JARVIS/releases/tag/v1.0.2"}
    assert seen["url"] == "https://api.github.com/repos/CycleWatchDev/JARVIS/releases/latest"
    assert seen["timeout"] <= 10 and seen["headers"]["User-Agent"] == "JARVIS-update-check"
    assert set(seen) == {"url", "timeout", "headers"}                  # no cookies, no data, no tokens


@pytest.mark.parametrize("data,status", [
    ({"tag_name": "v9.0.0", "draft": True}, 200),
    ({"tag_name": "v9.0.0", "prerelease": True}, 200),
    ({"tag_name": "nightly"}, 200),
    ({"message": "Not Found"}, 404),
    (["not", "a", "dict"], 200),
])
def test_fetch_skips_drafts_prereleases_and_errors(data, status):
    assert fetch_latest(reply(data, status)) is None


def test_fetch_offline_is_none():
    def boom(url, **kw):
        raise OSError("offline")
    assert fetch_latest(boom) is None


def test_a_release_link_elsewhere_is_replaced_with_the_projects_own_page():
    r = fetch_latest(reply({"tag_name": "v2.0.0", "html_url": "https://evil.example/download"}))
    assert r["url"] == "https://github.com/CycleWatchDev/JARVIS/releases/latest"


def test_the_real_check_is_off_in_tests():
    assert updates.fetch_latest() is None                              # conftest: no GitHub in tests


# ------------------------------------------------------------------ the daily check

NEW = {"version": "1.0.2", "title": "JARVIS 1.0.2", "notes": "Faster", "url": updates.RELEASES_PAGE}


class Clock:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def checker(tmp_path, release=NEW, current="1.0.1"):
    calls, told = [], []
    clock = Clock()

    def fetch():
        calls.append(clock.t)
        return release
    c = Checker(tmp_path, fetch=fetch, notify=lambda t, m: told.append((t, m)), clock=clock, current=current)
    return c, calls, told, clock


def test_tells_you_once_per_version_and_asks_at_most_daily(tmp_path):
    c, calls, told, clock = checker(tmp_path)
    assert c.check() == NEW and told == [("JARVIS 1.0.2 is out", "JARVIS 1.0.2")]
    assert c.check() == NEW and len(calls) == 1                         # not again within the day
    clock.t += updates.EVERY_S
    assert c.check() == NEW and len(calls) == 2 and len(told) == 1     # asked again, not told again
    c2, _, told2, _ = checker(tmp_path)                                 # JARVIS restarted
    assert c2.available == NEW and c2.check(force=True) == NEW and told2 == []


def test_nothing_newer_means_no_card_and_no_notification(tmp_path):
    for release in ({**NEW, "version": "1.0.1"}, {**NEW, "version": "1.0.0"}, None):
        c, _, told, _ = checker(tmp_path / str(id(release)), release)
        assert c.check() is None and told == [] and c.info()["update"] is None


def test_later_hides_that_version_but_not_the_next(tmp_path):
    c, _, _, clock = checker(tmp_path)
    c.check()
    assert c.info()["update"] == NEW
    c.dismiss()
    assert c.info()["update"] is None
    newer = {**NEW, "version": "1.0.3", "title": "JARVIS 1.0.3"}
    c.fetch = lambda: newer
    clock.t += updates.EVERY_S
    assert c.check() == newer and c.info()["update"] == newer


def test_offline_keeps_what_it_knew_and_tries_again_later(tmp_path):
    c, _, _, clock = checker(tmp_path)
    c.check()
    c.fetch = lambda: None
    clock.t += updates.EVERY_S
    assert c.check() == NEW


def test_a_broken_state_file_is_ignored(tmp_path):
    (tmp_path / "update_check.json").write_text("{not json", encoding="utf-8")
    c, _, told, _ = checker(tmp_path)
    assert c.check() == NEW and told
    assert json.loads((tmp_path / "update_check.json").read_text(encoding="utf-8"))["notified"] == "1.0.2"


def test_a_failing_notification_doesnt_stop_the_card(tmp_path):
    def bad(t, m):
        raise RuntimeError("no notification center")
    c = Checker(tmp_path, fetch=lambda: NEW, notify=bad, current="1.0.1")
    assert c.check() == NEW and c.info()["update"] == NEW


# ------------------------------------------------------------------ installing

class Git:
    """A pretend `git` (and pip): records the commands, answers like the real ones."""

    def __init__(self, dirty="", pull_rc=0, moved=True, changed=("jarvis/app/web/app.js",), pip_rc=0):
        self.cmds, self.dirty, self.pull_rc, self.moved, self.changed, self.pip_rc = [], dirty, pull_rc, moved, changed, pip_rc
        self.head = "aaaa1111"

    def __call__(self, cmd, cwd, timeout=600):
        self.cmds.append(cmd)
        ok = lambda out="": SimpleNamespace(returncode=0, stdout=out, stderr="")
        if cmd[:2] == ["git", "status"]:
            return ok(self.dirty)
        if cmd[:2] == ["git", "rev-parse"]:
            return ok(self.head + "\n")
        if cmd[:2] == ["git", "pull"]:
            if self.pull_rc == 0 and self.moved:
                self.head = "bbbb2222"
            return SimpleNamespace(returncode=self.pull_rc, stdout="", stderr="fatal: Not possible to fast-forward")
        if cmd[:2] == ["git", "diff"]:
            return ok("\n".join(self.changed))
        return SimpleNamespace(returncode=self.pip_rc, stdout="", stderr="pip error")


@pytest.fixture
def gitroot(tmp_path, monkeypatch):
    (tmp_path / ".git").mkdir()
    (tmp_path / "requirements.txt").write_text("requests\n", encoding="utf-8")
    monkeypatch.setattr(updates.shutil, "which", lambda name: "/usr/bin/git")
    return tmp_path


def test_a_zip_download_never_runs_git(tmp_path):
    git = Git()
    r = apply_update(tmp_path, run=git)
    assert not r["ok"] and "ZIP" in r["message"] and git.cmds == []


def test_your_own_changes_are_never_overwritten(gitroot):
    git = Git(dirty=" M jarvis/brain.py\n")
    r = apply_update(gitroot, run=git)
    assert not r["ok"] and "Nothing was changed" in r["message"]
    assert not any(c[:2] == ["git", "pull"] for c in git.cmds)
    status = git.cmds[0]
    assert "--untracked-files=no" in status          # settings.cfg and other new files don't count


def test_update_pulls_fast_forward_only_and_asks_for_a_restart(gitroot):
    git = Git()
    r = apply_update(gitroot, run=git, python="py")
    assert r == {"ok": True, "restart": True, "message": "Update installed. Restart JARVIS to use it."}
    assert ["git", "pull", "--ff-only", "-q"] in git.cmds
    assert not any("pip" in c for cmd in git.cmds for c in cmd)      # requirements didn't change
    for cmd in git.cmds:                                              # never anything that throws work away
        assert not set(cmd) & {"reset", "--hard", "stash", "checkout", "clean", "--force", "-f"}


def test_new_requirements_are_installed_with_uv_then_pip(gitroot):
    git = Git(changed=("requirements.txt", "jarvis/x.py"), pip_rc=0)
    assert apply_update(gitroot, run=git, python="py")["ok"]
    assert ["py", "-m", "uv", "pip", "install", "--python", "py", "-q", "-r", "requirements.txt"] in git.cmds
    git = Git(changed=("requirements.txt",), pip_rc=1)
    r = apply_update(gitroot, run=git, python="py")
    assert ["py", "-m", "pip", "install", "-q", "-r", "requirements.txt"] in git.cmds
    assert not r["ok"] and "Setup script" in r["message"]


def test_a_failed_pull_or_nothing_new(gitroot):
    r = apply_update(gitroot, run=Git(pull_rc=1))
    assert not r["ok"] and not r["restart"] and "Nothing was changed" in r["message"]
    r = apply_update(gitroot, run=Git(moved=False))
    assert r["ok"] and not r["restart"] and "up to date" in r["message"]


# ------------------------------------------------------------------ restarting

def test_restart_helper_waits_for_this_copy_then_opens_the_start_script(tmp_path):
    script = updates.start_script(tmp_path)
    assert script.name == ("Start JARVIS.bat" if sys.platform == "win32" else "Start JARVIS.command")
    assert not updates.relaunch_after_exit(tmp_path, pid=123, popen=lambda *a, **k: 1 / 0)   # no script: no helper
    script.write_text("x", encoding="utf-8")
    seen = {}
    assert updates.relaunch_after_exit(tmp_path, pid=4321, popen=lambda cmd, **kw: seen.update(cmd=cmd, **kw))
    assert seen["cmd"][1:] == ["-m", "jarvis.updates", "--relaunch", "4321", str(script)]
    assert seen["stdout"] == subprocess.DEVNULL


def test_the_helper_opens_the_script_once_the_old_copy_is_gone(tmp_path, monkeypatch):
    import psutil
    opened = []
    alive = iter([True, True, False])
    monkeypatch.setattr(psutil, "pid_exists", lambda pid: next(alive))
    monkeypatch.setattr(updates.time, "sleep", lambda s: None)
    if sys.platform == "win32":
        monkeypatch.setattr(updates.os, "startfile", lambda p: opened.append(p), raising=False)
    else:
        monkeypatch.setattr(updates.subprocess, "Popen", lambda cmd: opened.append(cmd[-1]))
    assert updates._wait_then_open(55, tmp_path / "Start JARVIS.bat") == 0
    assert opened == [str(tmp_path / "Start JARVIS.bat")]


# ------------------------------------------------------------------ the app

def test_the_setting_is_on_by_default_and_on_the_settings_page():
    from jarvis.prefs import DEFAULTS
    assert DEFAULTS["update_check"] is True
    js = (ROOT / "jarvis/app/web/app.js").read_text(encoding="utf-8")
    assert 'toggleCtl(body, "update_check", "Check for updates"' in js and "checkUpdateNow" in js


def test_the_page_asks_before_installing_and_before_restarting():
    js = (ROOT / "jarvis/app/web/app.js").read_text(encoding="utf-8")
    body = js.split("async function installUpdate(info)")[1].split("async function checkUpdateNow")[0]
    assert body.index("confirmBox(\"Install JARVIS") < body.index("api().update_now()")
    assert body.index("confirmBox(\"Restart JARVIS now?\"") < body.index("api().update_restart()")
    assert "innerHTML" not in js.split("function showUpdate(info)")[1].split("async function checkUpdateNow")[0]


def test_app_update_calls(tmp_path, monkeypatch):
    import jarvis.app as app_mod
    ui = app_mod.AppUI.__new__(app_mod.AppUI)
    ui.data_dir, ui.updates, ui.closed = tmp_path, None, False
    api = app_mod.Api(ui)
    assert api.update_info()["update"] is None and api.update_info()["current"] == jarvis.__version__
    monkeypatch.setattr(updates, "fetch_latest", lambda: {**NEW, "version": "99.0.0"})
    monkeypatch.setattr("jarvis.platform.notify", lambda t, m: True)
    info = api.update_check_now()
    assert info["update"]["version"] == "99.0.0"
    opened = []
    monkeypatch.setattr(updates, "install_kind", lambda root=None: "zip")
    monkeypatch.setattr("webbrowser.open", lambda url: opened.append(url))
    r = api.update_now()
    assert r["opened"] and opened == [updates.RELEASES_PAGE]
    assert api.update_dismiss()["update"] is None


def test_no_check_until_the_app_has_started_and_off_when_switched_off(tmp_path, monkeypatch):
    import threading
    import jarvis.app as app_mod
    from jarvis.prefs import Prefs
    ui = app_mod.AppUI.__new__(app_mod.AppUI)
    ui.data_dir, ui.updates, ui.closed = tmp_path, None, False
    ui.prefs = Prefs(tmp_path)
    ui.prefs.set("update_check", False)
    asked = threading.Event()
    monkeypatch.setattr(updates, "fetch_latest", lambda: asked.set())
    ui.start_update_checks()
    assert not asked.wait(0.5)
    ui.closed = True
