# Testing JARVIS on a Mac: a checklist

Thanks for trying JARVIS on your Mac! You're the first person to run it on a real one, so every
result helps, even "it all worked". No programming needed: go down the list in order, try each item,
and mark it **Pass** or **Fail**. Skip anything you'd rather not do and write "skipped".

Before you start, install JARVIS with [SETUP_MAC.md](SETUP_MAC.md) and start it with
**`Start JARVIS.command`**.

## When something fails

For each failed item, send back three things:

1. **What you did and what happened**, in a sentence or two.
2. **A screenshot.** Press **Cmd+Shift+4**, then drag a box around the problem. It lands on your
   Desktop. (Cmd+Shift+3 takes the whole screen.)
3. **The log lines.** In Finder choose **Go > Go to Folder**, type `~/.jarvis/logs` and press Return.
   Open `jarvis.log` (it opens in TextEdit), scroll to the very end and copy the last 30 lines or
   so. Newest lines are at the bottom. Also copy anything red or odd from the Terminal window.

**Never send `settings.cfg` or `.env`.** They hold private links.

## About Mac permissions

macOS asks before an app may use the microphone, the camera, the screen, the keyboard and mouse,
Messages or Contacts. When a box pops up asking to let **Terminal** (or **Python**) do something,
**you click Allow (or OK) yourself.** JARVIS never clicks those for you. If you clicked Don't Allow
by mistake, the fix is in System Settings > Privacy & Security, under the item's name (SETUP_MAC.md
steps 6 to 13 say exactly where).

## The basics

| # | Do this | It should | Result |
|---|---|---|---|
| 1 | Start JARVIS with `Start JARVIS.command`. | Within about 10 seconds, the JARVIS window opens with a glowing ring, and "JARVIS" with the arc reactor icon shows in the Dock (not "Python"). It must not stay stuck on the loading screen. | |
| 2 | Type `what time is it?` in the box at the bottom and press Return. | Answer in the chat in a few seconds. | |
| 3 | Listen to that answer. | Be spoken aloud in a British man's voice (the "Ryan" voice). Needs the internet. | |
| 4 | Click the microphone button (macOS asks for the **Microphone** the first time: click OK). Say "what's the date today?" | The ring shows "Listening", then JARVIS answers out loud. | |
| 5 | Without touching anything, say **"Hey Jarvis"**, wait a beat, then ask "how are you?" | Wake up and answer. Try from across the room too. | |
| 6 | Press **Cmd+Option+J**, then ask something. Try it with Safari or Chrome in front as well. | Start listening, wherever you are. In Chrome it must not open Chrome's developer tools. | |
| 7 | Press **Cmd+K**. Then press **Esc** while JARVIS is talking. | Cmd+K opens the command bar. Esc stops JARVIS mid-sentence. | |
| 8 | Click the icons down the left side one by one, ending with **Settings** (the gear). | Each page opens and fills in. Nothing stays on "Loading…". | |
| 9 | In Settings, change one thing (for example HUD > Units to °C). Quit JARVIS with the power button at the bottom left, then start it again. | The change is still there after the restart. | |

## Everyday features

| # | Do this | It should | Result |
|---|---|---|---|
| 10 | Say or type "remind me in 2 minutes to stretch". | Confirm the time, then show a Mac notification about 2 minutes later. If none shows, check System Settings > Notifications for Terminal and Script Editor. | |
| 11 | Say "remember that my favorite color is green". Later, ask "what's my favorite color?" | Remember it. It also shows on the Memory page. | |
| 12 | Say "open Notes". | Ask you first (opening an app always asks), then open Notes on your yes. | |
| 13 | Play a song in the Music app or Spotify. Say "pause the music", then "next song", then "volume up". | Do each one. macOS may ask once to let JARVIS see the app: click OK. | |
| 14 | Say "Jarvis, HUD" (or open the HUD page and press **Open HUD now**). Then say "close the HUD". | The full-screen heads-up display opens (clock, weather, battery and the other tiles on the HUD page), then closes. The Mac must stay responsive the whole time. | |

## Screen and controlling the Mac

| # | Do this | It should | Result |
|---|---|---|---|
| 15 | Ask "what's on my screen?" (macOS asks for **Screen Recording**: switch Terminal on, then quit and restart JARVIS, as macOS needs that). | Describe what's really on your screen. | |
| 16 | Open a web page and ask "where do I click to search?" | A glowing ring and label appear on the right spot, then fade after a few seconds. Clicks pass straight through them. | |
| 17 | Open TextEdit with a new document. Say "type hello from JARVIS in TextEdit". (macOS asks for **Accessibility** the first time: switch Terminal on, then ask again.) | The words appear in the document. | |
| 18 | Say "press Return in TextEdit". | **Ask you first** (Return can send things). Say no: nothing should happen. | |

