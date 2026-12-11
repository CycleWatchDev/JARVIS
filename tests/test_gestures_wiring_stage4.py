"""Stage 4: gestures wired into the app, the camera, the orb, the outline and look_at_screen.
Fakes only: no webcam, no real mouse or keys."""
from __future__ import annotations

import asyncio
import re
import threading
import types
from pathlib import Path

import numpy as np

from jarvis import overlay, screen
from tests.test_app import ui  # noqa: F401  (the fake-window AppUI fixture)
from tests.test_gestures_stage4 import FakeActions, every_gesture

WEB = Path(__file__).resolve().parents[1] / "jarvis" / "app" / "web"
SAFE = {"move_cursor"}                     # all a gesture may do while JARVIS is asking


def test_gestures_are_off_and_never_run_the_tracker(ui):
    calls = []
    ui.gesture_engine.tracker = types.SimpleNamespace(process=lambda f, t: calls.append(t) or [])
    ui.gesture_engine.on_frame(np.zeros((4, 4, 3), np.uint8), 1.0)
    assert ui.prefs.get("gestures") is False and calls == []


def test_the_camera_feeds_presence_and_gestures(ui):
    assert ui.gesture_engine.on_frame in ui.camera._subs and ui.presence.on_frame in ui.camera._subs


def test_while_jarvis_asks_a_gesture_only_moves_the_pointer(ui):
    acts = FakeActions()
    ui.gesture_ctrl.actions = acts
    ui.prefs.set("gestures", True)
    ui.state = "confirm"
    every_gesture(ui.gesture_ctrl)
    assert set(acts.names()) <= SAFE and "mouse_down" not in acts.names()
    ui.state = "idle"
    ui.bridge = types.SimpleNamespace(ears=types.SimpleNamespace(confirming=True, wake=threading.Event()))
    assert ui._gesture_state() == "confirm"                     # a spoken question counts too
    ui._gesture_wake()
    assert not ui.bridge.ears.wake.is_set()
    ui.prefs.set("gestures", False)


def test_wave_wakes_and_palm_hushes(ui):
    ui.bridge = types.SimpleNamespace(ears=types.SimpleNamespace(confirming=False, wake=threading.Event()))
    ui._gesture_wake()
    assert ui.bridge.ears.wake.is_set()
    stopped = []
    ui.speaker = types.SimpleNamespace(stop=lambda: stopped.append(1))
    ui._gesture_hush()
    assert stopped == [1]


def test_a_gesture_cannot_click_when_jarvis_windows_are_unknown(ui):
    acts = FakeActions()
    ui.gesture_ctrl.actions = acts

    def unknown():
        raise RuntimeError("window not ready")
    ui.gesture_ctrl._own_windows = unknown
    ui.prefs.set("gestures", True)
    every_gesture(ui.gesture_ctrl)
    assert "mouse_down" not in acts.names()
    ui.prefs.set("gestures", False)


def test_the_orb_button_toggles_gestures_and_fetches_the_model(ui, monkeypatch):
    started = []
    monkeypatch.setattr(ui.hand_model, "start_download", lambda: started.append(1))
    assert ui.api.gestures_toggle()["gestures"] is True and started == [1]
    st = ui.api.gesture_status()
    assert set(st) == {"on", "camera", "model", "pose", "fit", "last"} and st["on"] is True
    assert st["fit"] == ""                       # no hand yet: no placement hint
    assert ui.api.gestures_toggle()["gestures"] is False
    ui.camera.stop()


def test_the_light_message_carries_the_gesture_state(ui):
    sent = []
    ui._ready["orb"].set()
    ui.orb.evaluate_js = sent.append
    ui.prefs.set("gestures", True)
    assert '"gestures", "on": true' in sent[-1]
    ui.prefs.set("gestures", False)
    ui.camera.stop()


# --- "what's this?" ---------------------------------------------------------------------------------

