"""Stage 4: hand gestures. Everything here is offline: synthetic hands, fake detector, fake fetch, fake
user32. No camera is opened, the model is never loaded, and the real mouse and keys are never touched."""
from __future__ import annotations

import ctypes
import hashlib
import math
import random
import sys
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from jarvis import gestures as g
from jarvis import prefs as prefs_mod
from jarvis.gesture_actions import INPUT, WindowsActions

# ------------------------------------------------------------------------------------------------
# Synthetic hands
# ------------------------------------------------------------------------------------------------
WRIST = (0.0, 1.0)
MCPS = ((-0.3, 0.0), (-0.1, 0.0), (0.1, 0.0), (0.3, 0.05))
THUMB_OUT = ((-0.25, 0.8), (-0.45, 0.55), (-0.65, 0.35), (-0.85, 0.2))
THUMB_IN = ((-0.2, 0.8), (-0.3, 0.6), (-0.25, 0.4), (-0.15, 0.3))
PINCH_THUMB = ((-0.25, 0.8), (-0.45, 0.4), (-0.4, -0.2), (-0.24, -0.56))
PINCH_INDEX = ((-0.3, -0.35), (-0.28, -0.5), (-0.25, -0.6))
TUCK_THUMB = ((-0.25, 0.8), (-0.4, 0.5), (-0.35, 0.0), (-0.22, -0.3))   # thumb tip against the index side


def _finger(mcp, extended):
    mx, my = mcp
    if extended:
        return [mcp, (mx, my - 0.35), (mx, my - 0.6), (mx, my - 0.8)]
    return [mcp, (mx, my - 0.3), (mx, my - 0.15), (mx, my + 0.1)]


SHAPES = {          # thumb out?, (index, middle, ring, pinky) extended?
    "palm": (True, (True, True, True, True)),
    "point": (False, (True, False, False, False)),
    "fist": (False, (False, False, False, False)),
    "relaxed": (False, (False, True, True, False)),        # a resting, half-open hand: no gesture
    "two": (False, (True, True, False, False)),            # two fingers up: scroll
    "four": (False, (True, True, True, True)),             # an open hand with the thumb tucked in
    "three": (True, (True, True, True, False)),            # a sloppy open hand (pinky down)
}


def rel_points(shape):
    if shape == "pinch":
        pts = [WRIST, *PINCH_THUMB, MCPS[0], *PINCH_INDEX]
        for mcp in MCPS[1:]:
            pts += _finger(mcp, False)
        return pts
    if shape == "tuck":
        pts = [WRIST, *TUCK_THUMB]
        for mcp, e in zip(MCPS, (True, False, False, False)):
            pts += _finger(mcp, e)
        return pts
    thumb_out, ext = SHAPES[shape]
    pts = [WRIST, *(THUMB_OUT if thumb_out else THUMB_IN)]
    for mcp, e in zip(MCPS, ext):
        pts += _finger(mcp, e)
    return pts


def make_hand(shape="point", cx=0.5, cy=0.5, s=0.15, label="Right", score=0.95, jitter=0.0, rng=None):
    rng = rng or random.Random(0)
    lm = tuple((cx + px * s + (rng.uniform(-jitter, jitter) if jitter else 0.0),
                cy + py * s + (rng.uniform(-jitter, jitter) if jitter else 0.0), 0.0)
               for px, py in rel_points(shape))
    assert len(lm) == 21
    return g.Hand(lm, label, score)


def palm_offset(shape="palm", s=0.15):
    """Palm centre relative to (cx, cy) for a shape, so tests can place the palm centre exactly."""
    pts = rel_points(shape)
    return (sum(pts[i][0] for i in g.PALM_POINTS) / 5 * s, sum(pts[i][1] for i in g.PALM_POINTS) / 5 * s)


# ------------------------------------------------------------------------------------------------
# Fakes
# ------------------------------------------------------------------------------------------------
class FakePrefs:
    def __init__(self, **over):
        self.values = {k: (list(v) if isinstance(v, list) else v) for k, v in prefs_mod.DEFAULTS.items()}
        self.values["gestures"] = True
        self.values.update(over)

    def get(self, key):
        return self.values.get(key)


ACTIONS = ("wake", "move_cursor", "mouse_down", "mouse_up", "scroll", "pause_media", "stop_speaking")


class FakeActions:
    """Records every call. Like the real mouse, the cursor sits where move_cursor last put it."""

    def __init__(self, pos=(100, 100), rect=(0, 0, 1920, 1080)):
        self.calls: list[tuple] = []
        self.queries: list[str] = []
        self.pos, self.rect = pos, rect

    def _rec(self, name, *args):
        self.calls.append((name, *args))

    def wake(self): self._rec("wake")
    def mouse_down(self): self._rec("mouse_down")
    def mouse_up(self): self._rec("mouse_up")
    def scroll(self, notches): self._rec("scroll", notches)
    def pause_media(self): self._rec("pause_media")
    def stop_speaking(self): self._rec("stop_speaking")

    def move_cursor(self, x, y):
        self._rec("move_cursor", x, y)
        if self.pos is not None:
            self.pos = (x, y)

    def cursor_pos(self):
        self.queries.append("cursor_pos")
        return self.pos

    def screen_rect(self):
        self.queries.append("screen_rect")
        return self.rect

    def names(self):
        return [c[0] for c in self.calls]

    def of(self, name):
        return [c for c in self.calls if c[0] == name]


FPS = 30.0


def run(ctrl, frame, t0, dur):
    """Feeds frames at 30 fps for `dur` seconds. frame(t_rel) -> list of hands (or one hand / None)."""
    n = int(round(dur * FPS))
    t = t0
    for i in range(n):
        t = t0 + i / FPS
        hands = frame(i / FPS)
        if hands is None:
            hands = []
        elif isinstance(hands, g.Hand):
            hands = [hands]
        ctrl.feed(hands, t)
    return t0 + n / FPS


def hold(shape, **kw):
    return lambda _t: make_hand(shape, **kw)


def controller(prefs=None, actions=None, **kw):
    prefs = prefs or FakePrefs()
    actions = actions or FakeActions()
    return g.GestureController(prefs, actions, **kw), actions


def every_gesture(ctrl, t=0.0):
    """Points, clicks, drags, scrolls, waves and holds a palm, one after another."""
    t = run(ctrl, hold("point", cx=0.4), t, 0.4)
    t = run(ctrl, hold("fist", cx=0.4), t, 0.25)
    t = run(ctrl, hold("point", cx=0.4), t, 0.4)
    t = run(ctrl, hold("fist", cx=0.4), t, 0.2)
    t = run(ctrl, lambda r: make_hand("fist", cx=0.4 + 0.1 * min(r / 0.4, 1)), t, 0.6)
    t = run(ctrl, hold("point", cx=0.5), t, 0.3)
    t = run(ctrl, hold("relaxed"), t, 0.3)
    t = run(ctrl, lambda r: make_hand("two", cy=0.6 - 0.15 * min(r / 0.6, 1)), t, 0.9)
    t = run(ctrl, hold("relaxed"), t, 0.3)
    t = run(ctrl, lambda r: make_hand("palm", cx=0.5 + 0.06 * math.sin(2 * math.pi * 2.5 * r)), t, 1.6)
    t = run(ctrl, hold("relaxed"), t, 0.3)
    t = run(ctrl, hold("palm"), t, 1.6)
    return t


