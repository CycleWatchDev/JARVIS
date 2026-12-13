# JARVIS on a Mac: setup

**Easiest: the Mac app.** Download `JARVIS-x.y.z-mac.dmg` from the
[release page](https://github.com/CycleWatchDev/JARVIS/releases/latest) and follow
[INSTALL.md](INSTALL.md). No terminal needed. This page is for running JARVIS from its source code
with `Setup JARVIS.command`. With the app, every "Terminal" below means "JARVIS".

This is the first Mac version. It covers the basics, screen help, controlling the Mac, texting,
the camera (presence, auto-lock, hand gestures), the talk hotkey and media keys (see `docs/MACOS.md`).
What it can't do yet, it says so instead of half-working.

## What you need

- A Mac with **Apple Silicon** (M1 or newer) is best. On an Intel Mac, JARVIS runs, but voice may not
  install (two of its packages only ship for Apple Silicon). You can still type to it.
- **Python 3.12**. Nothing to do: setup uses the one on your Mac, or, if there isn't one, asks
  "Download it now?" and fetches a private copy into `~/.jarvis` (about 20 MB, no password). If you'd
  rather install it yourself: `brew install python@3.12` (with [Homebrew](https://brew.sh)), or the
  macOS installer from [python.org](https://www.python.org/downloads/macos/).
- Your **Claude account** (the same one as the Claude app). JARVIS signs in with it. It never uses an
  API key.
- Claude Code. If it's missing, setup asks "Install it now?" and runs Anthropic's official installer
  on a yes. On a no it shows the command to run yourself: `curl -fsSL https://claude.ai/install.sh | bash`

## Steps

1. Copy the JARVIS folder (or the `.zip`) onto the Mac and unzip it. Double-clicking the zip in
   Finder unzips it.
2. In the folder, **right-click `Setup JARVIS.command` and choose Open**, then click **Open** again.
   macOS blocks double-clicking a downloaded script the first time (this is Gatekeeper). If there's
   no Open button, go to System Settings > Privacy & Security, scroll down, and click **Open Anyway**.
   - If it says you "do not have appropriate access privileges", the zip lost the files' "can run"
     setting. Open Terminal, type `cd ` (with a space), drag the JARVIS folder onto the Terminal
     window, press Return, then run: `chmod +x *.command` and try again.
3. Setup finds (or downloads) Python 3.12, makes JARVIS's own environment (`.venv`), and installs
   everything with uv, a fast installer. This takes a minute or two the first time. Voice is optional:
   if it fails, JARVIS still works by typing.
4. Setup then asks its questions: sign in to Claude (a browser page opens), whether your school uses
   Schoology (a no skips it), any other calendars, and whether to start JARVIS when you log in.
5. Last, setup asks about the Mac permissions one at a time: **Microphone**, **Screen Recording**
   and **Accessibility**. Say yes, and click OK (or Allow) when macOS asks. If macOS doesn't switch one
   on by itself, setup opens the right page of System Settings: switch **Terminal** on there, go back
   to the setup window and press Return. Because this happens before JARVIS starts, there's no restart
   later. Anything you skip, JARVIS asks for the first time you use that feature (steps 6 to 13 below
   are what that looks like).
6. JARVIS starts. The first time it listens, macOS asks to let **Terminal** use the
   **Microphone**: click **OK**. If you click Don't Allow by mistake, turn it back on in System
   Settings > Privacy & Security > Microphone. When JARVIS starts at login instead of from Terminal,
   macOS may ask again, this time for Python.
7. The first time you ask "what's on my screen?", macOS asks to let **Terminal** record the screen
   (or JARVIS says it isn't allowed yet). Open System Settings > Privacy & Security >
   **Screen & System Audio Recording**, switch Terminal on (or Python, if JARVIS started at login),
   then quit JARVIS and start it again. macOS only lets an app see the screen after a restart.
8. The first time you ask JARVIS to click or type, macOS asks to let **Terminal** control the computer
   (or JARVIS says it isn't allowed yet). Open System Settings > Privacy & Security >
   **Accessibility**, switch Terminal on (or Python, if JARVIS started at login), then try again.
   Turning it off there takes JARVIS's hands off the Mac at once.
9. Texting goes through the **Messages** app, so sign in to Messages with your Apple Account first.
   For texts to Android phones, also turn on Text Message Forwarding on your iPhone (Settings > Apps >
   Messages > Text Message Forwarding) and pick this Mac. The first time JARVIS sends a text, macOS
   asks to let **Terminal** control **Messages**: click **OK**. (If you clicked Don't Allow: System
   Settings > Privacy & Security > **Automation** > Terminal > switch on Messages.)
10. To text people by name, open **Text someone** in the JARVIS app and press **Import from Contacts**.
   JARVIS copies only names and phone numbers from the Contacts app into its own list on this Mac.
   macOS asks once to let Terminal use Contacts.
11. The camera is off until you switch on Camera or Gestures in JARVIS's Settings. The first time,
    macOS asks to let **Terminal** use the **Camera**: click **OK**, then switch the setting off and
    on again. (If you clicked Don't Allow: System Settings > Privacy & Security > Camera.)
12. **For auto-lock to really lock the Mac**, set System Settings > Lock Screen > "Require password
    after screen saver begins or display is turned off" to **Immediately**. JARVIS locks by turning
    the display off; without that setting the screen only goes dark.
13. The talk hotkey **Cmd+Option+J** uses the same Accessibility switch as step 8. Restart JARVIS
    after switching it on. Gestures use it too, to move the pointer.

After setup, start JARVIS with **`Start JARVIS.command`** (right-click > Open the first time).

**Testing JARVIS on your Mac?** [MAC_TESTING.md](MAC_TESTING.md) is a short checklist to go through
one feature at a time, from "it opens" to gestures and texting, with what to send back when
something doesn't work.

## What works

- The app window, the orb, the app's pages, and HUD mode
- Talking ("Hey Jarvis") and typing, with the Ryan voice
- School sync, briefings, reminders (as Mac notifications), and memory
- The Safety page and every safety rule. JARVIS still asks before sending, deleting, running commands
  or changing settings. It never moves money or types passwords.
- Opening files, folders, links and apps ("open Notes"). Opening an app or program asks you first.
- Screen help (Stage 2): "what's on my screen?" and "where do I click?". JARVIS looks at the screen the
  mouse is on and can point at things with glowing rings and labels. The marks are small windows that
  clicks pass straight through. They disappear by themselves after a few seconds, and JARVIS never
  sees its own marks in the next picture. The picture is sent to Claude in that request and isn't
  kept: macOS's screenshot tool writes it to a private temporary folder that is deleted at once.
- Controlling the Mac (Stage 3): clicking, typing, scrolling, dragging and shortcuts in any app, with
  the same rules as on Windows. JARVIS looks at the screen before it clicks. It asks first before it
  presses Return (that sends or submits), presses Cmd+Return, Cmd+Delete or other send/delete keys,
  clicks in Messages, Mail, FaceTime, Phone or a chat app, or clicks on a shopping, payment or bank
  page. When it can't tell which app a click would land in (in a browser, macOS only shows page
  titles with Screen Recording on), it asks too. AppleScript always asks.
- Texting (Stage 4): "text Mom on my way", or Text someone in the app. JARVIS always shows or says
  exactly who and what first and sends through Messages only on your yes. Messages has no draft to
  check, so JARVIS holds the text itself until you answer: a no sends nothing. It never texts any
  other way (clicking in Messages or an AppleScript that drives Messages or FaceTime is refused).
- The camera (Stage 5), off until you switch it on, with the same light in the app when it's on:
  presence (welcome back, and the HUD closing when you look away), auto-lock when you've been gone
  (it only ever locks, never unlocks), and hand gestures (move the pointer, a quick fist to click, close-move-open to drag,
  scroll, open palm to pause). A gesture never answers JARVIS's questions. Pictures stay in memory on
  this Mac. Settings > Gestures > Show hand outline draws a faint outline of your hand where the
  pointer is (a small click-through window, just the size of the hand).
- The talk hotkey Cmd+Option+J, and media keys: "pause the music", "next song", "volume up". The HUD
  shows what's playing in Music or Spotify (macOS asks once to let JARVIS see each app). Songs in a
  browser don't show: macOS doesn't let other apps read them.
- JARVIS looks like a Mac app: "JARVIS" and the arc reactor in the Dock and the menu bar (instead of
  Python), the Mac's own fonts, and Mac keys in the app (Cmd+K for the command bar).
- Starting at login: `python -m jarvis startup on`, `startup off`, or `startup status`. It's a login
  item that macOS runs for you (`~/Library/LaunchAgents/com.jarvis.assistant.plist`).

## Not on the Mac yet

- Typing PowerShell, Windows desktop control (Windows-MCP), Phone Link, and the Desktop / Start menu
  shortcuts: they're Windows things. The Mac has its own versions above.
- The startup splash. The app window appears after a few seconds instead.

## If something goes wrong

Send Claude:

1. Everything in the Terminal window (select all, then copy), and
2. the log file `~/.jarvis/logs/jarvis.log`. In Finder: Go > Go to Folder, type `~/.jarvis/logs`.

**Never send `settings.cfg`.** It holds your private Schoology calendar link.
