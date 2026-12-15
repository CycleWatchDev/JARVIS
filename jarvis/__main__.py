"""Command line.

  python -m jarvis check            test your Schoology / calendar setup
  python -m jarvis sync             pull everything now
  python -m jarvis today|week|overdue|brief
  python -m jarvis course "Biology"
  python -m jarvis ask "what do I need to study for this week?"
  python -m jarvis chat             text conversation with JARVIS
  python -m jarvis run              background: sync + reminders + morning briefing
  python -m jarvis voice            run + "Hey Jarvis" voice assistant
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys

from .config import Config
from .store import Store


def utf8_console(streams=None) -> None:
    """Windows consoles and pipes default to cp1252, so printing an assignment title with an emoji
    or a non-English letter raises UnicodeEncodeError. Switch our output to UTF-8 and never crash."""
    for s in streams if streams is not None else (sys.stdout, sys.stderr):
        try:
            s.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def _stop_builds(data_dir) -> bool:
    """The emergency stop: every build that's still working."""
    from .bigtask import builds_for
    b = builds_for(data_dir)
    ids = list(b.running)
    for build_id in ids:
        b.stop(build_id)
    return bool(ids)


def _stop_focus(store) -> bool:
    from . import nudges
    return bool(nudges.focus_stop(store).get("note", "").startswith("Focus ended"))


def _setup(args):
    cfg = Config.load(args.env)          # first: the log filter needs the secrets it must hide
    from .logs import setup_logging
    setup_logging(cfg.data_dir, verbose=args.verbose)
    return cfg, Store(cfg.db_path, cfg.timezone)


def cmd_check(cfg: Config, store: Store) -> int:
    ok = True
    print(f"Data folder: {cfg.data_dir}")
    print(f"Time zone:   {cfg.timezone}")
    if cfg.has_api:
        from .sync import make_client
        try:
            me = make_client(cfg).get("users/me")
            print(f"Schoology API: OK, signed in as {me.get('name_display') or me.get('id')}")
        except Exception as exc:
            ok = False
            print(f"Schoology API: FAILED - {exc}")
    else:
        print(f"Schoology API: not configured (get keys at https://{cfg.schoology_domain}/api)")
    from .privacy import explain_fetch_error
    if getattr(cfg, "canvas_token", None):
        from .sources import canvas_api
        try:
            canvas_api.CanvasClient(canvas_api.domain_from(cfg) or "", cfg.canvas_token).me()
            print("Canvas token: OK")
        except Exception as exc:
            ok = False
            print(f"Canvas token: FAILED - {exc if isinstance(exc, canvas_api.CanvasError) else explain_fetch_error(exc)}")
    from .sources.school import feeds as school_feeds
    feeds = school_feeds(cfg)
    from .sources.ical import fetch_ics, parse_ics
    for feed in feeds:
        name = feed.name
        try:
            n = len(parse_ics(fetch_ics(feed.url), feed.name, cfg.timezone, platform=feed.platform))
            print(f"Calendar '{name}': OK, {n} items in range"
                  + (" (the calendar is empty: Schoology only shares a feed once it has entries)"
                     if not n and feed.platform == "schoology" else ""))
        except Exception as exc:
            ok = False
            print(f"Calendar '{name}': FAILED - {explain_fetch_error(exc)}")
    if not cfg.has_school and not feeds:
        ok = False
        print("No school connected yet. Run Setup, or paste your Schoology, Canvas or Google Classroom "
              "calendar link in Settings > School.")
    return 0 if ok else 1


