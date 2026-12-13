"""`python -m jarvis doctor`: what JARVIS's brain is really connected to.

Answers from what actually started (idea from github.com/ethanplusai/jarvis): each tool server's
status, how many tools it brings, and what they cost in context on every turn. Also the
connector allowlist (JARVIS_CONNECTORS), so the user's accounts are only connected on purpose.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import time

from .privacy import redact

CLAUDEAI_SCOPES = ("claudeai",)


from .policy import connectors_allowed  # noqa: E402  (shared with the safety rules)


def is_connector(server: dict) -> bool:
    cfg = server.get("config") or {}
    return server.get("scope") in CLAUDEAI_SCOPES or cfg.get("type") == "claudeai-proxy" \
        or server.get("name", "").lower().startswith(("claude.ai", "claude_ai"))


async def apply_connector_allowlist(client, servers: list[dict], log=print) -> list[str]:
    """Make the claude.ai connectors match JARVIS_CONNECTORS: switch off the ones the user hasn't
    chosen and back on the chosen ones that are off. Returns the names that end up off.

    The CLI saves these switches per working folder in ~/.claude.json, which is why JARVIS's Claude
    runs in JARVIS's own data folder: the user's other projects are never affected."""
    off = []
    for s in servers:
        if not is_connector(s):
            continue
        name, status, want = s["name"], s.get("status"), connectors_allowed(s["name"])
        try:
            if not want and status != "disabled":
                await client.toggle_mcp_server(name, False)
            elif want and status == "disabled":
                await client.toggle_mcp_server(name, True)
        except Exception as exc:   # e.g. 'needs-auth'; not fatal: policy.py still gates every call
            log(f"couldn't switch {name} {'on' if want else 'off'}: {redact(exc)}")
        if not want:
            off.append(name)
    return off


async def wait_until_listed(client, timeout: float = 10.0, grace: float = 3.0) -> list[dict]:
    """Right after connect() the server list is empty; JARVIS's own server appears first and the
    claude.ai connectors arrive together a moment later (measured: ~0.2 s after). Wait for the
    connectors, but only `grace` seconds past JARVIS's server, so someone with none isn't kept waiting.
    Late arrivals are still caught by enforce-before-each-turn and by policy.py."""
    end = time.monotonic() + timeout
    seen_jarvis = None
    while True:
        servers = (await client.get_mcp_status()).get("mcpServers", [])
        now = time.monotonic()
        if any(s.get("name") == "jarvis" for s in servers) and seen_jarvis is None:
            seen_jarvis = now
        if any(is_connector(s) for s in servers) or now > end or \
                (seen_jarvis is not None and now - seen_jarvis > grace):
            return servers
        await asyncio.sleep(0.2)


async def wait_for_servers(client, timeout: float = 60.0) -> list[dict]:
    """Poll until no server is still 'pending' (Windows-MCP can take a while on first start)."""
    end = time.monotonic() + timeout
    while True:
        servers = (await client.get_mcp_status()).get("mcpServers", [])
        if not any(s.get("status") == "pending" for s in servers) or time.monotonic() > end:
            return servers
        await asyncio.sleep(1.0)


def summarize(servers: list[dict], usage: dict | None) -> list[dict]:
    """[{name, status, kind, tools, tokens, error}] — no URLs or secrets."""
    tokens: dict[str, int] = {}
    for t in (usage or {}).get("mcpTools", []) or []:
        if t.get("isLoaded", True):
            tokens[t.get("serverName", "")] = tokens.get(t.get("serverName", ""), 0) + int(t.get("tokens") or 0)
    out = []
    for s in servers:
        err = s.get("error")
        if s.get("name") == "windows" and s.get("status") == "failed":
            from .desktop import explain
            err = explain(err)
        out.append({
            "name": s.get("name", "?"),
            "status": s.get("status", "?"),
            "kind": "your account (claude.ai connector)" if is_connector(s) else
                    "JARVIS" if s.get("name") == "jarvis" else
                    "desktop control" if s.get("name") == "windows" else (s.get("scope") or "other"),
            "tools": len(s.get("tools") or []),
            "tokens": tokens.get(s.get("name", ""), 0),
            "error": redact(err)[:160] if err else "",
        })
    return out


def format_report(rows: list[dict], usage: dict | None) -> str:
    lines = []
    for r in rows:
        tok = f", ~{r['tokens']:,} tokens/turn" if r["tokens"] else ""
        err = f" - {r['error']}" if r["error"] else ""
        lines.append(f"  {r['status']:<10} {r['name']:<28} {r['tools']:>3} tools{tok}  [{r['kind']}]{err}")
    if usage:
        lines.append(context_line(usage))
    return "\n".join(lines)


def context_line(usage: dict) -> str:
    cats = {c.get("name"): c.get("tokens", 0) for c in usage.get("categories") or []}
    total, cap = usage.get("totalTokens", 0), usage.get("rawMaxTokens") or usage.get("maxTokens") or 0
    pct = 100 * total / cap if cap else 0
    return (f"  Context before you say anything: {total:,} tokens "
            f"({pct:.1f}% of {cap:,}); tools from servers "
            f"{cats.get('MCP tools', 0):,}; model {usage.get('model', '?')}")


async def _usage(client) -> dict | None:
    try:
        return await client.get_context_usage()
    except Exception:
        return None


def claude_account() -> str:
    from .setup_wizard import claude_cli
    cli = claude_cli()
    if not cli:
        return "Claude engine: NOT FOUND (reinstall requirements)"
    try:
        ver = subprocess.run([cli, "--version"], capture_output=True, text=True, timeout=60).stdout.strip()
        st = json.loads(subprocess.run([cli, "auth", "status", "--json"], capture_output=True,
                                       text=True, timeout=60).stdout or "{}")
    except Exception as exc:
        return f"Claude engine: couldn't run it ({redact(exc)})"
    who = (f"signed in with your Claude account ({st.get('subscriptionType') or 'plan unknown'})"
           if st.get("loggedIn") and st.get("authMethod") == "claude.ai" else
           f"signed in via {st.get('authMethod')}" if st.get("loggedIn") else
           "NOT signed in - run: python -m jarvis login")
    return f"Claude engine: {ver or '?'}; {who}"


def quick_check(cfg, store, gather=None) -> str:
    """The same plain-words check as saying "Jarvis, check yourself" (jarvis/selfcheck.py), for when
    JARVIS isn't open: microphone and speakers plugged in, brain signed in, phone link, calendar."""
    from . import selfcheck
    from .prefs import Prefs
    try:
        prefs = Prefs(cfg.data_dir)
    except Exception:
        prefs = None
    results = (gather or selfcheck.gather)(prefs=prefs, cfg=cfg, store=store, running=False)
    return "Quick check (the same as saying \"Jarvis, check yourself\"):\n" + selfcheck.report(results)


