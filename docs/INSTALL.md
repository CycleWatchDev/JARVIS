# Install JARVIS (the easy way)

No terminal and no Python needed. Each [release](https://github.com/CycleWatchDev/JARVIS/releases/latest)
has a Windows installer and a Mac app. They hold JARVIS and everything it needs. It takes about ten
minutes, most of it the download.

You need a **Claude account** (the same one as the Claude app). JARVIS signs in with it and never asks
for an API key.

JARVIS isn't signed with a paid certificate, so Windows and macOS ask "are you sure?" the first time.
The steps below say exactly what to click. You only do it once.

## Windows

1. On the [release page](https://github.com/CycleWatchDev/JARVIS/releases/latest), under **Assets**,
   click **JARVIS-Setup-x.y.z.exe**.
2. If your browser says the file "isn't commonly downloaded": click the **...** next to it, then
   **Keep**, then **Show more**, then **Keep anyway**.
3. Open the file. Windows shows a blue box, "Windows protected your PC". Click **More info**, then
   **Run anyway**. (That's SmartScreen. It shows for any new app that isn't signed.)
4. Click **Install**. No admin password is needed: JARVIS installs just for you, in
   `%LOCALAPPDATA%\Programs\JARVIS`.
5. Leave **Start JARVIS now** ticked and click **Finish**.

## Mac (Apple Silicon: M1 or newer)

1. On the [release page](https://github.com/CycleWatchDev/JARVIS/releases/latest), under **Assets**,
   click **JARVIS-x.y.z-mac.dmg**, then open it.
2. Drag **JARVIS** onto the **Applications** folder in that window.
3. Open **Applications** and double-click **JARVIS**.
4. macOS says it can't check JARVIS for malicious software. Click **Done** (or **Cancel**).
5. Open **System Settings > Privacy & Security**. Scroll down to "JARVIS was blocked" and click
   **Open Anyway**. Type your Mac password if asked, then click **Open Anyway** again. (That's Gatekeeper.
   It shows for any app that isn't signed with a paid Apple certificate.)
6. JARVIS opens. When it first listens, macOS asks to let **JARVIS** use the microphone: click **Allow**.

If macOS says JARVIS "is damaged and can't be opened", the download was blocked harder than usual. Drag
JARVIS to the Bin, download the `.dmg` again with Safari, and repeat the steps.

## The first time JARVIS opens

JARVIS shows **Setup steps**. Each one can be skipped, and they stay in **Settings > Setup steps**:

1. **Sign in to Claude.** A browser page opens. Sign in with your Claude account and approve.
2. **Pick a voice.** Ryan (British) is the default. Press play to hear the others.
3. **Test the microphone.** Press the button and say something. JARVIS only listens while you test.
4. **Pair your phone.** Switch it on, press **Pair a phone**, and scan the code with your phone's camera.
5. **Connect your school calendar.** Paste the calendar's private link (Schoology, Google Calendar,
   Outlook). It stays on this computer.
6. **Connect your email.** Connect Gmail in the Claude app first (Settings > Connectors), then press
   **Use my Gmail**. JARVIS always asks before it sends anything.

Then say **"Hey Jarvis"**.

## Updates

When a new JARVIS is out, a card shows in the app. Click **Update now**, read what's new, and say yes.
JARVIS downloads the new installer from GitHub, checks it against the release's checksum file, closes,
installs it, and opens again. The version you had is kept: if the new one doesn't start within a few
minutes, JARVIS puts the old one back and tells you. Nothing downloads without your yes.

On a Mac, after an update macOS may ask about the microphone, screen and Accessibility again.

## Something not right?

Say **"Jarvis, check yourself"** (or press **Check** in Settings). JARVIS checks the microphone,
speakers, brain, phone link and calendar, and says how to fix each problem. It only looks; it doesn't
change anything.

Still stuck? **Settings > Report a problem** puts together what's needed, with private details hidden.

## Uninstalling

- Windows: **Settings > Apps > Installed apps > JARVIS > Uninstall**.
- Mac: drag JARVIS from Applications to the Bin.

Your settings and JARVIS's memory stay in the `.jarvis` folder in your home folder. Delete that folder
too to remove everything.