def run_voice(cfg, store, args) -> int:
    """JARVIS: startup sequence -> voice + the app (or the small HUD) + reminders.
    The window runs on the main thread; startup checks and the conversation run on a worker thread."""
    import os
    import queue as _q
    import threading
    from .agent import Jarvis
    from .reminders import Daemon, Notifier
    from .tasks import Planner
    from .voice import Ears, Speaker, VoiceConfirmer, converse, greeting

    address = os.environ.get("JARVIS_ADDRESS", "sir")
    from .prefs import Prefs
    prefs = Prefs(cfg.data_dir)            # the Settings page's values, shared by every part of JARVIS
    typed: _q.Queue = _q.Queue()
    stop_task = threading.Event()          # the HUD's Stop: end the current request
    # Trust (1.12): the Settings > Safety area rules, and the emergency stop that ends everything at once
    from . import trust
    trust.clear_stoppers()
    trust.attach(prefs, store)
    trust.on_stop_all("the current request", stop_task.set)
    trust.on_stop_all("builds", lambda: _stop_builds(cfg.data_dir))
    trust.on_stop_all("focus mode", lambda: _stop_focus(store))
    from . import routines                 # routines (1.13): the emergency stop ends a running one
    trust.on_stop_all("routines", routines.stop_all)
    stop_key = trust.start_hotkey()        # Ctrl+Alt+. (Cmd+Option+. on a Mac)
    hud = boot = None
    booted = threading.Event()
    if not args.no_hud and os.environ.get("JARVIS_APP", "1") != "0":
        try:                                  # the JARVIS app: full window + the orb that follows you
            from . import app as jarvis_app
            if jarvis_app.available():
                play = os.environ.get("JARVIS_BOOT", "1") != "0"
                # the launch music plays even in quiet hours (the user's choice, 2026-12-06);
                # Settings > Launch music turns it off
                hud = jarvis_app.AppUI(on_submit=typed.put, on_stop=stop_task.set, cfg=cfg, planner=Planner(store),
                                       boot=play, music=play, on_boot_done=booted.set, prefs=prefs)
                boot = hud
        except Exception as exc:
            from .app import splash
            splash.close()
            logging.getLogger("jarvis").warning("JARVIS app unavailable, using the small HUD: %s: %s", type(exc).__name__, exc)
            print(f"(JARVIS app unavailable, using the small HUD: {exc})")
            hud = boot = None
    if not args.no_hud and hud is None:
        try:
            from .hud import HUD
            hud = HUD(on_submit=typed.put, on_stop=stop_task.set)
            if os.environ.get("JARVIS_BOOT", "1") != "0":
                from .boot import BootSequence
                hud.root.withdraw()

                def after_boot():
                    hud.root.deiconify()
                    booted.set()
                boot = BootSequence(hud.root, after_boot)
            else:
                booted.set()
        except Exception as exc:
            print(f"(HUD unavailable: {exc})")
            hud = boot = None
    if hud is None:
        booted.set()

    def report(label, value, ok=True):
        print(f"  {label:<26}{value}")
        if boot:
            boot.report(label, value, ok)

    state: dict = {}
    stopping = threading.Event()          # set when the HUD has gone and JARVIS is ending on purpose
    import logging as _logging
    _log = _logging.getLogger("jarvis")
    _log.info("JARVIS started (process %s)", os.getpid())

    def worker():
        level = hud.set_level if hud else None
        speaker = Speaker(voice_hint=args.voice_name, on_level=level, prefs=prefs)
        trust.on_stop_all("speech", speaker.stop)
        if hasattr(hud, "attach_voice"):
            hud.attach_voice(speaker)
        threading.Thread(target=speaker.prewarm, name="jarvis-voice-cache", daemon=True).start()
        from .tts import VOICES
        engine = VOICES[speaker.choice()].engine if speaker.choice() in VOICES else "edge"
        if engine != "edge" and not speaker.laptop.download(engine):
            report("VOICE SYNTHESIS", f"ONLINE (OLD VOICE; {speaker.voice_label.upper()} DOWNLOADING)")
        elif engine != "edge":
            # load the voice now (a few seconds) so the first reply isn't kept waiting
            threading.Thread(target=lambda: speaker._synth_laptop(speaker.choice(), "Ready."),
                             name="jarvis-voice-warm", daemon=True).start()
            report("VOICE SYNTHESIS", f"ONLINE ({speaker.voice_label.upper()})")
        else:
            report("VOICE SYNTHESIS", f"ONLINE ({speaker.voice_label.upper()})")
        Daemon(cfg, store, Notifier(cfg, speaker.say), prefs=prefs).start_background()
        planner = Planner(store)
        report("SCHOOLOGY", f"{len(planner.named_range('week'))} ITEMS THIS WEEK")
        try:
            ears = Ears(args.whisper, on_level=level)
            ears.attach_speaker(speaker, prefs)      # barge-in: talk over JARVIS to cut him off
            report("SPEECH RECOGNITION", "ONLINE")
            keys = "CMD+OPTION+J" if sys.platform == "darwin" else "CTRL+ALT+J"
            report("WAKE WORD", "ARMED" if ears.oww else f"HOTKEY ONLY ({keys})", bool(ears.oww))
            import time as _t
            _t.sleep(2.2)
            if ears.mic_blocked:
                from .voice import mic_blocked_hint
                report("MICROPHONE", "BLOCKED BY " + ("MACOS" if sys.platform == "darwin" else "WINDOWS"), False)
                print(mic_blocked_hint())
        except Exception as exc:
            report("MICROPHONE", "UNAVAILABLE", False)
            print(f"{exc} Type in the HUD instead.")
            ears = None

        async def go():
            from .voiceid import VoiceID
            voiceid = VoiceID(cfg.data_dir) if ears else None
            if voiceid is not None and voiceid.enrolled:
                report("VOICE ID", "YOUR VOICE ONLY", True)
            j = Jarvis(cfg, store, confirmer=VoiceConfirmer(speaker, ears, hud, voiceid) if ears else None,
                       on_activity=hud.activity if hud else None)
            async with j:
                loop = asyncio.get_running_loop()
                trust.on_stop_all("the brain", lambda: asyncio.run_coroutine_threadsafe(j.interrupt(), loop))
                from .bridge import start_bridge     # the JARVIS page in the Claude app can hand over tasks
                state["bridge"] = start_bridge(j, hud, ears)
                if hasattr(hud, "attach"):
                    hud.attach(state["bridge"], asyncio.get_running_loop())
                from .companion import start_companion     # JARVIS on your phone (the phone box in the app)
                state["companion"] = start_companion(j, state["bridge"], hud, prefs, cfg.data_dir, ears=ears,
                                                     whisper=args.whisper, planner=planner, address=address)
                if hasattr(hud, "attach_companion"):
                    hud.attach_companion(state["companion"])
                trust.on_stop_all("the phone's questions", state["companion"].cancel_questions)
                # routines (1.13): their questions and "Ask JARVIS to…" steps use the same brain and yes/no
                routines.attach(jarvis=j, bridge=state["bridge"], loop=loop, companion=state["companion"])
                from . import missions        # missions (2.3): their brain steps and yes/no use the same parts
                missions.attach(jarvis=j, bridge=state["bridge"], loop=loop, companion=state["companion"])
                report("CLAUDE CORE", "ONLINE" if j.online else "OFFLINE: RECONNECTS WHEN ASKED", j.online)
                from .agent import _windows_mcp_server
                report("DESKTOP CONTROL", "ONLINE" if _windows_mcp_server(cfg) else "OFF", bool(_windows_mcp_server(cfg)))
                if boot:
                    boot.all_ready()
                await asyncio.to_thread(booted.wait, 60)
                from .quiet import quiet_now
                if quiet_now(cfg):            # signing in at school or at night: greet on screen only
                    print(f"JARVIS: {greeting(planner, address)}")
                else:
                    speaker.say(greeting(planner, address))
                routines.started()            # "when JARVIS starts" routines, after the greeting
                if ears:
                    # a glitch (audio device unplugged, a bad transcription) restarts the listening
                    # loop instead of ending JARVIS; only a burst of failures gives up
                    import time as _time
                    failures: list[float] = []
                    while True:
                        try:
                            await converse(j, speaker, ears, hud=hud, typed=typed, address=address,
                                           voiceid=voiceid, stop=stop_task,
                                           on_command=getattr(hud, "hud_voice", None))
                            break                       # "goodbye"
                        except Exception:
                            if stopping.is_set():
                                return                  # ending on purpose: not a crash
                            _logging.getLogger("jarvis").exception("conversation loop crashed")
                            now = _time.monotonic()
                            failures = [t for t in failures if now - t < 120] + [now]
                            if len(failures) >= 5:
                                raise
                            speaker.say(f"Bear with me, {address}. I hit a snag and I'm back.")
                            await asyncio.sleep(3)
                else:
                    while True:
                        text = await asyncio.to_thread(typed.get)
                        if trust.wants_stop_all(text):       # never sent to Claude
                            speaker.say(trust.stop_all("typed")["say"])
                            continue
                        said = routines.heard(text)           # a routine's phrase: also never sent to Claude
                        if said is not None:
                            speaker.say(said)
                            continue
                        if hud:
                            hud.set("thinking", text)
                        await speaker.speak_stream(j.stream(text), on_text=lambda t: hud and hud.set("speaking", t))
                        await asyncio.to_thread(speaker.wait)
                        if hud:
                            hud.set("idle")
        try:
            asyncio.run(go())
            state.setdefault("reason", "said goodbye")
        except Exception as exc:
            if stopping.is_set():
                return
            state["reason"] = f"error: {type(exc).__name__}"
            print(f"JARVIS stopped: {exc}")
            report("CORE", f"ERROR: {exc}"[:60], False)
            speaker.say("I've hit a problem and need restarting. The details are on screen.")
            speaker.wait(15)
        finally:
            if state.get("bridge"):
                state["bridge"].stop()
            if state.get("companion"):
                state["companion"].stop()
            if hud:
                if hasattr(hud, "root"):
                    hud.root.after(0, hud.close)
                else:
                    hud.close()

    t = threading.Thread(target=worker, name="jarvis-brain", daemon=True)
    t.start()
    if hud:
        hud.run()
        stopping.set()
        state.setdefault("reason", hud.stop_reason or "the HUD window was closed")
    else:
        t.join()
    _log.info("JARVIS stopped: %s", state.get("reason", "unknown"))
    return 0


