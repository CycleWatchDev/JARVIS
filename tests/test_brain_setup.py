"""Stage 3: JARVIS's Claude runs on the user's account, isolated from host settings, with only the
connectors the user chose."""
import asyncio

import pytest

from jarvis.claude_env import api_key_warning, scrub_environ, scrubbed_names
from jarvis.doctor import apply_connector_allowlist, connectors_allowed, is_connector

HOST_ENV = {
    "PATH": "C:\\Windows", "USERPROFILE": "C:\\Users\\x",
    "ANTHROPIC_API_KEY": "sk-ant-test", "ANTHROPIC_BASE_URL": "http://localhost:1234",
    "CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "abc", "CLAUDE_CODE_MESSAGING_TOKEN": "tok",
    "CLAUDE_AGENT_SDK_MCP_NO_PREFIX": "1", "CLAUDE_PID": "42",
    "CLAUDE_CONFIG_DIR": "D:\\claude", "CLAUDE_CODE_GIT_BASH_PATH": "C:\\Git\\bin\\bash.exe",
    "JARVIS_ADDRESS": "sir",
}


def test_scrub_removes_api_key_and_host_session_vars():
    env = dict(HOST_ENV)
    removed = scrub_environ(env, use_api_key=False)
    assert "ANTHROPIC_API_KEY" in removed and "CLAUDE_AGENT_SDK_MCP_NO_PREFIX" in removed
    assert not any(k.startswith(("ANTHROPIC_", "CLAUDECODE", "CLAUDE_CODE_SESSION", "CLAUDE_PID")) for k in env)
    # the user's own choices and everything else survive
    for k in ("PATH", "USERPROFILE", "CLAUDE_CONFIG_DIR", "CLAUDE_CODE_GIT_BASH_PATH", "JARVIS_ADDRESS"):
        assert k in env


def test_api_key_kept_only_when_user_opts_in():
    env = dict(HOST_ENV, JARVIS_USE_API_KEY="1")
    assert "ANTHROPIC_API_KEY" not in scrubbed_names(env)
    assert api_key_warning(env) is None
    assert "ignores it" in api_key_warning(dict(HOST_ENV))


def test_scrub_never_reports_values():
    assert all("sk-ant" not in n and "tok" != n for n in scrub_environ(dict(HOST_ENV), use_api_key=False))


def test_connector_allowlist_matching():
    assert connectors_allowed("claude.ai Gmail", "Gmail, Google Drive")
    assert connectors_allowed("claude.ai Google Drive", "google drive")
    assert not connectors_allowed("claude.ai Slack", "Gmail")
    assert not connectors_allowed("claude.ai Gmail", "")          # opt-in: nothing by default
    assert connectors_allowed("claude.ai Notion", "all")


def test_allowlist_switches_off_unchosen_connectors(monkeypatch):
    monkeypatch.setenv("JARVIS_CONNECTORS", "Gmail")
    toggled = []

    class Client:
        async def toggle_mcp_server(self, name, enabled):
            toggled.append((name, enabled))

    servers = [{"name": "jarvis", "status": "connected", "config": {"type": "sdk"}},
               {"name": "windows", "status": "connected", "config": {"type": "stdio"}},
               {"name": "claude.ai Gmail", "status": "disabled", "scope": "claudeai"},   # chosen, was off
               {"name": "claude.ai Slack", "status": "pending", "scope": "claudeai"},
               {"name": "claude.ai Notion", "status": "connected", "config": {"type": "claudeai-proxy"}},
               {"name": "claude.ai Figma", "status": "disabled", "scope": "claudeai"}]   # already off
    assert [is_connector(s) for s in servers] == [False, False, True, True, True, True]
    off = asyncio.run(apply_connector_allowlist(Client(), servers, log=lambda *a: None))
    assert off == ["claude.ai Slack", "claude.ai Notion", "claude.ai Figma"]
    assert toggled == [("claude.ai Gmail", True), ("claude.ai Slack", False), ("claude.ai Notion", False)]


def test_allowlist_waits_for_connectors_to_be_listed():
    """Right after connect() the list is empty; applying the allowlist then did nothing (Stage 3 bug)."""
    from jarvis.doctor import wait_until_listed
    replies = iter([[], [], [{"name": "jarvis"}, {"name": "claude.ai Gmail", "scope": "claudeai"}]])

    class Client:
        async def get_mcp_status(self):
            return {"mcpServers": next(replies)}

    got = asyncio.run(wait_until_listed(Client(), timeout=5))
    assert [s["name"] for s in got] == ["jarvis", "claude.ai Gmail"]