def presses(act):
    return act.names().count("mouse_down")


# ------------------------------------------------------------------------------------------------
# Poses
# ------------------------------------------------------------------------------------------------
def test_gesture_keys_match_settings():
    assert g.GESTURES == prefs_mod.GESTURES == ("point", "click", "scroll", "palm", "wave")
    assert "swipe_action" not in prefs_mod.DEFAULTS


@pytest.mark.parametrize("shape,pose", [("palm", "palm"), ("point", "point"), ("fist", "fist"),
                                        ("pinch", "point"), ("tuck", "point"), ("relaxed", "none"),
                                        ("two", "scroll"),
                                        ("four", "palm"), ("three", "none")])
def test_classify_each_pose(shape, pose):
    for label in ("Right", "Left"):
        assert g.classify_pose(make_hand(shape, label=label).landmarks) == pose


def test_classify_is_size_and_position_independent():
    for s, cx, cy in ((0.08, 0.3, 0.3), (0.25, 0.6, 0.55)):
        assert g.classify_pose(make_hand("point", cx=cx, cy=cy, s=s).landmarks) == "point"
        assert g.classify_pose(make_hand("palm", cx=cx, cy=cy, s=s).landmarks) == "palm"


def test_a_finger_bent_toward_the_camera_is_not_up():
    """Depth counts: a finger bent hard at its middle joint toward the camera is not 'up', even if
    its tip lands past the joint in the picture."""
    lm = [tuple(p) for p in make_hand("palm").landmarks]
    for pip, tip in g.FINGERS[1:]:
        lm[tip] = (lm[pip][0], lm[pip][1] - 0.03, -0.25)
    assert g.finger_states(tuple(lm))[1:] == (False, False, False)


def test_sensitivity_scales_thresholds():
    assert g.factor(0) > g.factor(0.5) > g.factor(1)
    assert g.factor("nonsense") == g.factor(0.5)



def drooping(s=0.15, cx=0.5, cy=0.5):
    """Pointing, but the finger has sagged: bent at its middle joint, the tip not folded back."""
    lm = list(make_hand("fist", cx=cx, cy=cy, s=s).landmarks)
    pip = lm[g.INDEX_PIP]
    lm[7] = (pip[0] + 0.12 * s, pip[1] - 0.15 * s, 0.0)
    lm[g.INDEX_TIP] = (pip[0] + 0.25 * s, pip[1] - 0.2 * s, 0.0)
    return g.Hand(tuple(lm), "Right", 0.95)


def test_a_drooping_finger_is_neither_pointing_nor_a_fist():
    assert g.classify_pose(drooping().landmarks) == "none"


def test_a_fist_is_a_fist_whatever_the_thumb_does():
    assert g.classify_pose(make_hand("fist").landmarks) == "fist"
    lm = list(make_hand("fist").landmarks)
    lm[g.THUMB_TIP] = lm[g.INDEX_TIP]                        # thumb wrapped over the folded finger
    assert g.classify_pose(tuple(lm)) == "fist"
    assert g.classify_pose(make_hand("pinch").landmarks) == "point"   # thumb on a straight finger


def test_debouncer_ignores_odd_frames():
    d = g.PoseDebouncer()
    t = 0.0
    for _ in range(6):
        assert d.update("point", t) in ("none", "point")
        t += 1 / 30
    assert d.pose == "point"
    assert d.update("pinch", t) == "point"
    assert d.update("pinch", t + 1 / 30) == "point"            # two odd frames are still not enough
    assert d.update("point", t + 2 / 30) == "point"


def test_count_reversals():
    xs = [0.5 + 0.05 * math.sin(2 * math.pi * k / 12) for k in range(40)]
    assert g.count_reversals(xs, 0.03) >= 5
    assert g.count_reversals([0.5 + 0.001 * (k % 2) for k in range(40)], 0.03) == 0
    assert g.count_reversals([0.1 * k for k in range(10)], 0.03) == 0


# ------------------------------------------------------------------------------------------------
# The cursor filter
# ------------------------------------------------------------------------------------------------
RECT = (0, 0, 1920, 1080)


def test_cursor_mapping_is_mirrored_and_clamped():
    cf = g.CursorFilter(smoothing=0, speed=1.0)
    x0, y0, x1, y1 = cf.box()
    assert cf.to_screen(x0, y0, RECT) == (1919, 0)               # image left = the user's right
    assert cf.to_screen(x1, y1, RECT) == (0, 1079)
    x, y = cf.to_screen(0.0, 0.5, RECT)                          # outside the box: clamped
    assert x == 1919 and abs(y - 540) <= 1
    assert cf.to_screen(0.0, 0.5, RECT, clamp=False)[0] > 1919
    assert g.CursorFilter(smoothing=0, mirror=False).to_screen(x0, y0, RECT) == (0, 0)


def test_cursor_speed_shrinks_the_box():
    slow, fast = g.CursorFilter(smoothing=0, speed=0.5), g.CursorFilter(smoothing=0, speed=2.0)
    span = lambda cf: abs(cf.to_screen(0.45, 0.5, RECT)[0] - cf.to_screen(0.55, 0.5, RECT)[0])
    assert span(fast) > span(slow)
    cf = g.CursorFilter(speed=99)
    assert cf.speed == 2.5


def test_no_smoothing_passes_straight_through():
    cf = g.CursorFilter(smoothing=0)
    assert cf.smooth(0.3, 0.7, 0.0) == (0.3, 0.7)
    assert cf.smooth(0.6, 0.2, 0.033) == (0.6, 0.2)


def _jitter(smoothing, sd=0.004):
    cf = g.CursorFilter(smoothing=smoothing)
    rng = random.Random(1)
    xs = []
    for i in range(300):
        x, _ = cf.smooth(0.5 + rng.gauss(0, sd), 0.5, i / 30)
        if i > 30:
            xs.append(x)
    mean = sum(xs) / len(xs)
    return math.sqrt(sum((x - mean) ** 2 for x in xs) / len(xs))


def test_more_smoothing_means_less_jitter():
    raw = _jitter(0.0)
    assert _jitter(0.3) < raw
    assert _jitter(0.9) < _jitter(0.3)
    assert _jitter(0.6) < raw / 3                                # the default: a steady pointer


