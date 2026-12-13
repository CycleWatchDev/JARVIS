"""Run JARVIS's school tools inside the Claude desktop app (as a local MCP server).

The setup wizard registers this automatically. Then in the Claude app you can just ask
"what's due this week?" or "open my bio notes" and Claude uses these tools.
"""
from __future__ import annotations

import asyncio
import threading

from .config import Config
from .store import Store, parse_iso, utcnow

try:  # mcp 2.x
    from mcp.server.mcpserver import MCPServer as _Server
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as _Server


INSTRUCTIONS = (
    "School tools for the student: courses, assignments, materials, grades and calendars from Schoology, "
    "Canvas or Google Classroom. "
    "Always use these tools before stating due dates or grades; never guess. Item ids look like "
    "'sgy:assignment:123' or 'canvas:assignment:45'. Read-only: it cannot submit or post anything."
)


def build_server(cfg: Config | None = None, store: Store | None = None, client=None, opener=None):
    from .agent import build_tools
    cfg = cfg or Config.load()
    store = store or Store(cfg.db_path, cfg.timezone)
    kw = {"opener": opener} if opener else {}
    tools = {t.name: t for t in build_tools(cfg, store, client, **kw)}
    srv = _Server("jarvis-school", instructions=INSTRUCTIONS)

    async def call(name: str, **args) -> str:
        res = await tools[name].handler(args)
        return res["content"][0]["text"]

    @srv.tool(name="school_briefing", description=tools["briefing"].description)
    async def school_briefing() -> str:
        return await call("briefing")

    @srv.tool(name="school_list_work", description="List schoolwork and events. range: overdue | today | "
              "tomorrow | week | next_week | month | all. course: optional partial course name.")
    async def school_list_work(range: str = "week", course: str = "") -> str:
        return await call("list_work", range=range, course=course)

    @srv.tool(name="school_courses", description="List enrolled courses.")
    async def school_courses() -> str:
        return await call("list_courses")

    @srv.tool(name="school_course_overview", description=tools["course_overview"].description)
    async def school_course_overview(course: str) -> str:
        return await call("course_overview", course=course)

    @srv.tool(name="school_search", description=tools["search"].description)
    async def school_search(query: str) -> str:
        return await call("search", query=query)

    @srv.tool(name="school_get_item", description=tools["get_item"].description)
    async def school_get_item(id: str) -> str:
        return await call("get_item", id=id)

    @srv.tool(name="school_read_material", description=tools["read_material"].description)
    async def school_read_material(id: str) -> str:
        return await call("read_material", id=id)

    @srv.tool(name="school_open", description="Open an item on the student's screen: its Schoology page "
              "(target='page') or its downloaded file (target='file').")
    async def school_open(id: str, target: str = "page") -> str:
        return await call("open_item", id=id, target=target)

    @srv.tool(name="school_mark_done", description=tools["mark_done"].description)
    async def school_mark_done(id: str) -> str:
        return await call("mark_done", id=id)

    @srv.tool(name="school_reopen", description=tools["reopen"].description)
    async def school_reopen(id: str) -> str:
        return await call("reopen", id=id)

    @srv.tool(name="school_snooze", description="Hide an item until a time: 'in 3 hours', 'in 1 day', "
              "or 'YYYY-MM-DD HH:MM' local.")
    async def school_snooze(id: str, until: str) -> str:
        return await call("snooze", id=id, until=until)

    @srv.tool(name="school_set_reminder", description="Schedule a reminder (delivered by the JARVIS "
              "background app). id: item id/title or empty; when: 'in 2 hours' or 'YYYY-MM-DD HH:MM'.")
    async def school_set_reminder(when: str, note: str = "", id: str = "") -> str:
        return await call("set_reminder", id=id, when=when, note=note)

    @srv.tool(name="school_add_task", description="Add a personal task. due: 'YYYY-MM-DD' or "
              "'YYYY-MM-DD HH:MM' local, or empty.")
    async def school_add_task(title: str, due: str = "", course: str = "", notes: str = "") -> str:
        return await call("add_task", title=title, due=due, course=course, notes=notes)

    @srv.tool(name="school_sync_now", description=tools["sync_now"].description)
    async def school_sync_now() -> str:
        return await call("sync_now")

    srv._jarvis = (cfg, store)
    return srv


def main() -> None:
    cfg = Config.load()
    store = Store(cfg.db_path, cfg.timezone)
    # refresh in the background if the data is stale, without delaying Claude
    ls = store.last_sync()
    stale = not ls or (utcnow() - parse_iso(ls["finished"])).total_seconds() > cfg.sync_interval_min * 60
    if stale:
        from .sync import sync_all
        threading.Thread(target=sync_all, args=(cfg, store), daemon=True).start()
    build_server(cfg, store).run("stdio")
