# Changelog

Every change to JARVIS that people will notice, newest first.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the version numbers follow [Semantic Versioning](https://semver.org/): the last number goes up for fixes, the middle one for new features, and the first one for big changes that stop something old from working.

**Changing something?** Add a line under **Unreleased** that says what changed in plain words. When a new version comes out, that section gets its number and date, and GitHub uses it as the release notes.

## [Unreleased]

### Added
- **Missions: goals that take days.** Say or type "start a mission: get my science fair project done by Friday" or "find me a used bike under $200 by the weekend", or pick **Start a mission** in the + menu. JARVIS makes a short plan with dates and shows it; nothing happens until you press **Start**. Then it works on it in the background a few steps a day: it checks your Canvas, Classroom and Schoology deadlines, searches for deals and watches prices, keeps notes and the deadline in the mission's project, drafts things, and checks how it's going. The **Missions** page (from the + menu, and **🎯 Missions** in the phone menu) shows each mission's steps done and next, what JARVIS found and anything waiting on you, with Pause, Resume, Edit, Mark done and Delete. JARVIS tells you (out loud on the laptop and on your phone) when a step needs you or a deadline is close. In the background it never buys, signs in, texts anyone or moves money; anything that needs your yes waits for you, each mission does only a few steps a day, and **Pause all** or Stop everything pauses them all.
- Earlier chats: conversations you had with JARVIS before Saved chats existed now show in the Chats list too, under their own dates and named by Claude. JARVIS brings them in once, from the brain's own conversation files on this computer, with only what was said: your words and JARVIS's answers, never tool output, thinking, the notes JARVIS adds for itself, its own quiet requests (the Gmail summary) or things that weren't said to it. Opening one carries on with it. A chat you delete doesn't come back.
- Asking about old chats: "what did we decide about the bike last week?" or "what was that recipe you gave me?" JARVIS looks through your saved chats (`chat_search`, `chat_read`) and answers from what was said, with dates. It only reads, and what it finds counts as outside content, so anything it would send or save afterwards asks first.

### Changed
- Everything said in a chat is kept: long answers are saved whole (up to 20,000 characters instead of 4,000), and opening a chat or restarting JARVIS shows the whole chat (up to 400 lines on the laptop and 200 on the phone) instead of only the last 40.

### Fixed
- The app's hang report (`logs/app-hang.txt`) no longer looks like a freeze when the laptop was only asleep: after a pause it adds a dated line saying whether the laptop slept or Python was stuck.

## [2.2.0] - 2026-12-13 - Saved chats and a deal-finding shopping agent

JARVIS 2.2 keeps every conversation, like chats in the Claude app: they're listed in the laptop sidebar and the phone menu, and opening one carries on where you left off. It also finds you the best deal on whatever you want, checks whether a sale is real, and watches prices for you. JARVIS never buys anything; you always finish a purchase yourself.

### Added
- **Saved chats, like in the Claude app.** Every conversation is now kept, and the laptop sidebar lists them under **Chats**, newest first (Today, Yesterday, Previous 7 days…). Click one to carry on where you left off: JARVIS picks that conversation back up, on the laptop and the phone. **⋯** renames or deletes a chat (delete asks first, and is for good). **New chat** sits at the top of the sidebar, and **Find a page or chat** also searches everything said in your chats.
- On the phone, the ☰ menu shows your newest chats at the top; tap one to carry on with it.
- **Shopping: JARVIS finds you the best deal.** Say "find me the best deal on noise-cancelling headphones" or "a desk chair under $150". JARVIS works out exactly what you want (asking one quick question only when it matters, like new or refurbished), checks several stores and reads their product pages, then tells you the best pick and a cheaper option, and why, in a couple of sentences. The links show in the chat and on the Shopping page; you open them and buy it yourself.
- **The sums are done properly.** Each offer's total includes shipping (and tax when the store shows it). Sellers with poor ratings or few reviews, short or no return windows, and listings missing something you asked for count against an offer. A price far below every other store is flagged as a possible scam and never picked.
- **"Is this sale real?"** A store's "was" price is checked against prices JARVIS has actually seen, and against a price-history page when one can be found. An inflated "was" price, or a "sale" that was cheaper last month, is called out. JARVIS keeps its own price history from every search and price watch, so the checks get better over time ("What has it cost before?").
- **Clean links.** Tracking and affiliate bits are taken off every store link, and link wrappers are skipped, so you go straight to the store.
- **Price watch.** "Tell me if the AirPods drop below $180", or add one on the Shopping page. Every few hours the laptop reads the store page itself (no AI, so it uses none of your Claude usage) and you get a notification on the laptop and your phone when the price drops: below your target, or any real drop if you didn't give one. Quiet hours still count. A price far below the last one is checked a second time before you're told, so a misread page can't send a false alarm. Amazon, Apple, IKEA and many brand stores can be watched; some big stores block JARVIS from reading their pages, and then the watch says so and you can ask "check my price watches".
- **A Shopping page.** On the laptop, open it from the **+** menu next to the chat box; the + menu also has a new **Find a deal** mode. On the phone, it's **🛒 Shopping** in the ☰ menu. Both show your price watches (latest price, lowest seen, your target, Check now, Pause, Delete) and your recent finds with their links.

### Safety
- **JARVIS never buys.** It doesn't add to a cart, check out, sign in, make accounts, or type card, address or coupon details; you always finish a purchase yourself.
- JARVIS now asks before opening any cart, checkout, buy-now or payment page, and refuses outright once it has read web pages in that request. Comparing prices is automatic; adding a price watch after reading web pages asks you first; deleting a watch always asks. Store pages are read only from the public internet (never this laptop or your home network), and a card number is never kept in a watch.

## [2.1.0] - 2026-12-13 - Canvas, Classroom and a clearer layout

JARVIS 2.1 works with more schools: Canvas and Google Classroom homework now joins the same list as Schoology's, so the brief, "what's due", reminders and routines all use it. The laptop sidebar names every page and opens groups in place, the phone page has a menu, and the chat box wraps onto new lines. Nothing you set up before changes.

### Added
- **Canvas and Google Classroom.** A student whose school uses Canvas or Google Classroom now gets everything a Schoology student gets: homework in the morning brief, "what's due" answers, reminders and nudges, the School card on the laptop and phone, and Routines that use homework. You can connect more than one (say Canvas and Google Classroom), and it all goes into one list.
- **Settings › School** (and Setup steps › Connect your calendar): pick Schoology, Canvas, Google Classroom or another calendar, read where to find its link, and paste it. Connected platforms show with a **Remove** button; the links themselves are never shown.
- **Canvas:** paste the link from Canvas › Calendar › Calendar Feed. The class name comes from the [brackets] in each title. Optional: a Canvas access token (Account › Settings › New Access Token) lets JARVIS see what you've turned in and what's been graded, so finished work stops showing as due. The token is only ever sent to your own school's Canvas site, and only to read.
- **Google Classroom:** each class has its own Google Calendar; paste each class calendar's "Secret address in iCal format". Homework is spotted by its link back to Classroom, and the class name comes from the calendar. Some schools turn the secret address off; then this way doesn't work.

### Changed
- **A clearer sidebar on the laptop.** Every group now shows its name next to its icon, and a group with several pages opens in place to list them, so any page is one click away and you can see where you are. **Find a page** at the top filters the list (Enter opens the first match), your phone's status sits near the bottom, and a button shrinks the sidebar to icons (names show on hover). When an open page would leave the chat too narrow, the sidebar shows icons only for now.
- **A menu on the phone.** Tap ☰ at the top left: Hands-free, the screen, the remote, the clipboard, flashcards, homework help, notifications, routines, memory, safety and sharing are grouped there, in place of the long row of buttons under the chat. Opening one closes the others, so one thing shows at a time; **Chat and today** goes back.
- **The chat box wraps onto new lines** instead of running on in one long line, on the laptop and the phone. It grows as you type (up to 7 lines on the laptop, 5 on the phone), then scrolls. Enter sends; on the laptop, Shift+Enter starts a new line.

### Fixed
- Syncing a calendar called "Calendar" no longer hid the homework of one called "Calendar 2".
- The "calendar link was refused" message no longer tells Canvas and Classroom students to get a new link from Schoology.

## [2.0.0] - 2026-12-12 - A JARVIS you can trust

JARVIS 2.0 is about trust: one button (or one sentence) stops everything, you choose what JARVIS may do area by area, a Safety dashboard shows what it did today, routines do a few things for you when something happens, and the phone link is harder to misuse. Paired phones keep working; on Windows, Settings › Phone may offer to update the firewall rule.

### Added
- **Stop everything.** Press **Ctrl+Alt+.** (Cmd+Option+. on a Mac), tap **■ Stop** at the top of the phone page, press **Stop everything** in Settings > Safety, or say "Jarvis, stop everything". It ends JARVIS's answer, any build, focus mode and speech at once, and answers any question waiting on your phone "no". The words are recognised on the laptop and never sent to Claude.
- **What JARVIS may do, area by area.** In Settings > Safety (or 🛡 Safety on the phone), email, files, web browsing, apps and the screen, phone and texts, and the calendar can each be set to Normal, Ask once per session, Ask every time, or Off. They can only make JARVIS more careful; money and passwords are always off. Only your own click changes them.
- **The Safety dashboard** shows today: what JARVIS did by itself, what it asked, what you answered, what it refused, and any stops. The full history of questions and refusals is still below.
- **SAFETY.md** starts with a five-minute, plain-language summary for parents.
- **Routines: when something happens, JARVIS does a few things for you.** Set them up with clicks in **Settings › Routines** on the laptop, or **🔁 Routines** on the phone. No code.
- **Four ways to start one:** a time on the days you pick ("weekdays at 3:30 PM"), a phrase you say or type ("Jarvis, homework time"), JARVIS starting up, or your school calendar (new work posted, or something due tonight).
- **Steps JARVIS does for you:** say something, read what's due or the morning brief out loud, open an app or a web page, start focus mode, play music, send a note to your phone, or "Ask JARVIS to…" anything in your own words.
- **Three ready-made routines** to switch on: **Morning** (weekdays 7:00 AM: the brief and a note on your phone), **Homework time** (say it: what's due tonight, 45 minutes of focus, study music) and **Bedtime** (9:30 PM: what's due tomorrow, time to wind down). Edit them to make them yours.
- **Run now** and **Dry run** (shows what each step would do, and whether it would ask you first, without doing anything).

### Changed
- On the laptop, the **Computer** card (CPU, memory, network and the quick actions) is now at the top of the right-hand column, above **Due**.

### Safety
- A routine can never do more than you could by asking. Anything that asks you today still asks (on your phone if you're using it, otherwise on the laptop), and if nobody answers in time the step is skipped, never done.
- Routines never send texts or email, delete, run commands, move money or type passwords on their own, and they can't change settings or other routines. Only your own clicks make or change a routine.
- **Stop everything** ends a running routine. Every routine run, and each step, shows on the Safety page.

### Security
- The paired phones' keys and the phone link's push and HTTPS key files are now private to JARVIS's own rules: refused in any tool call and hidden in logs. On a Mac, the file holding the phone keys is readable only by you.
- Files sent from the phone get Windows' "downloaded from the internet" mark, so SmartScreen and Office's Protected View check them before they open.
- The list of uploads waiting to go with a message is capped at 200.
- The phone page counts a connection as Tailscale only when it arrives on this laptop's own Tailscale address. Other 100.x addresses (some hotel, school and phone-hotspot networks use them) are refused, and the pairing code never labels one "Tailscale".
- Windows: JARVIS's firewall rule now lets Tailscale phones reach only the laptop's own Tailscale address. Settings › Phone offers **Update** for the older, wider rule (Windows asks first).
- The key in a pairing QR code works once: the phone's first request gets a new key, wrapped in the old one, and the code stops working. Phones paired before keep working and switch to a new key by themselves (on an iPhone, open both Safari's and the home-screen JARVIS within 30 days).
- New setting, off by default: **Secure address only**. Once the secure (Tailscale HTTPS) address is ready, the phone page refuses plain http, and a phone that has moved to the secure address forgets the key it kept for the plain address.
- The phone list shows where each phone last connected from, so an unfamiliar address stands out.
- The phone page only answers to the laptop's own names and addresses (blocks DNS rebinding), and a replayed "check for news" request can't empty the shared-file box.

## [1.11.0] - 2026-12-12 - Anyone can have a JARVIS

### Added
- **Install JARVIS without a terminal.** Each release now has a Windows installer (`JARVIS-Setup-x.y.z.exe`) and a Mac app (`JARVIS-x.y.z-mac.dmg`, for Apple Silicon). They hold JARVIS and everything it needs, so there's no Python to install. Windows and macOS ask "are you sure?" the first time because JARVIS isn't signed with a paid certificate; [docs/INSTALL.md](docs/INSTALL.md) says exactly what to click.
- **Setup steps in the app.** The first time the installed JARVIS opens, it walks you through signing in to Claude, picking a voice, testing the microphone, pairing your phone, and connecting your school calendar and Gmail. Skip any step; they stay in **Settings > Setup steps**. JARVIS never asks for an API key.
- **One-click updates for the installed app.** Click **Update now**, read what's new, and say yes. JARVIS downloads the new installer from GitHub, checks it, installs it and opens again. The version you had is kept: if the new one doesn't start, JARVIS goes back to it by itself and tells you.
- **"Jarvis, check yourself."** Say or type it (or press **Check** in Settings) and JARVIS checks the microphone, speakers, brain, phone link and calendar, and says in plain words how to fix any problem. It only looks; it never changes a setting. `python -m jarvis doctor` shows the same check first.

## [1.10.0] - 2026-12-12 - JARVIS remembers

### Added
- **JARVIS learns as you talk.** Tell him something lasting about yourself, like "I have Geometry with Mrs. Rivera" or "short answers in the morning, please", and he keeps it and says "I'll remember that." He only learns from your own words, never from emails, web pages, files or the screen. You'll see these on the Memory page as "JARVIS picked this up".
- **"Jarvis, forget that."** Say or type it on the laptop or the phone and he forgets what he just saved. "Forget that I have band on Tuesdays" finds the closest memory. He asks you first.
- **What I remember, on your phone.** Tap **🧠 What I remember** on the phone page to see, add, edit and forget memories. Forget asks you first.
- **One conversation everywhere.** Start a conversation on the laptop and carry on from your phone, or the other way round. The phone shows what was said on the laptop ("On the laptop"), and the laptop shows JARVIS's answers to the phone. After a restart, the last conversation is still there. **New conversation** (over the chat on the laptop, ✨ on the phone, or "Jarvis, new conversation") starts fresh; JARVIS still remembers what's on the Memory page.
- **Projects.** "The science fair" can hold its notes, files, deadlines and what you said about it. Ask JARVIS ("add a note to the science fair…", "the science fair board is due March 14") or use **Memory › Projects**. Mention a project and JARVIS picks it up. Deadlines also go on your list, with reminders.
- **Encrypted backup.** **Memory › Backup** saves JARVIS's memories, projects and settings to one file locked with a passphrase you choose. Restore it on a new laptop. Your private settings file and phone pairings are never in it.

### Fixed
- Phone answers now show in the laptop's chat, and laptop conversations show on the phone, instead of each keeping its own half.
- The chat on the laptop and the phone is no longer empty after JARVIS restarts.

## [1.9.0] - 2026-12-12 - Study copilot

### Added
- **Flashcards from anything.** Send JARVIS your notes, a photo of a page, a PDF or a Schoology material and say "make flashcards from this". The deck is ready to review on the phone (🃏 **Flashcards**): see the question, tap **Show answer**, then **Again**, **Good** or **Easy**. Spaced repetition brings each card back at the right time: a missed card in ten minutes, a known one days later.
- **Quiz me, by voice.** "Jarvis, quiz me on chapter 4" asks the cards out loud, judges your answer, tells you the right one when you miss, and keeps score. It works on the laptop and the phone, hands-free too.
- **Homework hints, not answers.** Tap 📚 **Homework help** on the phone and snap the worksheet. JARVIS explains the idea and gives the next step, and only shows a full answer when you ask it to check yours.
- **Week planner and test countdown.** A test or quiz on your calendar starts a review plan a week out. Work due soon gets a "finish it" block the day before, and late work gets a catch-up block today. The plan is made fresh from your calendar every time, so it moves when something is done or slips. Today's blocks and the countdown show on the phone's Today card, the laptop's new **Study** card and in the morning brief. "Jarvis, plan my week" says it all.

### Fixed
- On the phone, an empty focus bar with a Stop button no longer shows when focus mode is off. The laptop's focus chip had the same problem. - 2026-12-12 - Your day, handled

## [1.8.0] - 2026-12-12 - Your day, handled

### Added
- **Nudges.** JARVIS speaks up once when something needs you: work that just went past its due time and isn't marked done, what's still due tonight (after school), new work posted on your school calendar, and, with the Schoology API keys, new grades and announcements. Each nudge shows on the laptop (a **Nudges** card under **Due**) and on the phone with **Done**, **Snooze 1 h**, **Dismiss** and **Not this kind**. They stay quiet at night (they wait until morning) and are shown, not spoken, during school.
- **Evening recap.** At a time you pick (5–10:30 PM): what got done today, what's due tomorrow, and one idea for tonight. On the laptop, as a phone notification, and in the phone chat with 🔊. Off until you turn it on.
- **Focus mode.** "Jarvis, focus for 45 minutes on chemistry" starts a countdown on the laptop (🎯 on the Nudges card) and the phone (on the Today card), with a Stop button. Nudges wait silently until it ends, then JARVIS checks in and says how many came in.
- **An off switch for each kind.** Settings › **Nudges** on the laptop, and 🔔 **Notifications** on the phone, have a switch for every kind of nudge and for the evening recap. "Jarvis, stop telling me about new work" asks first, then turns that kind off.

## [1.7.1] - 2026-12-12 - Talking from the phone works

### Fixed
- **Talking from the phone works.** Every phone recording failed with "couldn't read the recording", because the newer audio library dropped an option the speech model still used. Recordings are now decoded directly.

## [1.7.0] - 2026-12-12 - JARVIS talks back on your phone

### Added
- **Talk to JARVIS from your phone.** Hold **🎙** on the phone page and speak, then let go. The laptop writes down your words with the same speech model voice mode uses, and they go to JARVIS like a typed message. JARVIS reads the answer out loud on your phone in his own voice. Tap **🔊** on any answer to hear it again.
- **Notifications on your phone.** Tap **🔔 Notifications** on the phone page and turn them on. Reminders, finished builds, JARVIS's "Shall I?" questions, and his answers while the page is closed now show up on your phone. Only your phone can read them. On an iPhone, open JARVIS from the Home Screen to turn them on. Turn them off on the phone or under **Pair your phone** on the laptop.
- **Morning brief.** Pick a time under **🔔 Notifications** and JARVIS sends what's due today, anything overdue, tomorrow's work and the weather every morning. **Brief me now** sends one straight away.
- **Hands-free on the phone.** Tap **👂 Hands-free** and say "Hey Jarvis, what's due tomorrow?" without touching anything. Say just "Hey Jarvis" and wait for the chime to ask your question. It turns itself off after five quiet minutes, or when you leave the page.
- **Today card.** The top of the phone page shows what's due today (with times), anything overdue, the next event on your school calendar, and the weather. It keeps itself up to date.
- **A secure address over Tailscale.** When HTTPS is switched on in your Tailscale account, the phone page gets a secure `https://` address, which iPhones need before they allow the microphone and notifications. New Tailscale pairing codes use it. A phone paired the old way shows **Switch to the secure address**, which moves it over without pairing again.

### Fixed
- **iPhone photos (HEIC).** Photos picked with the 📎 are turned into JPEGs on the phone, and photos shared from the Photos app now open on the laptop too (the new `pillow-heif` package), so JARVIS can look at them.
- A phone request that was too big now always gets its answer, instead of the connection being cut first on a Mac.

## [1.6.0] - 2026-12-12 - Your phone as a remote

### Added
- **Phone remote.** Tap **🎛 Remote** on your phone for play/pause, next and previous track, volume, the next and previous slide, and Lock. It can't type, click or unlock. Turn it off under **Pair your phone** on the laptop.
- **Shared clipboard.** Tap **📋 Clipboard** on your phone to send text to the laptop's clipboard, or get the laptop's clipboard on your phone. The laptop notes each time, and JARVIS's private links and keys never leave it.
- **Share from other iPhone apps.** Under **Share from other apps** on the phone page, JARVIS walks you through a 3-step Shortcut. Then **Share › Send to JARVIS** in Photos, Safari or Files saves the file to the **JARVIS From phone** folder, and it waits in the phone page, ready for your question.

### Fixed
- **A home-screen JARVIS that said "Offline".** When the laptop moves to a Wi-Fi network that isn't marked as home, the phone page now says so ("Not home Wi-Fi") and how to fix it, and the box under the gauges on the laptop says "Your phone can't connect". It reconnects by itself once you click **Mark as home**.
- New pairing codes use the laptop's name on the network (like `mylaptop.local`) instead of its number, so a home-screen JARVIS keeps working when the router gives the laptop a new address.
- The Safari JARVIS and the home-screen JARVIS on the same phone no longer trip over each other's request numbers.

## [1.5.0] - 2026-12-12 - Photos, files and your phone

### Added
- **Attachments.** The 📎 next to the chat box, on the laptop and on your phone, sends JARVIS a photo, file or video. JARVIS looks at photos and reads PDFs, Word documents and text files. It can't watch videos, and says so. Files from your phone are saved in a **JARVIS From phone** folder; send one with no words and JARVIS just saves it. JARVIS can only open what you attached.
- **Show me the screen** on your phone: a snapshot of the laptop's screen. The laptop notes each time, and you can turn it off under **Pair your phone** on the laptop.
- **Send to phone.** Ask JARVIS to "send my essay to my phone" or "send me that link" (it asks first), or click the phone button on any file in **This computer > Files** or **Downloads**. It shows up in JARVIS on your phone to download or open.

### Fixed
- An open phone page now keeps showing new messages after JARVIS restarts, without a reload.

## [1.4.0] - 2026-12-12 - JARVIS on your phone

### Added
- **JARVIS on your phone.** Click **Pair your phone** under the gauges, turn it on, mark your home Wi-Fi, press **Pair a phone** and scan the code with your phone's camera. Your phone gets a JARVIS page; add it to your home screen and it gets the JARVIS arc-reactor icon: type to JARVIS, answer its "Shall I?" questions with Yes or No, and watch or stop your builds. It works only on networks you've marked as home, or anywhere over [Tailscale](https://tailscale.com). Every request is signed with a key that never leaves the phone, and a phone can't do anything you couldn't do by typing to JARVIS on the laptop ([SAFETY.md](https://github.com/CycleWatchDev/JARVIS/blob/main/SAFETY.md)).
- **Phone can't connect on Windows?** The phone page offers **Allow**, which adds one narrow firewall rule after Windows' own admin prompt. Without it, a home network can silently block your phone.

### Changed
- **A tidier sidebar, with nothing in two places.** Activity is gone: Builds and the task queue are at the bottom of the **+** menu, and Show me how is one of its modes. **Camera & gestures** and **HUD** have their own sidebar buttons again. Safety moved into Settings. The model choice is only in the **+** menu now, so it left Settings.

## [1.3.0] - 2026-12-11 - The + menu and @

### Added
- **The + button** next to the chat bar: choose Chat, Think hard, Build or Show me how for your next message, and the model for it (Sonnet, Opus or Fable, the same setting as Settings > Brain). It goes back to Chat after sending.
- **@ in the chat bar** points JARVIS at one app, connected account, recent file or contact (type `@` and pick), so it goes straight to the right place. It only points: every safety rule still applies.
- Two new checks (35 and 36) in the [Mac test checklist](https://github.com/CycleWatchDev/JARVIS/blob/main/docs/MAC_TESTING.md).

## [1.2.0] - 2026-12-11 - Big task mode

### Added
- **Big task mode.** Say "think hard about..." or "take your time" and that one request goes to the strongest model with the most thinking. Say "build me a website for my chess club" (or use Activity > Builds) and, after one yes, a separate Claude Code worker builds it in your JARVIS Projects folder while you carry on; you get a notification when it's ready. It works only in that folder, runs only its own code, and never installs or publishes anything by itself ([SAFETY.md](https://github.com/CycleWatchDev/JARVIS/blob/main/SAFETY.md)).
- **Choose the brain**, at the top of Settings: Sonnet (the quick default), Opus or Fable for everyday answers, and separately for big tasks (Fable by default).
- Three new checks (32 to 34) in the [Mac test checklist](https://github.com/CycleWatchDev/JARVIS/blob/main/docs/MAC_TESTING.md).

### Changed
- Everyday answers now use Sonnet by default, for quicker replies. Pick Opus or Fable in Settings if you prefer.

## [1.1.0] - 2026-12-11 - Show me how

### Added
- **Show me how**: say or type "Show me how to make a chart in Excel" (or use the box at the top of Activity, the home screen or the command bar) and JARVIS teaches you on your own screen: it says one step, rings the spot, and waits while you do it yourself, then checks and gives the next. It never clicks for you unless you say "do it for me". "Hey Jarvis" stops it.
- A shorter sidebar: five groups with tabs instead of a long row of icons.
- Three new checks (29 to 31) in the [Mac test checklist](https://github.com/CycleWatchDev/JARVIS/blob/main/docs/MAC_TESTING.md) for Show me how and Report a problem.
- **Report a problem** (Settings > App): puts together JARVIS's version, your kind of computer and the end of its log, with links, emails, phone numbers and your user folder hidden. You read it all first; it goes on your clipboard and GitHub's bug form opens, and you paste it and press Submit yourself.

### Changed
- Newer versions of Pillow, pypdf, requests, Playwright and pyvda (Dependabot).

## [1.0.1] - 2026-12-11 - Mac loading fix

### Fixed
- **Mac:** the JARVIS window no longer sits on its loading screen forever. The page's safety rule blocked the way pywebview links the page to Python on a Mac, so the page never heard back from JARVIS. A Mac now gets a copy of each page that allows that link; other scripts stay blocked as before. Windows is unchanged.
- If the window ever can't reach JARVIS, it now says "This window can't reach JARVIS" after 20 seconds instead of waiting silently, and JARVIS writes a warning in its log.
- **Mac tests:** the setup test for a Mac without PyObjC now really runs without PyObjC on a real Mac.

### Changed
- **Setup is quicker on both systems.** It installs with uv, about twice as fast as pip, and falls back to pip if uv can't.
- **Mac:** no Python 3.12? Setup asks "Download it now?" and fetches a private copy just for JARVIS, with no password.
- **Mac:** no Claude Code? Setup asks, and installs it on a yes.
- Setup asks "Does your school use Schoology?" A no skips that step.
- **Windows:** setup now needs Python 3.11 or newer (3.10 is too old for the newest Pillow, which JARVIS uses for images).

### Added
- **Update alerts:** once a day JARVIS asks GitHub whether a new version is out. If one is, you get a notification and a card in the app. **Update now** installs it only after you say yes, never over changes you made yourself, and then offers to restart JARVIS. A ZIP download opens the release page instead. Turn it off in Settings > App > Check for updates. Nothing about you is sent.
- **A Mac test checklist** ([docs/MAC_TESTING.md](https://github.com/CycleWatchDev/JARVIS/blob/main/docs/MAC_TESTING.md)): 28 pass/fail checks, from "it opens" to gestures and texting yourself.
- **Mac permissions up front:** the last setup step asks for Microphone, Screen Recording and Accessibility one at a time, before JARVIS starts, so nothing needs a restart later. If macOS doesn't switch one on by itself, setup opens the right System Settings page.
- New automatic checks on GitHub: one opens the real JARVIS window on a Mac and waits for it to load, and one runs both real setup scripts on clean Windows and Mac computers.
- For people who help build JARVIS: a security policy (report safety holes privately), a code of conduct, a pull request checklist, a Team section in the README, weekly Dependabot checks, and this changelog. New versions on GitHub now get their release notes from this file automatically.

## [1.0.0] - 2026-12-10 - First public release

The first public release of JARVIS: a personal AI assistant for Windows and Mac, powered by your own Claude account. No API key is needed.

### Added
- **Voice:** say "Hey Jarvis", or press Ctrl+Alt+J (Cmd+Option+J on a Mac).
- **Computer control:** opens apps, clicks, types, reads the screen, manages files, and controls music and volume.
- **Texting** through your phone (Phone Link on Windows, Messages on a Mac), always confirmed by you first.
- **Hand gestures** with your webcam: point, a quick fist to click or drag, two fingers to scroll, an open palm to pause, and a wave to wake.
- **School:** Schoology courses and due dates, reminders, and a morning briefing.
- **Memory, web search,** and the apps you've connected to Claude.
- **Safety:** JARVIS asks before it sends, deletes, runs commands or changes settings. It never moves money or types passwords, and it stops trusting instructions it finds in web pages and emails. The rules are in [SAFETY.md](https://github.com/CycleWatchDev/JARVIS/blob/main/SAFETY.md) and are checked by over 1,200 tests on real Windows and Mac computers.

### Known limits
- The Mac version is new and hasn't been used much on real Macs yet. Please report what goes wrong.
- No Linux version yet.
- Windows and macOS may warn about an unrecognized app the first time, because JARVIS isn't signed by a paid developer account.

[Unreleased]: https://github.com/CycleWatchDev/JARVIS/compare/v2.2.0...HEAD
[2.2.0]: https://github.com/CycleWatchDev/JARVIS/compare/v2.1.0...v2.2.0
[2.1.0]: https://github.com/CycleWatchDev/JARVIS/compare/v2.0.0...v2.1.0
[2.0.0]: https://github.com/CycleWatchDev/JARVIS/compare/v1.11.0...v2.0.0
[1.11.0]: https://github.com/CycleWatchDev/JARVIS/compare/v1.10.0...v1.11.0
[1.10.0]: https://github.com/CycleWatchDev/JARVIS/compare/v1.9.0...v1.10.0
[1.9.0]: https://github.com/CycleWatchDev/JARVIS/compare/v1.8.0...v1.9.0
[1.8.0]: https://github.com/CycleWatchDev/JARVIS/compare/v1.7.1...v1.8.0
[1.7.1]: https://github.com/CycleWatchDev/JARVIS/compare/v1.7.0...v1.7.1
[1.7.0]: https://github.com/CycleWatchDev/JARVIS/compare/v1.6.0...v1.7.0
[1.6.0]: https://github.com/CycleWatchDev/JARVIS/compare/v1.5.0...v1.6.0
[1.5.0]: https://github.com/CycleWatchDev/JARVIS/compare/v1.4.0...v1.5.0
[1.4.0]: https://github.com/CycleWatchDev/JARVIS/compare/v1.3.0...v1.4.0
[1.3.0]: https://github.com/CycleWatchDev/JARVIS/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/CycleWatchDev/JARVIS/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/CycleWatchDev/JARVIS/compare/v1.0.1...v1.1.0
[1.0.1]: https://github.com/CycleWatchDev/JARVIS/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/CycleWatchDev/JARVIS/releases/tag/v1.0.0