def test_smoothing_still_reaches_the_target():
    cf = g.CursorFilter(smoothing=1.0)
    cf.smooth(0.2, 0.2, 0.0)
    for i in range(1, 120):
        x, y = cf.smooth(0.7, 0.6, i / 30)
    assert abs(x - 0.7) < 0.01 and abs(y - 0.6) < 0.01


def test_a_fast_move_is_followed_without_much_lag():
    cf = g.CursorFilter(smoothing=0.6)
    cf.smooth(0.3, 0.5, 0.0)
    for i in range(1, 9):                                         # a quick sweep over 0.27 s
        x, _ = cf.smooth(0.3 + 0.4 * i / 8, 0.5, i / 30)
    assert x > 0.6                                                # most of the way there already


def test_the_pointer_follows_the_knuckle_more_than_the_fingertip():
    lm = list(make_hand("point").landmarks)
    before = g.aim_point(lm)
    lm[g.INDEX_TIP] = (lm[g.INDEX_TIP][0] + 0.03, lm[g.INDEX_TIP][1] + 0.03, 0.0)   # the tip tugged
    after = g.aim_point(lm)
    assert abs(after[0] - before[0]) < 0.0095 and abs(after[1] - before[1]) < 0.0095


# ------------------------------------------------------------------------------------------------
# The controller: point
# ------------------------------------------------------------------------------------------------
def test_point_moves_the_cursor_mirrored():
    ctrl, act = controller()
    t = run(ctrl, hold("point", cx=0.35), 0.0, 0.6)         # hand on the image's left = user's right
    moves = act.of("move_cursor")
    assert moves and moves[-1][1] > 960
    run(ctrl, lambda r: make_hand("point", cx=0.35 + 0.3 * min(r / 0.3, 1)), t, 1.0)
    assert act.of("move_cursor")[-1][1] < 960
    assert set(act.names()) == {"move_cursor"}


def test_a_still_hand_does_not_keep_moving_the_cursor():
    ctrl, act = controller()
    run(ctrl, hold("point"), 0.0, 1.0)
    n = len(act.of("move_cursor"))
    run(ctrl, hold("point"), 1.0, 1.0)
    assert len(act.of("move_cursor")) == n                       # nothing new to say: nothing sent


# ------------------------------------------------------------------------------------------------
# The controller: click, drag and highlight (a fist made while pointing)
# ------------------------------------------------------------------------------------------------
def _mouse(act):
    """The button story only: downs and ups, in order."""
    return [n for n in act.names() if n in ("mouse_down", "mouse_up")]


def _where(act, name):
    """Where the cursor was each time `name` happened."""
    pos, out = None, []
    for c in act.calls:
        if c[0] == "move_cursor":
            pos = (c[1], c[2])
        elif c[0] == name:
            out.append(pos)
    return out


def fist_click(ctrl, t, cx=0.5, cy=0.5, closed=0.25, after=0.4):
    """Close the pointing hand into a fist and open it again."""
    t = run(ctrl, hold("fist", cx=cx, cy=cy), t, closed)
    return run(ctrl, hold("point", cx=cx, cy=cy), t, after)


def test_a_quick_fist_is_a_click_in_place():
    ctrl, act = controller()
    t = run(ctrl, hold("point"), 0.0, 0.5)
    spot = act.of("move_cursor")[-1][1:]
    t = run(ctrl, hold("fist"), t, 0.25)
    assert presses(act) == 0                                    # nothing while the hand is closed
    t = run(ctrl, hold("point"), t, 0.4)
    assert _mouse(act) == ["mouse_down", "mouse_up"]            # opening it: one click
    assert _where(act, "mouse_down") == [spot] and _where(act, "mouse_up") == [spot]   # same place
    fist_click(ctrl, t)
    assert presses(act) == 2                                    # and again


def test_the_thumb_no_longer_clicks():
    ctrl, act = controller()
    t = run(ctrl, hold("point"), 0.0, 0.4)
    for _ in range(4):
        t = run(ctrl, hold("pinch"), t, 0.2)
        t = run(ctrl, hold("tuck"), t, 0.2)
        t = run(ctrl, hold("point"), t, 0.3)
    assert presses(act) == 0 and act.of("move_cursor")


def test_the_pointer_holds_still_while_the_hand_closes():
    ctrl, act = controller()
    t = run(ctrl, hold("point"), 0.0, 0.5)
    n = len(act.of("move_cursor"))
    # the hand dips a little as it closes
    t = run(ctrl, lambda r: make_hand("fist", cy=0.5 + 0.01 * min(r / 0.1, 1)), t, 0.3)
    assert len(act.of("move_cursor")) == n                      # nothing moves while closed
    run(ctrl, hold("point", cy=0.51), t, 0.3)
    assert _where(act, "mouse_down")[0] == act.of("move_cursor")[n - 1][1:]


def test_a_drooping_finger_never_clicks():
    ctrl, act = controller()
    t = run(ctrl, hold("point"), 0.0, 0.4)
    for _ in range(5):
        t = run(ctrl, lambda r: drooping(), t, 0.3)
        t = run(ctrl, hold("point"), t, 0.3)
    assert presses(act) == 0


def test_a_fist_held_still_too_long_is_let_go_without_a_click():
    ctrl, act = controller()
    rng = random.Random(7)
    t = run(ctrl, hold("point"), 0.0, 0.4)
    t = run(ctrl, lambda r: make_hand("fist", jitter=0.0015, rng=rng), t, g.GRAB_CLICK_MAX + 0.5)
    run(ctrl, hold("point"), t, 0.3)
    assert presses(act) == 0                                    # changed your mind


def test_a_still_fist_with_a_shaky_hand_is_a_click_not_a_drag():
    ctrl, act = controller()
    rng = random.Random(7)
    t = run(ctrl, hold("point"), 0.0, 0.4)
    t = run(ctrl, lambda r: make_hand("fist", jitter=0.0015, rng=rng), t, 0.6)
    run(ctrl, hold("point"), t, 0.3)
    i = act.names().index("mouse_down")
    assert act.names()[i:i + 2] == ["mouse_down", "mouse_up"]   # no wobble turned into a drag


def test_lowering_a_closed_hand_out_of_view_never_clicks():
    ctrl, act = controller()
    t = run(ctrl, hold("point"), 0.0, 0.4)
    t = run(ctrl, hold("fist"), t, 0.3)
    t = run(ctrl, lambda r: None, t, 1.0)                       # the hand drops out of the picture
    run(ctrl, hold("point"), t, 0.4)                            # and comes back pointing later
    assert presses(act) == 0


def test_a_fist_made_from_an_open_hand_does_not_click():
    ctrl, act = controller()
    t = run(ctrl, hold("palm"), 0.0, 0.4)
    t = run(ctrl, hold("fist"), t, 0.3)
    run(ctrl, hold("point"), t, 0.4)
    assert presses(act) == 0                                    # only a fist made while pointing


