"""Stage 1.12: the Windows installer and the Mac app (built on GitHub), and updating them with a way back."""
import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import jarvis
from jarvis import installer, updates
from jarvis.installer import Plan
from jarvis.updates import fetch_latest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "installer"))
import build  # noqa: E402  (installer/build.py)

DL = "https://github.com/CycleWatchDev/JARVIS/releases/download/v9.1.0/"


def make_install(root: Path, version="9.0.0", plat="windows") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "install.json").write_text(json.dumps(build.marker(version, plat)), encoding="utf-8")
    return root


# ------------------------------------------------------------------ what kind of install this is

def test_a_source_copy_is_not_an_installer_install():
    assert installer.info(ROOT) is None and not installer.is_installer(ROOT)
    assert updates.install_kind(ROOT) in ("git", "zip")


def test_install_json_marks_an_installer_install(tmp_path):
    root = make_install(tmp_path / "9.0.0")
    assert installer.info(root)["version"] == "9.0.0"
    assert updates.install_kind(root) == "installer"
    (root / "install.json").write_text("{not json", encoding="utf-8")
    assert not installer.is_installer(root)
    (root / "install.json").write_text('{"kind": "zip"}', encoding="utf-8")
    assert not installer.is_installer(root)


def test_settings_live_in_the_data_folder_for_installer_installs(tmp_path, monkeypatch):
    from jarvis import config
    root = make_install(tmp_path / "app")
    monkeypatch.setattr(config, "PROJECT_ROOT", root)
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "home" / ".jarvis"))
    assert config.default_env_path() == tmp_path / "home" / ".jarvis" / "settings.cfg"
    # even if an old settings.cfg somehow sat next to the app, the data folder wins
    (root / "settings.cfg").write_text("", encoding="utf-8")
    assert config.default_env_path().parent == tmp_path / "home" / ".jarvis"


def test_mac_bundle_and_how_to_start(tmp_path):
    res = make_install(tmp_path / "Applications" / "JARVIS.app" / "Contents" / "Resources", plat="mac")
    assert installer.mac_bundle(res) == tmp_path / "Applications" / "JARVIS.app"
    assert installer.mac_bundle(tmp_path) is None
    assert installer.launch_command(res, plat="darwin") == ["open", "-n", str(tmp_path / "Applications" / "JARVIS.app")]
    win = tmp_path / "9.0.0"
    assert installer.launch_command(win, plat="win32") == [str(win / "runtime" / "pythonw.exe"), "-m", "jarvis", "voice"]
    assert installer.mac_app_name(res) == "JARVIS"
    assert installer.mac_app_name(ROOT) == "Terminal"


def test_the_mac_app_starts_at_login_as_itself(tmp_path, monkeypatch):
    from jarvis.platform import mac
    res = make_install(tmp_path / "JARVIS.app" / "Contents" / "Resources", plat="mac")
    assert mac.agent_plist(res)["ProgramArguments"] == [str(tmp_path / "JARVIS.app" / "Contents" / "MacOS" / "JARVIS")]
    assert mac.agent_plist(ROOT)["ProgramArguments"][1:] == ["-m", "jarvis", "voice"]


# ------------------------------------------------------------------ the release's files

def release(**extra):
    return {"tag_name": "v9.1.0", "name": "JARVIS 9.1.0", "body": "- New", "html_url":
            "https://github.com/CycleWatchDev/JARVIS/releases/tag/v9.1.0", **extra}


ASSETS = [
    {"name": "JARVIS-Setup-9.1.0.exe", "browser_download_url": DL + "JARVIS-Setup-9.1.0.exe", "size": 5},
    {"name": "JARVIS-9.1.0-mac.dmg", "browser_download_url": DL + "JARVIS-9.1.0-mac.dmg", "size": 6},
    {"name": "SHA256SUMS.txt", "browser_download_url": DL + "SHA256SUMS.txt", "size": 100},
    {"name": "evil.exe", "browser_download_url": "https://example.com/evil.exe", "size": 1},
    {"name": "../up.exe", "browser_download_url": DL + "up.exe", "size": 1},
]


