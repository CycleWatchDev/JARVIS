"""Regression tests for bugs that only show up on Windows (found in the Stage 1 port)."""
import io
import json
import re
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
# Bytes that are valid UTF-8 but undecodable as cp1252 (0x81 inside "Á"), so a missing
# encoding="utf-8" crashes on Windows instead of silently passing.
NON_ASCII = "Álgebra → café"


def test_batch_files_have_crlf_line_endings():
    bats = list(ROOT.glob("*.bat"))
    assert bats
    for bat in bats:
        raw = bat.read_bytes()
        assert re.search(rb"(?<!\r)\n", raw) is None, f"{bat.name} has bare LF line endings"


def test_write_env_keeps_non_ascii_text(tmp_path):
    from jarvis.setup_wizard import write_env
    p = tmp_path / "settings.cfg"
    p.write_bytes(f"# {NON_ASCII}\nJARVIS_ADDRESS=sir\n".encode("utf-8"))
    write_env(p, {"JARVIS_ADDRESS": "Señor"})
    assert p.read_bytes().decode("utf-8").splitlines() == [f"# {NON_ASCII}", "JARVIS_ADDRESS=Señor"]


def test_claude_desktop_config_with_non_ascii(tmp_path):
    from jarvis.setup_wizard import add_to_claude_desktop
    c = tmp_path / "claude_desktop_config.json"
    c.write_bytes(json.dumps({"note": NON_ASCII}, ensure_ascii=False).encode("utf-8"))
    add_to_claude_desktop(c, "C:/py.exe", tmp_path / "settings.cfg")
    d = json.loads(c.read_bytes().decode("utf-8"))
    assert d["note"] == NON_ASCII and "jarvis-school" in d["mcpServers"]


def test_material_text_files_read_as_utf8(tmp_path):
    from jarvis.materials import extract_text
    f = tmp_path / "notes.txt"
    f.write_bytes(NON_ASCII.encode("utf-8"))
    assert extract_text(f) == NON_ASCII


def test_console_output_survives_emoji_on_cp1252():
    from jarvis.__main__ import utf8_console
    buf = io.BytesIO()
    out = io.TextIOWrapper(buf, encoding="cp1252")
    utf8_console([out])
    print("📚 Bio test", file=out)
    out.flush()
    assert buf.getvalue().decode("utf-8").startswith("📚 Bio test")


def test_timezone_database_available():
    # Windows has no system tz database; zoneinfo needs the tzdata package.
    assert ZoneInfo("America/Chicago").key == "America/Chicago"
    reqs = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    assert re.search(r"^tzdata", reqs, re.M)


def test_sdk_pinned_to_release_with_windows_wheel():
    reqs = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    m = re.search(r"^claude-agent-sdk>=0\.2\.(\d+)", reqs, re.M)
    assert m and int(m.group(1)) >= 189


def test_settings_file_is_never_committed():
    ignored = (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "settings.cfg" in ignored and ".env" in ignored