def test_fist_and_move_drags_then_lets_go_where_the_hand_stopped():
    ctrl, act = controller()
    t = run(ctrl, hold("point"), 0.0, 0.4)
    t = run(ctrl, hold("fist"), t, 0.3)
    spot = act.of("move_cursor")[-1][1:]
    t = run(ctrl, lambda r: make_hand("fist", cx=0.5 - 0.1 * min(r / 0.4, 1)), t, 0.8)
    assert ctrl.last()["gesture"] == "drag"
    run(ctrl, hold("point", cx=0.4), t, 0.3)
    assert _mouse(act) == ["mouse_down", "mouse_up"]
    down_at, up_at = _where(act, "mouse_down")[0], _where(act, "mouse_up")[0]
    assert down_at == spot                                      # pressed where you were pointing
    assert up_at[0] - down_at[0] > 250 and abs(up_at[1] - down_at[1]) < 30   # dragged to the user's right


def test_highlighting_a_line_of_text():
    """Point at the start of a line, close the hand, sweep right along it, open: the button is held
    for the whole sweep and the pointer moves smoothly, with no jumps and no stray press."""
    ctrl, act = controller()
    t = run(ctrl, hold("point", cx=0.6, cy=0.5), 0.0, 0.5)
    t = run(ctrl, hold("fist", cx=0.6, cy=0.5), t, 0.25)
    t = run(ctrl, lambda r: make_hand("fist", cx=0.6 - 0.2 * min(r / 0.8, 1), cy=0.5), t, 1.0)
    i = act.names().index("mouse_down")
    held = act.calls[i + 1:]
    xs = [c[1] for c in held if c[0] == "move_cursor"]
    assert all(c[0] == "move_cursor" for c in held)              # the button stayed down throughout
    assert len(xs) > 10 and xs == sorted(xs)                     # steadily rightwards
    assert max(b - a for a, b in zip(xs, xs[1:])) < 120          # no jumps
    run(ctrl, hold("point", cx=0.4, cy=0.5), t, 0.3)
    assert _mouse(act) == ["mouse_down", "mouse_up"]


def test_dragging_up_and_down_works_too():
    ctrl, act = controller()
    t = run(ctrl, hold("point"), 0.0, 0.4)
    t = run(ctrl, hold("fist"), t, 0.3)
    t = run(ctrl, lambda r: make_hand("fist", cy=0.5 + 0.1 * min(r / 0.4, 1)), t, 0.7)
    run(ctrl, hold("point", cy=0.6), t, 0.3)
    down_at, up_at = _where(act, "mouse_down")[0], _where(act, "mouse_up")[0]
    assert up_at[1] - down_at[1] > 120 and abs(up_at[0] - down_at[0]) < 30


def test_letting_go_does_not_jump_the_pointer():
    ctrl, act = controller()
    t = run(ctrl, hold("point"), 0.0, 0.4)
    t = run(ctrl, hold("fist"), t, 0.3)
    t = run(ctrl, lambda r: make_hand("fist", cx=0.5 - 0.1 * min(r / 0.4, 1)), t, 0.8)
    assert "mouse_up" not in act.names()                         # still held
    t = run(ctrl, hold("point", cx=0.4), t, 0.5)
    up_at = _where(act, "mouse_up")[0]
    after = act.of("move_cursor")[-1][1:]
    assert math.hypot(after[0] - up_at[0], after[1] - up_at[1]) < 60


def test_a_fist_clicks_where_the_pointer_was_before_the_hand_closed():
    ctrl, act = controller()
    t = run(ctrl, lambda r: make_hand("point", cx=0.4 + 0.2 * r), 0.0, 0.6)   # still moving
    before = list(act.of("move_cursor"))
    fist_click(ctrl, t, cx=0.52, closed=0.3)
    aim = act.calls[act.names().index("mouse_down") - 1]
    assert aim[0] == "move_cursor" and aim in before[:-2]        # back to a spot from a moment ago


def test_a_one_frame_fist_does_not_click():
    ctrl, act = controller()
    frames = [make_hand("point")] * 10 + [make_hand("fist")] + [make_hand("point")] * 10
    for i, h in enumerate(frames):
        ctrl.feed([h], i / 30)
    assert presses(act) == 0


def test_a_flickering_fist_does_not_double_click():
    ctrl, act = controller()
    t = run(ctrl, hold("point"), 0.0, 0.4)
    k = [0]
    def frame(r):
        k[0] += 1
        return make_hand("point" if k[0] % 7 == 0 else "fist")   # a lost frame now and then
    t = run(ctrl, frame, t, 0.8)
    run(ctrl, hold("point"), t, 0.4)
    assert presses(act) == 1


# ------------------------------------------------------------------------------------------------
# The controller: scroll, palm, wave
# ------------------------------------------------------------------------------------------------
def test_two_fingers_scroll_up_and_down():
    ctrl, act = controller()
    t = run(ctrl, lambda r: make_hand("two", cy=0.6 - 0.15 * min(r / 0.6, 1)), 0.0, 0.9)
    ups = [c[1] for c in act.of("scroll")]
    assert ups and all(n > 0 for n in ups) and 4 <= sum(ups) <= 8
    assert set(act.names()) == {"scroll"}                          # the pointer doesn't move
    t = run(ctrl, hold("relaxed"), t, 0.3)
    act.calls.clear()
    run(ctrl, lambda r: make_hand("two", cy=0.4 + 0.1 * min(r / 0.5, 1)), t, 0.8)
    downs = [c[1] for c in act.of("scroll")]
    assert downs and all(n < 0 for n in downs)


def test_scroll_goes_to_what_you_were_pointing_at():
    ctrl, act = controller()
    t = run(ctrl, hold("point", cx=0.4), 0.0, 0.5)
    aim = act.of("move_cursor")[-1][1:]
    t = run(ctrl, hold("relaxed", cx=0.45), t, 0.1)          # changing shape drifts the hand
    act.calls.clear()
    run(ctrl, lambda r: make_hand("two", cx=0.45, cy=0.6 - 0.15 * min(r / 0.6, 1)), t, 0.9)
    assert act.of("scroll")
    assert all(c[1:] == aim for c in act.of("move_cursor"))  # the pointer only ever goes back to aim


def test_dropping_the_hand_away_does_not_scroll():
    ctrl, act = controller()
    t = run(ctrl, hold("two"), 0.0, 0.5)
    run(ctrl, lambda r: make_hand("two", cy=0.5 + 2.0 * r), t, 0.25)     # a quick drop out of view
    assert not act.of("scroll")