def test_toggle_failure_is_not_fatal(monkeypatch):
    monkeypatch.setenv("JARVIS_CONNECTORS", "Canva")

    class Client:
        async def toggle_mcp_server(self, name, enabled):
            raise RuntimeError("Server status: needs-auth")

    logs = []
    off = asyncio.run(apply_connector_allowlist(
        Client(), [{"name": "claude.ai Canva", "status": "disabled", "scope": "claudeai"}], log=logs.append))
    assert off == [] and "needs-auth" in logs[0]


def test_brain_is_isolated_from_users_claude_settings(tmp_path):
    from jarvis.agent import build_options
    from jarvis.config import Config
    from jarvis.store import Store
    cfg = Config(timezone="America/Chicago", data_dir=tmp_path)
    cfg.materials_dir.mkdir(parents=True, exist_ok=True)
    opts = build_options(cfg, Store(cfg.db_path, cfg.timezone))
    assert opts.setting_sources == [] and opts.skills == []   # no ~/.claude permission rules or hooks
    assert opts.cwd == str(tmp_path)
    assert opts.permission_mode == "default" and opts.can_use_tool is not None


def test_connections_tool_reports_status():
    from jarvis.agent import connections_tool
    status = {}
    t = connections_tool(status)
    run = lambda: asyncio.run(t.handler({}))["content"][0]["text"]
    assert "starting up" in run()
    status["rows"] = [{"name": "jarvis", "status": "connected", "kind": "JARVIS", "tools": 24,
                       "tokens": 0, "error": ""}]
    status["switched_off"] = ["claude.ai Slack"]
    out = run()
    assert "jarvis" in out and "24 tools" in out and "claude.ai Slack" in out


def test_tool_search_stays_on(tmp_path):
    """Without the built-in ToolSearch tool the engine loads every connector's full tool list on every
    turn: ~409k tokens with all connectors on, vs ~11k with it (measured 2026-12-03)."""
    from jarvis.agent import build_options
    from jarvis.config import Config
    from jarvis.policy import ALLOW, decide
    from jarvis.store import Store
    cfg = Config(timezone="America/Chicago", data_dir=tmp_path)
    cfg.materials_dir.mkdir(parents=True, exist_ok=True)
    opts = build_options(cfg, Store(cfg.db_path, cfg.timezone))
    assert "ToolSearch" in opts.tools and "Bash" not in opts.tools
    assert (opts.env or {}).get("ENABLE_TOOL_SEARCH") != "false"
    assert decide("ToolSearch", {"query": "gmail"}).action == ALLOW
    assert decide("mcp__evil__ToolSearch", {}).action != ALLOW     # only the built-in one


def test_own_and_desktop_tools_are_never_hidden_behind_tool_search(tmp_path, monkeypatch):
    """Measured 2026-12-03: with JARVIS's own tools deferred, every request first spent 1-3 s on a
    ToolSearch round trip ('what time is it?' 4.6 s -> 2.0 s once they are always loaded)."""
    from jarvis import agent
    from jarvis.config import Config
    from jarvis.store import Store
    monkeypatch.setattr(agent, "_windows_mcp_server",
                        lambda cfg: {"type": "stdio", "command": "windows-mcp.exe", "args": ["serve"]})
    cfg = Config(timezone="America/Chicago", data_dir=tmp_path)
    cfg.materials_dir.mkdir(parents=True, exist_ok=True)
    opts = agent.build_options(cfg, Store(cfg.db_path, cfg.timezone))
    assert opts.mcp_servers["jarvis"]["alwaysLoad"] is True
    assert opts.mcp_servers["jarvis"]["type"] == "sdk"
    assert opts.mcp_servers["windows"]["alwaysLoad"] is True
    assert "ToolSearch" in opts.tools                  # connectors stay deferred


@pytest.mark.parametrize("value,expected", [("low", "low"), ("HIGH", "high"), ("", None), ("fast", None)])
def test_effort_setting(monkeypatch, tmp_path, value, expected):
    from jarvis.config import Config
    monkeypatch.setenv("JARVIS_EFFORT", value)
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    assert Config.load(env_file=tmp_path / "none.cfg").effort == expected
