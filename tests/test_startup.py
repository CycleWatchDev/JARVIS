"""Starting with Windows: a Startup-folder shortcut to the JARVIS app (no console window)."""
import sys

import pytest

from jarvis import setup_wizard as sw


@pytest.fixture
def fake_shortcuts(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    from jarvis.app import icon
    made = []

    def make_shortcut(lnk, ico):
        lnk.parent.mkdir(parents=True, exist_ok=True)
        lnk.write_text("shortcut")
        made.append(lnk)
    monkeypatch.setattr(icon, "make_shortcut", make_shortcut)
    monkeypatch.setattr(icon, "ensure_icon", lambda data_dir=None: tmp_path / "jarvis.ico")
    return made


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows Startup folder")
def test_on_off_and_status(fake_shortcuts):
    assert sw.startup_status() == "off"
    sf = sw.set_startup(True)
    assert sf.name == "JARVIS.lnk" and sf.parent.name == "Startup" and fake_shortcuts == [sf]
    assert sw.startup_status() == "on"
    sw.set_startup(False)
    assert sw.startup_status() == "off" and not sf.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows Startup folder")
def test_the_old_console_launcher_is_replaced(fake_shortcuts):
    old = sw.old_startup_file()
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_bytes(b'@echo off\r\nstart "JARVIS" /min "C:\\JARVIS\\Start JARVIS.bat"\r\n')
    assert sw.startup_status() == "outdated"
    sw.set_startup(True)
    assert not old.exists() and sw.startup_status() == "on"


@pytest.mark.skipif(sys.platform != "win32", reason="the Windows Startup folder")
def test_the_startup_shortcut_opens_the_app_without_a_console(tmp_path, monkeypatch):
    from jarvis.app import icon
    ran = []
    monkeypatch.setattr(icon.subprocess, "run", lambda cmd, **k: ran.append(cmd[-1]))
    monkeypatch.setattr(icon, "_set_app_id", lambda lnk: None)
    icon.make_shortcut(tmp_path / "Startup" / "JARVIS.lnk", tmp_path / "jarvis.ico")
    assert "pythonw.exe" in ran[0] and "'-m jarvis voice'" in ran[0]


def test_start_jarvis_does_not_pause_when_already_running():
    bat = (sw.PROJECT_ROOT / "Start JARVIS.bat").read_bytes()
    assert b"if %errorlevel%==2 exit /b 0\r\nif errorlevel 1 pause" in bat
