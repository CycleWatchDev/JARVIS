# JARVIS - handoff for Claude Code

You are taking over JARVIS, a personal voice assistant for a Windows 11 laptop. It was written in a
cloud sandbox and has **never run on Windows**. Your job is to get it fully working on this machine,
stage by stage, testing each stage for real before moving on.

## What exists (read the code first)

Python package `jarvis/` in this folder (`C:\Users\you\Projects\JARVIS`):

| File | Purpose |
|---|---|
| `__main__.py` | CLI: `check, sync, today, week, overdue, brief, course, ask, chat, run, voice, setup, login, connect, mcp, done` |
| `agent.py` | Claude Agent SDK brain: school tools, system tools, Windows-MCP server, `can_use_tool` permission handler, streaming (`Jarvis.stream`) |
| `policy.py` | allow / confirm / deny rules for every tool call (money = deny; send/delete/PowerShell = spoken confirm) |
| `voice.py` | edge-tts neural voice (en-GB-RyanNeural) + sentence streaming + barge-in; mic -> openWakeWord "hey_jarvis" + faster-whisper; Ctrl+Alt+J hotkey; `converse()` loop; `VoiceConfirmer` |
| `hud.py` | tkinter always-on-top corner HUD (animated ring, voice visualizer, activity line, type box) |
| `boot.py` | full-screen startup animation + procedurally generated soundtrack; shows real startup checks |
| `systools.py` | now, remember/recall notes, media keys, open_url/app, system_status |
| `sources/schoology_api.py`, `sources/ical.py`, `sync.py`, `store.py`, `tasks.py`, `reminders.py`, `materials.py` | Schoology + calendar sync into SQLite (`~/.jarvis/jarvis.db`), planner, reminders, morning briefing |
| `setup_wizard.py`, `connect.py` | guided setup (Claude login via bundled CLI, Schoology connect), shortcuts, Claude Desktop MCP registration |
| `mcp_server.py` | exposes school tools to the Claude desktop app (`python -m jarvis mcp`) |
| `persona.md` | JARVIS personality/system prompt (`{address}` = what it calls the user, default "sir") |
| `settings.cfg` | the settings file (dotenv format; used instead of `.env`). **Contains a private Schoology calendar link - never print it, commit it, or send it anywhere.** |
| `tests/` | 47 offline tests (fake Schoology API + fake site). Run `python -m pytest -q`. |

Schoology: the school (mtnbrookk12.schoology.com) blocks student API keys, so JARVIS uses the
calendar (iCal) feed in `settings.cfg`. Materials/grades are not available without the API.

## Ground rules

- Work in this folder. Use a venv at `.venv` (Python 3.12 is installed; `py -3.12`).
- After every stage: run the tests, run the real thing, and tell the user in plain language what works
  and what they need to do (e.g. "say Hey Jarvis now"). Ask them to confirm sound/mic/visual results;
  you can't hear or see them.
- Keep the safety model: JARVIS must ask before sending, deleting, running commands, or changing
  settings, and must never move money or type passwords. Don't weaken `policy.py` to make something work.
- Don't put secrets in logs, commits, or chat. `git init` early with a `.gitignore` covering
  `.venv/`, `settings.cfg`, `.env`, `*.db`, `__pycache__/`.
- Prefer small fixes with a test over rewrites. Add a regression test for every Windows bug you fix.

## Stages (do them in order; don't skip the "done when")

### Stage 0 - Orientation
Read README.md, this file, and skim every module. Init git and commit the baseline.
**Done when:** baseline committed; you've listed any obvious problems you spotted.

### Stage 1 - Install and offline tests on Windows
Create `.venv`, `pip install -r requirements-voice.txt`. Run `python -m pytest -q`; fix
Windows-only failures (paths, encodings, `%-d`-style date formats, file locking in SQLite tests).
**Done when:** all tests pass on Windows.

### Stage 2 - Schoology data
`python -m jarvis check`, `python -m jarvis sync`, `python -m jarvis brief`, `week`, `overdue`.
Verify the iCal feed parses, due dates are in America/Chicago, course names are extracted, duplicates
and recurring events behave. Compare a few items against the Schoology website with the user.
**Done when:** the user agrees the briefing matches Schoology.

