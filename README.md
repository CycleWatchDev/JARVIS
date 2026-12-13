<p align="center">
  <img src="claude_page/jarvis-icon-512.png" alt="JARVIS" width="120">
</p>

<h1 align="center">J.A.R.V.I.S.</h1>

<p align="center">
  A personal AI assistant for your laptop, powered by Claude.<br>
  Say <b>"Hey Jarvis,"</b> press <b>Ctrl+Alt+J</b> (<b>Cmd+Option+J</b> on a Mac), or wave at the camera, and it gets things done.
</p>

<p align="center">
  <a href="https://github.com/CycleWatchDev/JARVIS/actions/workflows/tests.yml"><img src="https://github.com/CycleWatchDev/JARVIS/actions/workflows/tests.yml/badge.svg" alt="Tests"></a>
  <img src="https://img.shields.io/badge/Windows-supported-0078D4" alt="Windows">
  <img src="https://img.shields.io/badge/macOS-supported-555555" alt="macOS">
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB" alt="Python 3.11+">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-green" alt="MIT license"></a>
</p>

## What it does

- **School:** every Schoology course and due date, reminders before deadlines, and a morning briefing
- **Your computer:** opens and switches apps, clicks, types, reads the screen, manages files, and controls music and volume
- **Texting:** texts people through your phone (Phone Link on Windows, Messages on a Mac). It always shows you the message and waits for your yes before sending
- **Hand gestures:** with your webcam, point to move the mouse, make a quick fist to click or drag, raise two fingers to scroll, hold up an open palm to pause, and wave to wake JARVIS
- **Your accounts:** Gmail, Google Drive, Slack, Notion and the other apps you've connected to Claude
- **The web:** searches and reads pages for current answers
- **Memory:** "Remember that..." and "What did I tell you about..."
- **Startup:** a full-screen animation with a generated soundtrack, then a small glowing ring in the corner of your screen. The ring reacts to JARVIS's voice and shows what it's doing, and you can type into it too.

## What makes it different

- **Safety comes first.** JARVIS asks "Shall I proceed?" before sending, deleting, running commands or changing settings. It never moves money, never types passwords, and stops trusting instructions it finds in web pages or emails. Every rule is written down in [SAFETY.md](SAFETY.md) and checked by tests, including attack tests.
- **Tested on real Windows and Mac computers.** Over a thousand automatic tests run on both every time the code changes.
- **No API key.** It runs on your own Claude account, the same login as the Claude app.

## What you need

- A Windows 10/11 PC or a Mac (Apple Silicon is best)
- A **Claude account**, signed in to the Claude app. JARVIS uses that login and never needs an API key.
- Python 3.11 or newer. Setup gets it for you on Windows, and on a Mac it can download a private copy.
- Optional: a Schoology account, a webcam for gestures, and a phone linked to your computer for texting

## Install the easy way

