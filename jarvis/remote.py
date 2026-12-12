"""The phone's remote control and shared clipboard (used by companion.py).

The remote has a fixed set of buttons: play/pause, next and previous track, volume, the next and previous
slide (the right and left arrow keys) and Lock. Nothing else can be pressed from the phone, so it can't
type, click, open anything or unlock: Lock only ever locks.

The clipboard goes both ways, as plain text only. Text from the phone is put on the laptop's clipboard
(nothing is pasted or run). The laptop's clipboard goes to the phone only when the phone asks for it,
never if it holds one of JARVIS's private links or keys (privacy.secret_values), and the laptop notes
each time. Both can be turned off in the app's phone page."""
from __future__ import annotations

import subprocess
import sys

BUTTONS = {
    "play_pause": "Play/pause", "next": "Next track", "previous": "Previous track",
    "volume_up": "Volume up", "volume_down": "Volume down", "mute": "Mute",
    "slide_next": "Next slide", "slide_back": "Previous slide", "lock": "Lock",
}
MEDIA = {"play_pause", "next", "previous", "volume_up", "volume_down", "mute"}
MAX_CLIP = 20_000                         # characters either way


def press(button: str) -> str:
    """Presses one remote button. '' when done, else why not."""
    if button not in BUTTONS:
        return "That isn't a remote button."
    mac = sys.platform == "darwin"
    try:
        if button == "lock":
            from .platform import lock_screen
            return "" if lock_screen() else "The laptop couldn't be locked."
        if button in MEDIA:
            if mac:
                from .platform import mac_media
                return "" if mac_media.press(button, 2 if button.startswith("volume") else 1) else \
                    "Media keys aren't available on this Mac."
            from .systools import MEDIA_KEYS, _press
            return "" if _press(MEDIA_KEYS[button], 2 if button.startswith("volume") else 1) else \
                "Media keys aren't available on this laptop."
        key = "right" if button == "slide_next" else "left"
        if mac:
            from .platform import mac_control
            mac_control.MacInput().press(key)
            return ""
        from .systools import _press
        return "" if _press(key) else "Keys can't be pressed on this laptop."
    except (PermissionError, RuntimeError, OSError) as exc:
        return str(exc)[:200] or "That didn't work."


def _powershell(script: str, text: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                          input=(text if text is not None else None), capture_output=True, timeout=10,
                          encoding="utf-8", errors="replace", check=False,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def get_clipboard() -> str:
    """The laptop's clipboard as text ('' if it holds none). Raises OSError if it can't be read."""
    if sys.platform == "darwin":
        from .platform import mac
        r = mac.run(["pbpaste"], 10)
        mac._check(r, "read the clipboard")
        return (r.stdout or "")[:MAX_CLIP]
    r = _powershell("[Console]::OutputEncoding = [Text.Encoding]::UTF8; Get-Clipboard -Raw")
    if r.returncode != 0:
        raise OSError("Couldn't read the clipboard.")
    out = r.stdout or ""
    return (out[:-1] if out.endswith("\n") else out).replace("\r\n", "\n")[:MAX_CLIP]


def set_clipboard(text: str) -> None:
    """Puts text on the laptop's clipboard. Raises OSError if it can't."""
    text = str(text or "")[:MAX_CLIP]
    if sys.platform == "darwin":
        from .platform import mac
        mac._check(mac.run(["pbcopy"], 10, text), "set the clipboard")
        return
    r = _powershell("[Console]::InputEncoding = [Text.Encoding]::UTF8; "
                    "Set-Clipboard -Value ([Console]::In.ReadToEnd())", text)
    if r.returncode != 0:
        raise OSError("Couldn't set the clipboard.")


def private(text: str) -> bool:
    """True when the text holds one of JARVIS's own private links or keys (never sent to the phone)."""
    try:
        from .privacy import secret_values
        return any(v and v in text for v in secret_values())
    except Exception:
        return True
