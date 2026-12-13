"""Guided setup: Claude sign-in, Schoology / Canvas / Google Classroom, calendars, shortcuts. Run by 'Setup JARVIS.bat'.

The same steps also run inside the JARVIS app the first time it opens after the Windows installer
or the Mac app ("Setup steps" below, shown by the app's page): sign in to Claude, pick a voice, test
the microphone, pair the phone, connect the school calendar and email. Every step can be skipped and
reopened from Settings. None of them asks for an API key: JARVIS runs on the Claude account."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from .config import PROJECT_ROOT, Config, default_env_path


def say(msg: str) -> None:
    print(f"  {msg}", flush=True)


AUTO = os.environ.get("JARVIS_AUTO") == "1"   # no typing needed: every question takes its default


def prompt(text: str) -> str:
    if AUTO:
        print(f"  {text}(skipped)")
        return ""
    try:
        return input(f"  {text}").strip()
    except EOFError:
        return ""


def ask(q: str, default: bool = True) -> bool:
    hint = "[Y/n]" if default else "[y/N]"
    if AUTO:
        print(f"  {q} {hint} -> {'yes' if default else 'no'}")
        return default
    try:
        a = input(f"  {q} {hint} ").strip().lower()
    except EOFError:
        return default
    return default if not a else a.startswith("y")


def heading(n: int, total: int, title: str) -> None:
    print(f"\n=== Step {n} of {total}: {title} ===", flush=True)


# ---- .env --------------------------------------------------------------------
def write_env(path: Path, updates: dict[str, str]) -> None:
    # Always UTF-8: Windows' default (cp1252) garbles or crashes on non-English text.
    if path.exists():
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    else:
        ex = PROJECT_ROOT / ".env.example"
        lines = ex.read_text(encoding="utf-8").splitlines() if ex.exists() else []
    for k, v in updates.items():
        pat = re.compile(rf"^\s*#?\s*{re.escape(k)}\s*=")
        for i, line in enumerate(lines):
            if pat.match(line):
                lines[i] = f"{k}={v}"
                break
        else:
            lines.append(f"{k}={v}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---- Claude sign-in -----------------------------------------------------------
# Anthropic's official installer. Setup runs it only after the user says yes.
MAC_CLAUDE_INSTALL = "curl -fsSL https://claude.ai/install.sh | bash"

def claude_cli() -> str | None:
    try:
        import claude_agent_sdk
        d = Path(claude_agent_sdk.__file__).parent / "_bundled"
        for n in ("claude.exe", "claude"):
            if (d / n).exists():
                return str(d / n)
    except ImportError:
        pass
    return shutil.which("claude")


def claude_status(cli: str) -> dict:
    try:
        r = subprocess.run([cli, "auth", "status", "--json"], capture_output=True, text=True, timeout=60)
        return json.loads(r.stdout or "{}")
    except Exception:
        return {}


def claude_login() -> bool:
    if os.environ.get("ANTHROPIC_API_KEY"):
        say("Using the API key in .env.")
        return True
    cli = claude_cli()
    if not cli and sys.platform == "darwin":
        if not ask("Claude Code isn't installed. Install it now (Anthropic's official installer)?"):
            say("To install it yourself later, run this in Terminal, then run setup again:")
            say(f"    {MAC_CLAUDE_INSTALL}")
            return False
        subprocess.run(["/bin/bash", "-c", MAC_CLAUDE_INSTALL])
        cli = shutil.which("claude") or str(Path.home() / ".local" / "bin" / "claude")
    if not cli and sys.platform == "win32" and ask("Claude Code isn't installed. Install it now?"):
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                        "irm https://claude.ai/install.ps1 | iex"])
        cli = shutil.which("claude") or str(Path.home() / ".local" / "bin" / "claude.exe")
    if not cli or not Path(cli).exists() and not shutil.which(cli):
        say("Couldn't find Claude Code. Install it (https://claude.ai/download), then run setup again.")
        return False
    st = claude_status(cli)
    if st.get("loggedIn"):
        say(f"Already signed in to Claude{(' as ' + st['email']) if st.get('email') else ''}.")
        return True
    say("A browser page will open. Sign in with your Claude account and approve.")
    subprocess.run([cli, "auth", "login", "--claudeai"])
    ok = bool(claude_status(cli).get("loggedIn"))
    say("Signed in to Claude." if ok else "Claude sign-in didn't finish. You can rerun setup any time.")
    return ok


# ---- Schoology ----------------------------------------------------------------
def connect_schoology(cfg: Config) -> dict[str, str]:
    from . import connect
    found = None
    try:
        import playwright  # noqa: F401
        say("Opening a browser window for Schoology...")
        found = connect.auto_connect(cfg.data_dir, ask, say)
    except ImportError:
        say("Browser helper isn't installed; using the copy method.")
    except Exception as exc:
        say(f"The automatic window had a problem ({exc}). Using the copy method.")

    if not found or not (found.key or found.ical_url):
        domain = (found.domain if found and found.domain else None) or connect.normalize_domain(
            prompt("Your school's Schoology address (e.g. myschool.schoology.com): "))
        found = connect.clipboard_connect(domain, say)

    if not (found.key or found.ical_url):
        say("Let's paste them instead (right-click pastes in this window).")
        domain = found.domain or connect.normalize_domain(prompt("Schoology address: "))
        key = prompt("Consumer Key (Enter to skip): ")
        if key:
            secret = prompt("Consumer Secret: ")
            me = connect.default_verify(key, secret)
            if me:
                found.key, found.secret, found.user_name = key, secret, me.get("name_display")
            else:
                say("Those didn't work.")
        if not found.key:
            link = prompt("Schoology calendar (iCal) link (Enter to skip): ")
            if link and connect.verify_ical(link):
                found.ical_url = link
        found.domain = domain

    upd: dict[str, str] = {}
    if found.domain:
        upd["SCHOOLOGY_DOMAIN"] = found.domain
    if found.key:
        upd["SCHOOLOGY_KEY"], upd["SCHOOLOGY_SECRET"] = found.key, found.secret
        say(f"Schoology connected{(' as ' + found.user_name) if found.user_name else ''}: full access.")
    if found.ical_url:
        upd["SCHOOLOGY_ICAL_URL"] = found.ical_url
        if not found.key:
            say("Schoology calendar connected: due dates and events (no files).")
    if not upd.get("SCHOOLOGY_KEY") and not upd.get("SCHOOLOGY_ICAL_URL"):
        say("Schoology isn't connected yet. Run 'Setup JARVIS' again any time.")
    return upd


# ---- Extras -------------------------------------------------------------------
def claude_desktop_configs() -> list[Path]:
    out = []
    if sys.platform == "win32":
        appdata = Path(os.environ.get("APPDATA", ""))
        out.append(appdata / "Claude" / "claude_desktop_config.json")
        pk = Path(os.environ.get("LOCALAPPDATA", "")) / "Packages"
        if pk.exists():
            out += [d / "LocalCache" / "Roaming" / "Claude" / "claude_desktop_config.json"
                    for d in pk.glob("*Claude*")]
    elif sys.platform == "darwin":
        out.append(Path.home() / "Library/Application Support/Claude/claude_desktop_config.json")
    else:
        out.append(Path.home() / ".config/Claude/claude_desktop_config.json")
    return [p for p in out if p.parent.exists()]


def add_to_claude_desktop(cfg_path: Path, python: str, env_file: Path) -> None:
    data = {}
    if cfg_path.exists():
        shutil.copy(cfg_path, cfg_path.with_suffix(".json.bak"))
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8-sig") or "{}")
        except json.JSONDecodeError:
            data = {}
    data.setdefault("mcpServers", {})["jarvis-school"] = {
        "command": python,
        "args": ["-m", "jarvis", "mcp"],
        "env": {"JARVIS_ENV_FILE": str(env_file), "PYTHONPATH": str(PROJECT_ROOT)},
    }
    cfg_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


# Starting at sign-in lives in jarvis.platform now (Windows: a Startup-folder shortcut; Mac: a
# LaunchAgent). The Windows names still work from here.
from .platform.windows import old_startup_file, startup_file, startup_folder  # noqa: E402,F401


def set_startup(on: bool) -> Path:
    from . import platform
    return platform.set_startup(on)


def startup_status() -> str:
    from . import platform
    return platform.startup_status()


def make_shortcuts(startup: bool, desktop: bool) -> None:
    if sys.platform != "win32":
        return
    target = PROJECT_ROOT / "Start JARVIS.bat"
    if startup:
        set_startup(True)
        say("JARVIS will start when Windows starts.")
    if desktop:
        ps = ("$d=[Environment]::GetFolderPath('Desktop');"
              "$s=(New-Object -ComObject WScript.Shell).CreateShortcut(\"$d\\JARVIS.lnk\");"
              f"$s.TargetPath='{target}';$s.WorkingDirectory='{PROJECT_ROOT}';"
              "$s.IconLocation='%SystemRoot%\\System32\\SHELL32.dll,13';$s.Save()")
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True)
        say("Added a JARVIS shortcut to your desktop.")


# ---- Mac permissions ----------------------------------------------------------
# Asked for here, before JARVIS starts, so it starts with them already on: Screen Recording and
# Accessibility only take effect in an app started after they're switched on, and nothing else
# interrupts the user later. Each is asked about first; a no just leaves that feature off.
MAC_SETTINGS = "x-apple.systempreferences:com.apple.preference.security?"
MAC_PANES = {"Screen Recording": MAC_SETTINGS + "Privacy_ScreenCapture",
             "Accessibility": MAC_SETTINGS + "Privacy_Accessibility",
             "Microphone": MAC_SETTINGS + "Privacy_Microphone",
             "Camera": MAC_SETTINGS + "Privacy_Camera"}


def _mic_probe(seconds: float = 0.3, sd=None) -> float:
    """Listen for a moment (nothing is kept or sent). Returns the loudest sound heard, 0 to 1.
    Setup uses it so macOS asks about the microphone now; the app's "Test the microphone" button
    uses it to show whether you're heard."""
    import time
    import numpy as np
    if sd is None:
        import sounddevice as sd
    peak = [0.0]

    def heard(indata, frames, t, status):
        if frames:
            peak[0] = max(peak[0], float(np.abs(indata).max()))
    with sd.InputStream(channels=1, samplerate=16000, dtype="float32", callback=heard):
        time.sleep(seconds)
    return min(1.0, peak[0])


