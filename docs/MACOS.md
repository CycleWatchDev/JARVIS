# JARVIS on macOS: the plan

One codebase, two versions. Everything that doesn't touch the computer is shared (the brain, the safety
rules, memory, school sync, reminders, voice, the app pages, HUD mode). Only the parts that do touch the
computer get a Windows version and a Mac version. The Windows version must keep working exactly as it
does now. Every stage runs the full test suite on Windows before it's committed.

The Mac code is written and tested offline on the Windows laptop (with fakes), then **checked on a real
Mac** at the end of each stage. Nothing counts as working on the Mac until it has run there.

## How the code is split

- `jarvis/platform/` holds the per-OS pieces behind one small interface:
  - `__init__.py`: `IS_WIN`, `IS_MAC`, and the shared helpers everything else calls (open a file, show
    it in its folder, lock the laptop, is the screen locked, a desktop notification, start at login).
  - `windows.py`: today's code, moved, not changed.
  - `mac.py`: the Mac versions, built on macOS's own commands first (`open`, `osascript`, `pmset`,
    `screencapture`, `launchctl`) so they can be tested here with fakes. PyObjC is used only where
    no command exists (click-through overlay windows, mouse control for gestures, the screen-lock check).
- Features that aren't ready on the Mac yet are **off with a clear message** ("Not on Mac yet"), never
  half-working.
- `requirements.txt` gets platform markers: Windows-only packages (`pyvda`, `keyboard`, `plyer`) install
  only on Windows, and Mac-only packages (`pyobjc-*`) only on the Mac.

## Safety comes first

The Windows safety rules in `jarvis/policy.py` look things up with Windows calls. On a Mac those calls
return nothing, so some rules would quietly **switch off** instead of protecting you. Each of these
must fail **closed** (ask or refuse) on the Mac before the matching feature is turned on there:

1. **Which app is in front / under a click** (`window_lookup`): on the Mac, find it with the frontmost
   app and window list. Until then, clicks and typing in other apps aren't available on the Mac at all.
2. **Messaging apps** (`MESSAGING_PROGRAMS`): add Messages, Mail, FaceTime, Slack, Discord, WhatsApp,
   Telegram, Signal, Teams, Outlook, Zoom by their Mac names.
3. **Risky keys** (`RISKY_KEYS`): add Cmd+Return, Cmd+Shift+D, Cmd+Delete, Cmd+D.
4. **Programs** (`open_target_risk`): on a Mac, `.app` bundles are folders, so today they'd open without
   asking. Treat `.app`, `.command`, `.tool`, `.workflow`, `.scpt`, `.applescript`, `.pkg`, `.dmg` and
   `.terminal` as programs (ask first).
5. **Private files** (`PRIVATE_FILE`): add the Mac Keychain (`~/Library/Keychains`, `*.keychain-db`).
6. **Mac desktop-control tools**: a "run AppleScript / shell" tool is treated exactly like PowerShell
   (always asks, refused after reading outside content).
7. **Texting**: Messages' AppleScript `send` sends immediately, with no draft to check. The Mac version
   must keep the same flow as Phone Link: show the exact text, ask, and only then send.
8. **Gestures never click JARVIS's own windows** (`_own_rects`): on the Mac this must return the real
   window rectangles or refuse, never "no windows".

## Stages

| Stage | What works on the Mac at the end | Size |
|---|---|---|
| 1 | Installs with a Mac setup script; JARVIS opens (app window, orb, pages, HUD); talk and type; "Hey Jarvis"; school sync, reminders (as Mac notifications), memory, Safety page; open files and apps; start at login. Mac-only safety rules (items 2-5 above) in place. | Medium |
| 2 | Screen help: "what's on my screen?", and the pointing overlay (click-through, PyObjC). | Medium |
| 3 | Controlling the Mac: a desktop-control tool (AppleScript and Accessibility) with its safety rules (items 1, 6). | Large |
| 4 | Texting through Messages (item 7), contacts. | Medium |
| 5 | Camera presence, auto-lock, gestures (item 8), the hotkey, what's playing, media keys. | Medium–large |
| 6 | Polish: fonts, icon (`.icns`), wording everywhere, a GitHub Actions check that runs the tests on Windows and macOS. Then the GitHub repo. | Small |

