""""Jarvis, check yourself": a quick look at the microphone, speakers, brain, phone link and calendar.

Each check says in plain words what it found and, for a problem, how to fix it. It only looks: it
never changes a setting, never turns anything on, and never opens the microphone itself (it asks the
listening JARVIS already has open whether sound is coming in). The words never include a calendar
link, a key, or anything from settings.cfg.

Used three ways: saying or typing "check yourself" (the app answers out loud and on screen), the
"Check yourself" button in Settings, and `python -m jarvis doctor` (printed first).
"""
from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

log = logging.getLogger(__name__)


@dataclass
class Result:
    name: str
    ok: bool | None          # True working, False a problem, None not set up (that's fine)
    says: str
    fix: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


# ------------------------------------------------------------------------------------- the words

_LEAD = re.compile(r"^(?:hey |ok |okay )?(?:jarvis )?(?:please |can you |could you |would you |go |now )*")
_ASKS = re.compile(
    r"(?:check|test|diagnose) (?:your ?self|yourself out|all (?:your )?systems|your systems)"
    r"|(?:run |do )?(?:a |an )?(?:self[ -]?check|self[ -]?test|system check|systems check|diagnostics?)"
    r"(?: on yourself)?"
    r"|are you (?:working|ok|okay) properly")


def is_self_check(text: str) -> bool:
    """True for "check yourself", "run a self-check", "Jarvis, diagnostics" and the like."""
    t = re.sub(r"[^a-z -]+", " ", (text or "").lower())
    t = " ".join(t.split())
    t = _LEAD.sub("", t).strip()
    t = re.sub(r"(?: please| now| for me)+$", "", t).strip()
    return bool(t) and bool(_ASKS.fullmatch(t))


# ------------------------------------------------------------------------------------- the checks

def check_mic(ears, devices: list[dict] | None, running: bool = True) -> Result:
    """running=False: JARVIS isn't open (the doctor command), so only the devices are looked at."""
    inputs = [d for d in (devices or []) if d.get("inputs", 0) > 0]
    if ears is None:
        if devices is not None and not inputs:
            return Result("Microphone", False, "No microphone found.",
                          "Plug in a microphone or headset, then restart JARVIS. You can type to JARVIS meanwhile.")
        if not running:
            return Result("Microphone", True if inputs else None, "A microphone is connected." if inputs
                          else "Couldn't list the microphones.", "" if inputs else "Start JARVIS and say \"Hey Jarvis\".")
        return Result("Microphone", False, "JARVIS isn't listening right now.",
                      "Restart JARVIS. If it still can't hear you, type to it and report it from Settings > "
                      "Report a problem.")
    if getattr(ears, "mic_blocked", False):
        from .voice import mic_blocked_hint
        return Result("Microphone", False, "The microphone is only giving silence.", mic_blocked_hint())
    return Result("Microphone", True, "The microphone is on and hearing sound.")


def check_speakers(speaker, devices: list[dict] | None, running: bool = True) -> Result:
    outputs = [d for d in (devices or []) if d.get("outputs", 0) > 0]
    if devices is not None and not outputs:
        return Result("Speakers", False, "No speakers or headphones found.",
                      "Plug in headphones or speakers, or turn the sound on, then try again.")
    if speaker is None and not running:
        return Result("Speakers", True if outputs else None, "Speakers are connected." if outputs
                      else "Couldn't list the speakers.")
    if speaker is None:
        return Result("Speakers", False, "JARVIS's voice didn't start.",
                      "Restart JARVIS. Replies still show on screen meanwhile.")
    fell = getattr(speaker, "fell_back", "") or ""
    if fell:
        return Result("Speakers", True, f"Speaking, but with a backup voice ({fell}).",
                      "Check the internet: the Ryan voice comes back by itself when it's online.")
    return Result("Speakers", True, "The voice is working.")


def check_brain(status: dict | None, online: bool | None) -> Result:
    """status: `claude auth status --json` ({} when it couldn't run, None when Claude isn't installed)."""
    if status is None:
        return Result("Brain", False, "The Claude engine is missing.",
                      "Install JARVIS again from the release page. Your settings stay as they are.")
    if not status.get("loggedIn"):
        return Result("Brain", False, "JARVIS isn't signed in to Claude.",
                      "Open Settings > Setup steps and press Sign in to Claude. Use the same account as "
                      "your Claude app.")
    if online is False:
        return Result("Brain", False, "Signed in, but JARVIS couldn't reach Claude.",
                      "Check the internet. JARVIS reconnects by itself the next time you ask something.")
    return Result("Brain", True, "Signed in to Claude and connected.")