def test_only_the_projects_own_release_files_are_kept():
    names = [a["name"] for a in installer.release_assets(release(assets=ASSETS))]
    assert names == ["JARVIS-Setup-9.1.0.exe", "JARVIS-9.1.0-mac.dmg", "SHA256SUMS.txt"]


def test_fetch_lists_the_installers_only_when_there_are_some():
    r = fetch_latest(lambda url, **kw: SimpleNamespace(status_code=200, json=lambda: release(assets=ASSETS)))
    assert [a["name"] for a in r["assets"]][:2] == ["JARVIS-Setup-9.1.0.exe", "JARVIS-9.1.0-mac.dmg"]
    r = fetch_latest(lambda url, **kw: SimpleNamespace(status_code=200, json=lambda: release()))
    assert "assets" not in r


def test_picks_the_installer_for_this_computer_and_version():
    assets = installer.release_assets(release(assets=ASSETS))
    assert installer.pick_asset(assets, "9.1.0", "win32")["name"] == "JARVIS-Setup-9.1.0.exe"
    assert installer.pick_asset(assets, "9.1.0", "darwin")["name"] == "JARVIS-9.1.0-mac.dmg"
    assert installer.pick_asset(assets, "9.2.0", "win32") is None          # a different version: no
    assert installer.pick_asset(assets, "9.1.0", "linux") is None


def test_parse_sums():
    h = "a" * 64
    assert installer.parse_sums(f"{h}  JARVIS-Setup-9.1.0.exe\n{h} *x.dmg\njunk\n") == \
        {"JARVIS-Setup-9.1.0.exe": h, "x.dmg": h}


class FakeResp:
    def __init__(self, body: bytes, status=200):
        self.body, self.status_code, self.text = body, status, body.decode("latin-1")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def iter_content(self, chunk_size=1):
        for i in range(0, len(self.body), 3):
            yield self.body[i:i + 3]


def fake_get(files: dict, seen=None):
    def get(url, **kw):
        if seen is not None:
            seen.append((url, kw))
        name = url.rsplit("/", 1)[-1]
        return FakeResp(files[name]) if name in files else FakeResp(b"", 404)
    return get


def assets_for(payload: bytes, listed_sum=None):
    a = [{"name": "JARVIS-Setup-9.1.0.exe", "url": DL + "JARVIS-Setup-9.1.0.exe", "size": len(payload)},
         {"name": "SHA256SUMS.txt", "url": DL + "SHA256SUMS.txt", "size": 0}]
    s = listed_sum or hashlib.sha256(payload).hexdigest()
    return a, {"JARVIS-Setup-9.1.0.exe": payload, "SHA256SUMS.txt": f"{s}  JARVIS-Setup-9.1.0.exe\n".encode()}


def test_download_checks_the_sum_and_keeps_only_a_good_file(tmp_path):
    payload = b"installer bytes"
    assets, files = assets_for(payload)
    seen = []
    out = installer.download(assets[0], assets, tmp_path, get=fake_get(files, seen))
    assert out.read_bytes() == payload and out.name == "JARVIS-Setup-9.1.0.exe"
    assert not list(tmp_path.glob("*.part"))
    assert all(set(kw) <= {"timeout", "headers", "stream"} for _, kw in seen)   # no cookies, no tokens


def test_a_wrong_sum_deletes_the_download(tmp_path):
    assets, files = assets_for(b"tampered", listed_sum="b" * 64)
    with pytest.raises(ValueError, match="checksum"):
        installer.download(assets[0], assets, tmp_path, get=fake_get(files))
    assert not list(tmp_path.iterdir())


