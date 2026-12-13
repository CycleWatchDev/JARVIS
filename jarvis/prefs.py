"""The app's own settings (~/.jarvis/app_prefs.json), shown on the Settings page. Never settings.cfg.

Every setting is declared once in SPEC with its default and what values it accepts, so the page can
only ever store a known key with a sensible value. Parts of JARVIS that care about a setting either
read it when they need it (prefs.get) or ask to hear about changes (prefs.watch).
"""
from __future__ import annotations

import json
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .brief import RECAP_TIMES, TIMES as BRIEF_TIMES

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Bool:
    default: bool

    def check(self, value) -> bool:
        return bool(value)


@dataclass(frozen=True)
class Num:
    default: float
    lo: float
    hi: float
    whole: bool = False

    def check(self, value) -> float:
        v = float(value)
        if v != v:                                   # NaN
            raise ValueError(value)
        v = max(self.lo, min(self.hi, v))
        return int(round(v)) if self.whole else round(v, 3)


@dataclass(frozen=True)
class Choice:
    default: str
    options: tuple | Callable[[], Any]

    def allowed(self):
        return self.options() if callable(self.options) else self.options

    def check(self, value) -> str:
        if value not in self.allowed():
            raise ValueError(value)
        return value


@dataclass(frozen=True)
class Text:
    default: str
    max_len: int = 80

    def check(self, value) -> str:
        text = " ".join(str(value or "").split())[: self.max_len]
        if any(c in text for c in "<>{}\\"):
            raise ValueError("not a plain name")
        return text


@dataclass(frozen=True)
class Flags:
    """A set of on/off switches stored together, e.g. which HUD tiles to show."""
    default: tuple
    options: tuple

    def check(self, value) -> list:
        items = list(value or [])
        if any(v not in self.options for v in items):
            raise ValueError(value)
        return [o for o in self.options if o in items]


def _songs():
    from .app.songs import SONGS
    return SONGS


def _voices():
    from .tts import VOICES
    return VOICES


HUD_TILES = ("clock", "weather", "calendar", "battery", "cpu", "memory", "music")
GESTURES = ("point", "click", "scroll", "palm", "wave")

