"""Presence: is someone at the laptop? A face check on the shared camera (Stage 3).

- Face DETECTION only (is there a face in view), with MediaPipe on this laptop. It never recognises who
  it is: no identity, no unlocking. The user switched voice ID off on purpose and this is not a substitute.
- Welcome back: when you come back after being away, JARVIS greets you (with a cooldown), but not while
  Windows is locked, so nobody at the lock screen hears what's on your calendar.
- Auto-lock: after you've been gone `lock_delay` seconds, Windows is locked (LockWorkStation). It only
  ever locks. It never unlocks, signs in or touches a password. If the camera stops sending pictures it
  does not lock: no pictures means it can't tell, so it does nothing.
- Looking away: the HUD reads away_for() to close itself (Settings > HUD > close when you look away).
"""
from __future__ import annotations

import logging
import sys
import threading
import time
from pathlib import Path

from .camera import ModelFile, ModelNotReady

log = logging.getLogger(__name__)

FACE_NAME = "blaze_face_short_range.tflite"
FACE_URL = ("https://storage.googleapis.com/mediapipe-models/face_detector/blaze_face_short_range/"
            "float16/1/blaze_face_short_range.tflite")
FACE_SHA256 = "b4578f35940bf5a1a655214a1cce5cab13eba73c1297cd78e1a04c2380b0152f"
FACE_SIZE = 229_746

CHECK_EVERY = 0.25        # seconds between face checks (the camera runs faster for gestures)
ARRIVE_CHECKS = 2         # face seen this many checks in a row = here
LOOK_AWAY = 2.5           # seconds with no face = looked away
GREET_AFTER = 60          # seconds away before a return gets a "welcome back"
FRAMES_FRESH = 2.0        # seconds: older than this and the camera counts as stopped (never lock)


class FaceModel(ModelFile):
    """The face detector model, fetched once and checked against its pinned hash."""

    def __init__(self, folder: Path | str | None = None, fetch=None):
        super().__init__(FACE_NAME, FACE_URL, FACE_SHA256, FACE_SIZE, folder, fetch)


class FaceDetector:
    """seen(frame_rgb, t) -> True when at least one face is in view. Nothing about the face is kept."""

    def __init__(self, detector=None, model: FaceModel | None = None, min_confidence: float = 0.5,
                 make_image=None):
        self._det = detector
        self.model = model or FaceModel()
        self.min_confidence = min_confidence
        self._make_image = make_image
        self._last_ms = -1

    def _detector(self):
        if self._det is None:
            if not self.model.ready():
                self.model.start_download()
                raise ModelNotReady("the face model is still downloading")
            from mediapipe.tasks.python import BaseOptions, vision
            opts = vision.FaceDetectorOptions(
                base_options=BaseOptions(model_asset_path=str(self.model.path)),
                running_mode=vision.RunningMode.VIDEO, min_detection_confidence=self.min_confidence)
            self._det = vision.FaceDetector.create_from_options(opts)
        return self._det

    def seen(self, frame_rgb, t: float) -> bool:
        det = self._detector()
        ms = max(int(t * 1000), self._last_ms + 1)          # VIDEO mode needs rising timestamps
        self._last_ms = ms
        if self._make_image:
            image = self._make_image(frame_rgb)
        else:
            import mediapipe as mp
            image = mp.Image(image_format=mp.ImageFormat.SRGB, data=frame_rgb)
        result = det.detect_for_video(image, ms)
        return bool(getattr(result, "detections", None))

    def close(self) -> None:
        if self._det is not None and hasattr(self._det, "close"):
            try:
                self._det.close()
            except Exception:
                pass
        self._det = None


def lock_workstation() -> bool:
    """Locks Windows, like Win+L. The only thing auto-lock ever does."""
    if sys.platform != "win32":
        return False
    import ctypes
    return bool(ctypes.windll.user32.LockWorkStation())


def windows_locked() -> bool:
    """True while the lock screen is up (the input desktop can't be opened then)."""
    if sys.platform != "win32":
        return False
    import ctypes
    user32 = ctypes.windll.user32
    h = user32.OpenInputDesktop(0, False, 0x0100)            # DESKTOP_SWITCHDESKTOP
    if not h:
        return True
    user32.CloseDesktop(h)
    return False