### Stage 3 - Claude brain + connectors
`python -m jarvis login` (Claude account sign-in through the SDK's bundled CLI; no API key).
`python -m jarvis ask "what's due this week?"` and `python -m jarvis chat`.
Add a `doctor` command that prints the SDK init message's MCP servers and their status, so we can see
whether the user's claude.ai connectors (Gmail, Drive, Slack, Notion...) actually load in the SDK
(`ENABLE_CLAUDEAI_MCP_SERVERS` in `build_options` is unverified). If they don't, document why and
propose the best alternative (e.g. adding those services' remote MCP servers with OAuth).
**Done when:** chat answers from real data; `doctor` shows which connectors are live.

### Stage 4 - Desktop control (Windows-MCP)
Ensure `uv` is in the venv; `uvx --python 3.14 windows-mcp serve` starts (it needs Python 3.14, which
uv downloads). Confirm the `windows` server loads in `doctor`. Test with the user watching:
"open Notepad and type hello", "switch to Chrome", "what's on my screen", "pause the music",
"turn the volume down". Then test that PowerShell, file deletes, and killing a process trigger a confirm
and that "no" stops them.
**Done when:** those all work and confirmations behave.

### Stage 5 - Voice
List audio devices; let the user pick mic/speaker if defaults are wrong (add `JARVIS_MIC` /
`JARVIS_SPEAKER` settings). Verify: neural voice plays (and falls back to pyttsx3 offline); sentence
streaming starts speaking quickly; "Hey Jarvis" wakes it (tune threshold); Ctrl+Alt+J works; barge-in
stops speech; follow-up window works; spoken yes/no confirmations work; Whisper accuracy is fine
(try `small.en` if `base.en` struggles; consider GPU). Watch for mic/speaker feedback triggering the
wake word, and sounddevice input+output running at the same time.
**Done when:** the user can hold a natural back-and-forth conversation hands-free.

### Stage 6 - HUD and startup animation
Run `python -m jarvis voice`. Fix tkinter-thread issues (all Tk calls on the main thread; the worker
uses `hud.set`/`hud.activity` queues), DPI scaling on high-res screens, multi-monitor placement,
frame rate/CPU usage of `boot.py`, and Esc-to-skip. Get the user's feedback on look and sound; iterate.
`JARVIS_BOOT_MUSIC` may point to a song the user owns.
**Done when:** the user likes the launch and the HUD doesn't lag.

### Stage 7 - Always-on reliability
Single-instance lock; logging to `~/.jarvis/logs/` with rotation (no secrets); auto-restart the brain
after errors; reconnect if the Claude session or Windows-MCP dies; graceful offline mode; reminders
and the morning briefing fire on time; startup with Windows (`Setup JARVIS` already offers a
Startup-folder launcher and a desktop shortcut - verify them).
**Done when:** it survives sleep/wake, Wi-Fi loss, and a reboot without the user touching anything.

### Stage 8 - Safety review
Read `policy.py` and `agent.py` adversarially: prompt injection from web pages, emails, and screen text;
tools that should confirm but don't; anything that could send, delete, or spend without a yes.
Add tests. Keep money/orders denied.
**Done when:** a written list of what was checked, with tests for each rule.

### Stage 9 - Extras (ask the user which ones they want, in order)
Spotify control, phone push alerts (ntfy), Google Calendar events, weather in the briefing, a
"study mode" (quiz from course material), custom voice/persona tweaks, the Claude desktop app
integration (`python -m jarvis mcp`, registered by setup), and a one-file installer.

## Known risks to check early
- Agent SDK on Windows: bundled CLI path, `permission_mode="default"` + `can_use_tool`,
  `include_partial_messages` stream event shapes (`jarvis.agent.Jarvis.stream`).
- `keyboard` hotkeys may need the console to be focused or admin in some setups.
- openWakeWord on Windows uses ONNX; the `hey_jarvis` model download must succeed.
- `miniaudio` decoding edge-tts MP3s; edge-tts needs internet.
- The boot animation redraws the whole canvas every frame; may need optimizing.
- `setup_wizard.py` runs with `JARVIS_AUTO=1` from `Setup JARVIS.bat` (no typing; takes defaults).