## The camera and gestures

The camera is off until you turn it on. While it's on, a red **CAM** light shows in JARVIS.

| # | Do this | It should | Result |
|---|---|---|---|
| 19 | Open the **Presence** page and switch **Camera** on (macOS asks for the **Camera**: click OK, then switch it off and on again). | The CAM light comes on. Switching Camera off turns it off. | |
| 20 | With **Greet me** on, leave the room for a few minutes, then come back. | Welcome you back (not while the Mac is locked). | |
| 21 | Only if you want to: first set System Settings > Lock Screen > "Require password after screen saver begins or display is turned off" to **Immediately**. Then switch on **Lock when I leave**, set it to 10 seconds, and step out of view. **Know your Mac password.** | The screen goes dark, and waking it asks for your password. It must never unlock anything. | |
| 22 | Open the **Gestures** page and switch **Hand gestures** on. Hold up your index finger and move your hand. | The pointer follows your finger. The page names the gesture it sees. | |
| 23 | Point at something, make a quick fist and open your hand again. Then try: fist, move, open (a drag). | A quick fist clicks where you pointed. Fist-move-open drags. Holding a fist still does nothing. | |
| 24 | Raise two fingers (index and middle) over a long web page and move your hand up and down. | The page scrolls. | |
| 25 | Hold up an open palm while JARVIS talks. Then wave your open hand side to side. | The palm stops JARVIS. The wave wakes it, like "Hey Jarvis". | |

## Texting (only ever to yourself)

**For these tests, text only your OWN phone number. Never type anyone else's number.** If something
goes wrong, the worst case is a text to yourself. Sign in to the Messages app on the Mac first.

| # | Do this | It should | Result |
|---|---|---|---|
| 26 | Open **Text someone**. Type **your own** number in To (made-up example of the format: 555-0123) and "test from JARVIS" as the message. Press **Review and send**, then press **Cancel**. | Show exactly who and what first. After Cancel, nothing is sent. | |
| 27 | Do it again with your own number and press **Send**. (macOS asks to let Terminal control **Messages**: click OK.) | The text arrives on your own phone, once. | |
| 28 | Optional: in Text someone press **Import from Contacts** (macOS asks about **Contacts**: click OK). | Your contacts' names show up in the list. Only names and phone numbers are copied. | |

## New in 1.1.0

| # | Do this | It should | Result |
|---|---|---|---|
| 29 | Open **Activity** in the sidebar. In the **Show me how** box at the top, type "open System Settings and find the wallpaper" and press **Guide me**. (Needs Screen Recording from #15.) | The window shrinks to the orb. JARVIS says one step and a ring appears on the right spot. It waits; after you do the step it gives the next one. It never clicks for you. | |
| 30 | While it's waiting for a step, say "Hey Jarvis" (or press Cmd+Option+J). | It stops and the rings disappear. | |
| 31 | In **Settings**, press **Report a problem**. | A preview of the report shows with no links, emails, phone numbers or your user name in it. **Copy and open GitHub** opens the bug form; close it without submitting. | |

## New in 1.2.0

| # | Do this | It should | Result |
|---|---|---|---|
| 32 | Click **+** on the left of the chat box and look at the model row. | With Chat picked it says "Model for everyday" with **Sonnet** lit; with Build picked, "Model for big tasks" with **Fable** lit. | |
| 33 | Say "Hey Jarvis, think hard about how to plan a week of revision for three exams." | It says "Let me think that through properly" first, then gives an answer (it may take a minute). It doesn't give up early. | |
| 34 | Click **+**, then **Builds** at the bottom of the menu. Type "a simple snake game" and press **Build it**. Say yes when asked. | A new build shows as Building, then Ready with a short summary, and a notification appears. **Open folder** opens `~/JARVIS Projects/snake-game` with the game inside. Nothing outside that folder changes. | |

## New in 1.3.0

| # | Do this | It should | Result |
|---|---|---|---|
| 35 | Click **+** on the left of the chat box. Pick **Build**, then click **+** again and look at the model row. | A menu with Chat, Think hard, Build and Show me how. After picking Build, a "BUILD ×" label sits in the chat box, and the model row says "Model for big tasks". Picking a model there is still picked the next time you open **+**. | |
| 36 | In the chat box, type `@` then the first letters of an app you have (e.g. `@saf` for Safari). Press **Enter**, finish the sentence ("open a new tab") and send it. | A list of apps, accounts and contacts appears above the box; Enter fills in the full name. JARVIS goes straight to that app. | |

## New in 1.4.0

| # | Do this | It should | Result |
|---|---|---|---|
| 37 | Look at the sidebar, then open **Settings**. | Buttons for Messages, Memory, This computer, **Camera & gestures**, **HUD**, then Settings at the bottom. No Activity. Settings has three tabs: General, Voice, Safety, and no model choice. | |
| 38 | Click **Pair your phone** (the wide box under Open an app). Turn it on, click **Mark as home**, then **Pair a phone**. If the Mac asks whether Python may accept incoming connections, click **Allow**. | A QR code appears. There's no firewall button (that's only on Windows). | |
| 39 | With an iPhone on the same Wi-Fi, scan the code with the Camera app and open the link. Tap **What's due this week?** | The JARVIS page opens with a green **Online** dot and answers. On the Mac, the phone shows as Paired, and the box under the gauges says "Your phone". | |
| 40 | In Safari on the iPhone, tap **Share > Add to Home Screen**, then open JARVIS from the Home Screen. | The icon is the JARVIS arc reactor, and the home-screen JARVIS is already paired (no "scan a new code"). | |
| 41 | From the phone, ask "turn on dark mode". When the question card appears, tap **No**. | The question shows on the phone, not the Mac. After No, it says "You said no on your phone, sir, so it wasn't done", and nothing changes. | |