## Progress

- **Stage 1: code written and tested offline (`tests/test_macos_stage1.py`). Not done until it has
  run on a real Mac.** `jarvis/platform/` (`__init__.py`, `windows.py`, `mac.py`); the Mac setup
  scripts (`Setup JARVIS.command`, `Start JARVIS.command`) and `docs/SETUP_MAC.md`; the safety items
  2-5 in `policy.py`. Also: a click, drag, typing or shortcut where the window can't be looked up
  (any non-Windows system, for now) asks first. On the Mac, the splash, the pointing overlay, the
  camera (presence, auto-lock, gestures), the hotkey, media keys, desktop control and texting are off
  with "Not on Mac yet". Gestures' "JARVIS's own windows" check refuses instead of returning nothing.
  - To check on the Mac: notifications, `pmset displaysleepnow` actually locking (needs "Require
    password: Immediately"), the LaunchAgent at login, the Microphone prompt, and pywebview's WebKit
    window with the orb.
  - Intel Macs: `onnxruntime` 1.32 and `mediapipe` 1.3 only ship arm64 wheels, so voice and camera
    may not install there.

- **Stage 2: code written and tested offline (`tests/test_macos_stage2.py`). Not done until it has
  run on a real Mac.** Screen pictures: Quartz finds the display under the mouse (points, top-left
  origin), `screencapture -x -R` takes it into a private temporary folder that is deleted at once,
  and Screen Recording permission is checked first (`CGPreflightScreenCaptureAccess`). Pointing:
  `jarvis/platform/mac_overlay.py` draws each mark in its own small AppKit window (never
  full-screen, click-through, not focusable, above other windows, left out of screen captures,
  drawn once, closed after its seconds), made on the main thread through PyObjC's `callAfter`.
  PyObjC (Cocoa, Quartz) installs on the Mac only.
  - To check on the Mac: the Screen Recording prompt, that `-R` captures the right display with two
    screens, and that the marks land on the thing JARVIS means (on a Retina screen too).

- **Stage 3: code written and tested offline (`tests/test_macos_stage3.py`). Not done until it has
  run on a real Mac.** `jarvis/mac_tools.py` is the `mac` tool server, in JARVIS's own process (Mac
  only; `JARVIS_DESKTOP_CONTROL=0` turns it off like Windows-MCP). Its tools keep Windows-MCP's names
  and arguments (App, Click, Move, Scroll, Type, Shortcut, Wait, Clipboard), so every desktop rule in
  `policy.py` applies to both servers (`DESKTOP_SERVERS`); AppleScript is treated exactly like
  PowerShell (always asks, refused after outside content, counts as passing text on).
  `jarvis/platform/mac_control.py` posts Quartz mouse and key events after checking Accessibility
  permission (`CGPreflightPostEventAccess`), maps x, y from the last look_at_screen picture to points,
  and looks up the frontmost app and the window under a click (`CGWindowListCopyWindowInfo`). The
  lookup fails closed: no picture, no window there, or a browser window with a hidden title gives
  nothing, and the click asks first. Messaging apps add macOS's Phone app.
  - To check on the Mac: the Accessibility prompt, that clicks land where the picture says (Retina,
    two displays), typing in another keyboard layout, Cmd shortcuts, and that a click in Messages
    or on a checkout page asks first.