Each [release](https://github.com/CycleWatchDev/JARVIS/releases/latest) has a **Windows installer**
(`JARVIS-Setup-x.y.z.exe`) and a **Mac app** (`JARVIS-x.y.z-mac.dmg`). No terminal, no Python: download,
open, and JARVIS walks you through signing in. [docs/INSTALL.md](docs/INSTALL.md) has every click,
including the "are you sure?" boxes Windows and macOS show for apps that aren't signed.

The steps below are for running JARVIS from its source code instead.

## Install on Windows

1. Download JARVIS: click the green **Code** button, then **Download ZIP** (or grab the newest version from [Releases](https://github.com/CycleWatchDev/JARVIS/releases)). Then right-click the zip, choose **Extract All**, and click **Extract**.
2. Double-click **Setup JARVIS**. If Windows shows "Windows protected your PC," click **More info**, then **Run anyway**.
3. Follow the black window. It will:
   - install Python and everything JARVIS needs (one time, a minute or two with uv, a fast installer),
   - open a page so you can **sign in to your Claude account** (no API key needed),
   - open **Schoology** so you can log in like you normally do. JARVIS then picks up your access on its own and asks before it changes any setting,
   - pull in all your courses,
   - offer to add JARVIS to the **Claude desktop app**, start it with Windows, and put a shortcut on your desktop.
4. After that, double-click **Start JARVIS** and say **"Hey Jarvis."** You can also open the Claude app and ask "what's due this week?"

If the automatic Schoology step doesn't work, setup switches to a copy method: highlight each code on the page and press Ctrl+C, and JARVIS picks it up.

## Install on a Mac

1. Download and unzip JARVIS (double-clicking the zip in Finder unzips it).
2. **Right-click `Setup JARVIS.command` and choose Open**, then click **Open** again. macOS blocks double-clicking a downloaded script the first time.
3. Setup uses your Mac's Python 3.12 or downloads a private copy (just say yes), installs everything, installs Claude Code if it's missing (it asks first), and asks you to sign in to Claude. Schoology is optional.
4. At the end it walks you through the **Microphone**, **Screen Recording** and **Accessibility** permissions, so nothing needs a restart later. The **Camera** is asked for when you first switch on Camera or Gestures.

The full step-by-step guide, with fixes for common problems, is in [docs/SETUP_MAC.md](docs/SETUP_MAC.md). Testing on a Mac? Work through the checklist in [docs/MAC_TESTING.md](docs/MAC_TESTING.md).

## Team

- [**CycleWatchDev**](https://github.com/CycleWatchDev), creator
- [**PattersonSmith**](https://github.com/PattersonSmith), contributor

## Contributing

Ideas and fixes are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for how to report a bug, suggest a feature, or send a change.

What changed in each version is in [CHANGELOG.md](CHANGELOG.md).

The rest of this README covers the manual setup and how JARVIS works inside.

## How it works

```
Schoology API ──┐
Schoology iCal ─┼─► sync (every 30 min) ─► local SQLite ─► tools ─► Claude (Agent SDK) ─► text / voice
Google/other ───┘                               │
                                                └─► reminders + morning briefing ─► desktop / voice / phone
```

JARVIS can only **read** Schoology. It has no way to submit, post or message anyone. On your computer it can open links and files and save downloaded course files to `~/.jarvis/materials`. It can't use the shell, edit files or touch anything else.

## Setup (about 10 minutes)

**1. Install** (Python 3.11 or newer)

```bash
cd JARVIS
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt                        # add -r requirements-voice.txt for voice
cp .env.example .env
```

**2. Connect Claude.** Sign in once with Claude Code or the Claude app. JARVIS uses that login, not an API key.

**3. Connect your school.** Schoology, Canvas and Google Classroom all work, and you can connect more than one. The easiest way is Settings › School in the app: pick your platform and paste its link. By hand:

- **Canvas:** in Canvas, click Calendar, then *Calendar Feed* at the bottom right, and copy the link into `CANVAS_ICAL_URL`. Optional: a token from Account › Settings › *New Access Token* in `CANVAS_TOKEN` lets JARVIS see what you've turned in.
- **Google Classroom:** every class has its own Google Calendar. In Google Calendar, go to Settings, click the class, and copy *Secret address in iCal format*. Put them in `CLASSROOM_ICAL`, comma-separated. Some schools turn the secret address off.
- **Schoology:** use Option A if your school allows it. Otherwise use Option B.

- **Option A: API key (complete).** While signed in to Schoology, open `https://<your-school>.schoology.com/api`. If you see a Consumer Key and Secret, copy them into `.env` along with `SCHOOLOGY_DOMAIN`. This gives JARVIS every course, folder, file, grade and submission.
- **Option B: calendar feed (due dates only).** Use this if the `/api` page says you don't have access, because some districts turn it off for students. Go to your name, then Settings, then *Share Your Schoology Calendar*, click Enable, and copy the iCal link into `SCHOOLOGY_ICAL_URL`. The feed only works if your Schoology calendar has at least one entry. You'll get assignment and event dates but not materials or files.
- **Both** is best: the API is the main source, and the feed fills any gaps (duplicates are removed).

**4. Other calendars (optional).** In Google Calendar, go to Settings, pick the calendar, and copy *Secret address in iCal format* into `EXTRA_ICAL=Google=<url>`.

**5. Test it**

```bash
python -m jarvis check      # verifies every connection
python -m jarvis sync       # pulls everything
python -m jarvis brief      # overdue / today / tomorrow / week / big tests
```

## Using it

| Command | What it does |
|---|---|
| `python -m jarvis chat` | Type to JARVIS |
| `python -m jarvis ask "..."` | One question |
| `python -m jarvis voice` | "Hey Jarvis" voice assistant, plus reminders running in the background |
| `python -m jarvis run` | Reminders, morning briefing and sync only (no mic) |
| `python -m jarvis today` / `week` / `overdue` | Quick lists, no AI |
| `python -m jarvis course "Biology"` | Everything in one course, including materials by folder |
| `python -m jarvis done "lab report"` | Mark something finished |

**Voice:** It runs locally and free. openWakeWord listens for "Hey Jarvis", Whisper transcribes, and your computer's voices speak. Use `--voice-name Daniel` (Mac) or another installed voice for a British butler sound. If the wake word can't load, press Enter to talk instead.

**Reminders:** By default they go out 1 day, 3 hours and 1 hour before each due date. If you get a grade or a submission shows up in Schoology, the item drops off your list on its own. Items you mark done stay done.

**Phone alerts:** Install the free *ntfy* app, subscribe to a long, random topic name, and put the same name in `NTFY_TOPIC`.

## Keep it running

- **Mac:** Setup offers to start JARVIS when you log in. To do it by hand, see [docs/SETUP_MAC.md](docs/SETUP_MAC.md).
- **Windows:** Setup offers to start JARVIS with Windows. To do it by hand, create a Task Scheduler task that runs at log on with `.venv\Scripts\python.exe -m jarvis voice`, starting in the project folder.

## What it can't see (and says so)

- Without API keys, JARVIS sees only due dates and titles, with no materials or files.
- Google Docs or external tools that a teacher links to show up as links, not text.
- "Done" status comes from Schoology grades and dropbox submissions. Work turned in on paper or through an outside tool stays open until it's graded or you mark it done.
- It never makes up a due date. If something isn't in the data, it tells you to sync or check the course page.

## Files

```
jarvis/sources/schoology_api.py  read-only Schoology client + full-course crawler
jarvis/sources/ical.py           calendar feeds (with recurring events)
jarvis/store.py                  local SQLite
jarvis/tasks.py                  due/overdue/briefing logic
jarvis/materials.py              downloads attachments, extracts PDF/DOCX/PPTX text
jarvis/reminders.py              reminder rules, morning briefing, background loop
jarvis/agent.py                  Claude Agent SDK tools + JARVIS conversation
jarvis/voice.py                  wake word, speech-to-text, text-to-speech
persona.md                       JARVIS's personality and rules (edit freely)
tests/                           offline tests against a fake Schoology
```

Run `python -m pytest` to run the offline tests.