class Presence:
    """Feeds on camera frames; decides here / away; greets and locks per Settings."""

    def __init__(self, prefs, detector: FaceDetector | None = None, clock=time.monotonic,
                 greet=None, lock=None, locked=None, check_every: float = CHECK_EVERY):
        self.prefs = prefs
        self.detector = detector or FaceDetector()
        self.clock = clock
        self.greet = greet                  # greet() -> None: says "Welcome back…" (the app decides the words)
        # looked up when used (not bound here), so tests can swap the real ones out
        self.lock = lock or (lambda: lock_workstation())
        self.locked = locked or (lambda: windows_locked())
        self.check_every = check_every
        self._busy = threading.Lock()
        self.reset()

    def reset(self, now: float | None = None) -> None:
        """Fresh start (the camera just came on): counts as 'here' now, so nothing locks straight away."""
        now = self.clock() if now is None else now
        self.present = True
        self.last_seen = now
        self.away_since: float | None = None
        self.streak = 0
        self.last_check = -1e9
        self.last_frame = 0.0
        self.locked_by_us = False
        self.greet_pending = False
        self.last_greet = getattr(self, "last_greet", -1e9)
        self.error = ""

    # ---------------------------------------------------------------------------------- frames
    def on_frame(self, frame_rgb, t: float) -> None:
        """The camera subscriber. Skips frames between checks and while a check is running."""
        if not self.prefs.get("camera"):
            return
        if t - self.last_check < self.check_every or not self._busy.acquire(blocking=False):
            return
        try:
            self.last_check = t
            try:
                seen = self.detector.seen(frame_rgb, t)
                self.error = ""
            except ModelNotReady:
                self.error = "Getting the face model ready…"
                self.last_frame = t
                self.last_seen = t                        # can't tell yet: count as here
                return
            self.update(seen, t)
        finally:
            self._busy.release()

    def update(self, seen: bool, now: float) -> None:
        self.last_frame = now
        if seen:
            self.streak += 1
            self.last_seen = now
            if not self.present and self.streak >= ARRIVE_CHECKS:
                gone = now - (self.away_since or now)
                self.present, self.away_since, self.locked_by_us = True, None, False
                if gone >= GREET_AFTER:
                    self.greet_pending = True
            self._maybe_greet(now)
            return
        self.streak = 0
        if self.present and now - self.last_seen >= LOOK_AWAY:
            self.present, self.away_since = False, self.last_seen
        if (not self.present and self.prefs.get("auto_lock") and not self.locked_by_us
                and now - self.last_seen >= float(self.prefs.get("lock_delay") or 60)):
            self.locked_by_us = True                     # once per absence, never again until you're back
            log.info("auto-lock: nobody at the laptop")
            try:
                self.lock()
            except Exception as exc:
                log.warning("auto-lock failed: %s", type(exc).__name__)

    def _maybe_greet(self, now: float) -> None:
        if not self.greet_pending:
            return
        if not self.prefs.get("presence_greet"):
            self.greet_pending = False
            return
        try:
            if self.locked():                            # wait until you've signed back in
                return
        except Exception:
            return
        self.greet_pending = False
        if now - self.last_greet < float(self.prefs.get("greet_cooldown") or 30) * 60:
            return
        self.last_greet = now
        if self.greet:
            try:
                self.greet()
            except Exception as exc:
                log.warning("welcome back failed: %s", type(exc).__name__)

    # ---------------------------------------------------------------------------------- reading
    def fresh(self, now: float | None = None) -> bool:
        now = self.clock() if now is None else now
        return bool(self.last_frame) and now - self.last_frame < FRAMES_FRESH

    def away_for(self, now: float | None = None) -> float:
        """Seconds since a face was last seen; 0 when the camera is off, stopped, or you're here."""
        now = self.clock() if now is None else now
        if not self.prefs.get("camera") or not self.fresh(now):
            return 0.0
        return max(0.0, now - self.last_seen)

    def status(self, now: float | None = None) -> dict:
        now = self.clock() if now is None else now
        return {"present": bool(self.present) if self.fresh(now) else None,
                "away_s": round(self.away_for(now)), "error": self.error,
                "model": self.detector.model.status() if getattr(self.detector, "model", None) else {}}