def run(cfg, store) -> int:
    from .agent import Jarvis
    from .claude_env import api_key_warning, scrubbed_names

    print("JARVIS doctor\n")
    print(quick_check(cfg, store) + "\n")
    warn = api_key_warning()
    print(warn or "API key: none in use (good: JARVIS runs on your Claude account)")
    hidden = scrubbed_names()
    if hidden:
        print(f"Host settings that will be kept away from JARVIS's Claude: {len(hidden)} "
              f"({', '.join(hidden[:6])}{'...' if len(hidden) > 6 else ''})")
    from .claude_env import scrub_environ
    scrub_environ()            # so the account check below sees what JARVIS will see
    print(claude_account())
    allow = os.environ.get("JARVIS_CONNECTORS", "")
    print(f"Connectors you've chosen (JARVIS_CONNECTORS): {allow or 'none'}")
    print("\nStarting JARVIS's brain to see what loads (up to a minute)...")

    async def go():
        async with Jarvis(cfg, store, apply_allowlist=False) as j:
            await wait_until_listed(j.client)
            servers = await wait_for_servers(j.client)
            print("\nEverything that tried to load:")
            print(format_report(summarize(servers, None), await _usage(j.client)))
            avail = [s["name"] for s in servers if is_connector(s)]
            chosen = [n for n in avail if connectors_allowed(n)]
            print(f"\nYour claude.ai connectors found: {len(avail)}")
            print(f"Turned on for JARVIS: {', '.join(chosen) or 'none'}")
            await apply_connector_allowlist(j.client, servers)
            after = await wait_for_servers(j.client, timeout=20)
            print("\nWhat JARVIS actually uses:")
            print(format_report(summarize([s for s in after if s.get("status") != "disabled"], None),
                                await _usage(j.client)))
            if avail and not chosen:
                print("\nTo use some accounts, add e.g. JARVIS_CONNECTORS=Gmail, Google Drive to settings.cfg"
                      " (each adds tools to every turn; fewer is faster).")
            return 0 if all(s.get("status") == "connected" for s in after
                            if not is_connector(s) and s.get("status") != "disabled") else 1
    try:
        return asyncio.run(go())
    except Exception as exc:
        print(f"\nThe brain didn't start: {redact(exc)}")
        return 1
