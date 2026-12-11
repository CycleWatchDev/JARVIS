"""Hand gestures for JARVIS (Stage 4): the hand model, the tracker, and turning hands into actions.

How it fits together (the app wires it; nothing here starts on its own):

    camera module --frame--> GestureEngine.on_frame(frame_rgb, t)
                               -> HandTracker.process(frame, t_ms)   MediaPipe HandLandmarker, VIDEO mode
                               -> GestureController.feed(hands, t)  poses, debounce, safety rules
                               -> actions.<move_cursor | mouse_down | ...>  (gesture_actions.WindowsActions)

Five gestures, each a clear hand shape: point (pointer), a quick fist while pointing (click; close,
move and open to drag), two fingers (scroll), open palm held still (stop talking, pause music) and a
wave (wake). Moving gestures that
misfired (swipe, raise/lower volume, grabbing a whole window to move it) were taken out on purpose.

Rules this module keeps (tests check each one):
  * Off by default. With the "gestures" setting off, nothing runs and no action is ever called.
  * A gesture is never a yes. While JARVIS is asking for a confirmation (state "confirm"), gestures can
    only move the cursor: no click, drag, scroll, wave or palm (a held button is let go at once).
    Clicks also wait a moment after a confirmation closes, and never land (or drag) on JARVIS's own
    windows.
  * Camera frames are only passed through: never kept, saved, logged or sent anywhere.
  * No identity features: handedness means left or right hand, nothing about who it is.

Coordinates: landmarks are MediaPipe's normalized image coordinates (x right, y down, 0..1) of the
frame as the camera gives it. A webcam frame is not mirrored, so the user's right is the image's left;
the cursor mapping mirrors x back (mirror=True) so moving your hand right moves the cursor right.
"""
from __future__ import annotations

import hashlib
import logging
import math
import os
import threading
import time
import urllib.request
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Protocol, Sequence

from .prefs import GESTURES

log = logging.getLogger(__name__)

# ------------------------------------------------------------------------------------------------
# The model file
# ------------------------------------------------------------------------------------------------
MODEL_NAME = "hand_landmarker.task"
# Version 1 of the float16 model; ".../float16/latest/..." served the same bytes on 2026-12-06.
MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/"
             "float16/1/hand_landmarker.task")
MODEL_SHA256 = "fbc2a30080c3c557093b5ddfc334698132eb341044ccee322ccf8bcf3607cde1"
MODEL_SIZE = 7_819_105


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _fetch(url: str, dest: Path, progress: Callable[[int], None]) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "jarvis-gestures"})
    with urllib.request.urlopen(req, timeout=30) as r, open(dest, "wb") as out:
        while True:
            block = r.read(1 << 16)
            if not block:
                break
            out.write(block)
            progress(len(block))


class HandModel:
    """Fetches hand_landmarker.task once into ~/.jarvis/models (JARVIS_DATA_DIR/models) and checks it against the pinned
    SHA-256 and size, so a damaged or swapped file is never loaded. Same pattern as tts.LocalVoices."""

    def __init__(self, folder: Path | str | None = None, fetch=None, url: str = MODEL_URL,
                 sha256: str = MODEL_SHA256, size: int = MODEL_SIZE):
        if folder is None:
            folder = Path(os.environ.get("JARVIS_DATA_DIR") or Path.home() / ".jarvis").expanduser() / "models"
        self.folder = Path(folder)
        self.path = self.folder / MODEL_NAME
        self.url, self.sha256, self.size = url, sha256, size
        self._fetch = fetch or _fetch
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._verified = False
        self.done = 0
        self.error = ""

    def ready(self) -> bool:
        if self._verified:
            return True
        try:
            ok = (self.path.exists() and self.path.stat().st_size == self.size
                  and _sha256(self.path) == self.sha256)
        except OSError:
            ok = False
        self._verified = ok
        return ok

    def downloading(self) -> bool:
        t = self._thread
        return bool(t and t.is_alive())

    def status(self) -> dict:
        if self.ready():
            return {"ready": True, "downloading": False}
        if self.downloading():
            return {"ready": False, "downloading": True, "progress": round(self.done / max(self.size, 1), 3)}
        return {"ready": False, "downloading": False, "error": self.error,
                "size_mb": round(self.size / 1e6, 1)}

    def download(self) -> bool:
        """Fetches the file now (blocking). True when a checked file is in place."""
        if self.ready():
            return True
        part = self.path.with_name(self.path.name + ".part")
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            self.done, self.error = 0, ""

            def progress(n: int) -> None:
                self.done += n
            self._fetch(self.url, part, progress)
            if part.stat().st_size != self.size or _sha256(part) != self.sha256:
                raise RuntimeError("the hand model didn't match its checksum")
            part.replace(self.path)
            self._verified = True
            return True
        except Exception as exc:
            self.error = str(exc)[:160] if isinstance(exc, RuntimeError) else "the download failed (check the internet)"
            log.warning("hand model download failed: %s", type(exc).__name__)
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
            return False

    def start_download(self) -> None:
        """Starts download() on a background thread, once."""
        with self._lock:
            if self.ready() or self.downloading():
                return
            self._thread = threading.Thread(target=self.download, name="jarvis-hand-model", daemon=True)
            self._thread.start()


# ------------------------------------------------------------------------------------------------
# Hands and the tracker
# ------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Hand:
    landmarks: tuple            # 21 x (x, y, z), normalized image coordinates
    handedness: str = "Right"   # the user's real hand: "Left" | "Right"
    score: float = 1.0


class ModelNotReady(RuntimeError):
    """The hand model isn't on the laptop yet (a download has been started)."""


def _mp_image(frame):
    import mediapipe as mp
    import numpy as np
    return mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(frame))