def test_no_scroll_at_the_edge_of_the_picture():
    ctrl, act = controller()
    t = run(ctrl, hold("two", cy=0.2), 0.0, 0.5)
    run(ctrl, lambda r: make_hand("two", cy=0.2 - 0.2 * min(r / 1.0, 1)), t, 1.2)   # tips leave the top
    ups = sum(c[1] for c in act.of("scroll"))
    assert ups <= 6                                          # only the part well inside the picture


def test_two_fingers_held_still_do_not_scroll():
    ctrl, act = controller()
    rng = random.Random(5)
    run(ctrl, lambda r: make_hand("two", jitter=0.002, rng=rng), 0.0, 2.0)
    assert act.calls == []


def test_wave_wakes_once():
    ctrl, act = controller()
    run(ctrl, lambda r: make_hand("palm", cx=0.5 + 0.06 * math.sin(2 * math.pi * 2.5 * r)), 0.0, 2.0)
    assert act.names() == ["wake"]


def test_a_wave_still_counts_when_the_camera_blurs_a_few_frames():
    ctrl, act = controller()
    def frame(r):
        x = 0.5 + 0.06 * math.sin(2 * math.pi * 2.5 * r)
        k = int(round(r * FPS))
        return make_hand("relaxed" if k % 4 == 3 else ("three" if k % 4 == 1 else "palm"), cx=x)
    run(ctrl, frame, 0.0, 2.0)
    assert act.names() == ["wake"]


def test_moving_an_open_hand_across_once_does_nothing():
    ctrl, act = controller()
    t = run(ctrl, hold("palm", cx=0.7), 0.0, 0.2)
    run(ctrl, lambda r: make_hand("palm", cx=0.7 - 1.4 * min(r, 0.25)), t, 0.6)
    assert act.calls == []


def test_holding_a_palm_still_pauses_and_hushes_once():
    ctrl, act = controller()
    rng = random.Random(3)
    run(ctrl, lambda r: make_hand("palm", jitter=0.002, rng=rng), 0.0, 2.5)
    assert sorted(act.names()) == ["pause_media", "stop_speaking"]


def test_a_palm_with_the_thumb_tucked_in_also_pauses():
    ctrl, act = controller()
    run(ctrl, hold("four"), 0.0, 1.5)
    assert sorted(act.names()) == ["pause_media", "stop_speaking"]


def test_a_resting_hand_does_nothing():
    ctrl, act = controller()
    rng = random.Random(4)
    run(ctrl, lambda r: make_hand("relaxed", jitter=0.003, rng=rng), 0.0, 3.0)
    run(ctrl, lambda r: make_hand("fist", jitter=0.003, rng=rng), 3.0, 2.0)
    run(ctrl, lambda r: None, 5.0, 1.0)
    assert act.calls == []


def test_disabled_gestures_do_nothing():
    ctrl, act = controller(FakePrefs(gesture_on=["point"]))
    every_gesture(ctrl)
    assert set(act.names()) == {"move_cursor"}


def test_each_gesture_can_be_turned_off_on_its_own():
    for off, name in (("wave", "wake"), ("palm", "pause_media"), ("click", "mouse_down"),
                      ("scroll", "scroll"), ("point", "move_cursor")):
        ctrl, act = controller(FakePrefs(gesture_on=[k for k in g.GESTURES if k != off]))
        every_gesture(ctrl)
        assert name not in act.names(), off


def test_every_gesture_fires_when_all_are_on():
    ctrl, act = controller()
    every_gesture(ctrl)
    assert set(ACTIONS) == set(act.names())
    assert _mouse(act) == ["mouse_down", "mouse_up"] * 2          # a click and a drag, both let go


# ------------------------------------------------------------------------------------------------
# Which hand
# ------------------------------------------------------------------------------------------------
def test_hand_preference_filters_hands():
    ctrl, act = controller(FakePrefs(gesture_hand="right"))
    run(ctrl, hold("point", label="Left"), 0.0, 0.6)
    assert act.calls == []
    run(ctrl, hold("point", label="Right"), 1.0, 0.6)
    assert act.of("move_cursor")

    ctrl, act = controller(FakePrefs(gesture_hand="left"))
    run(ctrl, hold("point", label="Right"), 0.0, 0.6)
    assert act.calls == []


def test_either_hand_uses_the_surest_one_and_ignores_weak_ones():
    ctrl, act = controller()
    run(ctrl, lambda r: [make_hand("pinch", label="Left", score=0.6),
                         make_hand("point", label="Right", score=0.9)], 0.0, 0.6)
    assert act.of("move_cursor") and "mouse_down" not in act.names()
    ctrl, act = controller()
    run(ctrl, hold("point", score=0.3), 0.0, 0.6)
    assert act.calls == []


# ------------------------------------------------------------------------------------------------
# Safety rules
# ------------------------------------------------------------------------------------------------
def test_master_switch_off_does_nothing_at_all():
    ctrl, act = controller(FakePrefs(gestures=False))
    every_gesture(ctrl)
    assert act.calls == [] and act.queries == []
    assert ctrl.pointer() is None and ctrl.hand_outline() is None


def test_master_switch_off_by_default():
    assert prefs_mod.DEFAULTS["gestures"] is False
    p = FakePrefs()
    p.values["gestures"] = prefs_mod.DEFAULTS["gestures"]
    ctrl, act = controller(p)
    every_gesture(ctrl)
    assert act.calls == []


def start_drag(ctrl, t):
    """Point, close the hand and move it: the button is held."""
    t = run(ctrl, hold("point"), t, 0.4)
    t = run(ctrl, hold("fist"), t, 0.3)
    return run(ctrl, lambda r: make_hand("fist", cx=0.5 - 0.1 * min(r / 0.3, 1)), t, 0.5)


def test_the_held_button_is_always_let_go():
    for how in ("lost", "confirm", "off"):
        state = {"s": "idle"}
        p = FakePrefs()
        ctrl, act = controller(p, state=lambda: state["s"])
        t = start_drag(ctrl, 0.0)
        assert _mouse(act) == ["mouse_down"]
        if how == "lost":
            run(ctrl, lambda r: None, t, 0.6)
        elif how == "confirm":
            state["s"] = "confirm"
            run(ctrl, hold("fist", cx=0.4), t, 0.2)
        else:
            p.values["gestures"] = False
            run(ctrl, hold("fist", cx=0.4), t, 0.2)
        assert _mouse(act) == ["mouse_down", "mouse_up"], how
    ctrl, act = controller()
    start_drag(ctrl, 0.0)
    ctrl.reset()
    assert _mouse(act) == ["mouse_down", "mouse_up"]


def test_during_a_confirmation_only_the_cursor_moves():
    ctrl, act = controller(state=lambda: "confirm")
    every_gesture(ctrl)
    assert act.of("move_cursor")
    assert set(act.names()) == {"move_cursor"}


