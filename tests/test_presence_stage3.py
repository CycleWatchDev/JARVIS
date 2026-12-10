"""Stage 3: the shared camera, presence, welcome back and auto-lock. Fakes only: no webcam, no lock."""
from __future__ import annotations

import gc
import re
import threading
import time
import types
from pathlib import Path

import numpy as np
import pytest

from jarvis import camera as camera_mod
from jarvis import presence as pres
from jarvis.prefs import Prefs

WEB = Path(__file__).resolve().parents[1] / "jarvis" / "app" / "web"


# --- the camera -----------------------------------------------------------------------------------

class FakeCap:
    def __init__(self, frames=None, fail_after=None):
        self.n, self.fail_after, self.released = 0, fail_after, False

    def read(self):
        self.n += 1
        if self.fail_after is not None and self.n > self.fail_after:
            return False, None
        time.sleep(0.002)
        return True, np.full((4, 6, 3), self.n % 255, np.uint8)

    def release(self):
        self.released = True


def wait_for(cond, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


def make_camera(tmp_path, cap=None, opened=None):
    prefs = Prefs(tmp_path)
    caps = []

    def opener(index):
        if opened is not None:
            opened.append(index)
        c = cap if cap is not None else FakeCap()
        caps.append(c)
        return c
    cam = camera_mod.Camera(prefs, opener=opener, to_rgb=lambda f: f[..., ::-1].copy(), fps=200)
    return prefs, cam, caps


def test_the_camera_is_off_by_default_and_never_opens(tmp_path):
    opened = []
    prefs, cam, _ = make_camera(tmp_path, opened=opened)
    cam.sync()
    time.sleep(0.05)
    assert not prefs.get("camera") and not prefs.get("gestures")
    assert opened == [] and cam.on is False and not cam.running()


def test_frames_reach_subscribers_and_the_light_covers_the_whole_time(tmp_path):
    prefs, cam, caps = make_camera(tmp_path)
    lights, got = [], []
    cam.on_light(lambda on: lights.append((on, cam.running() or on)))
    cam.subscribe(lambda f, t: got.append((f.shape, f.dtype, t)))
    prefs.set("camera", True)                           # the Settings switch starts it
    assert wait_for(lambda: len(got) >= 3)
    assert lights[0][0] is True and cam.on
    assert got[0][0] == (4, 6, 3) and got[0][1] == np.uint8 and got[1][2] >= got[0][2]
    prefs.set("camera", False)
    assert wait_for(lambda: not cam.running()) and caps[0].released
    assert cam.on is False and [on for on, _ in lights] == [True, False]


def test_gestures_alone_also_open_the_camera(tmp_path):
    prefs, cam, _ = make_camera(tmp_path)
    prefs.set("gestures", True)
    assert wait_for(cam.running) and cam.on
    cam.stop()
    assert not cam.on


def test_no_frame_is_kept_anywhere(tmp_path):
    prefs, cam, _ = make_camera(tmp_path)
    seen = []
    cam.subscribe(lambda f, t: seen.append(id(f)))
    prefs.set("camera", True)
    assert wait_for(lambda: len(seen) >= 5)
    cam.stop()
    gc.collect()
    held = [v for v in vars(cam).values() if isinstance(v, np.ndarray)]
    assert held == [] and cam.frames >= 5                  # a count, never a picture


def test_a_camera_that_will_not_open_explains_and_the_light_goes_off(tmp_path):
    prefs = Prefs(tmp_path)
    cam = camera_mod.Camera(prefs, opener=lambda i: None)
    prefs.set("camera", True)
    assert wait_for(lambda: not cam.running())
    assert "Couldn't open camera 0" in cam.error and cam.on is False


def test_a_camera_that_stops_sending_shuts_down(tmp_path):
    prefs, cam, caps = make_camera(tmp_path, cap=FakeCap(fail_after=2))
    cam.sleep = lambda s: None
    prefs.set("camera", True)
    assert wait_for(lambda: not cam.running())
    assert "stopped" in cam.error and caps[0].released and cam.on is False


def test_a_failing_subscriber_does_not_stop_the_others(tmp_path):
    prefs, cam, _ = make_camera(tmp_path)
    got = []

    def bad(f, t):
        raise RuntimeError("boom")
    cam.subscribe(bad)
    cam.subscribe(lambda f, t: got.append(t))
    prefs.set("camera", True)
    assert wait_for(lambda: len(got) >= 3)
    cam.stop()


def test_changing_the_camera_number_reopens_it(tmp_path):
    opened = []
    prefs, cam, _ = make_camera(tmp_path, opened=opened)
    prefs.set("camera", True)
    assert wait_for(lambda: opened == [0])
    prefs.set("camera_index", 1)
    assert wait_for(lambda: opened == [0, 1])
    cam.stop()


# --- presence -------------------------------------------------------------------------------------

class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class Faces:
    """detector.seen() answers from a switch the test flips."""

    def __init__(self):
        self.here = True
        self.model = types.SimpleNamespace(status=lambda: {"ready": True})

    def seen(self, frame, t):
        return self.here


def make_presence(tmp_path, **prefs_set):
    prefs = Prefs(tmp_path)
    prefs.set("camera", True)
    for k, v in prefs_set.items():
        prefs.set(k, v)
    clock, faces = Clock(), Faces()
    locks, greets, locked = [], [], [False]
    p = pres.Presence(prefs, detector=faces, clock=clock, greet=lambda: greets.append(clock.t),
                      lock=lambda: locks.append(clock.t), locked=lambda: locked[0])
    p.reset()
    return types.SimpleNamespace(prefs=prefs, clock=clock, faces=faces, p=p, locks=locks, greets=greets, locked=locked)


def run(s, seconds, step=0.25):
    """Frames for `seconds`, one face check per step."""
    end = s.clock.t + seconds
    while s.clock.t < end:
        s.clock.t += step
        s.p.on_frame(np.zeros((2, 2, 3), np.uint8), s.clock.t)


def test_walking_away_locks_once_after_the_delay(tmp_path):
    s = make_presence(tmp_path, auto_lock=True, lock_delay=60)
    run(s, 5)
    s.faces.here = False
    run(s, 59)
    assert s.locks == []
    run(s, 2)
    assert len(s.locks) == 1
    run(s, 300)
    assert len(s.locks) == 1                                # once per absence


def test_auto_lock_is_off_by_default(tmp_path):
    s = make_presence(tmp_path)
    s.faces.here = False
    run(s, 1000)
    assert s.locks == [] and s.p.present is False


def test_no_pictures_means_no_lock(tmp_path):
    s = make_presence(tmp_path, auto_lock=True, lock_delay=10)
    run(s, 1)
    s.faces.here = False
    s.clock.t += 600                                        # the camera stopped: no frames at all
    assert s.locks == [] and s.p.away_for() == 0.0


def test_turning_the_camera_on_never_locks_straight_away(tmp_path):
    s = make_presence(tmp_path, auto_lock=True, lock_delay=10)
    s.clock.t += 10_000                                     # long after the last time anyone was seen
    s.p.reset()                                             # camera light came on
    s.faces.here = False
    run(s, 9)
    assert s.locks == []
    run(s, 2)
    assert len(s.locks) == 1


def test_coming_back_after_locking_resets_it(tmp_path):
    s = make_presence(tmp_path, auto_lock=True, lock_delay=10)
    s.faces.here = False
    run(s, 15)
    s.faces.here = True
    run(s, 2)
    s.faces.here = False
    run(s, 15)
    assert len(s.locks) == 2


def test_a_glance_away_is_not_leaving(tmp_path):
    s = make_presence(tmp_path, presence_greet=True, auto_lock=True, lock_delay=10)
    s.faces.here = False
    run(s, 2)
    assert s.p.present is True                              # under LOOK_AWAY
    s.faces.here = True
    run(s, 1)
    assert s.greets == [] and s.locks == []


def test_welcome_back_after_a_minute_away_with_a_cooldown(tmp_path):
    s = make_presence(tmp_path, presence_greet=True, greet_cooldown=30)
    s.faces.here = False
    run(s, 90)
    s.faces.here = True
    run(s, 2)
    assert len(s.greets) == 1
    s.faces.here = False
    run(s, 90)
    s.faces.here = True
    run(s, 2)
    assert len(s.greets) == 1                               # within 30 minutes: quiet
    s.faces.here = False
    run(s, 30 * 60)
    s.faces.here = True
    run(s, 2)
    assert len(s.greets) == 2


def test_no_welcome_back_after_a_short_absence_or_when_switched_off(tmp_path):
    s = make_presence(tmp_path, presence_greet=True)
    s.faces.here = False
    run(s, 20)
    s.faces.here = True
    run(s, 2)
    assert s.greets == []
    s2 = make_presence(tmp_path / "b")
    s2.faces.here = False
    run(s2, 200)
    s2.faces.here = True
    run(s2, 2)
    assert s2.greets == []


def test_no_welcome_back_at_the_lock_screen(tmp_path):
    s = make_presence(tmp_path, presence_greet=True, auto_lock=True, lock_delay=30)
    s.faces.here = False
    run(s, 100)
    s.locked[0] = True                                      # we locked it; someone walks up
    s.faces.here = True
    run(s, 10)
    assert s.greets == []
    s.locked[0] = False                                     # signed back in
    run(s, 1)
    assert len(s.greets) == 1


def test_nothing_happens_while_the_face_model_downloads(tmp_path):
    s = make_presence(tmp_path, auto_lock=True, lock_delay=10)

    def not_ready(frame, t):
        raise pres.ModelNotReady("downloading")
    s.faces.seen = not_ready
    run(s, 100)
    assert s.locks == [] and "ready" in s.p.status()["error"]


def test_gestures_alone_never_run_the_face_check(tmp_path):
    s = make_presence(tmp_path, auto_lock=True, lock_delay=10)
    s.prefs.set("camera", False)
    s.prefs.set("gestures", True)
    calls = []
    s.faces.seen = lambda f, t: calls.append(t) or False
    run(s, 100)
    assert calls == [] and s.locks == [] and s.p.away_for() == 0.0


def test_auto_lock_only_ever_locks():
    # presence locks through jarvis.platform (Windows: LockWorkStation; Mac: pmset), so all three are checked
    from jarvis.platform import mac, windows
    codes = {}
    for mod in (pres, windows, mac):
        src = (Path(mod.__file__)).read_text(encoding="utf-8")
        codes[mod.__name__] = re.sub(r'""".*?"""', "", src, flags=re.S)
    assert "platform.lock_screen()" in codes[pres.__name__]
    assert "LockWorkStation" in codes[windows.__name__]
    assert '["pmset", "displaysleepnow"]' in codes[mac.__name__]
    for name, code in codes.items():
        for word in ("LogonUser", "SwitchDesktop", "CredUI", "password", "SendInput", "keybd_event", "unlock("):
            assert word not in code, (name, word)


def test_the_face_model_is_pinned(tmp_path):
    m = pres.FaceModel(tmp_path)
    assert m.path.name == "blaze_face_short_range.tflite" and m.size == 229_746 and len(m.sha256) == 64
    good = b"x" * 10

    def fetch(url, dest, progress):
        Path(dest).write_bytes(good)
    m2 = pres.FaceModel(tmp_path, fetch=fetch)
    assert m2.download() is False and not m2.path.exists()  # wrong bytes are thrown away


def test_the_detector_says_whether_a_face_is_in_view():
    class Det:
        def __init__(self):
            self.ts = []

        def detect_for_video(self, image, ms):
            self.ts.append(ms)
            return types.SimpleNamespace(detections=[object()] if len(self.ts) % 2 else [])
    d = Det()
    fd = pres.FaceDetector(detector=d, make_image=lambda f: f)
    assert fd.seen(np.zeros((2, 2, 3), np.uint8), 1.0) is True
    assert fd.seen(np.zeros((2, 2, 3), np.uint8), 1.0) is False
    assert d.ts[1] > d.ts[0]                                # timestamps always rise


# --- the app ---------------------------------------------------------------------------------------

from tests.test_app import ui  # noqa: E402,F401  (the fake-window AppUI fixture)


def test_the_hud_closes_when_you_look_away(ui):
    ui.prefs.set("hud_timeout", 0)
    ui.hud_open("button")
    ui.hud_opened_at -= 10
    ui.prefs.set("camera", False)
    ui.hud_tick()
    assert ui.hud_open_now                                  # camera off: never closes for this
    ui.prefs.set("camera", True)
    now = time.monotonic()
    ui.presence.last_frame, ui.presence.last_seen = now, now - 5
    ui.prefs.set("hud_look_away", False)
    ui.hud_tick()
    assert ui.hud_open_now
    ui.prefs.set("hud_look_away", True)
    ui.hud_tick()
    assert not ui.hud_open_now
    ui.camera.stop()


def test_the_camera_light_is_sent_to_the_app_and_the_orb(ui):
    sent = []
    for name in ("main", "orb"):
        ui._ready[name].set()
        getattr(ui, name).evaluate_js = (lambda n: lambda js: sent.append((n, js)))(name)
    ui._camera_light(True)
    ui.camera.on = True
    ui._light_js()
    assert {n for n, _ in sent} == {"main", "orb"} and '"camera"' in sent[-1][1] and '"on": true' in sent[-1][1]


def test_welcome_back_says_what_is_on_today_only_when_idle(ui, monkeypatch):
    said = []
    ui.speaker = types.SimpleNamespace(say=said.append)
    ui.planner = types.SimpleNamespace(named_range=lambda n: [{"title": "Quiz"}, {"title": "Essay"}])
    monkeypatch.setattr("jarvis.quiet.quiet_now", lambda cfg=None, now=None: "")
    ui._welcome_back()
    assert said == ["Welcome back, sir. You have 2 things today."]
    ui.state = "speaking"
    ui._welcome_back()
    ui.state = "idle"
    monkeypatch.setattr("jarvis.quiet.quiet_now", lambda cfg=None, now=None: "school hours")
    ui._welcome_back()
    assert len(said) == 1


def test_the_camera_light_turns_everything_off_and_status_has_no_pictures(ui):
    ui.prefs.set("gestures", True)
    ui.prefs.set("camera", True)
    st = ui.api.presence_status()
    assert set(st) == {"camera", "presence", "lock_in"} and "frame" not in str(st).replace("frames", "")
    prefs = ui.api.camera_off()
    assert prefs["camera"] is False and prefs["gestures"] is False
    assert wait_for(lambda: not ui.camera.running())


def test_presence_page_icon_and_camera_lights_exist():
    js = (WEB / "app.js").read_text(encoding="utf-8")
    assert '["presence", "Presence"' in js and re.search(r"^\s+presence: '", js, re.M) and "FEATURE_PAGES.presence" in js
    assert 'id="camLight"' in (WEB / "index.html").read_text(encoding="utf-8")
    orb_html, orb_js = (WEB / "orb.html").read_text(encoding="utf-8"), (WEB / "orb.js").read_text(encoding="utf-8")
    assert 'id="cam"' in orb_html and 'm.type === "camera"' in orb_js and "api.camera_off()" in orb_js
