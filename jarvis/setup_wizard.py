"""Guided setup: Claude sign-in, Schoology, calendars, shortcuts. Run by 'Setup JARVIS.bat'."""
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
# On a Mac the wizard only shows this; the user runs it themselves.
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
        say("Claude Code isn't installed. In Terminal, run this, then run setup again:")
        say(f"    {MAC_CLAUDE_INSTALL}")
        return False
    if not cli and sys.platform == "win32" and ask("Claude Code isn't installed. Install it now?"):
        subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
                        "irm https://claude.ai/install.ps1 | iex"])
        cli = shutil.which("claude") or str(Path.home() / ".local" / "bin" / "claude.exe")
    if not cli or not Path(cli).exists() and not shutil.which(cli):
        say("Couldn't find Claude. Put ANTHROPIC_API_KEY in .env instead, then run setup again.")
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


# ---- Main --------------------------------------------------------------------
def run() -> int:
    env_path = default_env_path()
    if not env_path.exists():
        write_env(env_path, {})
    cfg = Config.load(env_path)
    print("\nJARVIS setup. This takes about 5 minutes.\n")

    heading(1, 4, "Sign in to Claude")
    claude_login()

    heading(2, 4, "Connect Schoology")
    if (cfg.has_api or cfg.schoology_ical_url) and not ask("Schoology is already connected. Connect again?", False):
        say("Schoology already connected" + (" (full access)." if cfg.has_api else " (calendar link)."))
        upd = {}
    else:
        upd = connect_schoology(cfg)
    if upd:
        write_env(env_path, upd)

    heading(3, 4, "Other calendars (optional)")
    say("Google Calendar: Settings > your calendar > 'Secret address in iCal format'.")
    link = prompt("Paste a calendar link, or press Enter to skip: ")
    if link:
        from .connect import verify_ical
        if verify_ical(link):
            existing = os.environ.get("EXTRA_ICAL", "")
            write_env(env_path, {"EXTRA_ICAL": (existing + ", " if existing else "") + f"Calendar={link}"})
            say("Added.")
        else:
            say("That link didn't work; skipped.")

    heading(4, 4, "Pull everything in")
    for k in ("SCHOOLOGY_KEY", "SCHOOLOGY_SECRET", "SCHOOLOGY_ICAL_URL", "SCHOOLOGY_DOMAIN", "EXTRA_ICAL"):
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
        print("\nAll set. Double-click 'Start JARVIS.command' and say \"Hey Jarvis\".\n")
        return 0
    make_shortcuts(startup=ask("Start JARVIS automatically when Windows starts?", True),
                   desktop=ask("Put a JARVIS shortcut on your desktop?", True))
    print("\nAll set. Double-click 'Start JARVIS' and say \"Hey Jarvis\".\n")
    return 0