def test_unknown_state_is_treated_as_a_confirmation():
    def broken():
        raise RuntimeError("no state")
    ctrl, act = controller(state=broken)
    every_gesture(ctrl)
    assert set(act.names()) == {"move_cursor"}


def test_no_click_right_after_a_confirmation_closes():
    state = {"s": "confirm"}
    ctrl, act = controller(state=lambda: state["s"])
    t = run(ctrl, hold("point"), 0.0, 1.0)
    state["s"] = "idle"
    t = run(ctrl, hold("point"), t, 0.1)
    t = fist_click(ctrl, t, closed=0.2, after=0.1)        # opened inside the grace period
    assert presses(act) == 0
    t = run(ctrl, hold("point"), t, 1.0)
    fist_click(ctrl, t)
    assert presses(act) == 1


def test_never_clicks_on_jarvis_windows():
    own = [(0, 0, 400, 300)]
    ctrl, act = controller(actions=FakeActions(pos=(100, 100)), own_windows=lambda: own,
                           prefs=FakePrefs(gesture_on=["click"]))           # the pointer stays on JARVIS
    t = run(ctrl, hold("point"), 0.0, 0.3)
    fist_click(ctrl, t)
    assert presses(act) == 0

    ctrl, act = controller(actions=FakeActions(pos=(1000, 700)), own_windows=lambda: own,
                           prefs=FakePrefs(gesture_on=["click"]))
    t = run(ctrl, hold("point"), 0.0, 0.3)
    fist_click(ctrl, t)
    assert act.names() == ["mouse_down", "mouse_up"]


def test_a_held_drag_never_moves_onto_jarvis_windows():
    own = [(0, 0, 900, 1080)]                                      # JARVIS on the left of the screen
    ctrl, act = controller(actions=FakeActions(pos=(1400, 500)), own_windows=lambda: own)
    t = run(ctrl, hold("point", cx=0.4), 0.0, 0.3)
    act.calls.clear()
    t = run(ctrl, hold("fist", cx=0.4), t, 0.3)
    run(ctrl, lambda r: make_hand("fist", cx=0.4 + 0.3 * min(r / 0.5, 1)), t, 0.8)  # to the user's left
    assert act.names()[0] == "mouse_down"
    assert all(c[1] >= 900 for c in act.of("move_cursor"))


def test_no_click_when_jarvis_windows_or_the_cursor_are_unknown():
    def broken():
        raise RuntimeError("can't list windows")
    blind = controller(FakePrefs(gesture_on=["click"]), actions=FakeActions(pos=None))  # never moved it either
    for ctrl, act in (controller(own_windows=broken), blind):
        t = run(ctrl, hold("point"), 0.0, 0.3)
        fist_click(ctrl, t)
        assert presses(act) == 0


def test_a_gesture_is_never_a_yes():
    """Nothing a gesture can do approves anything: the actions it may call have no approve/confirm,
    and the controller never touches anything else on the actions object."""
    proto = {n for n in vars(g.GestureActions) if not n.startswith("_")}
    assert proto == set(g.ACTION_NAMES)
    for name in proto:
        assert not any(w in name.lower() for w in ("approve", "confirm", "yes", "allow", "accept", "answer"))

    touched = set()

    class Spy(FakeActions):
        def __getattribute__(self, name):
            if not name.startswith("_") and name not in ("calls", "queries", "pos", "rect", "names", "of"):
                touched.add(name)
            return object.__getattribute__(self, name)

    for state in ("idle", "confirm", "listening", "speaking"):
        ctrl, act = controller(actions=Spy(), state=lambda s=state: s)
        every_gesture(ctrl)
    assert touched <= set(g.ACTION_NAMES)


def test_a_failing_action_does_not_break_the_loop():
    class Boom(FakeActions):
        def move_cursor(self, x, y):
            raise OSError("nope")
    ctrl, act = controller(actions=Boom())
    t = run(ctrl, hold("point"), 0.0, 0.4)
    fist_click(ctrl, t)
    assert act.names() == ["mouse_down", "mouse_up"]


# ------------------------------------------------------------------------------------------------
# pointer() and hand_outline()
# ------------------------------------------------------------------------------------------------
def test_pointer_is_where_the_cursor_was_sent():
    ctrl, act = controller()
    t = run(ctrl, hold("point", cx=0.4), 0.0, 0.6)
    last = act.of("move_cursor")[-1]
    assert ctrl.pointer() == (last[1], last[2])
    run(ctrl, lambda r: None, t, 3.0)                    # hand gone a while: stale
    assert ctrl.pointer() is None


def test_pointer_needs_pointing_on():
    ctrl, act = controller(FakePrefs(gesture_on=["click", "palm"]))
    run(ctrl, hold("point"), 0.0, 0.6)
    assert ctrl.pointer() is None and act.calls == []


def test_hand_outline_in_screen_pixels():
    ctrl, _ = controller()
    assert ctrl.hand_outline() is None
    t = run(ctrl, hold("palm"), 0.0, 0.2)
    pts = ctrl.hand_outline()
    assert len(pts) == 21 and all(isinstance(p[0], int) and isinstance(p[1], int) for p in pts)
    assert all(max(a, b) < 21 for a, b in g.HAND_CONNECTIONS)
    run(ctrl, lambda r: None, t, 1.0)
    assert ctrl.hand_outline() is None


def test_last_reports_the_last_gesture():
    ctrl, _ = controller()
    run(ctrl, lambda r: make_hand("palm", cx=0.5 + 0.06 * math.sin(2 * math.pi * 2.5 * r)), 0.0, 2.0)
    assert ctrl.last()["gesture"] == "wave"


# ------------------------------------------------------------------------------------------------
# The model file
# ------------------------------------------------------------------------------------------------
DATA = b"pretend hand model " * 100


def _model(tmp_path, data=DATA, served=None, **kw):
    fetched = []

    def fetch(url, dest, progress):
        fetched.append(url)
        body = served if served is not None else data
        dest.write_bytes(body)
        progress(len(body))
    m = g.HandModel(tmp_path / "models", fetch=fetch, sha256=hashlib.sha256(data).hexdigest(),
                    size=len(data), **kw)
    return m, fetched


def test_model_pins_are_set():
    assert g.MODEL_URL.startswith("https://storage.googleapis.com/mediapipe-models/hand_landmarker/")
    assert g.MODEL_URL.endswith("/hand_landmarker.task")
    assert len(g.MODEL_SHA256) == 64 and int(g.MODEL_SHA256, 16)
    assert g.MODEL_SIZE == 7_819_105


def test_model_default_folder_follows_the_data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path / "data"))
    assert g.HandModel().path == tmp_path / "data" / "models" / "hand_landmarker.task"