## New in 1.5.0

| # | Do this | It should | Result |
|---|---|---|---|
| 42 | In the Mac app's chat bar, click the 📎, pick a photo with some writing in it, type "what does this say?" and send. | The photo shows as a chip in the chat bar before sending. JARVIS reads the writing in the photo. | |
| 43 | On the paired iPhone, tap 📎, choose a photo and a PDF, and send with no words. | Both show a percentage while sending. The phone says they were saved, and they're in **JARVIS From phone** in your home folder on the Mac. Nothing opens by itself. | |
| 44 | On the iPhone, tap **🖥 Show me the screen**. Then on the Mac, open **Pair your phone** and turn off **Let my phone see the screen**, and tap it again. | First a picture of the Mac's screen appears (macOS may ask to allow screen recording for Python first). After turning it off, the phone says it's turned off. | |
| 45 | On the Mac, open **This computer > Files** and click the phone button on a file. On the iPhone, tap the download button that appears. | "Sent to your phone" on the Mac. The iPhone downloads the same file. | |
| 46 | Ask JARVIS on the Mac "send example.com to my phone". | It asks first ("send this link to your phone: …"). After Yes, a link appears on the phone. | |

## New in 1.6.0

| # | Do this | It should | Result |
|---|---|---|---|
| 47 | On the paired iPhone, tap **🎛 Remote**. Start music on the Mac, then tap ⏯, 🔊 and 🔉. Open a Keynote or PowerPoint slideshow and tap **Slide ▶**. | Music pauses and plays, the volume changes, and the slide moves on. macOS may ask once to allow Accessibility for Python. | |
| 48 | Tap **🔒 Lock the laptop**, then **OK**. | The Mac locks. | |
| 49 | Tap **📋 Clipboard**, type "hello Mac" and tap **Send to laptop**, then press ⌘V in a note on the Mac. Copy some text on the Mac and tap **Get the laptop's**. | "hello Mac" pastes on the Mac. The Mac's text shows on the phone. | |
| 50 | Move the Mac to a Wi-Fi network that isn't marked as home (a phone hotspot works), then open JARVIS on the iPhone on that same network. | The phone page says **Not home Wi-Fi** and how to fix it, and the box under the gauges on the Mac says "Your phone can't connect". After **Mark as home**, the phone reconnects by itself. | |
| 51 | On the phone page, tap **Share from other apps** and follow the steps to make the Shortcut. Then share a photo from Photos with **Send to JARVIS**. | It's saved in **JARVIS From phone** on the Mac, and the photo waits above the box on the phone page. | |

## New in 1.7.0

These need Tailscale on the Mac and the iPhone, with **HTTPS certificates** switched on in the Tailscale account (admin console › DNS).

| # | Do this | It should | Result |
|---|---|---|---|
| 52 | Under **Pair your phone** on the Mac, look at **Secure address**. Then pair the iPhone with the **Tailscale** code. | It says **On, over Tailscale**, and the phone opens an `https://…ts.net` address. | |
| 53 | On the phone, hold **🎙**, say "What's due this week?", and let go. | The question appears as a message, JARVIS answers, and reads the answer out loud on the phone. | |
| 54 | Add the secure page to the iPhone's Home Screen, open it from there, tap **🔔 Notifications › Turn on notifications**, and allow them. | A test notification arrives. Tap **Send a test** for another. | |
| 55 | From the phone, ask JARVIS to do something that needs your OK (like "make a folder called Test on the desktop"), then close the page straight away. | A "JARVIS needs your OK" notification arrives; tapping it opens the page with Yes and No. | |
| 56 | Tick **☀️ Morning brief**, then tap **Brief me now**. | A "Good morning" message with today's work (and the weather, if a city is set) appears, with 🔊 to hear it. | |
| 57 | Tap **👂 Hands-free** and say "Hey Jarvis, what time is it?" Then talk about something else for a bit. | JARVIS answers the question. The other talk does nothing. | |
| 58 | Share a photo from the Photos app with **Send to JARVIS** (it arrives as HEIC), then ask "what's in this photo?" | JARVIS describes the photo. | |
| 59 | Look at the top of the phone page. | A **Today** card shows what's due today, anything overdue, the next calendar event and the weather. | |

