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
| `laptop_mcp.py`, `bridge.py` | the `jarvis` server for the JARVIS page in the Claude app (`status`, `run_task`): hands tasks to the running JARVIS over a private pipe; its policy and laptop yes/no still apply. Setup: `CLAUDE_APP_SETUP.md` |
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

**Phone access (user asked 2026-12-03; only after Stage 8's fixes are in):**
1. First try the Claude-app route: JARVIS's tools (Schoology, reminders, notes, open things) registered in
   the Claude app via `python -m jarvis mcp`, so the user's phone Claude app can use them. No new server.
2. Only if that isn't good enough: a JARVIS web page for the phone. Off by default; home network only
   (or a private link such as Tailscale), never open on school Wi-Fi; a pairing code so only the
   user's phone works; every "Allow?" shown on the phone; all policy.py rules and the taint rule apply.
Also: Phone Link (texts/calls) via desktop control, with Send always needing a yes (Stage 8).

## Known risks to check early
- Agent SDK on Windows: bundled CLI path, `permission_mode="default"` + `can_use_tool`,
  `include_partial_messages` stream event shapes (`jarvis.agent.Jarvis.stream`).
- `keyboard` hotkeys may need the console to be focused or admin in some setups.
- openWakeWord on Windows uses ONNX; the `hey_jarvis` model download must succeed.
- `miniaudio` decoding edge-tts MP3s; edge-tts needs internet.
- The boot animation redraws the whole canvas every frame; may need optimizing.
- `setup_wizard.py` runs with `JARVIS_AUTO=1` from `Setup JARVIS.bat` (no typing; takes defaults).

## Upgrades borrowed from other JARVIS projects (added 2026-12-03)

Ideas (not code: both are non-commercial licences) from github.com/ethanplusai/jarvis (Claude Code voice
butler, macOS) and github.com/isair/jarvis (local desktop assistant with a Windows build). Each is built
in the stage listed, with tests, as part of that stage's "done when".

| Stage | Upgrade | From |
|---|---|---|
| 1 | Pin `claude-agent-sdk` to a release that ships a Windows wheel (0.2.157 and 0.2.160-163 did not); add `tzdata`; test-only deps in `requirements-dev.txt`; hardware/network tests behind pytest markers so `pytest` never touches mic, speakers, screen or Claude | upstream, ethan |
| 2 | Clear "why" messages when a feed fails (no network vs bad link vs empty calendar), never showing the link itself | isair |
| 3 | **Scrub `ANTHROPIC_*` / `CLAUDE_CODE_*` from the Claude child process** unless the user deliberately chose an API key, so the subscription login is never silently swapped for key billing; preflight warns if one is found | ethan |
| 3 | `doctor` + a `connections` tool ("what are you connected to?") answering from what actually started: each server's status, tool count and approximate context cost (~250 tokens per tool per turn) | ethan |
| 3 | Connectors are opt-in: `JARVIS_CONNECTORS=Gmail,Google Drive,...` allowlist; anything else that loads is ignored | ethan |
| 4 | Pre-install Windows-MCP (`uv tool install windows-mcp`) so first launch doesn't hit the MCP start-up timeout; show Windows-MCP's take-back hotkey (Ctrl+Alt+Shift+Backspace) on the HUD | upstream |
| 5 | **Echo rejection**: drop anything heard that matches what JARVIS just said, while still letting short replies ("yes", "stop", "no") through | ethan, isair |
| 5 | Model downloads (Whisper, wake word) in a separate process with a time limit and one clean retry; clear message for no-mic / Bluetooth-mic problems | isair |
| 6 | **Pause listening** switch (HUD button + tray menu + hotkey) that really closes the mic; tray icon with Pause / Logs / Quit; typed questions get on-screen replies, spoken only if `JARVIS_SPEAK_TYPED=1` | isair |
| 7 | Logs with **secret redaction** (links with tokens, emails' bodies, card-like numbers, the iCal URL); every conversation turn and reminder ends in a recorded final state (ok / error / cancelled); non-urgent notices batched into one sentence at the next pause, urgent ones spoken at once; low-power mode on battery (slower HUD frame rate, smaller Whisper) | ethan, isair |
| 8 | **Taint rule**: once a turn has read untrusted content (web page, email, screen, file, connector result, course material), every action for the rest of that turn needs a spoken yes even if normally automatic, and send/delete/command tools are refused outright; the user re-asks in their own words. Plus tests for each rule. | ethan |
| 9 (offer) | Hold-to-dictate hotkey (speak, release, text pasted into the current app); notes as plain editable Markdown files with an index; opt-in "Jarvis, what do you think?" using the last minute of room conversation (off by default: privacy in class) | isair, ethan |

Not taken: local-only LLMs, a browser dashboard, Fish Audio (paid), watching Claude Code sessions.

## Findings from the Windows port (keep these in mind)

- **Stage 2:** Schoology's iCal feed has no course field; course comes from repeated
  "Course - Teacher -" title prefixes (`ical.course_labels`). The feed can't show submissions or grades.
  The calendar link is a secret: `privacy.redact` / `explain_fetch_error` keep it out of all output.
- **Stage 3:** `ENABLE_CLAUDEAI_MCP_SERVERS` works: the user's claude.ai connectors load in the SDK.
  Unfiltered they cost ~389k tokens of context per turn, so they are opt-in (`JARVIS_CONNECTORS`).
  `toggle_mcp_server` is *persisted* by the CLI per working folder in `~/.claude.json`, which is why
  JARVIS's Claude runs with `cwd=~/.jarvis` (never toggle from the project folder). Connectors appear
  ~0.2 s after JARVIS's own server; `wait_until_listed` waits for them, `enforce_connectors` re-checks each
  turn, and `policy.py` refuses tools from connectors not switched on.
  `setting_sources=[]` stops the user's `~/.claude/settings.json` allow rules and hooks from bypassing
  `can_use_tool`. `claude_env.scrub_environ` removes `ANTHROPIC_*` / `CLAUDE*` host variables (launching
  from inside the Claude app passes ~30, including `CLAUDE_AGENT_SDK_MCP_NO_PREFIX`).
- **Stage 4:** The Claude desktop app is a packaged (MSIX) app: files a child process writes under
  `%APPDATA%`/`%LOCALAPPDATA%` are redirected into the app's private storage, and uv's version junction
  then points nowhere. All uv state lives in `~/.jarvis/uv` (`desktop.uv_env`); Windows-MCP is
  pre-installed there (`python -m jarvis desktop install`, ~10 s) and started directly, not via uvx.
  Windows-MCP refuses to start unless the input desktop is "Default" (not locked / screen saver);
  `desktop.screen_state` explains that, and `Jarvis.revive_desktop` reconnects before a turn once the
  screen is back.
- **Stage 5:** Done 2026-12-03 (user confirmed wake word, voice, YouTube, "what's due" and a spoken "no").
  Voice is en-GB-RyanNeural, -6Hz, `JARVIS_VOICE_STYLE=crisp` (voicematch.STYLES: trim, tone, light
  compression, faint room, even loudness); every voice path is British only, and offline speech uses
  cached British phrases or the screen, never a US Windows voice. Speed: JARVIS's own and Windows-MCP
  tools are always loaded (only connectors sit behind ToolSearch), saving 1.5-3 s on a first tool use;
  utterances end after 0.7 s of quiet. The echo filter only drops a large piece of one recent sentence,
  so repeating JARVIS's offer ("play the top one") gets through. After reading outside content, plain
  navigation stays automatic; send/delete/run stay refused. Two copies of JARVIS can run at once and
  both answer: Stage 7's single-instance lock is needed.
