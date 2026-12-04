"""Stage 4: desktop control (Windows-MCP) on Windows."""
import asyncio
import sys

import pytest

from jarvis import desktop


def test_uv_files_live_in_jarvis_data_folder():
    """The Claude app is a packaged app: writes under AppData from inside it are redirected, so uv's
    Python must not live there (it broke Windows-MCP's start with a dangling shortcut)."""
    from pathlib import Path
    home = Path("C:/Users/someone/.jarvis")
    env = desktop.uv_env(home)
    for key in ("UV_PYTHON_INSTALL_DIR", "UV_TOOL_DIR", "UV_TOOL_BIN_DIR", "UV_CACHE_DIR"):
        assert env[key].startswith(str(home)) and "AppData" not in env[key]
    assert env["UV_PYTHON_PREFERENCE"] == "only-managed"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_server_prefers_preinstalled_exe(tmp_path, monkeypatch):
    """First start via uvx downloads Python 3.14 and times out ('Connection closed')."""
    monkeypatch.delenv("JARVIS_DESKTOP_CONTROL", raising=False)
    fallback = desktop.server_config(tmp_path)
    if fallback:                                  # uvx present in the venv
        assert fallback["args"][-1] == "serve" and "--python" in fallback["args"]
    exe = tmp_path / "uv" / "bin" / "windows-mcp.exe"
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    cfg = desktop.server_config(tmp_path)
    assert cfg["command"] == str(exe) and cfg["args"] == ["serve"]
    assert cfg["env"]["WINDOWS_MCP_EXCLUDE_TOOLS"] == "Registry"
    assert cfg["env"]["UV_TOOL_DIR"].startswith(str(tmp_path))


def test_desktop_control_can_be_switched_off(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DESKTOP_CONTROL", "0")
    assert desktop.server_config(tmp_path) is None


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_screen_state_runs():
    assert desktop.screen_state() in ("ok", "locked", "screen saver", "away")


@pytest.mark.parametrize("tool,args,expect", [
    # Windows-MCP's App gained launch_executable: any program, any arguments = a command
    ("App", {"mode": "launch_executable", "executable": "powershell.exe", "args": ["-c", "Remove-Item x"]}, "confirm"),
    ("App", {"mode": "launch", "name": "Spotify"}, "allow"),
    ("App", {"mode": "switch", "name": "Chrome"}, "allow"),
    ("App", {"name": "Notepad"}, "allow"),
    ("Process", {"mode": "list", "name": "ping"}, "allow"),       # a look, changes nothing
    ("Process", {"mode": "kill", "pid": 123}, "confirm"),
    ("Process", {}, "confirm"),
    ("FileSystem", {"mode": "delete", "path": "a.txt"}, "confirm"),
    ("Registry", {"mode": "get"}, "confirm"),
])
def test_desktop_policy_matches_windows_mcp_modes(tool, args, expect):
    from jarvis.policy import decide
    assert decide(f"mcp__windows__{tool}", args).action == expect


def test_confirm_wording_for_desktop_actions():
    from jarvis.policy import describe
    assert describe("mcp__windows__Process", {"mode": "kill", "pid": 42}) == "end a process: 42"
    d = describe("mcp__windows__App", {"mode": "launch_executable", "executable": "cmd.exe", "args": ["/c", "del x"]})
    assert d == "run a program: cmd.exe /c del x"


@pytest.mark.skipif(not desktop.installed_exe(desktop.Path.home() / ".jarvis"), reason="Windows-MCP not installed")
def test_every_installed_windows_mcp_tool_has_a_rule():
    """A new Windows-MCP tool must be looked at, not silently allowed (it falls to 'confirm')."""
    import re
    from jarvis.policy import WIN_CONFIRM, WIN_SAFE
    tools_dir = desktop.Path.home() / ".jarvis/uv/tools/windows-mcp/Lib/site-packages/windows_mcp/tools"
    names = set()
    for f in tools_dir.glob("*.py"):
        names |= set(re.findall(r'name="([A-Z][A-Za-z]+)"', f.read_text(encoding="utf-8")))
    known = WIN_SAFE | WIN_CONFIRM | {"FileSystem", "Clipboard"}
    assert names - known == set(), f"review these new desktop tools in policy.py: {names - known}"


def test_big_screenshots_fit(tmp_path):
    """'What's on my screen?' returned a >1 MB screenshot and killed the session (SDK default 1 MB)."""
    from jarvis.agent import build_options
    from jarvis.config import Config
    from jarvis.store import Store
    cfg = Config(timezone="America/Chicago", data_dir=tmp_path)
    cfg.materials_dir.mkdir(parents=True, exist_ok=True)
    opts = build_options(cfg, Store(cfg.db_path, cfg.timezone))
    assert opts.max_buffer_size >= 32 * 1024 * 1024


def test_failure_explained_in_plain_words():
    assert "screen saver is on" in desktop.explain("Connection closed", "screen saver")
    assert "screen is locked" in desktop.explain("Connection closed", "locked")
    assert desktop.explain("Connection closed", "ok") == "Connection closed"


class FakeClient:
    def __init__(self, status):
        self.status, self.reconnects = status, 0

    async def get_mcp_status(self):
        return {"mcpServers": [{"name": "jarvis", "status": "connected"},
                               {"name": "windows", "status": self.status}]}

    async def reconnect_mcp_server(self, name):
        assert name == "windows"
        self.reconnects += 1
        self.status = "connected"


def _jarvis(client):
    from jarvis.agent import Jarvis
    j = Jarvis.__new__(Jarvis)
    j.client, j.status, j._desktop_retry_at = client, {}, 0.0
    return j


def test_desktop_reconnects_once_screen_is_back():
    c = FakeClient("failed")
    j = _jarvis(c)
    assert asyncio.run(j.revive_desktop(screen_state=lambda: "screen saver")) is False
    assert c.reconnects == 0                     # pointless while the screen saver is on
    assert asyncio.run(j.revive_desktop(screen_state=lambda: "ok")) is True
    assert c.reconnects == 1 and j.status["rows"]


def test_desktop_retry_is_rate_limited_and_harmless():
    class Broken(FakeClient):
        async def reconnect_mcp_server(self, name):
            self.reconnects += 1
            raise RuntimeError("Connection closed")
    c = Broken("failed")
    j = _jarvis(c)
    assert asyncio.run(j.revive_desktop(screen_state=lambda: "ok")) is False
    assert asyncio.run(j.revive_desktop(screen_state=lambda: "ok")) is False
    assert c.reconnects == 1                     # not retried on every single turn


def test_connected_desktop_left_alone():
    c = FakeClient("connected")
    assert asyncio.run(_jarvis(c).revive_desktop(screen_state=lambda: "ok")) is True
    assert c.reconnects == 0