def hands_from_result(result, frame_mirrored: bool = False) -> list[Hand]:
    """MediaPipe HandLandmarkerResult -> [Hand]. MediaPipe labels handedness as if the image were
    mirrored (a selfie view); for an unmirrored webcam frame its label is the other hand, so swap."""
    hands = []
    for lms, cats in zip(getattr(result, "hand_landmarks", None) or [], getattr(result, "handedness", None) or []):
        if len(lms) != 21:
            continue
        label = cats[0].category_name if cats else "Right"
        score = float(cats[0].score) if cats else 0.0
        if not frame_mirrored:
            label = {"Left": "Right", "Right": "Left"}.get(label, label)
        hands.append(Hand(tuple((float(p.x), float(p.y), float(getattr(p, "z", 0.0) or 0.0)) for p in lms),
                          label, score))
    return hands


class HandTracker:
    """Wraps MediaPipe's HandLandmarker in VIDEO mode. The detector is injectable so tests never load
    the model. Frames are handed straight to the detector and never kept."""

    def __init__(self, detector=None, model: HandModel | None = None, num_hands: int = 2,
                 frame_mirrored: bool = False, make_image: Callable | None = None):
        self._det = detector
        self.model = model
        self.num_hands = num_hands
        self.frame_mirrored = frame_mirrored
        self._make_image = make_image or _mp_image
        self._last_ms = -1
        self._lock = threading.Lock()

    def _detector(self):
        if self._det is None:
            model = self.model or HandModel()
            self.model = model
            if not model.ready():
                model.start_download()
                raise ModelNotReady(MODEL_NAME)
            from mediapipe.tasks.python import vision
            from mediapipe.tasks.python.core.base_options import BaseOptions
            opts = vision.HandLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=str(model.path)),
                running_mode=vision.RunningMode.VIDEO, num_hands=self.num_hands,
                min_hand_detection_confidence=0.5, min_hand_presence_confidence=0.5,
                min_tracking_confidence=0.5)
            self._det = vision.HandLandmarker.create_from_options(opts)
        return self._det

    def process(self, frame_rgb, t_ms) -> list[Hand]:
        """frame_rgb: HxWx3 uint8 RGB. t_ms: a timestamp in milliseconds (VIDEO mode needs them to
        rise; equal or older ones are nudged forward)."""
        shape = getattr(frame_rgb, "shape", None)
        if not shape or len(shape) != 3 or shape[2] != 3:
            return []
        with self._lock:
            det = self._detector()
            t_ms = int(t_ms)
            if t_ms <= self._last_ms:
                t_ms = self._last_ms + 1
            self._last_ms = t_ms
            result = det.detect_for_video(self._make_image(frame_rgb), t_ms)
        return hands_from_result(result, self.frame_mirrored)

    def close(self) -> None:
        det, self._det = self._det, None
        if det is not None and hasattr(det, "close"):
            try:
                det.close()
            except Exception:
                pass


# ------------------------------------------------------------------------------------------------
# Poses: pure functions of 21 landmarks
# ------------------------------------------------------------------------------------------------
WRIST, THUMB_TIP, INDEX_MCP, INDEX_PIP, INDEX_TIP, MIDDLE_MCP = 0, 4, 5, 6, 8, 9
FINGERS = ((6, 8), (10, 12), (14, 16), (18, 20))          # (pip, tip): index, middle, ring, pinky
PALM_POINTS = (0, 5, 9, 13, 17)
HAND_CONNECTIONS = ((0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8), (5, 9), (9, 10),
                    (10, 11), (11, 12), (9, 13), (13, 14), (14, 15), (15, 16), (13, 17), (0, 17),
                    (17, 18), (18, 19), (19, 20))
POSES = ("none", "point", "fist", "palm", "scroll")
MIDDLE_TIP = 12
TIPS = (8, 12, 16, 20)


