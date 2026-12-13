"""Trust (stage 1.12): your own say over what JARVIS may touch, and one button that stops everything.

Permissions per area. Six areas (email, files, web browsing, apps and the screen, phone and texts,
calendar), each set in Settings > Safety, on the laptop or the phone, by the user's own click (no JARVIS
tool can change them):

  normal  today's rules (policy.py), unchanged
  once    things JARVIS may do on its own in that area need one yes first, once per session (until
          JARVIS restarts or the emergency stop). Things that already ask still ask every time.
  ask     everything in that area asks first, every time
  off     nothing in that area: JARVIS is refused and says so

These can only make policy.decide STRICTER (tighten() keeps the stricter of the two decisions, and
tests/test_trust.py checks it). Nothing that asks or is refused today ever becomes automatic. Money
and passwords are already refused by policy.py, with no switch: no setting here reaches them.

The emergency stop. Ctrl+Alt+. on the laptop (Cmd+Option+. on a Mac), the phone's Stop everything
button, the laptop's button in Settings > Safety, or saying or typing "Jarvis, stop everything" (done on
the laptop, never sent to Claude). It ends the brain's request, builds, focus mode, speech and the
phone's waiting questions at once, and clears the "once per session" yeses.
"""
from __future__ import annotations

import logging
import re
import sys
import threading
from typing import Callable

from .policy import ALLOW, CONFIRM, DENY, DESKTOP_SERVERS, OWN_SELF_CONFIRM, Decision, _split

log = logging.getLogger(__name__)

AREAS = (
    ("email", "Email", "Reading, writing and sending email through a connected account."),
    ("files", "Files", "The laptop's files and folders, cloud drives, and files you attach."),
    ("browser", "Web browsing", "Searching the web, reading pages and opening links."),
    ("apps", "Apps and the screen", "Opening apps, looking at the screen, clicking and typing."),
    ("phone", "Phone and texts", "Texting through your phone and sending things to it."),
    ("calendar", "Calendar", "Your school calendar, reminders, and connected calendars."),
)
AREA_KEYS = tuple(a[0] for a in AREAS)
LABELS = {a[0]: a[1] for a in AREAS}
MODES = ("normal", "once", "ask", "off")
MODE_LABELS = {"normal": "Normal", "once": "Ask once per session", "ask": "Ask every time", "off": "Off"}


def pref_key(area: str) -> str:
    return f"trust_{area}"


# --- which area a tool call belongs to -----------------------------------------------------------------
OWN_AREAS = {
    "calendar": {"sync_now", "briefing", "list_work", "list_courses", "course_overview", "search", "get_item",
                 "read_material", "open_item", "mark_done", "reopen", "snooze", "set_reminder"},
    "browser": {"open_url", "play_youtube"},
    "apps": {"open_app", "media", "look_at_screen", "point_on_screen", "wait_for_user", "system_status"},
    "phone": {"send_text", "send_to_phone", "list_contacts"},
    "files": {"look_at_attachment"},
}
_OWN = {name: area for area, names in OWN_AREAS.items() for name in names}


def area_of(tool: str, args: dict | None = None) -> str:
    """'' when the tool isn't in one of the six areas (it then follows today's rules only)."""
    server, name = _split(str(tool or ""))
    if not server:
        return "browser" if name in ("WebSearch", "WebFetch") else ""
    if server == "jarvis":
        return _OWN.get(name, "")
    if server in DESKTOP_SERVERS:
        if name == "FileSystem":
            return "files"
        if name == "Scrape":
            return "browser"
        return "apps"
    if server in ("laptop",) and name == "list_contacts":
        return "phone"
    words = f"{server} {name}".lower()
    if "calendar" in words:
        return "calendar"
    if any(w in words for w in ("gmail", "mail", "outlook")):
        return "email"
    if any(w in words for w in ("drive", "dropbox", "onedrive", "sharepoint")):
        return "files"
    return ""


# --- the settings ---------------------------------------------------------------------------------------
_prefs = None                       # the app's Prefs (attach); None = every area Normal
_approved: set[str] = set()         # areas the user said yes to this session ("once")
_lock = threading.Lock()


def attach(prefs=None, store=None) -> None:
    """Called once at start-up with the app's Prefs and the store (for the safety log)."""
    global _prefs, _journal_store
    _prefs = prefs
    _journal_store = store
    if prefs is not None and hasattr(prefs, "watch"):
        prefs.watch(_pref_changed)


def _pref_changed(key: str, value) -> None:
    if str(key).startswith("trust_"):
        with _lock:
            _approved.discard(str(key)[len("trust_"):])     # a changed setting starts fresh


def mode_of(area: str) -> str:
    if not area or _prefs is None:
        return "normal"
    try:
        v = _prefs.get(pref_key(area))
    except Exception:
        return "normal"
    return v if v in MODES else "normal"


def modes() -> dict:
    return {a: mode_of(a) for a in AREA_KEYS}


RANK = {ALLOW: 0, CONFIRM: 1, DENY: 2}