def check_phone(pref_on: bool, brief: dict | None, running: bool = True) -> Result:
    if not pref_on:
        return Result("Phone link", None, "The phone link is off.",
                      "To use JARVIS from your phone, open Your phone and switch it on.")
    if not running:
        return Result("Phone link", None, "Switched on. Ask \"check yourself\" in the app to test it.")
    if not brief or not brief.get("running"):
        return Result("Phone link", False, "The phone link is switched on but isn't running.",
                      "Open Your phone in the app: it says what's stopping it. Restarting JARVIS often fixes it.")
    if brief.get("blocked"):
        return Result("Phone link", False, "Your phone tried to connect, but this network isn't marked as home.",
                      "Open Your phone and press Allow this network, if it's a network you trust.")
    paired = int(brief.get("paired") or 0)
    if not paired:
        return Result("Phone link", None, "The phone link is on, but no phone is paired yet.",
                      "Open Your phone and scan the code with your phone's camera.")
    return Result("Phone link", True, f"On, with {paired} phone{'s' if paired != 1 else ''} paired.")


def _hours_ago(when: str | None, now: datetime) -> float | None:
    try:
        t = datetime.fromisoformat(str(when))
    except (TypeError, ValueError):
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return (now - t).total_seconds() / 3600


def check_calendar(cfg, last_sync: dict | None, now: datetime | None = None) -> Result:
    has = bool(cfg is not None and (getattr(cfg, "has_api", False) or getattr(cfg, "schoology_ical_url", None)
                                    or getattr(cfg, "canvas_ical_url", None) or getattr(cfg, "canvas_token", None)
                                    or getattr(cfg, "classroom_ical", None) or getattr(cfg, "extra_ical", None)))
    if not has:
        return Result("Calendar", None, "No school calendar is connected.",
                      "Open Settings > Setup steps and paste your calendar link.")
    if not last_sync:
        return Result("Calendar", None, "Connected, but it hasn't synced yet.",
                      "Give it a few minutes. JARVIS syncs every half hour.")
    if not last_sync.get("ok"):
        return Result("Calendar", False, "The last calendar sync didn't work.",
                      "Check the internet. If it keeps failing, the link may have changed: paste a fresh one "
                      "in Settings > Setup steps.")
    ago = _hours_ago(last_sync.get("finished") or last_sync.get("started"), now or datetime.now(timezone.utc))
    if ago is not None and ago > 6:
        return Result("Calendar", False, f"The calendar last synced {int(ago)} hours ago.",
                      "Check the internet. JARVIS tries again every half hour.")
    return Result("Calendar", True, "Connected and up to date.")


def run_checks(steps: dict) -> list[Result]:
    """steps: {name: function returning a Result}. One that fails is reported, not raised."""
    out = []
    for name, fn in steps.items():
        try:
            out.append(fn())
        except Exception as exc:
            log.warning("self-check %s failed: %s", name, type(exc).__name__)
            out.append(Result(name, False, f"Couldn't check the {name.lower()}.",
                              "Restart JARVIS and try again. If it keeps happening, report it from Settings."))
    return out


# ------------------------------------------------------------------------------------- what JARVIS says

def spoken(results: list[Result], address: str = "sir") -> str:
    problems = [r for r in results if r.ok is False]
    off = [r for r in results if r.ok is None]
    if not problems:
        tail = (" Not set up yet: " + ", ".join(r.name.lower() for r in off) + ".") if off else ""
        return f"All systems are working, {address}.{tail}"
    n = len(problems)
    lines = [f"I found {n} problem{'s' if n != 1 else ''}, {address}."]
    for r in problems:
        lines.append(f"{r.name}: {r.says} {r.fix}".strip())
    return " ".join(lines)


def report(results: list[Result]) -> str:
    marks = {True: "OK     ", False: "PROBLEM", None: "OFF    "}
    lines = []
    for r in results:
        lines.append(f"  {marks[r.ok]} {r.name}: {r.says}")
        if r.fix and r.ok is not True:
            lines.append(f"          To fix: {r.fix}")
    return "\n".join(lines)


# ------------------------------------------------------------------------------------- gathering

def _devices() -> list[dict] | None:
    try:
        from .voice import audio_devices
        return audio_devices()
    except Exception:
        return None


def _brain_status() -> dict | None:
    from .setup_wizard import claude_cli, claude_status
    cli = claude_cli()
    return None if not cli else claude_status(cli)


def gather(*, ears=None, speaker=None, online=None, prefs=None, companion=None, cfg=None, store=None,
           devices=None, brain=None, running: bool = True) -> list[Result]:
    """Runs every check with what the running JARVIS has (anything left out is looked up)."""
    devs = devices if devices is not None else _devices()
    pref_on = bool(prefs.get("phone")) if prefs is not None else False
    return run_checks({
        "Microphone": lambda: check_mic(ears, devs, running),
        "Speakers": lambda: check_speakers(speaker, devs, running),
        "Brain": lambda: check_brain(brain() if brain else _brain_status(), online),
        "Phone link": lambda: check_phone(pref_on, companion.brief() if companion is not None else None, running),
        "Calendar": lambda: check_calendar(cfg, store.last_sync() if store is not None else None),
    })