def test_no_sums_file_or_not_listed_means_no_install(tmp_path):
    payload = b"x"
    assets, files = assets_for(payload)
    with pytest.raises(ValueError, match="no checksum"):
        installer.download(assets[0], assets[:1], tmp_path, get=fake_get(files))
    files["SHA256SUMS.txt"] = b"c" * 64 + b"  other.exe\n"
    with pytest.raises(ValueError, match="doesn't list"):
        installer.download(assets[0], assets, tmp_path, get=fake_get(files))


def test_a_short_download_is_thrown_away(tmp_path):
    payload = b"full installer"
    assets, files = assets_for(payload)
    assets[0]["size"] = len(payload) + 10
    with pytest.raises(ValueError, match="cut short"):
        installer.download(assets[0], assets, tmp_path, get=fake_get(files))
    assert not list(tmp_path.iterdir())


def test_download_installer_only_after_yes_and_keeps_a_way_back(tmp_path, monkeypatch):
    payload = b"new mac app"
    sums = hashlib.sha256(payload).hexdigest()
    upd = {"version": "9.1.0", "assets": [
        {"name": "JARVIS-9.1.0-mac.dmg", "url": DL + "JARVIS-9.1.0-mac.dmg", "size": len(payload)},
        {"name": "SHA256SUMS.txt", "url": DL + "SHA256SUMS.txt", "size": 0}]}
    files = {"JARVIS-9.1.0-mac.dmg": payload, "SHA256SUMS.txt": f"{sums}  JARVIS-9.1.0-mac.dmg".encode()}
    res = make_install(tmp_path / "Applications" / "JARVIS.app" / "Contents" / "Resources", "9.0.0", "mac")
    copied = []
    monkeypatch.setattr(sys, "platform", "darwin")
    plan, r = updates.download_installer(upd, tmp_path / "data", root=res, get=fake_get(files),
                                         copy=lambda a, b: copied.append((a, b)), pid=4242, current="9.0.0")
    assert r["ok"] and r["restart"] and r["installer"]
    assert plan.new_version == "9.1.0" and plan.old_version == "9.0.0" and plan.pid == 4242
    assert copied == [(tmp_path / "Applications" / "JARVIS.app",
                       tmp_path / "data" / "updates" / "previous" / "JARVIS.app")]
    assert Path(plan.installer).read_bytes() == payload


def test_no_installer_for_this_computer_says_so(tmp_path):
    plan, r = updates.download_installer({"version": "9.1.0", "assets": []}, tmp_path)
    assert plan is None and not r["ok"] and "no installer" in r["message"]


def test_a_mac_app_still_in_downloads_is_asked_to_move_first(tmp_path):
    root = Path("/private/var/folders/x/AppTranslocation/ABC/d/JARVIS.app/Contents/Resources")
    plan, r = updates.download_installer({"version": "9.1.0", "assets": []}, tmp_path, root=root)
    assert plan is None and "Applications" in r["message"]


# ------------------------------------------------------------------ the helper: install, start, or go back

class FakeOps:
    def __init__(self, install_ok=True, starts=True):
        self.calls, self.install_ok, self.starts = [], install_ok, starts

    def wait_closed(self, pid): self.calls.append(("wait", pid))
    def install(self): self.calls.append("install"); return self.install_ok
    def start_new(self): self.calls.append("start_new")
    def start_old(self): self.calls.append("start_old")
    def started(self, v): return self.starts
    def stop_new(self): self.calls.append("stop_new")
    def restore(self): self.calls.append("restore"); return True
    def tidy(self): self.calls.append("tidy")


def plan_for(tmp_path, plat="win32") -> Plan:
    return Plan(platform=plat, old_version="9.0.0", new_version="9.1.0", old_root=str(tmp_path / "JARVIS" / "9.0.0"),
                installer=str(tmp_path / "JARVIS-Setup-9.1.0.exe"), data=str(tmp_path / "data"), pid=77)


def fake_clock():
    t = [0.0]

    def clock():
        return t[0]

    def sleep(s):
        t[0] += s
    return clock, sleep


