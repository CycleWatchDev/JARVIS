"""The one webcam, shared by presence (Stage 3) and gestures (Stage 4).

- It is open only while Settings has the camera or gestures switched on. Everything is off by default.
- Frames go straight from the webcam to the subscribers (face check, hand tracking) in memory, on this
  laptop. Nothing here, or in a subscriber, ever saves, logs or sends a frame.
- `on_light(fn)` callbacks hear True the moment the webcam is being opened and False once it is released,
  so the camera light on the orb and in the app is never off while the camera is on.
"""
from __future__ import annotations

import hashlib
import logging
import os
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)

FPS = 15                 # frames handed to subscribers each second (presence uses fewer)
GESTURE_FPS = 30         # the most the webcam is asked for (a hand in view, plugged in)
WIDTH, HEIGHT = 640, 480
FAILS_BEFORE_GIVING_UP = 30


class ModelNotReady(RuntimeError):
    """A camera model (face or hand) isn't on the laptop yet; its download has been started."""


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _fetch(url: str, dest: Path, progress: Callable[[int], None]) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "jarvis-camera"})
    with urllib.request.urlopen(req, timeout=30) as r, open(dest, "wb") as out:
        while True:
            block = r.read(1 << 16)
            if not block:
                break
            out.write(block)
            progress(len(block))


class ModelFile:
    """A model file fetched once into ~/.jarvis/models (JARVIS_DATA_DIR/models) and checked against a pinned
    SHA-256 and size before it's ever loaded. A damaged or swapped file is thrown away."""

    def __init__(self, name: str, url: str, sha256: str, size: int, folder: Path | str | None = None, fetch=None):
        if folder is None:
            folder = Path(os.environ.get("JARVIS_DATA_DIR") or Path.home() / ".jarvis").expanduser() / "models"
        self.folder = Path(folder)
        self.path = self.folder / name
        self.url, self.sha256, self.size = url, sha256, size
        self._fetch = fetch or _fetch
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._verified = False
        self.done, self.error = 0, ""

    def ready(self) -> bool:
        if not self._verified:
            try:
                self._verified = (self.path.exists() and self.path.stat().st_size == self.size
                                  and _sha256(self.path) == self.sha256)
            except OSError:
                self._verified = False
        return self._verified

    def downloading(self) -> bool:
        t = self._thread
        return bool(t and t.is_alive())

    def status(self) -> dict:
        if self.ready():
            return {"ready": True, "downloading": False}
        if self.downloading():
            return {"ready": False, "downloading": True, "progress": round(self.done / max(self.size, 1), 3)}
        return {"ready": False, "downloading": False, "error": self.error, "size_mb": round(self.size / 1e6, 1)}

    def download(self) -> bool:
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
                raise RuntimeError("the model didn't match its checksum")
            part.replace(self.path)
            self._verified = True
            return True
        except Exception as exc:
            self.error = str(exc)[:160] if isinstance(exc, RuntimeError) else "the download failed (check the internet)"
            log.warning("camera model download failed: %s", type(exc).__name__)
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
            return False

    def start_download(self) -> None:
        with self._lock:
            if self.ready() or self.downloading():
                return
            self._thread = threading.Thread(target=self.download, name="jarvis-camera-model", daemon=True)
            self._thread.start()


# Mac Stage 5 turned the camera on for Macs (AVFoundation; macOS asks for Camera permission once).
# NOT_ON_MAC stays for any other system where the webcam never opens.
NOT_ON_MAC = "Not on this computer: the camera, presence and hand gestures work on Windows and Macs."


def supported() -> bool:
    return sys.platform in ("win32", "darwin")


def wanted(prefs) -> bool:
    return supported() and bool(prefs.get("camera") or prefs.get("gestures"))


def _backend(cv2) -> int:
    if sys.platform == "darwin":
        return cv2.CAP_AVFOUNDATION                          # the Mac's own camera framework
    if sys.platform == "win32":
        return cv2.CAP_DSHOW                                 # DirectShow opens fast on Windows
    return cv2.CAP_ANY


def _open_cv(index: int):
    import cv2
    cap = cv2.VideoCapture(int(index), _backend(cv2))
    if not cap.isOpened():
        cap.release()
        return None
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, WIDTH)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, HEIGHT)
    cap.set(cv2.CAP_PROP_FPS, GESTURE_FPS)          # webcams that can, run at 30; FPS paces the rest
    return cap


def _to_rgb(frame):
    import cv2
    return cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)