- **Stage 4: code written and tested offline (`tests/test_macos_stage4.py`). Not done until it has
  run on a real Mac.** `jarvis/platform/mac_messages.py`: `MacMessages` keeps phone.py's steps
  (draft, ask with the exact words, check the draft, send). Because Messages' AppleScript `send`
  sends at once, the draft is held by JARVIS, the check covers the number as well as the words, and
  `send()` sends each draft once (number and message go to osascript as arguments, never into the
  script). A no forgets the draft. `send_text` and the app's Text someone use it on a Mac
  (`phone.default_phone()`); Windows wording is unchanged. Contacts: Import from Contacts copies only
  names and phone numbers from the Contacts app into `~/.jarvis/contacts.vcf`. `policy.py` refuses
  AppleScript that drives Messages, FaceTime or Phone.
  - To check on the Mac: the Automation prompts (Messages, Contacts), iMessage vs SMS (Text Message
    Forwarding), and what Messages does with a number that has no iMessage.

- **Stage 5: code written and tested offline (`tests/test_macos_stage5.py`). Not done until it has
  run on a real Mac.** The camera opens on a Mac (AVFoundation). `platform/mac.py`'s
  `screen_locked()` reads Quartz's session info (`CGSSessionScreenIsLocked`; off the console or can't
  tell = locked), so welcome back works and is never said at a lock screen; auto-lock still only
  turns the display off (`pmset displaysleepnow`). Gestures: `platform/mac_gestures.py` (`MacActions`,
  Quartz events; drags post left-dragged events; scrolling stays in its window; Accessibility checked
  every few seconds, logged once). Item 8: `_own_rects` on a Mac returns each shown window's bounds
  from Quartz (`windowNumber`) and raises when it can't, so a gesture never clicks JARVIS's windows.
  Hotkey: `platform/mac_hotkey.py`, a Quartz event tap for exactly Cmd+Option+J (swallowed; every
  other key passes untouched and unrecorded). Media: `platform/mac_media.py`, the keyboard's own
  media key events, and what's playing in Music or Spotify (only when already running).
  - Not on a Mac yet: the faint hand outline (a Tk overlay on Windows).
  - To check on the Mac: the Camera prompt, that the session-lock check matches the real lock
    screen, that auto-lock locks with "Require password: Immediately", the pointer landing where the
    hand points on a Retina screen, fist-drag, Cmd+Option+J in Chrome (it must not open the
    developer console), media keys, and what's playing.

- **Stage 6: code written and tested offline (`tests/test_macos_stage6.py`). Not done until it has
  run on a real Mac.** Polish: the Mac's fonts after the Windows ones in every font stack (Windows
  unchanged); Mac wording in the app (auto-lock, welcome back, now playing, Cmd+K, the mic button),
  the microphone hints, the boot screen and the Claude app's description of JARVIS; "JARVIS" and the
  arc reactor (`.icns`, drawn by `icon.py`) in the Dock and menu bar; the gesture hand outline on a
  Mac (one small click-through AppKit window sized to the hand). `.github/workflows/tests.yml` runs
  the tests on Windows (all required) and on a Mac (the Mac stage tests and `test_phone.py`
  required; the rest reported, not required, until it passes there: run as a pretend Mac, 51 of
  1097 tests expect Windows' answers). Six tests that quietly assumed Windows now say so.
  - Not done: the GitHub repo. The workflow runs once the code is on GitHub.
  - To check on the Mac: the Dock and menu bar name and icon, fonts, the hand outline.

- **Safety check after Stage 6 (`tests/test_macos_attacks.py`, `tests/test_macos_appkit_fake.py`).**
  77 attacks on the Mac rules; 37 got through and are now closed, Mac only:
  - Shortcuts are judged by the key the Mac really presses: `backspace` is the Mac's Delete key
    (Mail: delete the selected message) and `forwarddelete`, `super+d`, `win+d` all ask now.
  - Type never types a character an app reads as a key (DEL, BS, ETX/Enter, ESC, U+F7xx arrows and
    Forward Delete); the line and paragraph separators and NEL become Return, and ask first.
  - AppleScript that texts or calls is refused however it's written: "Messages.app", a path,
    process "Messages", "Mess" & "ages", escaped nested scripts, sms:/imessage:/facetime:/tel: links,
    `open -a Messages`, the bundle ids. Ordinary scripts still ask.
  - A long AppleScript's question says its length, every app it talks to, whether it runs shell
    commands or presses keys, and its start and end. (Still possible: a name built from character
    codes. That script asks, like every AppleScript.)
  - The drawing code runs against a strict fake AppKit (only real AppKit names); six deliberate breaks
    (a misspelled selector, a window that takes clicks, an unflipped frame, ...) are all caught.
  - On Windows, the committed and new rules gave the same answer and question for ~11,700 generated
    calls; on the Mac, 785 calls changed, every one stricter.

- **Gestures, both systems (`tests/test_gestures_feel.py`).**
  - Clicking: a quick tap counts after two frames (the 40 ms hold needed three at 30 fps); a tap seen
    in one frame counts when that frame stood for 45 ms or more (slow camera, dropped frame) and the
    thumb was clearly on the finger; a pinch that bends the finger into a fist shape stays pointing
    (a real fist still never clicks). In 300 simulated sessions (10-30 fps, 15% dropped frames, a
    shaky hand): normal taps 81.3% -> 99.9% clicked, quick taps 22.5% -> 94.2%; pointing alone never
    clicks.
  - Scrolling: quarter-notch steps (pixels on a Mac, so the page glides), at most 3 notches a frame
    (was 5); quicker strokes go farther; two fingers held still well above or below where the scroll
    started keep scrolling (bring the hand back to stop; it never scrolls back); only frames that
    really show two fingers scroll. A Mac notch is now 40 px, about Windows' three lines (it was one
    line, a third the speed).
