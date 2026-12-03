"""The environment JARVIS's Claude engine starts with.

Two dangers this prevents (idea from github.com/ethanplusai/jarvis):
1. Billing switch: the Claude CLI silently prefers an inherited ANTHROPIC_API_KEY over the user's
   Claude account login, while `claude auth status` keeps saying "logged in". JARVIS runs on the
   user's Claude subscription, so any API key is removed unless JARVIS_USE_API_KEY=1.
2. Borrowed identity: started from inside the Claude app or Claude Code, the process inherits that
   host's session variables (CLAUDE_CODE_*, ANTHROPIC_BASE_URL, messaging tokens, and
   CLAUDE_AGENT_SDK_MCP_NO_PREFIX, which renames tools and would bypass policy.py's rules).
   The SDK can add variables for the child but can't remove inherited ones, so they're removed
   from this process before Claude starts.
"""
from __future__ import annotations

import os

# a user's own settings are respected: config folder, and the Git Bash path Claude Code uses on Windows
KEEP = {"CLAUDE_CONFIG_DIR", "CLAUDE_CODE_GIT_BASH_PATH"}


def scrubbed_names(environ: dict | None = None, use_api_key: bool | None = None) -> list[str]:
    env = os.environ if environ is None else environ
    if use_api_key is None:
        use_api_key = env.get("JARVIS_USE_API_KEY") == "1"
    out = []
    for k in env:
        up = k.upper()
        if up in KEEP:
            continue
        if up == "ANTHROPIC_API_KEY" and use_api_key:
            continue
        if up.startswith(("ANTHROPIC_", "CLAUDE")):
            out.append(k)
    return sorted(out)


def scrub_environ(environ: dict | None = None, use_api_key: bool | None = None) -> list[str]:
    """Remove the variables above. Returns their names (never their values) for the doctor report."""
    env = os.environ if environ is None else environ
    names = scrubbed_names(env, use_api_key)
    for k in names:
        env.pop(k, None)
    return names


def api_key_warning(environ: dict | None = None) -> str | None:
    env = os.environ if environ is None else environ
    if env.get("ANTHROPIC_API_KEY") and env.get("JARVIS_USE_API_KEY") != "1":
        return ("An ANTHROPIC_API_KEY is set on this computer. JARVIS ignores it and uses your Claude "
                "account login (set JARVIS_USE_API_KEY=1 to bill the key instead).")
    return None