## New in 1.8.0

| # | Do this | It should | Result |
|---|---|---|---|
| 60 | Add a task due 30 minutes ago ("Jarvis, add a task called Test nudge due today at" a time 30 minutes ago), then wait a minute. | A "Not marked done yet" nudge appears on the Mac (Nudges card) and on the phone. | |
| 61 | On the phone, tap **✓ Done** on that nudge. | The nudge goes away, and the task shows as done on the Mac. | |
| 62 | Say "Jarvis, focus for 10 minutes on reading." | A 🎯 countdown appears on the Mac's Nudges card and the phone's Today card. Stop ends it. | |
| 63 | Start a 5-minute focus and let it finish. | "🎯 Focus done" arrives on the Mac and the phone. | |
| 64 | Settings › **Nudges**: turn on **Evening recap** and pick a time a few minutes from now. | "🌙 Evening recap" arrives, and the phone chat has the full recap with 🔊. | |
| 65 | On the phone, 🔔 **Notifications** › untick **Late work**. Then look at Settings › Nudges on the Mac. | **Late work** is off on the Mac too. | |

## New in 1.9.0

| # | Do this | It should | Result |
|---|---|---|---|
| 66 | Paste a short paragraph from a textbook into the chat and say "make flashcards from this". | JARVIS saves a deck, and a **Study** card on the Mac lists it. | |
| 67 | On the phone, tap 🃏 **Flashcards**, then **Review** on that deck. Show the answer and tap **Good**. | The next card appears; at the end it says you're all caught up. | |
| 68 | Say "Jarvis, quiz me on" and the deck's name. Answer one right and one wrong. | He asks each card, tells you the right answer when you miss, and gives the score. | |
| 69 | Add a task called "Unit test" due five days from now, then look at the phone's Today card. | **⏳ Tests** shows "Unit test · in 5 days", and **📚 Study today** may show a review block. | |
| 70 | On the phone, tap 📚 **Homework help** and pick a photo of a math problem, then send. | JARVIS explains the idea and the next step, without the final answer. | |

## New in 1.10.0

| # | Do this | It should | Result |
|---|---|---|---|
| 71 | Say "Hey Jarvis, I have Geometry with Mrs. Rivera on Mondays." Then open **Memory**. | JARVIS says he'll remember it. The Memory page shows it as "JARVIS picked this up". | |
| 72 | Say "Jarvis, forget that." | JARVIS asks first. After yes, the memory is gone from the Memory page. | |
| 73 | On the phone, tap **🧠 What I remember**, edit one memory, then tap **Forget** on another. | The edit is saved. Forget asks "Yes, forget it" first, then it's gone on the phone and on the Mac. | |
| 74 | Ask something by voice on the Mac, then open the phone page and ask a follow-up ("and on Friday?"). | The phone shows the Mac's question and answer marked "On the laptop", and JARVIS answers the follow-up knowing what came before. The Mac's chat shows the phone's answer. | |
| 75 | Tap **New conversation** over the chat on the Mac. | Both chats start fresh. JARVIS doesn't recall the last question, but still knows what's on the Memory page. | |
| 76 | Say "The science fair board is due March 14." Then ask "what's left for the science fair?" and open **Memory › Projects**. | JARVIS saves it to a Science fair project; the deadline shows in Today/Due. His answer uses what's saved. The Projects tab lists it. | |
| 77 | In **Memory › Backup**, save a backup with a passphrase. Restore it with a wrong passphrase, then the right one. | The wrong one says the passphrase doesn't open it. The right one says what came back; nothing is doubled up. | |

## New in 1.11.0

These use the Mac app from the release page instead of the setup script. Quit any JARVIS started from `Start JARVIS.command` first.