def mac_permissions(quartz=None, opener=None, mic=None) -> dict[str, bool | None]:
    """Microphone, Screen Recording and Accessibility, asked one at a time. Returns what macOS says
    now (True on, False off, None couldn't tell). The camera waits until Camera or Gestures is
    switched on in JARVIS, since it's off until then."""
    from .platform import mac
    q = quartz if quartz is not None else mac._quartz()
    opener = opener or (lambda url: subprocess.run(["open", url], capture_output=True))
    mic = mic or _mic_probe
    say("macOS asks before an app can use the microphone, see the screen or click for you.")
    say("Allowing them now means no restarts later. Each is only used for its own feature,")
    say("and you can switch any of them off in System Settings > Privacy & Security.")
    out: dict[str, bool | None] = {}

    if ask("Let JARVIS hear you (Microphone)?"):
        say("If macOS asks about the microphone, click OK.")
        try:
            mic()
        except Exception:
            pass
    out["Microphone"] = None                         # macOS doesn't say; JARVIS tells you if it's blocked

    def toggle(name: str, why: str, check, request) -> None:
        if q is None:
            out[name] = None
            return
        now = check()
        if now is not False:
            out[name] = now
            if now:
                say(f"{name}: already on.")
            return
        if not ask(f"Let JARVIS {why} ({name})?"):
            out[name] = False
            return
        try:
            request()
        except Exception:
            pass
        if check() is False:
            opener(MAC_PANES[name])
            say(f"System Settings is open at {name}. Switch on {mac_app_name()}, then come back here.")
            prompt("Press Return when it's on: ")
        out[name] = check()
        say(f"{name}: " + ("on." if out[name] else "still off. JARVIS will remind you when it's needed."))

    def screen():
        return mac.screen_access(q)

    def control():
        try:
            return bool(q.CGPreflightPostEventAccess())
        except Exception:
            return None

    toggle("Screen Recording", "see the screen when you ask", screen, lambda: q.CGRequestScreenCaptureAccess())
    toggle("Accessibility", "click, type, use the Cmd+Option+J hotkey and gestures", control,
           lambda: q.CGRequestPostEventAccess())
    say("The camera is asked for later, when you first switch on Camera or Gestures in JARVIS.")
    return out