def test_model_download_checks_the_hash(tmp_path):
    m, fetched = _model(tmp_path)
    assert not m.ready()
    assert m.download() is True
    assert m.ready() and m.path.read_bytes() == DATA
    assert not m.path.with_name(m.path.name + ".part").exists()
    assert m.download() is True and len(fetched) == 1          # already here: not fetched again
    assert m.status() == {"ready": True, "downloading": False}


def test_model_with_a_bad_hash_is_thrown_away(tmp_path):
    m, _ = _model(tmp_path, served=b"x" * len(DATA))             # right size, wrong bytes
    assert m.download() is False
    assert "checksum" in m.error
    assert not m.path.exists() and not m.path.with_name(m.path.name + ".part").exists()
    assert not m.ready()


def test_model_with_a_bad_size_is_thrown_away(tmp_path):
    m, _ = _model(tmp_path, served=DATA + b"extra")
    assert m.download() is False and not m.path.exists()


def test_model_fetch_failure(tmp_path):
    def fetch(url, dest, progress):
        dest.write_bytes(b"half")
        raise OSError("offline")
    m = g.HandModel(tmp_path, fetch=fetch, sha256="0" * 64, size=10)
    assert m.download() is False
    assert "internet" in m.error
    assert not list(tmp_path.iterdir())
    assert m.status()["ready"] is False


def test_model_already_on_disk_is_used(tmp_path):
    m, fetched = _model(tmp_path)
    m.folder.mkdir(parents=True)
    m.path.write_bytes(DATA)
    assert m.ready() and m.download() and fetched == []


def test_model_background_download(tmp_path):
    m, fetched = _model(tmp_path)
    m.start_download()
    m._thread.join(5)
    assert m.ready() and len(fetched) == 1
    m.start_download()
    assert len(fetched) == 1


# ------------------------------------------------------------------------------------------------
# The tracker (fake detector: the model is never loaded)
# ------------------------------------------------------------------------------------------------
class FakeDetector:
    def __init__(self, label="Left", n=1):
        self.label, self.n, self.stamps, self.images = label, n, [], []

    def detect_for_video(self, image, ts):
        self.stamps.append(ts)
        self.images.append(type(image).__name__)
        lms = [SimpleNamespace(x=0.01 * i, y=0.02 * i, z=0.0) for i in range(21)]
        return SimpleNamespace(hand_landmarks=[lms] * self.n,
                               handedness=[[SimpleNamespace(category_name=self.label, score=0.9)]] * self.n)


FRAME = np.zeros((48, 64, 3), np.uint8)


def test_tracker_turns_results_into_hands():
    det = FakeDetector("Left")
    tr = g.HandTracker(detector=det, make_image=lambda f: "img")
    hands = tr.process(FRAME, 1000)
    assert len(hands) == 1
    h = hands[0]
    assert len(h.landmarks) == 21 and h.landmarks[3] == (0.03, 0.06, 0.0)
    assert h.handedness == "Right"           # unmirrored webcam: MediaPipe's label is the other hand
    assert h.score == pytest.approx(0.9)
    tr2 = g.HandTracker(detector=FakeDetector("Left"), frame_mirrored=True, make_image=lambda f: "img")
    assert tr2.process(FRAME, 1000)[0].handedness == "Left"


def test_tracker_timestamps_always_rise():
    det = FakeDetector()
    tr = g.HandTracker(detector=det, make_image=lambda f: "img")
    for ts in (1000, 1000, 990, 1033.7):
        tr.process(FRAME, ts)
    assert det.stamps == [1000, 1001, 1002, 1033]


def test_tracker_ignores_bad_frames():
    det = FakeDetector()
    tr = g.HandTracker(detector=det, make_image=lambda f: "img")
    assert tr.process(np.zeros((48, 64), np.uint8), 1) == []
    assert tr.process(None, 2) == []
    assert det.stamps == []


def test_tracker_without_the_model_starts_the_download():
    class NoModel:
        started = 0
        path = "nowhere"

        def ready(self):
            return False

        def start_download(self):
            NoModel.started += 1
    tr = g.HandTracker(model=NoModel(), make_image=lambda f: "img")
    with pytest.raises(g.ModelNotReady):
        tr.process(FRAME, 1)
    assert NoModel.started == 1


def test_hands_from_an_empty_result():
    assert g.hands_from_result(SimpleNamespace(hand_landmarks=[], handedness=[])) == []
    assert g.hands_from_result(None) == []


# ------------------------------------------------------------------------------------------------
# The camera subscriber
# ------------------------------------------------------------------------------------------------
class FakeTracker:
    def __init__(self, hands=None, exc=None):
        self.calls, self.hands, self.exc = [], hands or [], exc

    def process(self, frame, t_ms):
        self.calls.append(t_ms)
        if self.exc:
            raise self.exc
        return self.hands


def test_engine_does_not_even_track_when_off():
    p = FakePrefs(gestures=False)
    ctrl, act = controller(p)
    tr = FakeTracker([make_hand("point")])
    eng = g.GestureEngine(ctrl, tr)
    for i in range(30):
        eng.on_frame(FRAME, i / 30)
    assert tr.calls == [] and act.calls == []


def test_engine_feeds_the_controller_and_keeps_no_frame():
    ctrl, act = controller()
    tr = FakeTracker([make_hand("point")])
    eng = g.GestureEngine(ctrl, tr)
    frame = np.zeros((48, 64, 3), np.uint8)
    before = sys.getrefcount(frame)
    for i in range(20):
        eng(frame, 10 + i / 30)
    assert sys.getrefcount(frame) == before
    assert tr.calls[0] == 10000 and len(tr.calls) == 20
    assert act.of("move_cursor")


def test_engine_survives_a_missing_model_and_tracker_errors():
    ctrl, act = controller()
    for exc in (g.ModelNotReady("x"), RuntimeError("boom")):
        eng = g.GestureEngine(ctrl, FakeTracker(exc=exc))
        eng.on_frame(FRAME, 1.0)
        eng.on_frame(FRAME, 1.1)
    assert act.calls == []


def test_engine_skips_frames_while_busy():
    ctrl, _ = controller()
    tr = FakeTracker()
    eng = g.GestureEngine(ctrl, tr)
    eng._busy.acquire()
    try:
        eng.on_frame(FRAME, 1.0)
    finally:
        eng._busy.release()
    assert tr.calls == []