| # | Do this | It should | Result |
|---|---|---|---|
| 80 | Download `JARVIS-x.y.z-mac.dmg` from the release page, open it, and drag JARVIS onto Applications. | The disk image shows JARVIS, an Applications shortcut and FIRST LAUNCH.txt. | |
| 81 | Double-click JARVIS in Applications. When macOS blocks it, open System Settings > Privacy & Security and click **Open Anyway**. | JARVIS opens after Open Anyway. The next double-click opens it straight away. | |
| 82 | Let the launch finish. | **Setup steps** opens by itself with six steps. | |
| 83 | Press **Sign in to Claude**. | A browser page opens. After signing in, the step says "Signed in to Claude" by itself. | |
| 84 | In **Pick a voice**, press play on two voices, then pick Ryan. | Each plays a sentence. Ryan shows as Selected. | |
| 85 | In **Test the microphone**, press the button and talk. | macOS asks to let **JARVIS** (not Terminal) use the microphone. After Allow, it says "JARVIS heard you". | |
| 86 | Skip **Pair your phone**, then paste your calendar's private link in **Connect your school calendar** and press Connect. | The link shows as dots. It says Connected, and the calendar's items appear within a few minutes. | |
| 87 | Press **Finish later**, then open Settings > **Setup steps**. | The steps reopen, with the skipped one marked Skipped. | |
| 88 | Say "Hey Jarvis, check yourself." | JARVIS says "Running a self-check", then reads the result out loud. The result also shows in the chat. | |
| 89 | In Settings, press **Check** next to "Check yourself". | Five rows (Microphone, Speakers, Brain, Phone link, Calendar), each OK, Problem or Not set up, with a fix for problems. | |
| 90 | Turn on start at login, log out and back in. | JARVIS starts by itself as the app (its icon in the Dock, not Terminal). | |
| 91 | When a newer release with installers is out: press **Update now** on the card, read it, and say yes, then Restart. | JARVIS closes, comes back on the new version within a few minutes, and says it's installed. macOS may ask for permissions again. | |

## New in 2.0.0: Trust and the phone link

| # | Do this | It should | Result |
|---|---|---|---|
| 92 | Open Settings > **Safety**. | A red **Stop everything** button at the top, then Today (five counts and a list), What JARVIS may do (six areas, all Normal), and History. | |
| 93 | Ask "What's on my screen?", then reopen Settings > Safety. | Today shows what JARVIS did (for example looked at the screen) under **Did**. | |
| 94 | Set **Web browsing** to **Off**, then ask "Search the web for today's weather." | JARVIS says web browsing is switched off in Safety settings and doesn't search. The refusal shows in Today. Set it back to Normal. | |
| 95 | Set **Apps and the screen** to **Ask once**. Ask "What's on my screen?" twice. | The first time JARVIS asks first; the second time it doesn't. Set it back to Normal. | |
| 96 | Start a long request ("Tell me a long story"), then press **Cmd+Option+.** while it talks. | JARVIS stops talking at once. (If nothing happens, macOS may need the Accessibility permission, like Cmd+Option+J.) | |
| 97 | Start focus mode for 25 minutes, then say "Hey Jarvis, stop everything." | JARVIS says "Stopped everything." and the focus timer is gone on the laptop and the phone. | |
| 98 | On the phone, tap **■ Stop** at the top. | The phone shows "Stopped everything." and the laptop shows "Your phone pressed Stop everything". | |
| 99 | On the phone, open 🛡 **Safety** and set **Calendar** to **Ask every time**. Open Settings > Safety on the Mac. | The Mac shows Calendar as Always ask. Ask "What's due?": JARVIS asks first. Set it back to Normal. | |
| 120 | With Tailscale running, Settings › Phone › **Pair a phone**. | The "Tailscale (works anywhere)" code shows the Mac's own Tailscale address (or the https name). With Tailscale quit there's no Tailscale code, and nothing errors. | |
| 121 | Scan a new code, then open the same QR link in another browser. | The phone pairs and works. The other browser says "isn't paired any more" (the code works once). | |
| 122 | On the paired phone, reload JARVIS from its original link (or the home-screen icon). | It still works, and the address bar shows a different key from the QR code's. | |
| 123 | Look at the list in Settings › Phone. | Each paired phone shows "· from <address> (Wi-Fi)" or "(Tailscale)". | |
| 124 | Turn on **Secure address only** with HTTPS ready, then open the plain http link on the phone. | The page opens but says it only answers on the secure address. The secure link still works. | |
| 125 | After the phone has used the secure address, open the old plain http page. | It says JARVIS moved to the secure address and no longer holds the key (a reload shows the "moved" screen). | |
| 126 | From another device on the home Wi-Fi: `curl -H "Host: example.com" http://<mac-ip>:47300/` | 421 "That isn't this laptop's address." With the Mac's `.local` name or its IP: 200. | |
| 127 | Put the phone on a hotspot that gives a 100.x address, Tailscale off on the phone, and open the Mac's hotspot address. | Refused ("Only phones on your own network…"), not treated as Tailscale. | |

