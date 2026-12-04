"""What JARVIS may do on its own, and what it must ask you about first.

Reading, looking, opening and navigating: automatic.
Sending, posting, deleting, running commands, changing settings: JARVIS asks
"Shall I proceed?" and waits for a yes.
Money and trades: refused outright.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

ALLOW, CONFIRM, DENY = "allow", "confirm", "deny"

# JARVIS's own tools (school, memory, system helpers) that only read or are harmless
SAFE_OWN = {
    "sync_now", "briefing", "list_work", "list_courses", "course_overview", "search", "get_item",
    "read_material", "open_item", "mark_done", "reopen", "snooze", "set_reminder", "add_task",
    "remember", "recall", "forget_note", "system_status", "set_volume", "media", "open_url",
    "open_app", "now", "connections",
}

# Windows-MCP tools
WIN_SAFE = {"App", "Screenshot", "Snapshot", "Wait", "WaitFor", "Scrape", "DisplayInventory",
            "ControlStatus", "Notification", "Click", "Type", "Scroll", "Move", "Shortcut",
            "MultiSelect", "MultiEdit"}
WIN_CONFIRM = {"PowerShell", "Process", "Registry"}

READ_WORDS = re.compile(
    r"(^|_)(get|list|search|read|fetch|query|view|find|lookup|describe|status|whoami|"
    r"download|preview|screenshot|snapshot|inventory|metadata|permissions|revisions|"
    r"comments|profile|members|resolve)(_|$)", re.I)
WRITE_WORDS = re.compile(
    r"(send|reply|forward|post|publish|share|delete|trash|remove|archive|create|update|"
    r"write|edit|move|rename|upload|invite|schedule|cancel|label|mark|spam|purchase|pay|"
    r"transfer|order|submit|approve|merge|commit|deploy)", re.I)
MONEY = re.compile(r"(purchase|checkout|pay(ment)?|transfer|trade|buy|sell|order|wire|invoice)", re.I)

FS_READ_MODES = {"read", "list", "search", "info", "stat", "exists", "tree"}


def connectors_allowed(name: str, allow: str | None = None) -> bool:
    """JARVIS_CONNECTORS: comma list of claude.ai connector names the user chose ('Gmail, Google
    Drive'), 'all' for every connector, empty/unset for none. Matches both the CLI's display name
    ('claude.ai Google Drive') and the tool-id form ('claude_ai_Google_Drive'), ignoring case."""
    import os
    allow = os.environ.get("JARVIS_CONNECTORS", "") if allow is None else allow
    norm = lambda s: "".join(ch for ch in s.lower().replace("claude.ai", "").replace("claude_ai", "")
                             if ch.isalnum())
    wanted = {norm(a) for a in allow.split(",") if a.strip()}
    return "all" in wanted or norm(name) in wanted


@dataclass
class Decision:
    action: str
    reason: str = ""


def _split(tool: str) -> tuple[str, str]:
    """'mcp__server__Tool' -> ('server', 'Tool'); built-ins -> ('', name)."""
    if tool.startswith("mcp__"):
        parts = tool.split("__", 2)
        if len(parts) == 3:
            return parts[1], parts[2]
    return "", tool


def decide(tool: str, args: dict) -> Decision:
    server, name = _split(tool)
    blob = json.dumps(args, default=str)[:2000]

    if server == "jarvis":
        return Decision(ALLOW) if name in SAFE_OWN else Decision(CONFIRM, "unlisted JARVIS tool")

    if server == "windows":
        mode = str(args.get("mode") or "").lower()
        # App's launch_executable runs any program with any arguments (powershell.exe -c ...): a command.
        if name == "App" and mode not in ("", "launch", "switch", "resize"):
            return Decision(CONFIRM, f"run a program ({mode})")
        if name == "Process" and mode == "list":
            return Decision(ALLOW)
        if name in WIN_SAFE:
            return Decision(ALLOW)
        if name == "FileSystem":
            mode = str(args.get("mode") or args.get("action") or args.get("operation") or "").lower()
            if mode in FS_READ_MODES:
                return Decision(ALLOW)
            return Decision(CONFIRM, f"file change ({mode or 'unknown'})")
        if name == "Clipboard":
            return Decision(ALLOW)
        if name in WIN_CONFIRM:
            return Decision(CONFIRM, name)
        return Decision(CONFIRM, f"unrecognized desktop tool {name}")

    if name in ("WebSearch", "WebFetch"):
        return Decision(ALLOW)
    if name == "ToolSearch" and not server:
        # Only looks up which connector tools exist (so their full lists needn't ride along on every
        # turn); every tool it finds is still decided by the rules here when actually used.
        return Decision(ALLOW)

    # claude.ai connectors: only the ones the user switched on (backstop if one slips past the toggle)
    if server.startswith("claude_ai_") and not connectors_allowed(server):
        return Decision(DENY, f"{server.replace('claude_ai_', '').replace('_', ' ')} isn't switched on "
                              "for JARVIS (add it to JARVIS_CONNECTORS in settings.cfg).")

    # claude.ai connectors and any other MCP server
    if MONEY.search(name) and not READ_WORDS.search(name):
        return Decision(DENY, "JARVIS doesn't move money or place orders.")
    if READ_WORDS.search(name) and not WRITE_WORDS.search(name):
        return Decision(ALLOW)
    if WRITE_WORDS.search(name):
        return Decision(CONFIRM, name)
    if server:
        return Decision(CONFIRM, name)
    return Decision(DENY, f"{name} isn't enabled for JARVIS")


def describe(tool: str, args: dict) -> str:
    """Short, speakable description of an action that needs a yes."""
    server, name = _split(tool)
    app = server.replace("claude_ai_", "").replace("_", " ") if server else ""
    if server == "windows" and name == "PowerShell":
        cmd = str(args.get("command") or args.get("script") or "")
        return f"run a PowerShell command: {cmd[:160]}"
    if server == "windows" and name == "Process":
        what = "end" if str(args.get("mode")) == "kill" else (args.get("mode") or "manage")
        return f"{what} a process: {args.get('name') or args.get('pid') or ''}"
    if server == "windows" and name == "App":
        a = args.get("args")
        a = " ".join(a) if isinstance(a, list) else (a or "")
        return f"run a program: {args.get('executable') or args.get('name') or '?'} {a}"[:200].strip()
    if server == "windows" and name == "FileSystem":
        return f"{args.get('mode') or 'change'} {args.get('path') or args.get('source') or 'a file'}"
    words = re.sub(r"[_\-]+", " ", re.sub(r"^(slack|gmail|notion)[_\-]", "", name, flags=re.I)).strip()
    target = ""
    for k in ("to", "recipient", "channel", "channel_id", "title", "subject", "name", "path", "fileId", "id"):
        if args.get(k):
            target = f" ({k}: {str(args[k])[:60]})"
            break
    return f"{words} in {app}{target}" if app else f"{words}{target}"