def main(argv=None) -> int:
    utf8_console()
    from .windowless import hide_child_consoles
    hide_child_consoles()          # started from the icon: no "claude" console window to close by mistake
    p = argparse.ArgumentParser(prog="jarvis")
    p.add_argument("--env", default=None, help="path to .env")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    for c in ("check", "sync", "today", "tomorrow", "week", "overdue", "brief", "courses", "chat", "run",
              "setup", "login", "mcp", "connect", "doctor"):
        sub.add_parser(c)
    sp = sub.add_parser("course"); sp.add_argument("name")
    sp = sub.add_parser("ask"); sp.add_argument("question", nargs="+")
    sp = sub.add_parser("done"); sp.add_argument("id")
    sp = sub.add_parser("audio", help="microphones, speakers and speech models")
    sp.add_argument("--speak", action="store_true", help="say a test sentence")
    sp.add_argument("--listen", type=float, default=0, metavar="SECONDS", help="test the microphone")
    sp.add_argument("--whisper", default="base.en")
    sp = sub.add_parser("voice-match", help="tune JARVIS's voice to the style of a clip you have")
    sp.add_argument("clips", nargs="+", help="audio or video files (mp4, mkv, mp3, wav...)")
    sp.add_argument("--start", type=float, default=None, help="seconds into each clip to start")
    sp.add_argument("--end", type=float, default=None, help="seconds into each clip to stop")
    sp.add_argument("--apply", action="store_true", help="save the result to settings.cfg")
    sp = sub.add_parser("voice-enroll", help="teach JARVIS your voice so it ignores other people")
    sp.add_argument("--forget", action="store_true", help="delete the voiceprint")
    sp.add_argument("--status", action="store_true", help="is a voiceprint saved?")
    sp.add_argument("--test", action="store_true", help="score a few clips against the voiceprint")
    sp = sub.add_parser("desktop", help="set up desktop control (Windows-MCP)")
    sp.add_argument("action", choices=["install", "upgrade", "status"])
    sp = sub.add_parser("startup", help="start JARVIS when you sign in")
    sp.add_argument("action", choices=["on", "off", "status"])
    sub.add_parser("shortcuts", help="put a JARVIS icon on the Desktop and in the Start menu")
    sp = sub.add_parser("voice")
    sp.add_argument("--whisper", default="base.en")
    sp.add_argument("--voice-name", default=None,
                    help="neural voice like en-GB-ThomasNeural, or part of a Windows voice name")
    sp.add_argument("--no-hud", action="store_true", help="no on-screen display")
    args = p.parse_args(argv)
    cfg, store = _setup(args)

    from .tasks import Planner
    planner = Planner(store)

    if args.cmd == "check":
        return cmd_check(cfg, store)
    if args.cmd == "doctor":
        from .doctor import run as doctor_run
        return doctor_run(cfg, store)
    if args.cmd == "voice-match":
        from .voicematch import run as voicematch_run
        return voicematch_run(args.clips, args.start, args.end, args.apply)
    if args.cmd == "voice-enroll":
        from .voiceid import enroll_cli
        return enroll_cli(cfg.data_dir, forget=args.forget, status=args.status, test=args.test)
    if args.cmd == "audio":
        from .voice import audio_check
        return audio_check(listen_seconds=args.listen, speak=args.speak, whisper_model=args.whisper)
    if args.cmd == "desktop":
        from . import desktop
        exe = desktop.installed_exe(cfg.data_dir)
        if args.action == "status":
            print(f"Desktop control: {'installed' if exe else 'not installed (run: python -m jarvis desktop install)'}")
            return 0 if exe else 1
        if exe and args.action == "install":
            print("Desktop control is already installed.")
            return 0
        print("Setting up desktop control (downloads Python 3.14 + Windows-MCP the first time; a few minutes)...")
        ok = desktop.install(cfg.data_dir, upgrade=args.action == "upgrade")
        print("Desktop control ready." if ok else "Desktop control isn't set up; JARVIS still works without it.")
        return 0 if ok else 1
    if args.cmd == "startup":
        from .platform import startup_words
        from .setup_wizard import set_startup, startup_status
        if args.action != "status":
            set_startup(args.action == "on")
        print(startup_words(startup_status()))
        return 0
    if args.cmd == "shortcuts":
        from .app.icon import install
        if sys.platform != "win32":
            print("Shortcuts are for Windows. On a Mac, double-click 'Start JARVIS.command' "
                  "(and keep JARVIS in the Dock while it runs: right-click its icon > Options > Keep in Dock).")
            return 0
        for lnk in install(cfg.data_dir):
            print(f"Added {lnk}")
        return 0
    if args.cmd == "setup":
        from .setup_wizard import run
        return run()
    if args.cmd == "login":
        from .setup_wizard import claude_login
        return 0 if claude_login() else 1
    if args.cmd == "connect":
        from .config import default_env_path
        from .setup_wizard import connect_schoology, write_env
        upd = connect_schoology(cfg)
        if upd:
            write_env(default_env_path(), upd)
        return 0 if upd else 1
    if args.cmd == "mcp":
        from .mcp_server import main as mcp_main
        mcp_main()
        return 0
    if args.cmd == "sync":
        from .sync import sync_all
        print(json.dumps(sync_all(cfg, store), indent=2, default=str))
        return 0
    if args.cmd in ("today", "tomorrow", "week", "overdue"):
        items = planner.named_range(args.cmd)
        print(planner.format(items, "Nothing. Nice."))
        return 0
    if args.cmd == "brief":
        print(planner.briefing())
        return 0
    if args.cmd == "courses":
        for c in store.courses():
            print(f"- {c['title']}")
        return 0
    if args.cmd == "course":
        ov = planner.course_overview(args.name)
        print("UPCOMING\n" + planner.format(ov["upcoming"], "None."))
        print("\nOVERDUE\n" + planner.format(ov["overdue"], "None."))
        print(f"\nMATERIALS ({len(ov['materials'])})")
        for m in ov["materials"]:
            fp = m["meta"].get("folder_path")
            print(f"- {(fp + ' / ') if fp else ''}{m['title']}")
        return 0
    if args.cmd == "done":
        it = store.find(args.id)
        if not it:
            print("Not found."); return 1
        store.set_status(it["uid"], "done"); print(f"Done: {it['title']}")
        return 0

    if args.cmd in ("ask", "chat"):
        from .agent import Jarvis

        async def go():
            async with Jarvis(cfg, store) as j:
                if args.cmd == "ask":
                    print(await j.ask(" ".join(args.question)))
                    return
                print("JARVIS ready. Ctrl-C to exit.")
                while True:
                    try:
                        q = input("\nYou: ").strip()
                    except (EOFError, KeyboardInterrupt):
                        return
                    if q:
                        print("\nJARVIS: " + await j.ask(q))
        asyncio.run(go())
        return 0

    if args.cmd in ("run", "voice"):
        # one JARVIS at a time: two copies both answer "Hey Jarvis" and both speak every reminder
        from .instance import AlreadyRunning, SingleInstance
        try:
            lock = SingleInstance(cfg.data_dir).acquire()
        except AlreadyRunning as exc:
            if args.cmd == "voice":              # the icon was clicked again: bring the running app up
                try:
                    from .app.icon import allow_focus, show_request_file
                    allow_focus()
                    show_request_file(cfg.data_dir).write_text("show", encoding="utf-8")
                except OSError:
                    pass
            print(f"{exc} Say \"Hey Jarvis\" to it, or close it before starting another.")
            return 2
        splash = None
        if args.cmd == "voice" and not getattr(args, "no_hud", False) and os.environ.get("JARVIS_APP", "1") != "0":
            from .app import splash                  # something on screen at once, so nobody clicks twice
            splash.show()
        try:
            return run_voice(cfg, store, args) if args.cmd == "voice" else run_daemon(cfg, store)
        finally:
            if splash:
                splash.close()
            lock.release()
    return 1


def run_daemon(cfg, store) -> int:
    """Background only: sync, reminders, morning briefing (no microphone)."""
    from .reminders import Daemon, Notifier
    print("JARVIS running: syncing, reminders, morning briefing. Ctrl-C to stop.")
    speaker = None
    if cfg.speak_reminders:
        try:
            from .voice import Speaker
            speaker = Speaker()
        except Exception:
            speaker = None
    d = Daemon(cfg, store, Notifier(cfg, speaker.say if speaker else None))
    try:
        d.run_forever()
    except KeyboardInterrupt:
        pass
    return 0


def _end(code) -> None:
    """Ends the process once main() has finished and cleaned up. The window, microphone and camera
    libraries can leave threads behind that kept a stopped JARVIS alive for minutes, still holding
    the camera and the window engine, so starting JARVIS again failed until it went away."""
    import logging
    try:
        logging.shutdown()
        sys.stdout.flush()
        sys.stderr.flush()
    except Exception:
        pass
    os._exit(code if isinstance(code, int) else (0 if code is None else 1))


if __name__ == "__main__":
    _end(main())