class Camera:
    """Opens the webcam when wanted, hands RGB frames to subscribers, and closes it when not."""

    def __init__(self, prefs, opener: Callable | None = None, to_rgb: Callable | None = None,
                 clock=time.monotonic, sleep=time.sleep, fps: float = FPS):
        self.prefs = prefs
        self._open = opener or _open_cv
        self._rgb = to_rgb or _to_rgb
        self.clock, self.sleep, self.fps = clock, sleep, fps
        self._subs: list[Callable] = []
        self._lights: list[Callable] = []
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self.on = False                 # the light: True while the webcam is (being) opened
        self.error = ""
        self.frames = 0                 # a count only, for the Settings page; never the frames themselves
        self.last_frame = 0.0
        self.rate: Callable[[], float | None] | None = None   # the app's say in the frame rate
        self._shut = False              # JARVIS is closing: the webcam never opens again
        prefs.watch(self._pref_changed)

    def _fps_now(self) -> float:
        """Frames a second right now: the gesture tracker's wish when it has one (fast with a hand
        in view, slow without, to save battery), else FPS."""
        if self.rate is not None:
            try:
                want = self.rate()
                if want:
                    return max(1.0, min(float(want), GESTURE_FPS))
            except Exception:
                pass
        return self.fps

    # ---------------------------------------------------------------------------------- subscribers
    def subscribe(self, fn: Callable) -> None:
        """fn(frame_rgb: HxWx3 uint8 RGB array, t: seconds). Called on the camera thread; keep it quick
        and never keep the frame."""
        with self._lock:
            if fn not in self._subs:
                self._subs.append(fn)

    def unsubscribe(self, fn: Callable) -> None:
        with self._lock:
            if fn in self._subs:
                self._subs.remove(fn)

    def on_light(self, fn: Callable[[bool], None]) -> None:
        self._lights.append(fn)

    def _light(self, on: bool) -> None:
        if self.on == on:
            return
        self.on = on
        for fn in list(self._lights):
            try:
                fn(on)
            except Exception as exc:
                log.debug("camera light listener failed: %s", type(exc).__name__)

    # ---------------------------------------------------------------------------------- on / off
    def _pref_changed(self, key, value) -> None:
        if key in ("camera", "gestures", "camera_index"):
            if key == "camera_index" and self.running():
                self.stop()
            self.sync()

    def running(self) -> bool:
        t = self._thread
        return bool(t and t.is_alive())

    def sync(self) -> None:
        """Starts or stops the webcam to match Settings."""
        if not supported():
            self.error = NOT_ON_MAC
        if wanted(self.prefs):
            self.start()
        else:
            self.stop()

    def start(self) -> None:
        if not supported():
            self.error = NOT_ON_MAC
            return
        with self._lock:
            if self.running() or self._shut:
                return
            self._stop.clear()
            self.error = ""
            self._light(True)                        # the light comes on before the webcam does
            self._thread = threading.Thread(target=self._run, name="jarvis-camera", daemon=True)
            self._thread.start()

    def shutdown(self, wait: float = 1.0) -> None:
        """For good: JARVIS is closing. Stops the webcam and refuses to open it again, so nothing
        still running during the shutdown (a settings change, a late startup step) can turn it on."""
        self._shut = True
        self.stop(wait)

    def stop(self, wait: float = 3.0) -> None:
        self._stop.set()
        t = self._thread
        if t and t.is_alive() and t is not threading.current_thread():
            t.join(wait)
        if not self.running():
            self._light(False)

    # ---------------------------------------------------------------------------------- the loop
    def _run(self) -> None:
        cap = None
        try:
            index = int(self.prefs.get("camera_index") or 0)
            cap = self._open(index)
            if cap is None:
                self.error = f"Couldn't open camera {index}. Is another app using it?"
                log.warning("camera %d didn't open", index)
                return
            log.info("camera on")
            fails = 0
            next_at = self.clock()
            while not self._stop.is_set():
                ok, frame = cap.read()
                if not ok or frame is None:
                    fails += 1
                    if fails >= FAILS_BEFORE_GIVING_UP:
                        self.error = "The camera stopped sending pictures."
                        log.warning("camera stopped sending frames")
                        return
                    self.sleep(0.05)
                    continue
                fails = 0
                now = self.clock()
                if now < next_at:                    # keep to FPS; the webcam may run faster
                    del frame
                    continue
                next_at = now + 1.0 / self._fps_now()
                rgb = self._rgb(frame)
                del frame
                self.frames += 1
                self.last_frame = now
                with self._lock:
                    subs = list(self._subs)
                for fn in subs:
                    try:
                        fn(rgb, now)
                    except Exception as exc:          # a subscriber's fault never stops the camera
                        log.warning("camera subscriber failed: %s", type(exc).__name__)
                del rgb                               # nothing keeps a frame
        except Exception as exc:
            self.error = "The camera hit a problem."
            log.warning("camera failed: %s", type(exc).__name__)
        finally:
            if cap is not None:
                try:
                    cap.release()
                except Exception:
                    pass
                log.info("camera off")
            self._light(False)

    def status(self) -> dict:
        return {"on": self.on, "wanted": wanted(self.prefs), "error": self.error if supported() else NOT_ON_MAC,
                "index": int(self.prefs.get("camera_index") or 0),
                "live": bool(self.on and self.last_frame and self.clock() - self.last_frame < 2.0)}