def stricter(a: Decision, b: Decision) -> Decision:
    """The stricter of two decisions (the first when they're the same)."""
    return b if RANK.get(b.action, 2) > RANK.get(a.action, 2) else a


def tighten(d: Decision, tool: str, args: dict | None = None) -> Decision:
    """The area settings applied on top of policy.py's decision. Never looser than `d`."""
    try:
        area = area_of(tool, args)
        mode = mode_of(area)
        if mode == "normal" or d.action == DENY:
            return d
        label = LABELS[area]
        if mode == "off":
            new = Decision(DENY, f"{label} is switched off for JARVIS in Settings > Safety, so it wasn't done. "
                                 "Tell the user; only they can switch it back on.", d.tainted)
        elif d.action == CONFIRM or _split(str(tool))[1] in OWN_SELF_CONFIRM and _split(str(tool))[0] == "jarvis":
            return d                    # already asks every time (send_text asks with the exact words)
        elif mode == "once":
            with _lock:
                if area in _approved:
                    return d
            new = Decision(CONFIRM, f"{label} is set to ask once per session", d.tainted)
        else:
            new = Decision(CONFIRM, f"{label} is set to ask every time", d.tainted)
        new.area = area
        return stricter(d, new)
    except Exception:
        log.exception("area settings check failed")
        return d


def approved(d: Decision) -> None:
    """The user said yes to a question the area settings asked: "once" areas stop asking this session."""
    area = getattr(d, "area", "")
    if area and mode_of(area) == "once":
        with _lock:
            _approved.add(area)


def forget_approvals() -> None:
    with _lock:
        _approved.clear()


def state() -> dict:
    """For the Safety page (laptop and phone)."""
    with _lock:
        ok = sorted(_approved)
    return {"areas": [{"key": k, "label": label, "about": about, "mode": mode_of(k),
                       "approved": k in ok} for k, label, about in AREAS],
            "modes": [[m, MODE_LABELS[m]] for m in MODES], "hotkey": hotkey_label()}


def set_mode(area: str, mode: str) -> dict:
    """The user's own click (laptop or phone). Never offered to JARVIS as a tool."""
    if area not in AREA_KEYS or mode not in MODES:
        return {"ok": False, "error": "Pick one of the areas and settings shown."}
    if _prefs is None:
        return {"ok": False, "error": "JARVIS's settings aren't ready yet."}
    _prefs.set(pref_key(area), mode)
    return {"ok": True, **state()}


# --- the emergency stop ---------------------------------------------------------------------------------
_stoppers: list[tuple[str, Callable[[], object]]] = []
_journal_store = None

STOP_WORDS = re.compile(
    r"^\s*(?:hey[\s,]+)?(?:jarvis[\s,!.]*)?(?:please\s+)?"
    r"(?:emergency\s+stop|stop\s+everything|stop\s+all(?:\s+tasks)?|cancel\s+everything|abort\s+everything)"
    r"(?:\s+(?:now|please|jarvis))*[\s.!]*$", re.I)


def wants_stop_all(text: object) -> bool:
    return bool(STOP_WORDS.match(str(text or "")))


def on_stop_all(name: str, fn: Callable[[], object]) -> None:
    """Register something the emergency stop ends. `fn` must be quick and must not raise (it's guarded)."""
    _stoppers.append((name, fn))


def clear_stoppers() -> None:
    _stoppers.clear()


def stop_all(source: str = "") -> dict:
    """End everything at once. Safe to call from any thread, as often as you like."""
    forget_approvals()
    stopped = []
    for name, fn in list(_stoppers):
        try:
            if fn() is not False:
                stopped.append(name)
        except Exception:
            log.exception("emergency stop: %s failed", name)
    log.warning("emergency stop%s", f" from {source}" if source else "")
    if _journal_store is not None:
        try:
            from .safety_log import SafetyLog
            SafetyLog(_journal_store).record("stopped", "Stopped everything" + (f" ({source})" if source else ""),
                                             "the emergency stop", request="")
        except Exception:
            pass
    return {"ok": True, "stopped": stopped, "say": "Stopped everything."}


def hotkey_label() -> str:
    return "Cmd+Option+." if sys.platform == "darwin" else "Ctrl+Alt+."


WIN_HOTKEY = "ctrl+alt+."


def start_hotkey(fn: Callable[[], object] | None = None):
    """The laptop's emergency-stop hotkey. Returns what keeps it alive, or None when it couldn't start."""
    fn = fn or (lambda: stop_all("hotkey"))
    if sys.platform == "darwin":
        try:
            from .platform.mac_hotkey import KEY_PERIOD, MacHotkey
            hk = MacHotkey(fn, key=KEY_PERIOD)
            return hk if hk.start() else None
        except Exception as exc:
            log.warning("emergency-stop hotkey unavailable: %s", type(exc).__name__)
            return None
    try:
        import keyboard
        return keyboard.add_hotkey(WIN_HOTKEY, lambda: threading.Thread(target=fn, name="jarvis-stop-all",
                                                                       daemon=True).start())
    except Exception as exc:
        log.warning("emergency-stop hotkey unavailable: %s", exc)
        return None