def mac_app_name() -> str:
    """'JARVIS' for the Mac app, 'Terminal' when JARVIS runs from the setup scripts."""
    from .installer import mac_app_name as name
    return name()


# ---- Setup steps in the app (the first time the installed app opens) -----------
STEPS = (("claude", "Sign in to Claude"), ("voice", "Pick a voice"), ("mic", "Test the microphone"),
         ("phone", "Pair your phone"), ("calendar", "Connect your school calendar"),
         ("email", "Connect your email"))
STEP_KEYS = tuple(k for k, _ in STEPS)


def steps_file(data_dir: Path) -> Path:
    return Path(data_dir) / "setup_steps.json"


def _load_steps(data_dir: Path) -> dict:
    try:
        d = json.loads(steps_file(data_dir).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_steps(data_dir: Path, d: dict) -> None:
    try:
        steps_file(data_dir).parent.mkdir(parents=True, exist_ok=True)
        steps_file(data_dir).write_text(json.dumps(d), encoding="utf-8")
    except OSError:
        pass


def steps_state(data_dir: Path, installed: bool | None = None) -> dict:
    """The steps with 'todo', 'done' or 'skipped', and whether the app should open them by itself:
    the first time an installer install opens, until they're finished (git and ZIP installs ran
    the Setup script instead, so they only see them from Settings)."""
    if installed is None:
        from .installer import is_installer
        installed = is_installer()
    d = _load_steps(data_dir)
    marks = d.get("steps") if isinstance(d.get("steps"), dict) else {}
    steps = [{"key": k, "title": t, "status": marks.get(k) if marks.get(k) in ("done", "skipped") else "todo"}
             for k, t in STEPS]
    finished = bool(d.get("finished"))
    return {"steps": steps, "finished": finished, "show": bool(installed) and not finished}


def mark_step(data_dir: Path, key: str, status: str, installed: bool | None = None) -> dict:
    if key in STEP_KEYS and status in ("done", "skipped", "todo"):
        d = _load_steps(data_dir)
        marks = d.get("steps") if isinstance(d.get("steps"), dict) else {}
        marks[key] = status
        d["steps"] = marks
        _save_steps(data_dir, d)
    return steps_state(data_dir, installed)


def finish_steps(data_dir: Path, installed: bool | None = None) -> dict:
    d = _load_steps(data_dir)
    d["finished"] = True
    _save_steps(data_dir, d)
    return steps_state(data_dir, installed)


def claude_check(cli_finder=None, status=None) -> dict:
    """Step 1: is JARVIS's Claude signed in? Never involves an API key."""
    cli = (cli_finder or claude_cli)()
    if not cli:
        return {"installed": False, "signed_in": False, "email": ""}
    st = (status or claude_status)(cli)
    return {"installed": True, "signed_in": bool(st.get("loggedIn")), "email": str(st.get("email") or "")}


SIGN_IN_HOSTS = ("claude.ai", "claude.com", "anthropic.com")
_URL = re.compile(r"https://[^\s\"'<>]+")


def sign_in_link(text: str) -> str | None:
    """The sign-in page's address from the Claude engine's output, only if it's Claude's own site."""
    from urllib.parse import urlparse
    for url in _URL.findall(str(text or "")):
        url = url.rstrip(".,)")
        host = (urlparse(url).hostname or "").lower()
        if any(host == h or host.endswith("." + h) for h in SIGN_IN_HOSTS):
            return url
    return None


class SignIn:
    """Step 1's button: starts Claude's own sign-in (a browser page opens), in the background with no
    console window. The page asks claude_check() until it says signed in."""

    def __init__(self, popen=subprocess.Popen, cli_finder=None):
        self.popen, self.cli_finder = popen, cli_finder or claude_cli
        self.proc = None
        self.link: str | None = None

    def start(self) -> dict:
        if self.proc is not None and self.proc.poll() is None:
            return self.status()
        cli = self.cli_finder()
        if not cli:
            return {"ok": False, "error": "The Claude engine is missing. Install JARVIS again from the release page."}
        self.link = None
        try:
            self.proc = self.popen([cli, "auth", "login", "--claudeai"], stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except OSError:
            return {"ok": False, "error": "Couldn't start the sign-in. Restart JARVIS and try again."}
        import threading
        threading.Thread(target=self._read, name="jarvis-sign-in", daemon=True).start()
        return {"ok": True, "running": True, "link": None}

    def _read(self) -> None:
        try:
            for line in self.proc.stdout:
                if self.link is None:
                    self.link = sign_in_link(line)
        except (OSError, ValueError, AttributeError):
            pass

    def status(self) -> dict:
        running = self.proc is not None and self.proc.poll() is None
        return {"ok": True, "running": running, "link": self.link}


def mic_test(seconds: float = 3.0, probe=None) -> dict:
    """Step 3, only when the button is pressed: listens for a few seconds and says whether you were
    heard. Nothing is kept or sent."""
    try:
        level = (probe or _mic_probe)(seconds)
    except Exception as exc:
        from .voice import explain_audio_error
        return {"ok": False, "heard": False, "level": 0.0, "message": explain_audio_error(exc)}
    if level <= 0.0:
        from .voice import mic_blocked_hint
        return {"ok": False, "heard": False, "level": 0.0, "message": "Only silence came in. " + mic_blocked_hint()}
    if level < 0.02:
        return {"ok": True, "heard": False, "level": level,
                "message": "The microphone works, but it barely heard you. Speak up or move closer, and try again."}
    return {"ok": True, "heard": True, "level": level, "message": "JARVIS heard you. The microphone works."}


CALENDAR_KEYS = ("SCHOOLOGY_KEY", "SCHOOLOGY_SECRET", "SCHOOLOGY_ICAL_URL", "SCHOOLOGY_DOMAIN", "EXTRA_ICAL",
                 "CANVAS_ICAL_URL", "CANVAS_TOKEN", "CANVAS_DOMAIN", "CLASSROOM_ICAL")


def _list(environ, key: str) -> list[str]:
    return [p.strip() for p in (environ.get(key) or "").split(",") if p.strip()]


def connect_calendar(link: str, env_path: Path, verify=None, environ=None, platform: str | None = None) -> dict:
    """Step 5 and Settings > School: a calendar link (Schoology's, Canvas's Calendar Feed, a Google
    Classroom class calendar, or any other calendar's secret iCal address). Checked first, then saved
    to settings. platform: 'schoology', 'canvas', 'classroom', 'other', or None to tell from the link.
    The link itself is never shown back, logged or sent anywhere else."""
    from urllib.parse import urlparse
    from .sources.school import PLATFORMS, detect_platform
    environ = os.environ if environ is None else environ
    link = re.sub(r"^webcals?://", "https://", str(link or "").strip(), flags=re.I)
    host = (urlparse(link).hostname or "").lower() if link.lower().startswith("https://") else ""
    if not host or any(c.isspace() for c in link) or "," in link:
        return {"ok": False, "message": "That doesn't look like a calendar link. It should start with https:// or webcal://."}
    platform = (platform or "").strip().lower() or None
    if platform not in (None, "other", *PLATFORMS):
        platform = None
    found = detect_platform(link)
    if platform in PLATFORMS and found and found != platform:
        return {"ok": False, "message": f"That looks like a {PLATFORMS[found]['label']} link, not "
                                        f"{PLATFORMS[platform]['label']}. Pick {PLATFORMS[found]['label']} and paste it again."}
    if platform == "schoology" and not found:
        return {"ok": False, "message": "That isn't a Schoology link. Schoology calendar links end in schoology.com "
                                        "(Settings > Share Your Schoology Calendar)."}
    if platform == "classroom" and host != "calendar.google.com":
        return {"ok": False, "message": "That isn't a Google Calendar link. In Google Calendar open Settings, click "
                                        "the class, and copy Secret address in iCal format."}
    platform = found if platform is None else platform
    from .connect import verify_ical
    if not (verify or verify_ical)(link):
        return {"ok": False, "message": "That link didn't open a calendar. Copy it again and paste the whole thing."}
    if platform == "schoology":
        upd = {"SCHOOLOGY_ICAL_URL": link, "SCHOOLOGY_DOMAIN": host}
        kind = "Schoology calendar"
    elif platform == "canvas":
        if environ.get("CANVAS_ICAL_URL") == link:
            return {"ok": True, "kind": "Canvas calendar", "message": "That Canvas calendar is already connected."}
        upd = {"CANVAS_ICAL_URL": link, "CANVAS_DOMAIN": host}
        kind = "Canvas calendar"
    elif platform == "classroom":
        have = _list(environ, "CLASSROOM_ICAL")
        if link in have:
            return {"ok": True, "kind": "Google Classroom class", "message": "That class is already connected."}
        upd = {"CLASSROOM_ICAL": ", ".join(have + [link])}
        kind = "Google Classroom class"
    else:
        existing = _list(environ, "EXTRA_ICAL")
        if any(p.split("=", 1)[-1].strip() == link for p in existing):
            return {"ok": True, "kind": "calendar", "message": "That calendar is already connected."}
        names = {p.split("=", 1)[0].strip() for p in existing if "=" in p}
        n, name = 1, "Calendar"
        while name in names:
            n += 1
            name = f"Calendar {n}"
        upd = {"EXTRA_ICAL": ", ".join(existing + [f"{name}={link}"])}
        kind = "calendar"
    write_env(Path(env_path), upd)
    environ.update(upd)
    more = " Add each class the same way." if platform == "classroom" else ""
    return {"ok": True, "kind": kind, "platform": platform or "other",
            "message": f"Connected your {kind}. Assignments and events show up in a minute or two.{more}"}


def connect_canvas_token(token: str, env_path: Path, environ=None, check=None) -> dict:
    """Settings > School > Canvas: the optional access token (Canvas > Account > Settings > New Access
    Token). It lets JARVIS see what's turned in and graded. Checked with one read-only call, then saved.
    Never shown back or logged."""
    from types import SimpleNamespace
    from .sources import canvas_api
    environ = os.environ if environ is None else environ
    token = str(token or "").strip()
    if len(token) < 20 or any(c.isspace() for c in token) or "," in token:
        return {"ok": False, "message": "That doesn't look like a Canvas access token. Copy the whole token Canvas showed you."}
    domain = canvas_api.domain_from(SimpleNamespace(canvas_domain=environ.get("CANVAS_DOMAIN"),
                                                    canvas_ical_url=environ.get("CANVAS_ICAL_URL")))
    if not domain:
        return {"ok": False, "message": "Connect your Canvas calendar link first, so JARVIS knows your school's Canvas site."}
    try:
        (check or (lambda d, t: canvas_api.CanvasClient(d, t).me()))(domain, token)
    except Exception:
        return {"ok": False, "message": "Canvas didn't accept that token. Make a new one in Canvas > Account > "
                                        "Settings > New Access Token, or skip it: the calendar link works without it."}
    write_env(Path(env_path), {"CANVAS_TOKEN": token, "CANVAS_DOMAIN": domain})
    environ.update({"CANVAS_TOKEN": token, "CANVAS_DOMAIN": domain})
    return {"ok": True, "message": "Canvas token saved. JARVIS can now see what you've turned in and what's been graded."}


FORGET_KEYS = {"schoology": ("SCHOOLOGY_ICAL_URL", "SCHOOLOGY_KEY", "SCHOOLOGY_SECRET"),
               "canvas": ("CANVAS_ICAL_URL", "CANVAS_TOKEN", "CANVAS_DOMAIN"),
               "classroom": ("CLASSROOM_ICAL",), "other": ("EXTRA_ICAL",)}


def forget_school(platform: str, env_path: Path, environ=None, store=None) -> dict:
    """Settings > School > Remove: deletes that platform's links from settings, and its homework from
    the list (so it doesn't hang around as if it were still due). Your own tasks are kept."""
    environ = os.environ if environ is None else environ
    keys = FORGET_KEYS.get(str(platform or ""))
    if not keys:
        return {"ok": False, "message": "Nothing to remove."}
    from .sources import school
    gone = {"schoology": ["ical:Schoology", "schoology"], "canvas": ["ical:Canvas", "canvas"],
            "classroom": [f"ical:{school.link_name('classroom', u)}" for u in _list(environ, "CLASSROOM_ICAL")],
            "other": [f"ical:{p.split('=', 1)[0].strip()}" for p in _list(environ, "EXTRA_ICAL") if "=" in p],
            }[platform]
    write_env(Path(env_path), {k: "" for k in keys})
    environ.update({k: "" for k in keys})
    if store is not None:
        for src in dict.fromkeys(gone):
            store.upsert_items([], source_prefix=src)
    label = {"other": "Other calendars"}.get(platform) or school.PLATFORMS[platform]["label"]
    return {"ok": True, "message": f"{label} removed from JARVIS."}


def school_status(environ=None) -> dict:
    """Settings > School: what's connected (never the links) and how to connect each platform."""
    from .config import Config
    from .sources import school
    environ = os.environ if environ is None else environ
    cfg = Config(schoology_key=environ.get("SCHOOLOGY_KEY") or None,
                 schoology_secret=environ.get("SCHOOLOGY_SECRET") or None,
                 schoology_ical_url=environ.get("SCHOOLOGY_ICAL_URL") or None,
                 canvas_ical_url=environ.get("CANVAS_ICAL_URL") or None,
                 canvas_token=environ.get("CANVAS_TOKEN") or None,
                 classroom_ical=_list(environ, "CLASSROOM_ICAL"),
                 extra_ical={p.split("=", 1)[0].strip(): p.split("=", 1)[1].strip()
                             for p in _list(environ, "EXTRA_ICAL") if "=" in p})
    return {"connected": school.connected(cfg), "platforms": school.platform_info()}


def resync(env_path: Path, store) -> dict:
    """Pulls the calendars in now, with the settings just saved (the same way Setup does)."""
    for k in CALENDAR_KEYS:
        os.environ.pop(k, None)
    cfg = Config.load(env_path)
    from .sync import sync_all
    return sync_all(cfg, store)


EMAIL_CONNECTOR = "Gmail"


def use_email(env_path: Path, on: bool = True, environ=None) -> dict:
    """Step 6: lets JARVIS use the Gmail you connected in the Claude app (Settings > Connectors).
    Only adds or removes "Gmail" in JARVIS_CONNECTORS; JARVIS still asks before it sends anything."""
    from .policy import connectors_allowed
    environ = os.environ if environ is None else environ
    have = [p.strip() for p in (environ.get("JARVIS_CONNECTORS") or "").split(",") if p.strip()]
    rest = [p for p in have if p.lower() != EMAIL_CONNECTOR.lower()]
    new = rest + [EMAIL_CONNECTOR] if on else rest
    if new != have:
        write_env(Path(env_path), {"JARVIS_CONNECTORS": ", ".join(new)})
        environ["JARVIS_CONNECTORS"] = ", ".join(new)
    on_now = connectors_allowed(f"claude.ai {EMAIL_CONNECTOR}", environ.get("JARVIS_CONNECTORS", ""))
    return {"ok": True, "on": on_now,
            "message": ("Gmail is on for JARVIS. If you haven't yet, connect Gmail in the Claude app: "
                        "Settings > Connectors > Gmail. JARVIS asks before it sends anything.")
            if on_now else "Gmail is off for JARVIS."}


# ---- Main --------------------------------------------------------------------
def run() -> int:
    env_path = default_env_path()
    if not env_path.exists():
        write_env(env_path, {})
    cfg = Config.load(env_path)
    print("\nJARVIS setup. This takes about 5 minutes.\n")

    total = 5 if sys.platform == "darwin" else 4
    heading(1, total, "Sign in to Claude")
    claude_login()

    heading(2, total, "Connect Schoology")
    if (cfg.has_api or cfg.schoology_ical_url) and not ask("Schoology is already connected. Connect again?", False):
        say("Schoology already connected" + (" (full access)." if cfg.has_api else " (calendar link)."))
        upd = {}
    elif not (cfg.has_api or cfg.schoology_ical_url) and not ask("Does your school use Schoology?", True):
        say("Skipped. JARVIS works without it; run setup again any time to connect it.")
        upd = {}
    else:
        upd = connect_schoology(cfg)
    if upd:
        write_env(env_path, upd)

    heading(3, total, "Canvas, Google Classroom and other calendars (optional)")
    say("Canvas: Calendar > Calendar Feed (bottom right) > copy the link.")
    say("Google Classroom: Google Calendar > Settings > click the class > 'Secret address in iCal format'. "
        "One link per class.")
    say("Any other calendar: its secret iCal address (Google, Outlook, Apple).")
    while True:
        link = prompt("Paste a calendar link, or press Enter to go on: ")
        if not link:
            break
        from .sources.school import detect_platform
        plat = None
        if detect_platform(link) is None and "calendar.google.com" in link.lower():
            plat = "classroom" if ask("Is this a Google Classroom class calendar?", False) else "other"
        say(connect_calendar(link, env_path, platform=plat)["message"])

    heading(4, total, "Pull everything in")
    for k in CALENDAR_KEYS:
        os.environ.pop(k, None)
    cfg = Config.load(env_path)
    from .store import Store
    from .sync import sync_all
    from .tasks import Planner
    store = Store(cfg.db_path, cfg.timezone)
    rep = sync_all(cfg, store)
    for src, r in rep["sources"].items():
        say(f"{src}: " + (f"{r.get('items', 0)} items" if r.get("ok") else f"problem - {r.get('error')}"))
    p = Planner(store)
    say(f"{len(p.overdue())} overdue, {len(p.named_range('week'))} due in the next 7 days, "
        f"{len(store.courses())} courses.")

    print()
    python = str(Path(sys.executable))
    configs = claude_desktop_configs()
    if configs and ask("Add JARVIS to the Claude desktop app, so you can ask Claude about your schoolwork there?"):
        for c in configs:
            add_to_claude_desktop(c, python, env_path)
        say("Done. Fully quit and reopen the Claude app to see it.")
    if sys.platform == "darwin":
        if ask("Start JARVIS automatically when you log in to this Mac?", True):
            set_startup(True)
            say("JARVIS will start when you log in.")
        heading(5, total, "Mac permissions")
        mac_permissions()
        print("\nAll set. Double-click 'Start JARVIS.command' and say \"Hey Jarvis\".\n")
        return 0
    make_shortcuts(startup=ask("Start JARVIS automatically when Windows starts?", True),
                   desktop=ask("Put a JARVIS shortcut on your desktop?", True))
    print("\nAll set. Double-click 'Start JARVIS' and say \"Hey Jarvis\".\n")
    return 0