# ------------------------------------------------------------------------------------------------
# The Windows actions, against a fake user32 (no real input is ever sent)
# ------------------------------------------------------------------------------------------------
class FakeUser32:
    def __init__(self, owner_pid=1234, cls="Notepad", zoomed=False):
        self.calls, self.inputs = [], []
        self.cursor = (500, 400)
        self.owner_pid, self.cls, self.zoomed = owner_pid, cls, zoomed

    def SetCursorPos(self, x, y):
        self.calls.append(("SetCursorPos", x, y))
        return 1

    def SendInput(self, n, arr, size):
        assert size == ctypes.sizeof(INPUT)
        for i in arr[:n]:
            self.inputs.append(("key", i.ki.wVk, i.ki.dwFlags) if i.type == 1 else ("mouse", i.mi.dwFlags))
        return n

    def GetCursorPos(self, ref):
        ref._obj.x, ref._obj.y = self.cursor
        return 1

    def GetSystemMetrics(self, i):
        return (2560, 1440)[i]

    def WindowFromPoint(self, pt):
        self.calls.append(("WindowFromPoint", pt.x, pt.y))
        return 11

    def GetAncestor(self, hwnd, flag):
        return 22

    def GetWindowThreadProcessId(self, hwnd, ref):
        ref._obj.value = self.owner_pid
        return 7

    def GetClassNameW(self, hwnd, buf, n):
        buf.value = self.cls
        return len(self.cls)

    def IsZoomed(self, hwnd):
        return self.zoomed

    def GetWindowRect(self, hwnd, ref):
        r = ref._obj
        r.left, r.top, r.right, r.bottom = 100, 50, 900, 650
        return 1

    def SetWindowPos(self, *args):
        self.calls.append(("SetWindowPos", *args))
        return 1


def _win(**kw):
    u = FakeUser32(**kw)
    return WindowsActions(user32=u, pid=999), u


@pytest.mark.skipif(__import__("jarvis.gesture_actions").gesture_actions.wintypes is None,
                    reason="Windows mouse code: needs ctypes.wintypes")
def test_windows_cursor_and_screen():
    a, u = _win()
    a.move_cursor(12.6, 30)
    assert u.calls == [("SetCursorPos", 12, 30)]
    assert a.cursor_pos() == (500, 400)
    assert a.screen_rect() == (0, 0, 2560, 1440)


@pytest.mark.skipif(__import__("jarvis.gesture_actions").gesture_actions.wintypes is None,
                    reason="Windows mouse code: needs ctypes.wintypes")
def test_windows_press_and_release_never_stick_or_double():
    a, u = _win()
    a.mouse_up()                                          # nothing held: nothing sent
    a.mouse_down()
    a.mouse_down()                                        # already held: not pressed twice
    assert u.inputs == [("mouse", 0x2)]
    a.mouse_up()
    a.mouse_up()
    assert u.inputs == [("mouse", 0x2), ("mouse", 0x4)]


@pytest.mark.skipif(__import__("jarvis.gesture_actions").gesture_actions.wintypes is None,
                    reason="Windows mouse code: needs ctypes.wintypes")
def test_windows_scroll_stays_in_the_window_it_started_in():
    a, u = _win()
    clock = [100.0]
    a.clock = lambda: clock[0]
    win = [22]
    u.GetAncestor = lambda hwnd, flag: win[0]
    sent = []
    a._send = lambda inputs: sent.extend(inputs)
    a.scroll(1)
    clock[0] += 0.1
    win[0] = 33                                         # another window slid under the pointer
    a.scroll(1)
    clock[0] += 0.3
    a.scroll(1)
    assert len(sent) == 1                               # stopped for the rest of that run
    clock[0] += 1.0
    a.scroll(1)                                         # a new run later: the new window is fine
    assert len(sent) == 2


@pytest.mark.skipif(__import__("jarvis.gesture_actions").gesture_actions.wintypes is None,
                    reason="Windows mouse code: needs ctypes.wintypes")
def test_windows_scroll_uses_the_wheel():
    a, u = _win()
    sent = []
    a._send = lambda inputs: sent.extend((i.mi.dwFlags, ctypes.c_int32(i.mi.mouseData).value) for i in inputs)
    a.scroll(2)
    a.scroll(-1)
    a.scroll(0)
    a.scroll(99)
    assert sent == [(0x800, 240), (0x800, -120), (0x800, 1200)]


@pytest.mark.skipif(__import__("jarvis.gesture_actions").gesture_actions.wintypes is None,
                    reason="Windows mouse code: needs ctypes.wintypes")
def test_windows_media_key():
    a, u = _win()
    a.pause_media()
    assert u.inputs == [("key", 0xB3, 1), ("key", 0xB3, 3)]


@pytest.mark.skipif(__import__("jarvis.gesture_actions").gesture_actions.wintypes is None,
                    reason="Windows mouse code: needs ctypes.wintypes")
def test_windows_wake_and_hush_use_the_apps_callbacks():
    seen = []
    a = WindowsActions(user32=FakeUser32(), wake=lambda: seen.append("wake"),
                       stop_speaking=lambda: seen.append("hush"))
    a.wake()
    a.stop_speaking()
    assert seen == ["wake", "hush"]
    WindowsActions(user32=FakeUser32()).wake()            # no callback: nothing happens


def test_windows_actions_satisfy_the_protocol():
    for name in g.ACTION_NAMES:
        assert callable(getattr(WindowsActions, name))


# ------------------------------------------------------------------------------------------------
# Battery: how often the camera looks
# ------------------------------------------------------------------------------------------------
def test_the_camera_looks_slowly_until_a_hand_shows_up():
    ctrl, act = controller()
    plugged, unplugged = (lambda: False), (lambda: True)
    assert controller(FakePrefs(gestures=False))[0].wanted_fps(0.0, plugged) is None   # off: not its call
    assert ctrl.wanted_fps(0.0, plugged) == g.IDLE_FPS                  # nobody there: a few looks a second
    t = run(ctrl, hold("point"), 0.0, 0.3)
    assert ctrl.wanted_fps(t, plugged) == g.ACTIVE_FPS                  # a hand: full speed
    assert ctrl.wanted_fps(t, unplugged) == g.BATTERY_FPS               # ...but gentler on battery
    t = run(ctrl, lambda r: None, t, 0.5)
    assert ctrl.wanted_fps(t, plugged) == g.ACTIVE_FPS                  # a moment out of view: stays quick
    assert ctrl.wanted_fps(t + g.ACTIVE_FOR + 0.1, plugged) == g.IDLE_FPS
    assert g.IDLE_FPS >= 4                                              # presence checks 4 times a second


def test_the_camera_follows_the_rate_it_is_given():
    from jarvis.camera import Camera, FPS, GESTURE_FPS
    from jarvis.prefs import DEFAULTS

    class P:
        def get(self, k): return DEFAULTS.get(k)
        def watch(self, fn): pass
    cam = Camera(P())
    assert cam._fps_now() == FPS
    cam.rate = lambda: None
    assert cam._fps_now() == FPS
    cam.rate = lambda: 5.0
    assert cam._fps_now() == 5.0
    cam.rate = lambda: 999
    assert cam._fps_now() == GESTURE_FPS
    def boom(): raise RuntimeError("x")
    cam.rate = boom
    assert cam._fps_now() == FPS
