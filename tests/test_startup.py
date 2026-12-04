"""Stage 7: the Startup-folder launcher really starts JARVIS (the old one never did)."""
import subprocess
import sys
import time

import pytest

from jarvis import setup_wizard as sw


@pytest.mark.skipif(sys.platform != "win32", reason="Windows launcher")
def test_launcher_runs_start_jarvis_even_with_spaces_in_the_path(tmp_path):
    root = tmp_path / "My Projects" / "JARVIS"
    root.mkdir(parents=True)
    marker = root / "started.txt"
    (root / "Start JARVIS.bat").write_bytes(f'@echo off\r\necho ok> "{marker}"\r\nexit\r\n'.encode())
    launcher = tmp_path / "JARVIS.bat"
    launcher.write_bytes(sw.startup_script(root).encode())
    subprocess.run(["cmd", "/c", str(launcher)], timeout=30, capture_output=True)
    for _ in range(50):
        if marker.exists():
            break
        time.sleep(0.1)
    assert marker.exists(), "the launcher did not start Start JARVIS.bat"


def test_on_off_status_and_the_old_broken_launcher(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert sw.startup_status() == "off"
    sf = sw.set_startup(True)
    assert sf.name == "JARVIS.bat" and "Startup" in str(sf.parent)
    assert sw.startup_status() == "on"
    assert b"\\\"" not in sf.read_bytes()              # no backslash-quotes: cmd can't read them
    sf.write_bytes(b'@echo off\r\nstart "JARVIS" /min cmd /c "\\"C:\\JARVIS\\Start JARVIS.bat\\""\r\n')
    assert sw.startup_status() == "outdated"
    sw.set_startup(False)
    assert sw.startup_status() == "off" and not sf.exists()


def test_start_jarvis_does_not_pause_when_already_running():
    bat = (sw.PROJECT_ROOT / "Start JARVIS.bat").read_bytes()
    assert b"if %errorlevel%==2 exit /b 0\r\nif errorlevel 1 pause" in bat