- **Real camera check (2026-12-10, Windows laptop webcam, 30 fps).** Taps were missed while the hand
  was very close to the camera (wrist to middle knuckle about 30% of the picture) and cut off at the
  bottom: the tracker put the thumb about 0.3 hand sizes short of the finger, so the press line was
  never crossed. Farther back and fully in view, the hand was tracked almost every frame. The
  thresholds stay as they are; the Gestures page now says when the hand is too close, cut off at an
  edge or too far (`hand_fit`, shown once most of the last second's frames agree).
- **A new click: a quick fist (2026-12-10).** The thumb pinch kept glitching on a real webcam (the
  thumb is small and often hidden behind the finger), so the click is now the plainest change the
  camera can see: while pointing, close the hand into a fist and open it again. Click where you were
  pointing just before it closed; close, move and open to drag. Never a click: lowering a closed hand
  out of view, a fist held still over 1.2 s, a fist made from an open palm, or a pointing finger that
  only droops (a fist needs the finger folded right back, tip nearer the wrist than its middle
  joint). A fist counts after two frames 50 ms apart (other shapes need three over 80 ms), so a quick
  fist on a 15 fps camera still clicks. 200 simulated sessions (15-30 fps, 15% dropped frames, a
  shaky hand): every fist the camera saw twice clicked exactly once.
- **Whole suite on a Mac.** Tests of Windows-only rules set `sys.platform` to win32 themselves;
  Windows-only features skip; `gesture_actions.py` imports without `ctypes.wintypes`. As a pretend Mac
  (sys.platform darwin from collection on) 1185 pass and 10 skip; the other 21 need what only a real
  Mac has (Unix sockets for the Claude-app bridge, fcntl, Playwright's Mac driver). The GitHub check
  now requires the whole suite on the Mac as well.

## Known Mac differences to plan for

- **Permissions:** macOS asks once for the microphone, camera, screen recording, accessibility and
  automation. The setup guide walks through each one.
- **Main thread:** on a Mac, Tk and AppKit windows only work on the main thread. The Windows version
  runs the splash and overlay in background threads, so those must change on the Mac.
- **Hotkey:** Ctrl+Alt+J becomes Cmd+Option+J, through a library that doesn't need admin rights.
- **Locking:** macOS has no simple "lock now" call; the options depend on the "require password
  immediately" setting, so auto-lock needs a real-Mac test.