def _d(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _angle(a, b, c) -> float:
    """The angle at b (degrees) between b->a and b->c, in 3D."""
    v1 = [a[i] - b[i] for i in range(min(len(a), len(b), 3))]
    v2 = [c[i] - b[i] for i in range(min(len(c), len(b), 3))]
    n1, n2 = math.sqrt(sum(x * x for x in v1)), math.sqrt(sum(x * x for x in v2))
    if n1 < 1e-9 or n2 < 1e-9:
        return 0.0
    cos = sum(x * y for x, y in zip(v1, v2)) / (n1 * n2)
    return math.degrees(math.acos(max(-1.0, min(1.0, cos))))


def factor(sensitivity) -> float:
    """Distance thresholds are multiplied by this: 1.5 at sensitivity 0 (needs bigger, surer moves)
    down to 0.5 at sensitivity 1 (reacts to small ones)."""
    try:
        s = float(sensitivity)
    except (TypeError, ValueError):
        s = 0.5
    return 1.5 - max(0.0, min(1.0, s))


def hand_scale(lm) -> float:
    return max(_d(lm[WRIST], lm[MIDDLE_MCP]), 1e-6)


STRAIGHT = 140.0         # degrees at the middle joint for a finger to count as up


def finger_states(lm) -> tuple[bool, bool, bool, bool]:
    """Up or not, for index, middle, ring, pinky: the finger is nearly straight at its middle joint
    (measured in 3D, so a hand tilted toward the camera still reads right) and its tip is past that
    joint, seen from the wrist."""
    w = lm[WRIST]
    return tuple(_angle(lm[pip - 1], lm[pip], lm[tip]) >= STRAIGHT and _d(lm[tip], w) > 1.05 * _d(lm[pip], w)
                 for pip, tip in FINGERS)


# Where the hand sits in the picture. Too close or half out of view, the tracker guesses the joints it
# can't see (a folding finger most of all), so clicks are missed and the hand gets lost; too far, every joint
# jitters. Hand size = wrist to middle knuckle, as a share of the picture.
FIT_CLOSE, FIT_FAR, FIT_EDGE = 0.24, 0.055, 0.02
FIT_WINDOW, FIT_SHARE = 1.0, 0.6         # s looked back over / share of those frames to say so


def hand_fit(lm) -> str:
    """"" when the hand sits well in the picture; else "close", "low", "high", "side" or "far"."""
    if hand_scale(lm) > FIT_CLOSE:
        return "close"
    xs, ys = [p[0] for p in lm], [p[1] for p in lm]
    if max(ys) > 1 - FIT_EDGE:
        return "low"
    if min(ys) < FIT_EDGE:
        return "high"
    if min(xs) < FIT_EDGE or max(xs) > 1 - FIT_EDGE:
        return "side"
    if hand_scale(lm) < FIT_FAR:
        return "far"
    return ""


FIST_FOLD = 1.0          # x the middle joint's distance from the wrist: a folded finger's tip is nearer


def palm_center(lm) -> tuple[float, float]:
    return (sum(lm[i][0] for i in PALM_POINTS) / len(PALM_POINTS),
            sum(lm[i][1] for i in PALM_POINTS) / len(PALM_POINTS))


def classify_pose(lm, sensitivity=0.5) -> str:
    """One of POSES for a single frame. The thumb doesn't change the pose: pointing with the thumb up
    or tucked is "point", and a fist is a fist whatever the thumb does. (sensitivity: kept for
    callers; the shapes themselves don't depend on it.)"""
    ext = finger_states(lm)
    if not any(ext[1:]):
        if ext[0]:
            return "point"
        # a fist only when the pointing finger has folded right down (its tip back nearer the wrist
        # than its middle joint): a finger that only droops is neither, so it never clicks
        if _d(lm[INDEX_TIP], lm[WRIST]) < FIST_FOLD * _d(lm[INDEX_PIP], lm[WRIST]):
            return "fist"
        return "none"
    if ext == (True, True, False, False):
        return "scroll"                      # two fingers up, like a peace sign
    if all(ext):
        return "palm"                        # the thumb can be in or out: four fingers up is enough
    return "none"


def open_hand(lm) -> bool:
    """Loosely open: at least three fingers up. A wave blurs the picture, so it counts any frame like
    this instead of needing a perfect palm every frame."""
    return sum(finger_states(lm)) >= 3


class PoseDebouncer:
    """A new pose only counts once it has been seen for `frames` frames in a row over at least `hold`
    seconds, so one odd frame never fires anything. `quick` gives some poses their own (hold, frames):
    never under two frames, so a single frame still never counts."""

    def __init__(self, hold: float = 0.08, frames: int = 3, quick: dict | None = None):
        self.hold, self.frames = hold, frames
        self.quick = {k: (h, max(2, n)) for k, (h, n) in (quick or {}).items()}
        self.reset()

    def reset(self) -> None:
        self.pose = "none"
        self._cand: str | None = None
        self._since = 0.0
        self._count = 0

    def update(self, raw: str, t: float) -> str:
        if raw == self.pose:
            self._cand = None
            return self.pose
        if raw != self._cand:
            self._cand, self._since, self._count = raw, t, 1
        else:
            self._count += 1
        hold, frames = self.quick.get(raw, (self.hold, self.frames))
        if self._count >= frames and t - self._since >= hold:
            self.pose, self._cand = raw, None
        return self.pose


def count_reversals(xs: Sequence[float], amp: float) -> int:
    """How many times a path turns back by at least `amp` (a wave turns back several times)."""
    if not xs:
        return 0
    ext, direction, rev = xs[0], 0, 0
    for x in xs[1:]:
        if direction == 0:
            if abs(x - ext) >= amp:
                direction, ext = (1 if x > ext else -1), x
        elif direction == 1:
            if x > ext:
                ext = x
            elif ext - x >= amp:
                direction, ext, rev = -1, x, rev + 1
        else:
            if x < ext:
                ext = x
            elif x - ext >= amp:
                direction, ext, rev = 1, x, rev + 1
    return rev


# ------------------------------------------------------------------------------------------------
# The cursor
# ------------------------------------------------------------------------------------------------
class OneEuro:
    """The One Euro filter (Casiez et al.): heavy smoothing when the hand is still, little lag when
    it moves fast."""

    def __init__(self, min_cutoff: float, beta: float, d_cutoff: float = 1.0):
        self.min_cutoff, self.beta, self.d_cutoff = min_cutoff, beta, d_cutoff
        self.reset()

    def reset(self) -> None:
        self._x = self._dx = self._t = None

    @staticmethod
    def _alpha(cutoff: float, dt: float) -> float:
        tau = 1.0 / (2 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    def __call__(self, x: float, t: float) -> float:
        if self._x is None:
            self._x, self._dx, self._t = x, 0.0, t
            return x
        dt = t - self._t
        if dt <= 0:
            return self._x
        dx = (x - self._x) / dt
        a_d = self._alpha(self.d_cutoff, dt)
        self._dx = a_d * dx + (1 - a_d) * self._dx
        cutoff = self.min_cutoff + self.beta * abs(self._dx)
        a = self._alpha(cutoff, dt)
        self._x = a * x + (1 - a) * self._x
        self._t = t
        return self._x


Rect = tuple  # (left, top, right, bottom) in screen pixels


class CursorFilter:
    """Smooths the fingertip and maps a central box of the camera view onto the screen.

    smoothing 0..1 (setting cursor_smoothing): 0 = raw, 1 = very smooth.
    speed 0.5..2.5 (setting cursor_speed): a faster cursor uses a smaller box, so less hand movement
    covers the whole screen. mirror: flip x for a webcam (selfie) view."""

    BASE_BOX = 0.6

    def __init__(self, smoothing: float = 0.6, speed: float = 1.0, mirror: bool = True):
        self.mirror = mirror
        self._fx = OneEuro(1.0, 0.1)
        self._fy = OneEuro(1.0, 0.1)
        self.configure(smoothing, speed)

    def configure(self, smoothing=None, speed=None) -> None:
        if smoothing is not None:
            s = max(0.0, min(1.0, float(smoothing)))
            if getattr(self, "smoothing", None) != s:
                self.smoothing = s
                for f in (self._fx, self._fy):
                    f.min_cutoff = 0.2 + 1.2 * (1 - s) ** 2     # Hz when the hand is still: steady
                    f.beta = 2.0 + 8.0 * (1 - s)                # opens up as the hand moves: no lag
        if speed is not None:
            self.speed = max(0.5, min(2.5, float(speed)))

    def reset(self) -> None:
        self._fx.reset()
        self._fy.reset()

    def box(self) -> tuple[float, float, float, float]:
        w = max(0.2, min(0.95, self.BASE_BOX / self.speed))
        return (0.5 - w / 2, 0.5 - w / 2, 0.5 + w / 2, 0.5 + w / 2)

    def to_unit(self, x: float, y: float, clamp: bool = True) -> tuple[float, float]:
        x0, y0, x1, y1 = self.box()
        u, v = (x - x0) / (x1 - x0), (y - y0) / (y1 - y0)
        if self.mirror:
            u = 1.0 - u
        if clamp:
            u, v = max(0.0, min(1.0, u)), max(0.0, min(1.0, v))
        return u, v

    def to_screen(self, x: float, y: float, rect: Rect, clamp: bool = True) -> tuple[int, int]:
        u, v = self.to_unit(x, y, clamp)
        left, top, right, bottom = rect
        return (int(round(left + u * (right - left - 1))), int(round(top + v * (bottom - top - 1))))

    def pixels_per_unit(self, rect: Rect) -> tuple[float, float]:
        """Screen pixels for one unit of hand movement in the image (signed for the mirror)."""
        x0, y0, x1, y1 = self.box()
        sx = (rect[2] - rect[0]) / (x1 - x0)
        return (-sx if self.mirror else sx, (rect[3] - rect[1]) / (y1 - y0))

    def smooth(self, x: float, y: float, t: float) -> tuple[float, float]:
        if self.smoothing <= 0:
            return x, y
        return self._fx(x, t), self._fy(y, t)

    def update(self, x: float, y: float, t: float, rect: Rect) -> tuple[int, int]:
        sx, sy = self.smooth(x, y, t)
        return self.to_screen(sx, sy, rect)


# ------------------------------------------------------------------------------------------------
# Actions and the controller
# ------------------------------------------------------------------------------------------------
class GestureActions(Protocol):
    """What a gesture can do. There is deliberately nothing here that approves, confirms or answers
    anything: a gesture is never a yes."""

    def wake(self) -> None: ...                              # as if "Hey JARVIS" was heard
    def move_cursor(self, x: int, y: int) -> None: ...
    def mouse_down(self) -> None: ...                        # the fist: press the left button
    def mouse_up(self) -> None: ...                          # ...and let it go
    def scroll(self, notches: int) -> None: ...              # +n up, -n down (mouse wheel notches)
    def pause_media(self) -> None: ...
    def stop_speaking(self) -> None: ...
    def cursor_pos(self) -> tuple[int, int] | None: ...      # optional: the real cursor
    def screen_rect(self) -> Rect: ...                       # optional: the screen to map onto


ACTION_NAMES = ("wake", "move_cursor", "mouse_down", "mouse_up", "scroll", "pause_media",
                "stop_speaking", "cursor_pos", "screen_rect")

LOST_AFTER = 0.35        # s without a hand before everything lets go
CLICK_COOLDOWN = 0.3
CONFIRM_GRACE = 0.75     # s after a confirmation closes before clicks come back
CLICK_LOOKBACK = 0.15    # s before the hand started closing: closing it tugs the hand, so click there
HOLD_DEADZONE = 30       # px the hand must move, button held, before the press turns into a drag
# The click: close the pointing hand into a fist and open it again. A fist held longer than
# GRAB_CLICK_MAX without moving is let go of without a click (you changed your mind); moving it
# GRAB_DRAG_PX while closed starts a drag instead.
GRAB_CLICK_MAX = 1.2     # s
FIST_CONFIRM = (0.05, 2)  # s, frames: a fist counts sooner than other shapes (see PoseDebouncer)
GRAB_DRAG_PX = 40        # px on the screen, measured from where the fist closed
GRAB_SMOOTH = 0.5        # how much of each new frame the closed hand's position takes (jitter)
OPEN_POSES = ("point", "scroll", "palm")   # opening the fist into one of these clicks
SCROLL_ARM, SCROLL_STEP, SCROLL_MAX = 0.15, 0.02, 3   # s to settle; picture-heights per notch; per frame
SCROLL_QUANTUM = 0.25    # notches: scrolls go out in quarter notches, so the page glides
# A quicker stroke scrolls farther (like mouse acceleration): from ACCEL_FROM picture-heights a second
# the distance counts up to ACCEL_MAX times. Slow moves stay precise.
SCROLL_ACCEL_FROM, SCROLL_ACCEL_SPAN, SCROLL_ACCEL_MAX = 0.3, 0.5, 2.5
# Hold to keep scrolling: two fingers held still well above (or below) where the scroll started keep
# the page moving, faster the farther away; back near the start stops it (and never scrolls back).
HOLD_ZONE, HOLD_AFTER, HOLD_STILL = 0.12, 0.4, 0.12   # picture-heights; s held; picture-heights a second
HOLD_STOP = 0.6          # x HOLD_ZONE: this close to the start, holding ends
HOLD_GAIN, HOLD_MAX = 30.0, 10.0                    # notches a second per picture-height; at most
SCROLL_EDGE = 0.06       # near the top/bottom of the picture the hand is half out of view: no scroll
SCROLL_FAST = 1.2        # picture-heights a second: faster is the hand dropping away, not a scroll
MOTION_GAP = 0.3         # s a wave may lose the open hand (motion blur) before it starts over
WAVE_WINDOW, WAVE_REVERSALS, WAVE_AMP, WAVE_COOLDOWN = 1.8, 3, 0.035, 3.0
PALM_HOLD, PALM_STILL, PALM_COOLDOWN = 1.0, 0.03, 2.0
DEFAULT_RECT = (0, 0, 1920, 1080)
# Frame rates (battery): the hand finder searches the whole picture while no hand is in view, which is
# the costly part, so it only looks a few times a second then. A hand in view gets the full rate.
IDLE_FPS, ACTIVE_FPS, BATTERY_FPS, ACTIVE_FOR = 5.0, 30.0, 15.0, 2.0


def on_battery() -> bool:
    """True when the laptop is unplugged (cached for 30 s; can't tell = plugged in)."""
    now = time.monotonic()
    if now - _battery[1] > 30:
        try:
            import psutil
            b = psutil.sensors_battery()
            _battery[:] = [bool(b is not None and not b.power_plugged), now]
        except Exception:
            _battery[:] = [False, now]
    return _battery[0]


_battery = [False, -1e9]


def aim_point(lm) -> tuple[float, float]:
    """What steers the pointer: mostly the index knuckle, a little of the fingertip. The knuckle
    hardly moves when the finger bends, so the pointer stays on what you aimed
    at, and it jitters much less than a fingertip."""
    k, tip = lm[INDEX_MCP], lm[INDEX_TIP]
    return (0.7 * k[0] + 0.3 * tip[0], 0.7 * k[1] + 0.3 * tip[1])


class GestureController:
    """Hands in, actions out. Call feed(hands, t) for every processed frame (t in seconds).

    Five gestures, each a clear, still hand shape (plus the wave):
      point (index up)        moves the pointer; "what's this?" uses where you point
      click (a quick fist)    while pointing, close the hand into a fist and open it again =
                              click where you were pointing; close it, move, open = drag /
                              highlight. Lowering a closed hand out of view never clicks.
      two fingers up          scroll by moving the hand up or down
      open palm, held still   stops JARVIS talking and pauses music
      wave                    wakes JARVIS

    prefs: anything with .get(key) (jarvis.prefs.Prefs). state(): JARVIS's state; "confirm" while a
    safety confirmation is open. own_windows(): screen rects (left, top, right, bottom) of JARVIS's
    own windows, never clicked or dragged onto."""

    def __init__(self, prefs, actions, state: Callable[[], str] = lambda: "idle",
                 own_windows: Callable[[], Iterable[Rect]] = lambda: [], mirror: bool = True):
        self.prefs, self.actions = prefs, actions
        self._state, self._own_windows = state, own_windows
        self.cursor = CursorFilter(mirror=mirror)
        self._scroll_filter = OneEuro(3.0, 0.3)
        # a fist (the click) is the most distinct shape there is, so two frames 50 ms apart are enough:
        # a quick fist on a 15 fps camera (battery), or with a dropped frame, still clicks
        self._debounce = PoseDebouncer(quick={"fist": FIST_CONFIRM})
        self._lock = threading.Lock()
        self._was_on = False
        self._rect: Rect = DEFAULT_RECT
        self._last_cursor: tuple[int, int] | None = None
        self._pointer: tuple[int, int, float] | None = None
        self._outline: tuple[Hand, float, Rect] | None = None
        self._last_event: dict = {}
        self._confirm_ended = -1e9
        self._in_confirm = False
        self._now = -1e9
        self._hand_at = -1e9                 # last time any hand was seen (survives _clear)
        self._clear(full=True)

    # --- settings ------------------------------------------------------------------------------
    def _get(self, key, default=None):
        try:
            v = self.prefs.get(key)
        except Exception:
            v = None
        return default if v is None else v

    def enabled(self) -> bool:
        return bool(self._get("gestures", False))

    def _enabled_set(self) -> set:
        return set(self._get("gesture_on", GESTURES) or ()) & set(GESTURES)

    # --- state -------------------------------------------------------------------------------------
    def _clear(self, full: bool = False) -> None:
        self._debounce.reset()
        self._pose = "none"
        self._pose_since = 0.0
        self._last_seen = -1e9
        self._fits: deque = deque()          # (t, hand_fit) of recent frames with a hand
        self._handed: str | None = None
        self._traj: deque = deque()          # (t, x, y) of the palm while it is held up
        self._motion: deque = deque()        # (t, fingertips x) of an open hand, for the wave
        self._open_last = -1e9
        self._hist: deque = deque()          # (t, x, y) of recent pointer positions
        self._raw_prev = "none"
        self._shape_at = 0.0                 # when the raw pose last changed (before the debounce)
        self._left_point_at = 0.0            # when the raw pose last stopped being "point"
        self._grab: dict | None = None       # the fist being made: {"t", "aim", "pos", "ref"}
        self._scroll_last: tuple[float, float] | None = None
        self._pressed = False
        self._press_at: tuple[int, int] | None = None
        self._press_ref: tuple[int, int] | None = None
        self._press_moving = False
        self._scroll_ref: float | None = None
        self._scroll_reset()
        self._scroll_filter.reset()
        self._palm_fired = False
        self.cursor.reset()
        if full:
            self._last_click = self._last_wave = self._last_palm = -1e9
            self._last_log = ("", -1e9)

    def _release(self) -> None:
        """Lets go of a held button. Called on every way out, so the button never sticks."""
        if self._pressed:
            self._pressed = False
            self._call("mouse_up")

    def reset(self) -> None:
        self._release()
        self._clear()

    def _call(self, name: str, *args):
        fn = getattr(self.actions, name, None)
        if fn is None:
            return None
        try:
            return fn(*args)
        except Exception:
            log.exception("gesture action %s failed", name)
            return None

    def _fired(self, gesture: str, t: float, **extra) -> None:
        with self._lock:
            self._last_event = {"gesture": gesture, "t": t, **extra}
        last, when = self._last_log
        if gesture != last or t - when > 1.0:        # one line per scroll run, not per notch
            log.info("gesture: %s", gesture)         # the name only: never a picture or a position
        self._last_log = (gesture, t)

    def _state_now(self) -> str:
        try:
            return str(self._state() or "idle")
        except Exception:
            return "confirm"                 # can't tell: be as careful as during a confirmation

    def _screen(self) -> Rect:
        fn = getattr(self.actions, "screen_rect", None)
        if fn:
            try:
                r = fn()
                if r and r[2] > r[0] and r[3] > r[1]:
                    return tuple(r)
            except Exception:
                pass
        return DEFAULT_RECT

    def _clear_pos(self) -> tuple[int, int] | None:
        """Where the cursor is, but only when we know that and it isn't over a JARVIS window."""
        pos = None
        if hasattr(self.actions, "cursor_pos"):
            pos = self._call("cursor_pos")
        if pos is None:
            pos = self._last_cursor
        if pos is None or self._over_own(*pos):
            return None
        return (int(pos[0]), int(pos[1]))

    def _cursor_clear(self) -> bool:
        return self._clear_pos() is not None

    def _over_own(self, x, y) -> bool:
        """Is (x, y) on one of JARVIS's own windows? Can't tell = yes."""
        try:
            rects = list(self._own_windows() or [])
        except Exception:
            return True
        return any(r[0] <= x < r[2] and r[1] <= y < r[3] for r in rects)

    def _pick(self, hands) -> Hand | None:
        want = self._get("gesture_hand", "either")
        good = [h for h in hands or [] if isinstance(h, Hand) and len(h.landmarks) == 21 and h.score >= 0.5
                and (want == "either" or h.handedness.lower() == want)]
        if not good:
            return None
        same = [h for h in good if h.handedness == self._handed]
        return max(same or good, key=lambda h: h.score)

    # --- the main loop -----------------------------------------------------------------------------
    def feed(self, hands, t: float) -> None:
        self._now = t
        if not self.enabled():
            if self._was_on:
                self._was_on = False
                self.reset()
                with self._lock:
                    self._pointer = self._outline = None
            return
        self._was_on = True
        on = self._enabled_set()
        sens = self._get("gesture_sensitivity", 0.5)
        f = factor(sens)
        self.cursor.configure(self._get("cursor_smoothing", 0.6), self._get("cursor_speed", 1.0))

        confirm = self._state_now() == "confirm"
        if confirm:
            self._release()                      # never keep a button held while JARVIS asks
            self._in_confirm = True
        elif self._in_confirm:
            self._in_confirm = False
            self._confirm_ended = t
        blocked = confirm or (t - self._confirm_ended) < CONFIRM_GRACE

        hand = self._pick(hands)
        if hand is None:
            if t - self._last_seen > LOST_AFTER:
                self._release()
                self._clear()
            return
        self._last_seen, self._handed, self._hand_at = t, hand.handedness, t
        lm = hand.landmarks
        self._fits.append((t, hand_fit(lm)))
        while self._fits and t - self._fits[0][0] > FIT_WINDOW:
            self._fits.popleft()
        self._rect = self._screen()
        with self._lock:
            self._outline = (hand, t, self._rect)

        prev = self._pose
        raw = classify_pose(lm, sensitivity=sens)
        if raw != self._raw_prev:
            self._shape_at = t
            if self._raw_prev == "point":
                self._left_point_at = t      # the finger started to fold (or the hand to change)
        self._raw_prev = raw
        pose = self._debounce.update(raw, t)
        if pose != prev:
            self._pose, self._pose_since = pose, t
            self._leave(prev, pose, t)
            if pose == "scroll" and "point" in on:
                self._back_to_aim(self._shape_at)    # scroll what you were pointing at
            if pose == "fist" and prev == "point":
                self._grab = {"t": t, "aim": self._aim(self._left_point_at), "pos": None, "ref": None}

        # Pointing: the index steers the pointer (by its knuckle, see aim_point).
        if pose == "point" and raw == "point":
            ax, ay = aim_point(lm)
            sx, sy = self.cursor.update(ax, ay, t, self._rect)
            if "point" in on:
                with self._lock:
                    self._pointer = (sx, sy, t)
                self._move(sx, sy, t)

        # A fist made while pointing is the mouse button: nothing happens while it's closed unless it
        # moves (a drag); opening it again clicks (see _leave).
        if pose == "fist" and raw == "fist" and self._grab is not None:
            self._grab_step(lm, t, on, blocked)

        # two fingers up: scroll by moving the hand up or down
        if pose == "scroll" and raw == "scroll" and "scroll" in on and not blocked:
            self._scroll(lm, t, f)

        # a loosely open hand swinging side to side: the wave (motion blur may spoil a frame or two)
        if not confirm and not self._pressed and raw in ("palm", "none") and open_hand(lm):
            self._wave_step(lm, t, f, on)
        elif t - self._open_last > MOTION_GAP:
            self._motion.clear()

        # an open palm held still
        if pose == "palm" and not confirm:
            self._palm(lm, t, f, on, blocked)
        else:
            self._traj.clear()

    def _move(self, x: int, y: int, t: float) -> None:
        if (x, y) != self._last_cursor:
            self._call("move_cursor", x, y)
            self._last_cursor = (x, y)
        self._hist.append((t, x, y))
        while self._hist and t - self._hist[0][0] > 1.0:
            self._hist.popleft()

    def _aim(self, since: float) -> tuple[int, int] | None:
        """Where the pointer was a moment before `since` (when the hand shape started
        to change): changing them tugs the hand, so act where you were aiming."""
        best = None
        for ht, x, y in self._hist:
            if since - ht >= CLICK_LOOKBACK:
                best = (x, y)
        if best is None and self._hist:
            best = self._hist[0][1:]
        return best

    def _back_to_aim(self, since: float) -> None:
        aim = self._aim(since)
        if aim is not None and aim != self._last_cursor and not self._over_own(*aim):
            self._call("move_cursor", *aim)
            self._last_cursor = aim

    def _may_click(self, t: float) -> bool:
        on = self._enabled_set()
        blocked = self._state_now() == "confirm" or (t - self._confirm_ended) < CONFIRM_GRACE
        return "click" in on and not blocked and t - self._last_click >= CLICK_COOLDOWN

    def _go_to(self, aim) -> None:
        """Back to where the hand was pointing before it started to close."""
        if "point" in self._enabled_set() and aim is not None and aim != self._last_cursor \
                and not self._over_own(*aim):
            self._call("move_cursor", *aim)
            self._last_cursor = aim

    def _click(self, t: float, aim) -> None:
        """The fist opened: a click where you were pointing."""
        if not self._may_click(t):
            return
        self._go_to(aim)
        if self._clear_pos() is None:
            return                                   # not over JARVIS's windows, and not blind
        self._last_click = t
        self._call("mouse_down")
        self._call("mouse_up")
        self._fired("click", t)

    def _grab_step(self, lm, t: float, on: set, blocked: bool) -> None:
        """The closed hand: once it has moved GRAB_DRAG_PX it presses where you were pointing and
        drags. Measured by the knuckle without the pointer's smoothing, from the first closed frame,
        so closing the hand itself never counts as moving it."""
        grab = self._grab
        k = lm[INDEX_MCP]
        x, y = self.cursor.to_screen(k[0], k[1], self._rect, clamp=False)
        if grab["pos"] is None:
            grab["pos"] = grab["ref"] = (x, y)
        else:
            px, py = grab["pos"]
            grab["pos"] = (px + GRAB_SMOOTH * (x - px), py + GRAB_SMOOTH * (y - py))
        sx, sy = int(round(grab["pos"][0])), int(round(grab["pos"][1]))
        if self._pressed:
            self._drag(sx, sy, t)
            return
        rx, ry = grab["ref"]
        if math.hypot(sx - rx, sy - ry) < GRAB_DRAG_PX:
            if t - grab["t"] > GRAB_CLICK_MAX:
                grab["cancel"] = True                # held still too long: changed your mind
            return
        if grab.get("cancel") or "click" not in on or "point" not in on or blocked or not self._may_click(t):
            grab["cancel"] = True                    # never a click after a move that couldn't drag
            return                                   # (dragging moves the pointer: needs Point on)
        self._go_to(grab["aim"])
        pos = self._clear_pos()
        if pos is None:
            grab["cancel"] = True
            return
        self._last_click = t
        self._call("mouse_down")
        self._pressed, self._press_at, self._press_moving = True, pos, False
        self._press_ref = (int(round(rx)), int(round(ry)))
        self._drag(sx, sy, t)

    def _drag(self, sx: int, sy: int, t: float) -> None:
        """Button held: once the hand has moved a little, the pointer follows it."""
        if self._press_ref is None:
            self._press_ref = (sx, sy)
            return
        rx, ry = self._press_ref
        if not self._press_moving:
            if math.hypot(sx - rx, sy - ry) < HOLD_DEADZONE:
                return
            self._press_moving = True
            self._fired("drag", t)
        left, top, right, bottom = self._rect
        x = int(max(left, min(right - 1, self._press_at[0] + sx - rx)))
        y = int(max(top, min(bottom - 1, self._press_at[1] + sy - ry)))
        if (x, y) == self._last_cursor or self._over_own(x, y):
            return                                   # never drag onto JARVIS's own windows
        self._call("move_cursor", x, y)
        self._last_cursor = (x, y)

    def _scroll_reset(self) -> None:
        self._scroll_anchor: float | None = None   # where this scroll started (filtered picture y)
        self._scroll_hold = False                  # hold-to-keep-scrolling is on
        self._scroll_still: float | None = None    # since when the hand has been still, away from the start
        self._scroll_acc = 0.0                     # notches owed by the hold, not sent yet
        self._scroll_v = 0.0                       # smoothed hand speed, picture-heights a second
        self._scroll_dir = 0                       # +1 / -1 once a hold scrolled up / down this run

    def _scroll(self, lm, t: float, f: float) -> None:
        raw_y = (lm[INDEX_TIP][1] + lm[MIDDLE_TIP][1]) / 2
        y = self._scroll_filter(raw_y, t)
        last, self._scroll_last = self._scroll_last, (t, raw_y)
        dt = t - last[0] if last is not None and t > last[0] else 0.0
        speed = abs(raw_y - last[1]) / dt if dt else 0.0
        fast = speed > SCROLL_FAST
        edge = not (SCROLL_EDGE < raw_y < 1 - SCROLL_EDGE)
        if self._scroll_ref is None or t - self._pose_since < SCROLL_ARM or fast or edge:
            self._scroll_ref = y                     # start over from here: dropping the hand away
            self._scroll_reset()                     # or leaving the picture never scrolls
            self._scroll_anchor = y
            return
        self._scroll_v = 0.7 * self._scroll_v + 0.3 * speed
        q, step = SCROLL_QUANTUM, SCROLL_STEP * f
        off = self._scroll_anchor - y                # + = the hand is above where it started

        # moving: image y grows downwards, so hand up = scroll up; quicker strokes go farther
        gain = 1.0 + min(SCROLL_ACCEL_MAX - 1.0, max(0.0, (self._scroll_v - SCROLL_ACCEL_FROM) / SCROLL_ACCEL_SPAN))
        moved = (self._scroll_ref - y) / step
        zone = HOLD_ZONE * f
        if self._scroll_dir and off * self._scroll_dir < -HOLD_STOP * zone:
            self._scroll_dir = 0                     # past the start the other way: a new direction
        if self._scroll_dir and moved * self._scroll_dir < 0:
            self._scroll_ref, moved = y, 0.0         # coming back after a hold: never scroll back
        n_move = max(-SCROLL_MAX, min(SCROLL_MAX, math.trunc(moved * gain / q) * q))
        if n_move:
            self._scroll_ref -= n_move / gain * step

        # holding still away from the start: keep scrolling
        if abs(off) <= HOLD_STOP * zone:
            self._scroll_hold, self._scroll_still, self._scroll_acc = False, None, 0.0
        elif abs(off) > zone and self._scroll_v < HOLD_STILL:
            if self._scroll_still is None:
                self._scroll_still = t
            if t - self._scroll_still >= HOLD_AFTER:
                self._scroll_hold, self._scroll_dir = True, (1 if off > 0 else -1)
        elif not self._scroll_hold:
            self._scroll_still = None
        n_hold = 0.0
        if self._scroll_hold:
            rate = min(HOLD_MAX, HOLD_GAIN * (abs(off) - HOLD_STOP * zone))
            self._scroll_acc += math.copysign(rate, off) * dt
            n_hold = math.trunc(self._scroll_acc / q) * q
            self._scroll_acc -= n_hold

        n = max(-SCROLL_MAX, min(SCROLL_MAX, n_move + n_hold))
        if n:
            self._call("scroll", n)
            self._fired("scroll", t, notches=n, held=self._scroll_hold)

    def _wave_step(self, lm, t: float, f: float, on: set) -> None:
        self._open_last = t
        tips = sum(lm[i][0] for i in TIPS) / len(TIPS)
        self._motion.append((t, 1.0 - tips if self.cursor.mirror else tips))
        while self._motion and t - self._motion[0][0] > WAVE_WINDOW:
            self._motion.popleft()
        # the fingertips swing furthest, so they're what's counted
        if "wave" in on and t - self._last_wave >= WAVE_COOLDOWN:
            if count_reversals([p[1] for p in self._motion], WAVE_AMP * f) >= WAVE_REVERSALS:
                self._call("wake")
                self._last_wave = t
                self._fired("wave", t)
                self._motion.clear()
                self._traj.clear()
                self._palm_fired = True              # the same open hand doesn't also pause

    def _leave(self, prev: str, pose: str, t: float = 0.0) -> None:
        if prev == "fist":
            grab, self._grab = self._grab, None
            if self._pressed:
                self._release()                      # a drag: opening the hand drops it
            elif (grab is not None and pose in OPEN_POSES and t - grab["t"] <= GRAB_CLICK_MAX
                  and not grab.get("cancel")):
                self._click(t, grab["aim"])
        if prev == "point":
            self._release()
        if prev == "scroll":
            self._scroll_ref = self._scroll_last = None
            self._scroll_reset()
            self._scroll_filter.reset()
        if pose == "palm" and t - self._last_wave > 1.0:
            self._palm_fired = False
        if prev == "palm":
            self._traj.clear()

    def _palm(self, lm, t: float, f: float, on: set, blocked: bool) -> None:
        """Open palm held still = stop JARVIS talking and pause music."""
        cx, cy = palm_center(lm)
        self._traj.append((t, cx, cy))
        while self._traj and t - self._traj[0][0] > PALM_HOLD + 0.1:
            self._traj.popleft()
        if self._palm_fired or "palm" not in on or blocked:
            return
        if t - self._pose_since < PALM_HOLD or t - self._last_palm < PALM_COOLDOWN:
            return
        pts = [p for p in self._traj if t - p[0] <= PALM_HOLD]
        mx = sum(p[1] for p in pts) / len(pts)
        my = sum(p[2] for p in pts) / len(pts)
        if max(math.hypot(p[1] - mx, p[2] - my) for p in pts) < PALM_STILL / f:
            self._call("stop_speaking")
            self._call("pause_media")
            self._last_palm = t
            self._palm_fired = True
            self._fired("palm", t)

    # --- for the rest of the app ------------------------------------------------------------------
    def wanted_fps(self, now: float | None = None, battery: Callable[[], bool] = on_battery) -> float | None:
        """For the camera: how often to look. None while gestures are off (the camera's own pace)."""
        if not self.enabled():
            return None
        ref = now if now is not None else self._now
        if ref - self._hand_at > ACTIVE_FOR and not self._pressed:
            return IDLE_FPS
        return BATTERY_FPS if battery() else ACTIVE_FPS

    def pointer(self, max_age: float = 2.0, now: float | None = None) -> tuple[int, int] | None:
        """Where the user last pointed on the screen ("what's this?"), for look_at_screen /
        point_on_screen. None when not pointing recently or pointing is off."""
        if not self.enabled() or "point" not in self._enabled_set():
            return None
        with self._lock:
            p = self._pointer
        if p is None:
            return None
        ref = now if now is not None else self._now
        if ref - p[2] > max_age:
            return None
        return (p[0], p[1])

    def hand_outline(self, max_age: float = 0.5, now: float | None = None) -> list[tuple[int, int]] | None:
        """The latest hand's 21 points in screen pixels (not clamped to the screen), for a faint
        overlay outline; draw HAND_CONNECTIONS between them. None when gestures are off or no hand."""
        if not self.enabled():
            return None
        with self._lock:
            o = self._outline
        if o is None:
            return None
        hand, t, rect = o
        if (now if now is not None else self._now) - t > max_age:
            return None
        return [self.cursor.to_screen(p[0], p[1], rect, clamp=False) for p in hand.landmarks]

    def fit(self) -> str:
        """How the hand sits in the picture lately (see hand_fit): "" when fine or when no hand is in
        view. Says so only when most recent frames agree, so one odd frame never shows a hint."""
        fits = [k for tt, k in list(self._fits) if self._now - tt <= FIT_WINDOW]
        if not fits:
            return ""
        kind = max(set(fits), key=fits.count)
        return kind if kind and fits.count(kind) >= FIT_SHARE * len(fits) else ""

    def pose(self) -> str:
        return self._pose

    def last(self) -> dict:
        """The last gesture that did something: {"gesture", "t", ...}; for a Settings 'try it' view."""
        with self._lock:
            return dict(self._last_event)


class GestureEngine:
    """The camera subscriber: on_frame(frame_rgb, t) with an HxWx3 uint8 RGB frame and t in seconds.
    Skips frames while the last one is still being processed, and while gestures are off it does not
    even run the tracker. The frame is never kept, saved, logged or sent."""

    def __init__(self, controller: GestureController, tracker: HandTracker):
        self.controller, self.tracker = controller, tracker
        self._busy = threading.Lock()
        self._warned = False

    def on_frame(self, frame_rgb, t: float) -> None:
        if not self.controller.enabled():
            self.controller.feed([], t)          # lets it let go once when switched off; else no-op
            return
        if not self._busy.acquire(blocking=False):
            return
        try:
            try:
                hands = self.tracker.process(frame_rgb, int(t * 1000))
            except ModelNotReady:
                return
            except Exception as exc:
                if not self._warned:
                    self._warned = True
                    log.warning("hand tracking failed: %s", type(exc).__name__)
                return
            self.controller.feed(hands, t)
        finally:
            del frame_rgb
            self._busy.release()

    __call__ = on_frame