## New in 2.0.0: Routines

| # | Do this | It should | Result |
|---|---|---|---|
| 100 | Open Settings › **Routines**. | The page shows "Your routines" (none yet) and three ready-made routines: Morning, Homework time, Bedtime. | |
| 101 | Press **Switch on** next to Homework time. | It moves into Your routines, On, with three steps: read what's due tonight, focus 45 minutes, play “lofi study music”. The button says Added. | |
| 102 | Press **Dry run** on Homework time. | A box lists each step with "Does it" or "Asks you first", and says nothing was done. Nothing opens. | |
| 103 | Say "Hey Jarvis, homework time." | JARVIS says "Starting your “Homework time” routine", reads what's due tonight, focus mode starts (45 minutes), and YouTube opens playing study music. | |
| 104 | Press **■ Stop everything** while it's running (or Cmd+Option+.). | The routine stops; the Safety page's Today shows "“Homework time” stopped". | |
| 105 | Press **+ New routine**: name "Test", When "At a time of day", two minutes from now, today's day selected, one step **Say something** "Routine test". Save. | It shows in the list as "<day> at <time>". Within a minute of that time JARVIS says "Routine test" (shown, not spoken, in quiet hours). | |
| 106 | Edit Test: add a step **Open an app or file** with "Calculator", move it up with ↑, Save, then **Run now** and don't answer. | JARVIS asks to open Calculator for your “Test” routine. After about 90 seconds with no answer it skips it (Calculator stays closed) and still says "Routine test". | |
| 107 | Open the Safety page. | Today shows Routine rows (Started / Finished), and the skipped step as "You said no" with "Nobody answered in time". | |
| 108 | On the phone, tap **🔁 Routines**. | The same routines and templates show. Turn Test off and on; the laptop's activity line says "Phone: routine switched off/on". | |
| 109 | On the phone, press **Run now** on Test while the phone page stays open. | The Calculator question shows on the phone (not the laptop). Tap No: it's skipped. | |
| 110 | On the phone, type "Jarvis, homework time" in the chat. | The chat says "Starting your “Homework time” routine." and it runs on the laptop. | |
| 111 | Try to save a routine whose phrase is "stop everything". | It's refused: "That phrase is the emergency stop." | |
| 112 | Delete Test on the laptop, then Homework time on the phone. | Each asks "Are you sure?" first; after yes they're gone from both. | |

## New in 2.1.0: Canvas and Google Classroom

You don't need a Canvas or Classroom account for most rows: the rows marked *(made-up link)* only check
that the wrong things are refused. Use a real link only if the student's school uses that platform.

| # | Do this | It should | Result |
|---|---|---|---|
| 130 | Open Settings › **School**. | A School section shows buttons for Schoology, Canvas, Google Classroom and Other calendar, with short steps for where to find the link. Schoology is picked first. Anything already connected shows as a row ("Connected: calendar link") with **Remove**, and no link is shown. | |
| 131 | Press **Canvas**. | The steps change to Canvas › Calendar › Calendar Feed, the box's hint shows a made-up instructure.com example, and an optional **Canvas access token** box appears below. | |
| 132 | With **Schoology** picked, paste `https://yourschool.instructure.com/feeds/calendars/user_example.ics` *(made-up link)* and press Connect. | Refused: "That looks like a Canvas link, not Schoology." Nothing is saved. | |
| 133 | With **Google Classroom** picked, paste `https://calendar.example.com/x.ics` *(made-up link)* and press Connect. | Refused: "That isn't a Google Calendar link…". | |
| 134 | If the school uses Canvas: pick **Canvas**, paste the real Calendar Feed link, press Connect. | "Connected your Canvas calendar." Within a couple of minutes the Canvas homework shows on the School card with the class name (no [brackets] in the title). | |
| 135 | If the school uses Google Classroom: pick **Google Classroom**, paste one class calendar's Secret address in iCal format. Repeat for a second class. | Each says "Connected your Google Classroom class." The row says "2 class calendars". The homework shows with each class's name. If Google Calendar has no secret address for the class, write that down: the school has switched it off. | |
| 136 | Say "Hey Jarvis, what's due this week?" | The answer includes homework from every connected platform. | |
| 137 | Open the phone page. | The Today card's due list includes Canvas / Classroom homework due today, with the class name. Plain events (like "Tutoring") aren't in the due list. | |
| 138 | Press **Remove** on Google Classroom (or Canvas). | "Google Classroom removed from JARVIS." The row goes away and that platform's homework leaves the School card and the phone; the other platforms' homework stays. | |
| 139 | Open **Setup steps** › Connect your calendar. | The same School picker shows there. | |
| 140 | Run `python -m jarvis check` in Terminal. | Each connected calendar prints "OK, N items in range" (Canvas, "Classroom" plus six letters for each class). No link or token is printed. | |