def test_a_good_update_starts_the_new_version_and_tidies(tmp_path):
    ops = FakeOps()
    clock, sleep = fake_clock()
    r = installer.finish(plan_for(tmp_path), ops, clock=clock, sleep=sleep)
    assert r == {"from_version": "9.0.0", "to_version": "9.1.0", "ok": True}
    assert ops.calls == [("wait", 77), "install", "start_new", "tidy"]
    assert installer.take_result(tmp_path / "data") == "JARVIS 9.1.0 is installed."
    assert installer.take_result(tmp_path / "data") is None                     # said once


def test_a_new_version_that_never_starts_is_rolled_back(tmp_path):
    ops = FakeOps(starts=False)
    clock, sleep = fake_clock()
    r = installer.finish(plan_for(tmp_path), ops, wait_s=60, clock=clock, sleep=sleep)
    assert r["rolled_back"]
    assert ops.calls == [("wait", 77), "install", "start_new", "stop_new", "restore", "start_old"]
    note = installer.take_result(tmp_path / "data")
    assert "didn't start" in note and "went back to 9.0.0" in note


def test_a_failed_install_puts_the_old_one_back(tmp_path):
    ops = FakeOps(install_ok=False)
    r = installer.finish(plan_for(tmp_path, "darwin"), ops)
    assert r["failed"] and ops.calls == [("wait", 77), "install", "restore", "start_old"]
    assert "nothing changed" in installer.take_result(tmp_path / "data")


def test_finish_clears_an_old_started_note_first(tmp_path):
    installer.mark_started("9.1.0", tmp_path / "data")                 # left from an earlier try
    seen = []

    class Ops(FakeOps):
        def install(self):
            seen.append(installer.started_version(tmp_path / "data"))
            return False
    installer.finish(plan_for(tmp_path), Ops())
    assert seen == [None]


def test_the_plan_round_trips_and_the_helper_runs_from_the_version_that_stays(tmp_path):
    p = plan_for(tmp_path)
    f = p.save()
    assert Plan.load(f) == p
    cmd, cwd = installer.helper_command(f, p)
    assert cmd[0] == str(Path(p.old_root) / "runtime" / "pythonw.exe") and cmd[1:4] == ["-m", "jarvis.installer", "--finish"]
    assert cwd == Path(p.old_root) and p.new_root == tmp_path / "JARVIS" / "9.1.0"
    m = plan_for(tmp_path, "darwin")
    m.old_root = str(tmp_path / "Applications" / "JARVIS.app" / "Contents" / "Resources")
    m.previous = str(tmp_path / "data" / "updates" / "previous" / "JARVIS.app")
    cmd, cwd = installer.helper_command(f, m)
    assert cmd[0] == str(Path(m.previous) / "Contents" / "Resources" / "runtime" / "bin" / "python3")
    assert m.app_path == tmp_path / "Applications" / "JARVIS.app"


def test_start_helper_detaches(tmp_path):
    seen = {}
    assert installer.start_helper(plan_for(tmp_path), popen=lambda cmd, **kw: seen.update(cmd=cmd, **kw))
    assert seen["cmd"][-2] == "--finish" and Path(seen["cmd"][-1]).name == "plan.json"
    assert seen["stdin"] is not None


def test_shortcuts_are_pointed_at_one_version_folder(tmp_path):
    seen = {}
    v = tmp_path / "it's" / "9.0.0"                                  # a quote in the path stays quoted
    installer.point_shortcuts(v, run=lambda cmd, **kw: seen.update(cmd=cmd), files=[tmp_path / "JARVIS.lnk"])
    ps = seen["cmd"][-1]
    assert seen["cmd"][:2] == ["powershell", "-NoProfile"]
    assert "it''s" in ps and "pythonw.exe" in ps and "-m jarvis voice" in ps and "Test-Path" in ps