SPEC: dict[str, Any] = {
    # the app and its launch
    "music": Bool(True), "sounds": Bool(True), "follow": Bool(True),
    "volume": Num(0.8, 0.0, 1.0), "song": Choice("ignition", _songs),
    # Stage 1: the voice
    "voice": Choice("edge:en-GB-RyanNeural", _voices),
    # how JARVIS's voice is finished (voicematch.STYLES); "auto" = what voice-match set up
    "voice_finish": Choice("auto", ("auto", "none", "natural", "crisp", "suit")),
    "voice_speed": Num(1.0, 0.7, 1.4),
    "voice_volume": Num(1.0, 0.1, 1.0),
    "voice_fallback": Bool(True),          # the old online voice (Ryan) when the laptop voice can't speak
    "barge_in": Bool(True),
    "barge_sensitivity": Num(0.5, 0.0, 1.0),
    # Stage 2: HUD mode
    "hud_tiles": Flags(HUD_TILES, HUD_TILES),
    "hud_city": Text(""),
    "hud_units": Choice("F", ("F", "C")),
    "hud_timeout": Num(30, 0, 300, whole=True),      # seconds; 0 = stays until closed
    "hud_animation": Num(0.7, 0.0, 1.0),
    # Stage 3: the camera (everything off by default)
    "camera": Bool(False),
    "camera_index": Num(0, 0, 9, whole=True),
    "presence_greet": Bool(False),
    "greet_cooldown": Num(30, 1, 480, whole=True),   # minutes
    "auto_lock": Bool(False),
    "lock_delay": Num(60, 10, 900, whole=True),      # seconds away before locking
    "hud_look_away": Bool(True),                     # close the HUD when you look away (camera on)
    # Stage 4: gestures (off by default)
    "gestures": Bool(False),
    "gesture_on": Flags(GESTURES, GESTURES),
    "gesture_sensitivity": Num(0.5, 0.0, 1.0),
    "cursor_smoothing": Num(0.6, 0.0, 1.0),
    "cursor_speed": Num(1.0, 0.5, 2.5),
    "gesture_hand": Choice("either", ("either", "right", "left")),
    "hand_outline": Bool(True),
    "update_check": Bool(True),           # ask GitHub once a day for a new JARVIS (jarvis/updates.py)
    # which Claude model answers (jarvis/bigtask.py MODELS); Sonnet is the quick everyday default
    "model": Choice("sonnet", ("sonnet", "opus", "fable")),
    "big_model": Choice("fable", ("sonnet", "opus", "fable")),   # "think hard" and Build mode
    "phone_screen": Bool(True),           # a paired phone may ask for a snapshot of the screen
    "phone_remote": Bool(True),           # a paired phone's remote: media keys, volume, slides, Lock
    "phone_clipboard": Bool(True),        # a paired phone may copy text to and from the clipboard
    "phone_notifications": Bool(True),    # notifications on phones that turned them on (Web Push)
    "morning_brief": Bool(False),         # the morning brief on the phone (☀️ on the phone page)
    "morning_brief_time": Choice("07:00", BRIEF_TIMES),
    # Stage 1.8: nudges (jarvis/nudges.py), each kind with its own switch, and the evening recap
    "nudge_late": Bool(True),
    "nudge_tonight": Bool(True),
    "nudge_new_work": Bool(True),
    "nudge_grade": Bool(True),
    "nudge_announcement": Bool(True),
    "evening_recap": Bool(False),
    "evening_recap_time": Choice("20:00", RECAP_TIMES),
    "phone": Bool(False),                 # JARVIS on your phone (jarvis/companion.py); off until you turn it on
    "phone_https_only": Bool(False),      # once the secure address is ready, refuse the phone page over plain http
    "sidebar_small": Bool(False),         # the laptop sidebar shrunk to icons (names show on hover)
    # Stage 1.12: Trust. Each area: normal (today's rules), once, ask or off. They only ever make JARVIS
    # stricter (trust.tighten); changed by the user's own click, never by a JARVIS tool.
    **{f"trust_{a}": Choice("normal", ("normal", "once", "ask", "off"))
       for a in ("email", "files", "browser", "apps", "phone", "calendar")},
}

DEFAULTS = {k: (list(v.default) if isinstance(v, Flags) else v.default) for k, v in SPEC.items()}


class Prefs:
    def __init__(self, data_dir: Path):
        self.file = Path(data_dir) / "app_prefs.json"
        self._lock = threading.Lock()
        self._watchers: list[Callable[[str, Any], None]] = []
        try:
            saved = json.loads(self.file.read_text(encoding="utf-8"))
        except Exception:
            saved = {}
        self.values: dict[str, Any] = {}
        for key, spec in SPEC.items():
            default = DEFAULTS[key]
            if key in saved:
                try:
                    self.values[key] = spec.check(saved[key])
                    continue
                except Exception:
                    pass                              # a bad value in the file: use the default
            self.values[key] = list(default) if isinstance(default, list) else default

    def get(self, key: str):
        return self.values.get(key, DEFAULTS.get(key))

    def set(self, key: str, value) -> dict:
        if key not in SPEC:
            raise KeyError(key)
        value = SPEC[key].check(value)
        with self._lock:
            self.values[key] = value
            try:
                self.file.parent.mkdir(parents=True, exist_ok=True)
                self.file.write_text(json.dumps(self.values), encoding="utf-8")
            except OSError:
                pass
            watchers = list(self._watchers)
        for fn in watchers:
            try:
                fn(key, value)
            except Exception:
                log.exception("a settings watcher failed for %s", key)
        return dict(self.values)

    def watch(self, fn: Callable[[str, Any], None]) -> None:
        self._watchers.append(fn)
