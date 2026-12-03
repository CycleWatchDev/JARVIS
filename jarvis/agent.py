"""The JARVIS agent: Claude (Agent SDK) + school tools + system tools + Windows control + your connectors."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path
from typing import Annotated, AsyncIterator

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    TextBlock,
    ToolUseBlock,
    create_sdk_mcp_server,
    tool,
)

from .config import Config
from .materials import read_material
from .sources.schoology_api import SchoologyClient
from .store import Store, utcnow
from .sync import make_client, sync_all
from .tasks import Planner

SERVER = "jarvis"


def _text(s: str) -> dict:
    return {"content": [{"type": "text", "text": s}]}


def _err(s: str) -> dict:
    return {"content": [{"type": "text", "text": s}], "is_error": True}


def build_tools(cfg: Config, store: Store, client: SchoologyClient | None = None,
                opener=webbrowser.open):
    planner = Planner(store)
    if client is None and cfg.has_api:
        client = make_client(cfg)

    def parse_when(s: str | None) -> datetime | None:
        """Accepts 'YYYY-MM-DD', 'YYYY-MM-DD HH:MM', or 'in 3 hours' / 'in 2 days'."""
        if not s:
            return None
        s = s.strip().lower()
        if s.startswith("in "):
            n, unit = s[3:].split(" ", 1)
            mins = {"minute": 1, "hour": 60, "day": 1440}[unit.rstrip("s").strip()]
            return utcnow() + timedelta(minutes=int(n) * mins)
        local = s if len(s) > 10 else s + " 23:59:00"
        if len(local) == 16:
            local += ":00"
        return store.local_to_utc(local, False)

    @tool("sync_now", "Pull the latest from Schoology and all calendars right now.", {})
    async def sync_now(args):
        rep = await asyncio.to_thread(sync_all, cfg, store, client)
        return _text(json.dumps(rep, indent=1, default=str))

    @tool("briefing", "Full status: overdue, today, tomorrow, rest of week, big tests/projects, "
          "and anything new since the last briefing.", {})
    async def briefing(args):
        return _text(planner.briefing())

    @tool("list_work", "List work and events in a time range.", {
        "range": Annotated[str, "overdue | today | tomorrow | week | next_week | month | all"],
        "course": Annotated[str, "optional course name filter, partial ok; empty for all"],
    })
    async def list_work(args):
        rng = args.get("range") or "week"
        items = planner.named_range(rng, args.get("course") or None)
        return _text(f"{rng.upper()} ({len(items)} items)\n" + planner.format(items))

    @tool("list_courses", "List all enrolled courses.", {})
    async def list_courses(args):
        cs = store.courses()
        if not cs:
            return _text("No courses stored (API not configured or not synced yet).")
        return _text("\n".join(f"- {c['title']} (id {c['id']})" for c in cs))

    @tool("course_overview", "Everything for one course: upcoming, overdue, materials by folder, "
          "recent announcements and grades.", {"course": str})
    async def course_overview(args):
        ov = planner.course_overview(args["course"])
        out = [f"UPCOMING:\n{planner.format(ov['upcoming'], 'None.')}",
               f"OVERDUE:\n{planner.format(ov['overdue'], 'None.')}"]
        if ov["recent_grades"]:
            out.append("RECENT GRADES:\n" + "\n".join(
                f"- {g['title']}: {g.get('grade')}" for g in ov["recent_grades"]))
        if ov["announcements"]:
            out.append("ANNOUNCEMENTS:\n" + "\n".join(
                f"- {a['title']} (id: {a['uid']})" for a in ov["announcements"]))
        if ov["materials"]:
            out.append(f"MATERIALS ({len(ov['materials'])}):\n" + "\n".join(
                f"- {(m['meta'].get('folder_path') + ' / ') if m['meta'].get('folder_path') else ''}"
                f"{m['title']} [{m['meta'].get('material_type')}] (id: {m['uid']})"
                for m in ov["materials"][:150]))
        return _text("\n\n".join(out))

    @tool("search", "Search titles, descriptions, courses and materials.", {"query": str})
    async def search(args):
        items = planner.search(args["query"])
        if not items:
            return _text("No matches.")
        return _text("\n".join(f"[{i['kind']}] " + planner.line(i) for i in items))

    @tool("get_item", "Full details for one item (id from other tools, or a title).", {"id": str})
    async def get_item(args):
        it = store.find(args["id"])
        return _text(planner.detail(it)) if it else _err("Not found.")

    @tool("read_material", "Load the actual content of an assignment or material: body text plus "
          "downloaded attachments (PDF/DOCX/PPTX) as text.", {"id": str})
    async def read_material_tool(args):
        it = store.find(args["id"])
        if not it:
            return _err("Not found.")
        res = await asyncio.to_thread(read_material, it, client, cfg.materials_dir)
        parts = [planner.detail(it)]
        if res["text"]:
            parts.append("CONTENT:\n" + res["text"])
        if res["links"]:
            parts.append("LINKS:\n" + "\n".join(f"- {l['title']}: {l['url']}" for l in res["links"]))
        if res["files"]:
            parts.append("SAVED FILES:\n" + "\n".join(res["files"]))
        if res["notes"]:
            parts.append("NOTES:\n" + "\n".join(res["notes"]))
        return _text("\n\n".join(parts))

    @tool("open_item", "Open an item on screen: its Schoology page, or a downloaded file.", {
        "id": str,
        "target": Annotated[str, "'page' (default) or 'file' to open the first downloaded attachment"],
    })
    async def open_item(args):
        it = store.find(args["id"])
        if not it:
            return _err("Not found.")
        if (args.get("target") or "page") == "file":
            res = await asyncio.to_thread(read_material, it, client, cfg.materials_dir)
            if res["files"]:
                opener(Path(res["files"][0]).resolve().as_uri())
                return _text(f"Opened {res['files'][0]}")
            return _err("No downloadable file on this item; try target='page'.")
        if not it.get("url"):
            return _err("This item has no link.")
        opener(it["url"])
        return _text(f"Opened {it['title']}: {it['url']}")

    @tool("mark_done", "Mark an item finished (only when the student says it's done).", {"id": str})
    async def mark_done(args):
        it = store.find(args["id"])
        if not it:
            return _err("Not found.")
        store.set_status(it["uid"], "done")
        return _text(f"Marked done: {it['title']}")

    @tool("reopen", "Mark an item as not done.", {"id": str})
    async def reopen(args):
        it = store.find(args["id"])
        if not it:
            return _err("Not found.")
        store.set_status(it["uid"], "open")
        return _text(f"Reopened: {it['title']}")

    @tool("snooze", "Hide an item from lists until a time.", {
        "id": str, "until": Annotated[str, "'in 3 hours', 'in 1 day', or 'YYYY-MM-DD HH:MM' local"]})
    async def snooze(args):
        it = store.find(args["id"])
        when = parse_when(args.get("until"))
        if not it or not when:
            return _err("Need a valid id and time.")
        store.snooze(it["uid"], when)
        return _text(f"Snoozed {it['title']} until {store.to_local(when):%a %b %d %I:%M %p}")

    @tool("set_reminder", "Schedule a reminder (optionally tied to an item).", {
        "id": Annotated[str, "item id or title; empty for a free-form reminder"],
        "when": Annotated[str, "'in 2 hours', 'YYYY-MM-DD HH:MM' local"],
        "note": Annotated[str, "what to say"],
    })
    async def set_reminder(args):
        when = parse_when(args.get("when"))
        if not when:
            return _err("Couldn't read that time.")
        it = store.find(args["id"]) if args.get("id") else None
        store.add_custom_reminder(it["uid"] if it else "", when, args.get("note") or (it or {}).get("title", ""))
        return _text(f"Reminder set for {store.to_local(when):%a %b %d %I:%M %p}.")

    @tool("add_task", "Add a personal task (not from Schoology).", {
        "title": str,
        "due": Annotated[str, "'YYYY-MM-DD' or 'YYYY-MM-DD HH:MM' local, or empty"],
        "course": Annotated[str, "optional course name"],
        "notes": Annotated[str, "optional"],
    })
    async def add_task(args):
        due = (args.get("due") or "").strip() or None
        if due and len(due) == 16:
            due += ":00"
        it = store.add_task(args["title"], due, args.get("course") or None, args.get("notes") or "")
        return _text(f"Added: {planner.line(it)}")

    tools = [sync_now, briefing, list_work, list_courses, course_overview, search, get_item,
             read_material_tool, open_item, mark_done, reopen, snooze, set_reminder, add_task]
    return tools


def _windows_mcp_server(cfg: Config) -> dict | None:
    """Windows-MCP: app launching, clicking, typing, screen reading, files, PowerShell."""
    if sys.platform != "win32" or os.environ.get("JARVIS_DESKTOP_CONTROL", "1") == "0":
        return None
    scripts = Path(sys.executable).parent
    uvx = scripts / "uvx.exe"
    cmd = str(uvx) if uvx.exists() else (shutil.which("uvx") or "")
    if not cmd:
        return None
    return {
        "type": "stdio",
        "command": cmd,
        "args": ["--python", "3.14", "windows-mcp", "serve"],
        "env": {"ANONYMIZED_TELEMETRY": "false", "WINDOWS_MCP_EXCLUDE_TOOLS": "Registry"},
    }


def persona_text(cfg: Config, store: Store) -> str:
    path = cfg.persona_file or Path(__file__).resolve().parent.parent / "persona.md"
    text = path.read_text(encoding="utf-8") if path.exists() else "You are JARVIS."
    address = os.environ.get("JARVIS_ADDRESS", "sir")
    text = text.replace("{address}", address)
    name = store.kv_get("student_name")
    return (text + f"\n\nUser: {name or 'the laptop owner'}. Time zone: {cfg.timezone}. "
            "School item ids look like 'sgy:assignment:123'; pass them to tools exactly.")


def activity_label(tool: str, args: dict) -> str:
    """'mcp__windows__App' {'name': 'Spotify'} -> 'App: Spotify' for the HUD activity line."""
    name = tool.split("__")[-1]
    detail = ""
    for k in ("name", "query", "range", "course", "url", "command", "text", "id", "path"):
        if isinstance(args, dict) and args.get(k):
            detail = str(args[k])
            break
    return f"{name}: {detail}"[:60] if detail else name


class Confirmer:
    """How JARVIS asks 'Shall I proceed?'. Voice mode replaces .ask with a spoken version."""

    async def ask(self, description: str) -> bool:
        def _q():
            try:
                return input(f"\n  JARVIS wants to {description}\n  Allow? [y/N] ").strip().lower()
            except EOFError:
                return ""
        return (await asyncio.to_thread(_q)).startswith("y")


def make_permission_handler(confirmer: Confirmer, log=print):
    from claude_agent_sdk import PermissionResultAllow, PermissionResultDeny
    from .policy import ALLOW, CONFIRM, decide, describe

    async def can_use_tool(tool_name: str, tool_input: dict, context):
        d = decide(tool_name, tool_input)
        if d.action == ALLOW:
            return PermissionResultAllow()
        if d.action == CONFIRM:
            desc = describe(tool_name, tool_input)
            ok = await confirmer.ask(desc)
            log(f"[{'approved' if ok else 'declined'}] {desc}")
            if ok:
                return PermissionResultAllow()
            return PermissionResultDeny(message="The user declined. Don't retry; ask what they'd like instead.")
        return PermissionResultDeny(message=d.reason or "Not permitted.")

    return can_use_tool


def build_options(cfg: Config, store: Store, client: SchoologyClient | None = None,
                  confirmer: Confirmer | None = None) -> ClaudeAgentOptions:
    from .systools import build_system_tools
    tools = build_tools(cfg, store, client) + build_system_tools(store)
    servers: dict = {SERVER: create_sdk_mcp_server(name=SERVER, version="2.0.0", tools=tools)}
    win = _windows_mcp_server(cfg)
    if win:
        servers["windows"] = win
    return ClaudeAgentOptions(
        system_prompt=persona_text(cfg, store),
        mcp_servers=servers,
        tools=["WebSearch", "WebFetch"],            # no raw shell; PowerShell goes through Windows-MCP + a yes
        permission_mode="default",
        can_use_tool=make_permission_handler(confirmer or Confirmer()),
        include_partial_messages=True,
        model=cfg.model,
        env={"ENABLE_CLAUDEAI_MCP_SERVERS": "true"},   # your claude.ai connectors (Gmail, Drive, Slack...)
    )


class Jarvis:
    """Multi-turn conversation that keeps context between questions."""

    def __init__(self, cfg: Config, store: Store, confirmer: Confirmer | None = None, on_activity=None):
        self.cfg, self.store = cfg, store
        self.on_activity = on_activity or (lambda text: None)
        self.confirmer = confirmer or Confirmer()
        self.client: ClaudeSDKClient | None = None
        self.servers: list[dict] = []

    async def __aenter__(self):
        self.client = ClaudeSDKClient(build_options(self.cfg, self.store, confirmer=self.confirmer))
        await self.client.connect()
        return self

    async def __aexit__(self, *exc):
        if self.client:
            await self.client.disconnect()

    async def interrupt(self):
        if self.client:
            try:
                await self.client.interrupt()
            except Exception:
                pass

    async def stream(self, text: str) -> AsyncIterator[str]:
        """Yields text as Claude writes it (for speaking sentence by sentence)."""
        now_local = utcnow().astimezone(self.store.tz)
        await self.client.query(f"[{now_local:%A %Y-%m-%d %I:%M %p}] {text}")
        streamed = False
        async for msg in self.client.receive_response():
            if isinstance(msg, StreamEvent):
                ev = msg.event or {}
                if ev.get("type") == "content_block_delta" and (ev.get("delta") or {}).get("type") == "text_delta":
                    streamed = True
                    yield ev["delta"]["text"]
                elif ev.get("type") == "message_stop" and streamed:
                    yield "\n"
            elif isinstance(msg, AssistantMessage):
                for block in msg.content:
                    if isinstance(block, ToolUseBlock):
                        self.on_activity(activity_label(block.name, block.input))
                    elif isinstance(block, TextBlock) and not streamed:
                        yield block.text
            elif isinstance(msg, SystemMessage) and msg.subtype == "init":
                self.servers = (msg.data or {}).get("mcp_servers") or []
            elif isinstance(msg, ResultMessage):
                self.on_activity("")
                break

    async def ask(self, text: str) -> str:
        return "".join([t async for t in self.stream(text)]).strip()