def test_prune_keeps_the_running_version_and_the_one_before(tmp_path):
    parent = tmp_path / "JARVIS"
    for v in ("8.0.0", "9.0.0", "9.1.0"):
        make_install(parent / v, v)
    (parent / "notes").mkdir()                                       # not a version folder: left alone
    (parent / "7.0.0").mkdir()                                       # no install.json: left alone
    assert installer.prune_versions(parent, keep=["9.1.0", "9.0.0"]) == ["8.0.0"]
    assert sorted(d.name for d in parent.iterdir()) == ["7.0.0", "9.0.0", "9.1.0", "notes"]


def test_on_start_tidies_once_per_version(tmp_path):
    parent = tmp_path / "JARVIS"
    for v in ("8.0.0", "9.0.0", "9.1.0"):
        make_install(parent / v, v)
    pointed, pruned = [], []
    kw = dict(data=tmp_path / "data", plat="win32", point=pointed.append,
              prune=lambda p, keep: pruned.append(keep))
    assert installer.on_start("9.1.0", parent / "9.1.0", **kw)
    assert pointed == [parent / "9.1.0"] and pruned == [["9.1.0", "9.0.0"]]
    assert installer.started_version(tmp_path / "data") == "9.1.0"
    assert not installer.on_start("9.1.0", parent / "9.1.0", **kw)    # second start: nothing to do
    assert len(pointed) == 1


# ------------------------------------------------------------------ the app

def test_app_installs_through_the_helper_after_yes(tmp_path, monkeypatch):
    import jarvis.app as app_mod
    ui = app_mod.AppUI.__new__(app_mod.AppUI)
    ui.data_dir, ui.updates, ui.closed = tmp_path, None, False
    api = app_mod.Api(ui)
    c = ui.update_checker()
    c.available = {"version": "99.0.0", "title": "t", "notes": "n", "url": updates.RELEASES_PAGE, "assets": []}
    monkeypatch.setattr(updates, "install_kind", lambda root=None: "installer")
    plan = plan_for(tmp_path)
    monkeypatch.setattr(updates, "download_installer", lambda upd, data: (plan, {"ok": True, "restart": True,
                                                                                 "installer": True, "message": "ok"}))
    r = api.update_now()
    assert r["installer"] and ui.update_plan is plan and c.available is None
    started, closed = [], []
    monkeypatch.setattr(installer, "start_helper", lambda p: started.append(p) or True)
    ui.close = lambda: closed.append(1)
    assert api.update_restart()["ok"] and started == [plan]


def test_the_page_says_what_an_installer_update_does():
    js = (ROOT / "jarvis/app/web/app.js").read_text(encoding="utf-8")
    body = js.split("async function installUpdate(info)")[1].split("async function checkUpdateNow")[0]
    assert "What's new" in body and "goes back to it by itself" in body
    assert body.index('confirmBox("Install JARVIS') < body.index("api().update_now()")


# ------------------------------------------------------------------ building the installers

def test_only_allowlisted_files_go_in_and_never_private_settings():
    listing = ["jarvis/agent.py", "jarvis/app/web/index.html", "claude_page/jarvis-icon.ico", "persona.md",
               "settings.cfg", "settings.cfg.bak", ".env", ".env.local", ".env.example", "jarvis/settings.cfg",
               "tests/test_app.py", ".github/workflows/tests.yml", "Setup JARVIS.bat", "docs/INSTALL.md",
               "jarvis/__pycache__/x.pyc", "jarvis/app/web/index.mac.html", "LICENSE", "requirements-voice.txt"]
    got = build.app_files(listing)
    assert got == sorted(["jarvis/agent.py", "jarvis/app/web/index.html", "claude_page/jarvis-icon.ico",
                          "persona.md", "LICENSE", "requirements-voice.txt"])
    assert not any("settings" in f or ".env" in f for f in got)