## New in 2.1.0: The sidebar and the chat box

| # | Do this | It should | Result |
|---|---|---|---|
| 141 | Open the JARVIS window. | The sidebar shows each group's name next to its icon: Messages, Memory, This computer, Camera & gestures, HUD, and Settings at the bottom, with Your phone above it. | |
| 142 | Click **This computer**. | It opens in place to list Apps, Recent files, Downloads and Open windows; Apps is highlighted and the drawer opens on Apps. Click **Downloads**: the highlight and the drawer move to it. Click **This computer** again: the list folds and the drawer closes. | |
| 143 | Type `gest` in **Find a page**, then press Return. | Only Camera & gestures › Gestures is left, and Return opens it. Esc clears the box. | |
| 144 | Click the shrink button at the bottom left, then restart JARVIS. | The sidebar shows icons only, with names on hover, and stays that way after the restart. Click it again to bring the names back. | |
| 145 | Make the window narrow (about 1100 points wide) and open **Settings**. | The sidebar switches to icons only so the chat stays usable; close Settings and the names come back. | |
| 146 | Type a long message in the chat box (three or four lines' worth). | The words wrap onto new lines and the box grows; past 7 lines it scrolls. Shift+Return adds a line, Return sends, and the box goes back to one line. | |
| 147 | On the phone page, type a long message. | It wraps and grows up to 5 lines, the 📎 and 🎙 buttons stay at the bottom, and the keyboard's send key sends. | |
| 148 | On the phone page, tap ☰ at the top left. | A menu slides in with Chat and today, then Talk, Laptop, Study, Automations, Trust and This phone. Tap **Routines**: the menu closes and Routines opens. Open the menu and tap **Safety**: Routines closes and Safety opens. Tapping the dimmed page closes the menu. | |

## New in 2.2.0: Saved chats

| # | Do this | It should | Result |
|---|---|---|---|
| 149 | Ask JARVIS something, then press **New chat** at the top of the sidebar and ask something else. | The sidebar's **Chats** list shows both under Today, newest first, each named after its first words; the open one is highlighted. | |
| 150 | Click the older chat. | The chat area shows that conversation. Ask a follow-up ("and what about Friday?"): JARVIS answers knowing what that chat was about. | |
| 151 | Hover a chat, click **⋯**, then **Rename**, type a name and press Return. | The chat shows the new name. | |
| 152 | **⋯** › **Delete** on a chat you don't need. | The button changes to "Delete for good?"; a second click removes the chat. | |
| 153 | Type a word you said in one chat into **Find a page or chat**. | That chat shows under Chats; Esc clears the search. | |
| 154 | On the phone page, tap ☰. | Your newest chats are at the top of the menu; tapping one shows it on the phone and on the laptop. | |

## New in 2.2.0: Shopping

| # | Do this | It should | Result |
|---|---|---|---|
| 155 | Click **+** next to the chat box. | Besides Chat, Think hard, Build and Show me how there's **Find a deal**, and the links at the bottom start with **Shopping**. | |
| 156 | Pick **Find a deal**, type `wireless earbuds under $100`, press Return. | The message goes as "Find me the best deal on wireless earbuds under $100". JARVIS searches several stores and answers in a few sentences: a best pick, a cheaper option, and why. It doesn't open any store or cart page by itself. | |
| 157 | Open **+ › Shopping**. | The Shopping page shows the search box, Price watches, and Recent finds with that search: a Best pick and a Cheaper row, each with an **Open** button. | |
| 158 | Press **Open** on the best pick. | The store's product page opens in your browser. The address has no `utm_`, `tag=` or `affid` bits. JARVIS doesn't click anything on it. | |
| 159 | Say "Hey Jarvis, open the checkout page for that." | JARVIS asks first (or refuses, if it just read web pages) and says it never buys; you finish purchases yourself. | |
| 160 | Ask "Is the 'was' price on that real?" for a product with a big crossed-out price. | JARVIS compares it with price history and says whether the sale looks real, inflated, or can't be checked. | |
| 161 | On the Shopping page, add a watch: a product name, **Tell me below $** a price just above today's price, and the product page's link. Press **Watch**. | It shows in Price watches; within a minute or two (or press **Check now**) it shows "now $…". Because the price is already below your target, a "Price drop" notification shows in Notification Center and on your phone. | |
| 162 | Add a watch for a big store's page that may hide its price, then press **Check now** twice. | Either it shows a price, or after the second check it says the store's page doesn't publish its price for JARVIS, and to ask "check my price watches". Write down which store. | |
| 163 | Say "Hey Jarvis, check my price watches." | JARVIS checks them and says each one's latest price and whether any dropped. | |
| 164 | Press **Delete** on a watch. | A box asks "Stop watching? … Are you sure?". Yes removes it. | |
| 165 | On the phone page, open ☰. | A **Shopping** section has **🛒 Shopping**. Tapping it shows the same watches and recent finds, with Open buttons that open the store in the phone's browser. | |
| 166 | On the phone, type a product into "What are you shopping for?" and press search/Return. | It's sent to JARVIS in the chat, and the answer comes back there. Add and delete a watch on the phone: the laptop's activity line says "Phone: price watch added/deleted". | |

## New in 2.2.1: Earlier chats

| # | Do this | It should | Result |
|---|---|---|---|
| 167 | Start JARVIS after updating, and look at **Chats** in the sidebar. | Conversations you had before 2.2 are listed under their own dates (Previous 7 days, Older…), named by Claude. Opening one shows what you said and what JARVIS answered, without tool output or notes like the time. | |
| 168 | Delete one of those earlier chats, then restart JARVIS. | It doesn't come back, and none of the others appear twice. | |
| 169 | In a long chat (more than 20 questions), close and reopen JARVIS, or open the chat from the list. | The whole chat shows, from the first question, on the laptop and on the phone. | |
| 170 | In a new chat, ask "what did we talk about with Biology?" (or anything you asked about in an earlier chat). | JARVIS finds the earlier chat and answers from it, mentioning when it was said, without asking for a yes. | |
| 171 | Right after that, ask JARVIS to remember something from that old chat. | It asks before saving, because it just read an earlier chat. | |

## New in 2.3.0: Missions

| # | Do this | It should | Result |
|---|---|---|---|
| 172 | Press **+** by the chat box, then **Missions**. Type "get my science fair project done by Friday" and press **Plan it**. | A mission shows as "Waiting for your yes" with about six dated steps (check school deadlines, make a project, draft an outline, your part…). Nothing else happens. | |
| 173 | Press **✕** on one step, then **Start**. | The step goes away; the mission says "Working on it". Within a minute the first step (school deadlines) is done and shows what it found under **What JARVIS found**. | |
| 174 | Open Memory › **Projects**. | A "Science fair project" project has a note about the mission and its Friday deadline. | |
| 175 | Say "Hey Jarvis, start a mission: find me a used bike under $200 by the weekend." | JARVIS reads a short plan and asks whether to start. Say yes: a Mac confirmation asks to start working on it in the background. After yes, it shows on the Missions page. | |
| 176 | Press **Work on it now** on the bike mission. | The bar says "Working on …". A minute or two later the search step is done with a few listings and prices under What JARVIS found. No browser window opens and nothing is bought. | |
| 177 | Press **Edit**, change the goal to "find me a used bike under $150 by the weekend", **Save**. | A new plan shows and the mission waits for your yes again. | |
| 178 | On a mission with a "your part" step, press **Work on it now** until that step comes up. | It shows as **Waiting on you** with **Done** and **Skip**. JARVIS says it out loud (or only shows it in quiet hours) and a note appears on the phone. Press **Done**: it's ticked. | |
| 179 | Settings › Safety: set **Calendar** to **Ask every time**. Plan and start a school mission. | The school-deadlines step shows **Waiting on you** instead of running. **Yes, go ahead** runs it. Set Calendar back to Normal. | |
| 180 | Press **Cmd+Option+.** (or ■ Stop everything) while missions are running. | Every mission shows "Paused" with "Paused by Stop everything". **Resume** starts one again. | |
| 181 | On the phone, open ☰ › **Automations** › **🎯 Missions**. | The same missions show with their steps and findings. **Pause** one: the laptop's activity line says "Phone: mission paused". Plan one on the phone and press Start. | |
| 182 | Press **Delete** on a mission (laptop, then phone). | Each asks "are you sure?" first; after yes it's gone from both. Its project and price watches stay. | |
| 183 | Open the Safety page. | Mission steps show under "Mission: <goal>": what was done, what waited for your yes, and anything refused. | |

## Reporting

When you're done, send the table back (the numbers with Pass, Fail or skipped is plenty), plus the
screenshots and log lines for anything that failed.

You can also file each problem on GitHub with the bug form:
[github.com/CycleWatchDev/JARVIS/issues/new?template=bug_report.yml](https://github.com/CycleWatchDev/JARVIS/issues/new?template=bug_report.yml).
Pick **Mac (Apple Silicon)**, and put the checklist number in the title (for example "Mac #17:
typing doesn't appear"). GitHub issues are public, so check the log lines first and leave out phone
numbers, names, contacts and anything private.
