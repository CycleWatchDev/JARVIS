"""Media on a Mac (Stage 5): the media keys, and what's playing.

- Media keys: the same "system defined" key events the keyboard's own play/pause, next, previous and
  volume keys send (NSEvent subtype 8), so they reach whatever app is playing, and macOS shows its
  volume display. Posting them needs the Accessibility permission (like Stage 3's clicks).
- What's playing: asks the Music app and Spotify, only when they're already running (it never opens
  either). macOS no longer lets other apps read the system-wide "now playing", so a song in a browser
  shows as nothing. macOS asks once to let JARVIS (Terminal) control Music / Spotify.
"""
from __future__ import annotations

import json

from . import mac

# NX_KEYTYPE_* (IOKit's ev_keymap.h)
MEDIA = {"play_pause": 16, "next": 17, "previous": 18, "volume_up": 0, "volume_down": 1, "mute": 7}
SYSTEM_DEFINED, MEDIA_SUBTYPE = 14, 8


def _appkit():
    try:
        import AppKit
        return AppKit
    except Exception:
        return None


def media_event(appkit, key: int, down: bool):
    """The NSEvent a keyboard media key sends (key down: 0xA, key up: 0xB)."""
    state = 0xA if down else 0xB
    return appkit.NSEvent.otherEventWithType_location_modifierFlags_timestamp_windowNumber_context_subtype_data1_data2_(
        SYSTEM_DEFINED, (0, 0), state << 8, 0, 0, None, MEDIA_SUBTYPE, (key << 16) | (state << 8), -1)


def press(action: str, times: int = 1, appkit=None, control=None) -> bool:
    """Presses a media key `times` times. False when it can't (unknown action, no PyObjC, or macOS
    hasn't allowed Accessibility yet: then macOS's prompt was asked for and PermissionError raised)."""
    key = MEDIA.get(action)
    ak = appkit if appkit is not None else _appkit()
    if key is None or ak is None:
        return False
    from .mac_control import MacInput
    ctl = control if control is not None else MacInput()
    ctl.require()
    q = ctl.q
    for _ in range(max(1, min(int(times or 1), 50))):
        for down in (True, False):
            q.CGEventPost(0, media_event(ak, key, down).CGEvent())
    return True


# ------------------------------------------------------------------------------------- what's playing

APPS = ("Music", "Spotify")          # fixed names only: nothing from outside goes into this script

NOW_PLAYING_SCRIPT = """on stateOf(appName)
    try
        if application appName is running then
            set s to run script "tell application \\"" & appName & "\\" to return {player state as text, name of current track, artist of current track}"
            return appName & tab & (item 1 of s) & tab & (item 2 of s) & tab & (item 3 of s)
        end if
    end try
    return ""
end stateOf
set out to ""
repeat with a in {"Music", "Spotify"}
    set line_ to stateOf(a as text)
    if line_ is not "" then set out to out & line_ & linefeed
end repeat
return out"""


def parse_now_playing(out: str) -> dict:
    """The first app that's playing (else the first that's paused), as hudmode.parse_media's dict."""
    rows = []
    for line in (out or "").splitlines():
        parts = line.split("\t")
        if len(parts) == 4 and parts[0] in APPS:
            rows.append(parts)
    for want in ("playing", "paused"):
        for app, state, title, artist in rows:
            if state.strip().lower() == want:
                return {"playing": want == "playing", "paused": want == "paused", "title": title[:120],
                        "artist": artist[:80], "app": app}
    return {"playing": False}


def now_playing_json(runner=None) -> str:
    """One JSON line like the Windows PowerShell gives, for hudmode.NowPlaying."""
    run = runner or (lambda cmd, timeout=10: mac.run(cmd, timeout))
    try:
        r = run(["osascript", "-e", NOW_PLAYING_SCRIPT], timeout=10)
    except Exception:
        return ""
    if r.returncode != 0:
        return ""
    d = parse_now_playing(r.stdout or "")
    if not d.get("playing") and not d.get("paused"):
        return ""
    return json.dumps({"app": d["app"], "status": "Playing" if d["playing"] else "Paused",
                       "title": d["title"], "artist": d["artist"]})
