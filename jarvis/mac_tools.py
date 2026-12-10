"""Desktop control on a Mac (Stage 3): the `mac` tools, JARVIS's own version of Windows-MCP.

Same tool names and argument names as Windows-MCP (App, Click, Move, Scroll, Type, Shortcut, Wait,
Clipboard), so every desktop rule in policy.py applies to them unchanged: Enter and the send/delete
keys ask, clicks in mail/chat and shopping windows ask, typing after reading outside content asks,
and a click where the app under it can't be told asks. AppleScript is the Mac's PowerShell: it
always asks, and it's refused outright once a request has read outside content.

Where to click: x, y in the pixels of the last look_at_screen picture (like point_on_screen); they're
mapped to the real screen here. Nothing in this file approves anything: policy.py has already
decided (and asked) before any of these run.
"""
from __future__ import annotations

import asyncio
import json

from claude_agent_sdk import tool

SERVER = "mac"
LOOK_FIRST = "Look at the screen first (look_at_screen), then use x, y from that picture."
MAX_OUTPUT = 4000


def _text(s: str) -> dict:
    return {"content": [{"type": "text", "text": s}]}


def _err(s: str) -> dict:
    return {"content": [{"type": "text", "text": s}], "is_error": True}


def _loc(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    return value


LOC = {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2,
       "description": "[x, y] in the pixels of the last look_at_screen picture"}


def build_mac_tools(control=None, shot: dict | None = None, sleep=asyncio.sleep):
    """The `mac` server's tools. control: a MacInput (tests pass a fake); shot: screen.last."""
    from .platform import mac, mac_control
    ctl = control if control is not None else mac_control.MacInput()

    def at(loc):
        p = mac_control.picture_to_screen(_loc(loc), shot)
        if p is None:
            raise LookupError(LOOK_FIRST)
        return p

    async def act(fn, *args, done: str):
        try:
            await asyncio.to_thread(fn, *args)
            return _text(done)
        except (PermissionError, LookupError, ValueError, OSError, RuntimeError) as exc:
            return _err(str(exc))

    @tool("App", "Open an app by name, or switch to it if it's already open (e.g. 'Safari', 'Notes').", {
        "type": "object",
        "properties": {"name": {"type": "string"}, "mode": {"type": "string", "enum": ["launch", "switch"]}},
        "required": ["name"]})
    async def app(args):
        name = str(args.get("name") or "").strip()

        def go():
            mac._check(mac.run(["open", "-a", mac._no_option(name)]), f"find an app called {name[:60]}")
        return await act(go, done=f"{name} is in front.")

    @tool("Click", "Click on the screen. loc: [x, y] in the last look_at_screen picture.", {
        "type": "object",
        "properties": {"loc": LOC, "button": {"type": "string", "enum": ["left", "right"]},
                       "clicks": {"type": "integer", "description": "1 or 2 (double-click)"}},
        "required": ["loc"]})
    async def click(args):
        try:
            x, y = at(args.get("loc"))
        except LookupError as exc:
            return _err(str(exc))
        return await act(ctl.click, x, y, str(args.get("button") or "left"), int(args.get("clicks") or 1),
                         done="Clicked.")

    @tool("Move", "Move the pointer to loc, or with drag=true drag from where the pointer is now to loc.", {
        "type": "object", "properties": {"loc": LOC, "drag": {"type": "boolean"}}, "required": ["loc"]})
    async def move(args):
        try:
            x, y = at(args.get("loc"))
        except LookupError as exc:
            return _err(str(exc))
        drag = args.get("drag") is True or str(args.get("drag")).lower() == "true"
        if drag:
            def go():
                x0, y0 = ctl.cursor()
                ctl.drag(x0, y0, x, y)
            return await act(go, done="Dragged.")
        return await act(ctl.move, x, y, done="Moved the pointer.")

    @tool("Scroll", "Scroll at loc (or where the pointer is).", {
        "type": "object",
        "properties": {"loc": LOC, "direction": {"type": "string", "enum": ["up", "down", "left", "right"]},
                       "wheel_times": {"type": "integer", "description": "how far, in steps (default 3)"}},
        "required": ["direction"]})
    async def scroll(args):
        n = max(1, min(int(args.get("wheel_times") or 3), 50))
        d = str(args.get("direction") or "down").lower()
        down, right = {"down": (n, 0), "up": (-n, 0), "right": (0, n), "left": (0, -n)}.get(d, (n, 0))

        def go():
            x, y = at(args.get("loc")) if args.get("loc") is not None else ctl.cursor()
            ctl.scroll(x, y, down, right)
        return await act(go, done="Scrolled.")

    @tool("Type", "Type text into the app in front, or click loc first. clear=true replaces what's in "
          "the field; press_enter=true presses Return after (that sends or submits: it asks first).", {
              "type": "object",
              "properties": {"text": {"type": "string"}, "loc": LOC, "clear": {"type": "boolean"},
                             "press_enter": {"type": "boolean"}},
              "required": ["text"]})
    async def type_(args):
        text = str(args.get("text") or "")
        truthy = lambda v: v is True or str(v).lower() == "true"     # noqa: E731
        try:
            where = at(args.get("loc")) if args.get("loc") is not None else None
        except LookupError as exc:
            return _err(str(exc))

        def go():
            if where:
                ctl.click(*where)
            if truthy(args.get("clear")):
                ctl.press("cmd+a")
            ctl.type_text(text)
            if truthy(args.get("press_enter")):
                ctl.press("return")
        return await act(go, done="Typed.")

    @tool("Shortcut", "Press a key or shortcut, e.g. 'cmd+c', 'cmd+tab', 'escape', 'down'.", {
        "type": "object", "properties": {"shortcut": {"type": "string"}}, "required": ["shortcut"]})
    async def shortcut(args):
        keys = str(args.get("shortcut") or "")
        return await act(ctl.press, keys, done=f"Pressed {keys[:40]}.")

    @tool("Wait", "Wait a few seconds for something to load (at most 30).", {
        "type": "object", "properties": {"duration": {"type": "number"}}, "required": ["duration"]})
    async def wait(args):
        s = max(0.0, min(float(args.get("duration") or 1), 30.0))
        await sleep(s)
        return _text(f"Waited {s:g} s.")

    @tool("Clipboard", "Read the clipboard (mode get) or put text on it (mode set).", {
        "type": "object",
        "properties": {"mode": {"type": "string", "enum": ["get", "set"]}, "text": {"type": "string"}},
        "required": ["mode"]})
    async def clipboard(args):
        mode = str(args.get("mode") or "get").lower()
        try:
            if mode == "set":
                r = await asyncio.to_thread(mac.run, ["pbcopy"], 10, str(args.get("text") or ""))
                mac._check(r, "set the clipboard")
                return _text("Copied to the clipboard.")
            r = await asyncio.to_thread(mac.run, ["pbpaste"], 10)
            mac._check(r, "read the clipboard")
            out = r.stdout or ""
            return _text(out[:MAX_OUTPUT] if out else "The clipboard is empty (or holds no text).")
        except OSError as exc:
            return _err(str(exc))

    @tool("AppleScript", "Run an AppleScript (osascript), e.g. to control an app that has no button "
          "for it. It always asks the user first; prefer the other tools.", {
              "type": "object", "properties": {"script": {"type": "string"}}, "required": ["script"]})
    async def applescript(args):
        script = str(args.get("script") or "")
        if not script.strip():
            return _err("No script given.")
        try:
            r = await asyncio.to_thread(mac.run, ["osascript", "-e", script], 60)
        except Exception as exc:
            return _err(f"The script didn't run: {type(exc).__name__}")
        if r.returncode != 0:
            return _err(("The script failed: " + (r.stderr or "").strip())[:MAX_OUTPUT])
        return _text((r.stdout or "").strip()[:MAX_OUTPUT] or "Done (no output).")

    return [app, click, move, scroll, type_, shortcut, wait, clipboard, applescript]