def test_pointing_is_turned_into_a_spot_in_the_picture(monkeypatch):
    shot = {"bbox": (1920, 0, 3840, 1080), "size": (1568, 882)}
    monkeypatch.setattr(screen, "pointer_source", lambda age: (2880, 540))
    assert screen.pointed_in_picture(shot) == (784, 441)
    monkeypatch.setattr(screen, "pointer_source", lambda age: (100, 100))     # another monitor
    assert screen.pointed_in_picture(shot) is None
    monkeypatch.setattr(screen, "pointer_source", lambda age: None)
    assert screen.pointed_in_picture(shot) is None
    monkeypatch.setattr(screen, "pointer_source", None)
    assert screen.pointed_in_picture(shot) is None


def test_look_at_screen_tells_jarvis_where_the_finger_is(tmp_path, monkeypatch):
    from jarvis.store import Store
    from jarvis.systools import build_system_tools

    def fake_capture():
        screen.last.clear()
        screen.last.update(bbox=(0, 0, 2000, 1000), size=(1000, 500))
        return "QUJD", 1000, 500
    ov = types.SimpleNamespace(clear=lambda: False)
    tools = {t.name: t for t in build_system_tools(Store(tmp_path / "j.db"), screen=fake_capture, overlay=ov)}
    monkeypatch.setattr(screen, "pointer_source", lambda age: (1000, 500))
    out = asyncio.run(tools["look_at_screen"].handler({}))
    assert "pointing at about (500, 250)" in out["content"][1]["text"]
    monkeypatch.setattr(screen, "pointer_source", lambda age: None)
    out = asyncio.run(tools["look_at_screen"].handler({}))
    assert "pointing" not in out["content"][1]["text"]


def test_the_app_gives_look_at_screen_the_gesture_pointer(ui):
    ui.gesture_ctrl.pointer = lambda max_age=2.0: (10, 20) if max_age >= 5 else None
    assert screen.pointer_source(screen.POINT_MAX_AGE) == (10, 20)


# --- the hand outline --------------------------------------------------------------------------------

def test_the_outline_window_fits_the_hand_never_the_screen():
    pts = [(500, 300), (560, 420), (530, 380)]
    assert overlay.outline_box(pts) == (476, 276, 108, 168)
    assert overlay.outline_box([]) is None and overlay.outline_box(None) is None
    assert overlay.outline_box([(0, 0), (9000, 9000)]) is None


def test_the_outline_is_tk_not_a_webview_window():
    src = Path(overlay.__file__).read_text(encoding="utf-8")
    assert "webview" not in src and "-transparentcolor" in src and "0x20" in src   # click-through
    assert src.count("tk.Tk()") == 1          # one Tk for all drawing (a second one crashed Tcl)


def test_the_outline_goes_through_the_one_overlay_and_hides_once():
    sent = []
    ov = types.SimpleNamespace(hand=lambda pts, conn: sent.append(pts))
    h = overlay.HandOutline(((0, 1),), overlay=ov)
    h.update(None)
    h.update([(1.6, 2.2), (3, 4)])
    h.update(None)
    h.update(None)
    assert sent == [[(1, 2), (3, 4)], None]


# --- the pages ----------------------------------------------------------------------------------------

def test_gestures_page_icon_and_orb_button_exist():
    js = (WEB / "app.js").read_text(encoding="utf-8")
    assert '["gestures", "Gestures"' in js and re.search(r"^\s+gestures: '", js, re.M) and "FEATURE_PAGES.gestures" in js
    from jarvis.prefs import GESTURES
    cards = re.findall(r'\{ k: "(\w+)", icon: "(\w+)"', js)
    assert [k for k, _ in cards] == list(GESTURES)              # one card per gesture, nothing extra
    for _, ic in cards:
        assert re.search(r"^\s+%s: '" % ic, js, re.M)          # every card's picture exists
    assert "swipe_action" not in js
    orb_html, orb_js = (WEB / "orb.html").read_text(encoding="utf-8"), (WEB / "orb.js").read_text(encoding="utf-8")
    assert 'id="gest"' in orb_html and "api.gestures_toggle()" in orb_js and 'm.type === "gestures"' in orb_js


def test_the_app_lets_the_gestures_set_the_camera_pace(ui):
    assert ui.camera.rate is not None
    assert ui.camera.rate() is None                         # gestures off: the camera's own pace
    ui.prefs.set("gestures", True)
    assert ui.camera.rate() == 5.0                          # on, nobody in view: slow
    ui.prefs.set("gestures", False)