def test_the_real_allowlist_has_jarvis_and_no_secrets():
    files = build.app_files(build.tracked_files())
    assert "jarvis/__main__.py" in files and "jarvis/config.py" in files and "persona.md" in files
    assert not any(build.forbidden(f) for f in files)


def test_a_stray_settings_file_stops_the_build(tmp_path):
    (tmp_path / "jarvis").mkdir()
    (tmp_path / "jarvis" / "ok.py").write_text("", encoding="utf-8")
    build.check_clean(tmp_path)
    (tmp_path / "jarvis" / "settings.cfg").write_text("", encoding="utf-8")
    with pytest.raises(SystemExit, match="private settings"):
        build.check_clean(tmp_path)


def test_versions_and_marker():
    assert build.clean_version("refs/tags/v1.12.0") == "1.12.0" and build.clean_version("1.12.0") == "1.12.0"
    with pytest.raises(SystemExit):
        build.clean_version("v1.12.0-beta")
    assert build.version_from_source() == jarvis.__version__
    assert build.marker("1.12.0", "mac") == {"kind": "installer", "version": "1.12.0", "platform": "mac"}


def test_the_mac_app_asks_for_the_microphone_properly():
    p = build.info_plist("1.12.0")
    assert p["CFBundleExecutable"] == "JARVIS" and p["CFBundleShortVersionString"] == "1.12.0"
    for k in ("NSMicrophoneUsageDescription", "NSCameraUsageDescription", "NSAppleEventsUsageDescription"):
        assert p[k]
    assert "exec ./runtime/bin/python3 -m jarvis voice" in build.MAC_LAUNCHER
    assert "\r" not in build.MAC_LAUNCHER


def test_the_installer_workflow_parses_and_says_what_it_builds():
    import yaml
    text = (ROOT / ".github/workflows/installers.yml").read_text(encoding="utf-8")
    wf = yaml.safe_load(text)
    on = wf[True]                                                     # yaml reads "on:" as True
    assert on["push"]["tags"] == ["v*"] and "workflow_dispatch" in on
    assert set(wf["jobs"]) == {"version", "windows", "mac", "publish"}
    assert wf["jobs"]["windows"]["runs-on"] == "windows-latest" and wf["jobs"]["mac"]["runs-on"] == "macos-latest"
    assert wf["permissions"] == {} and wf["jobs"]["publish"]["permissions"] == {"contents": "write"}
    for job in ("version", "windows", "mac"):
        assert wf["jobs"][job]["permissions"] == {"contents": "read"}
    head = text.split("name: installers")[0]
    assert "Windows" in head and "Mac" in head and "SHA256SUMS.txt" in head and "settings.cfg" in head
    assert "secrets." not in text                                     # only the built-in token
    # release.yml still makes the release from CHANGELOG.md on tags, untouched
    rel = yaml.safe_load((ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8"))
    assert rel[True]["push"]["tags"] == ["v*"] and "changelog_section.py" in str(rel)


def test_the_windows_installer_is_per_user_and_versioned():
    iss = (ROOT / "installer/windows/JARVIS.iss").read_text(encoding="utf-8")
    assert "PrivilegesRequired=lowest" in iss and r"{localappdata}\Programs\JARVIS" in iss
    assert '#define VerDir "{app}\\" + AppVersion' in iss and "OutputBaseFilename=JARVIS-Setup-{#AppVersion}" in iss
    assert installer.WINDOWS_ASSET.match("JARVIS-Setup-1.12.0.exe") and installer.MAC_ASSET.match("JARVIS-1.12.0-mac.dmg")
    assert "-m jarvis voice" in iss


def test_first_launch_steps_are_written_down():
    doc = (ROOT / "docs/INSTALL.md").read_text(encoding="utf-8")
    assert "More info" in doc and "Run anyway" in doc and "Open Anyway" in doc and "API key" in doc
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "docs/INSTALL.md" in readme
    assert "Open Anyway" in (ROOT / "installer/mac/FIRST LAUNCH.txt").read_text(encoding="utf-8")
