"""How clicking and scrolling feel: quick taps, slow cameras, dropped frames, a pinch that bends the
finger, long pages. Synthetic hands only (test_gestures_stage4's), no camera, no real mouse."""
import math
import random

from jarvis import gestures as g
from test_gestures_stage4 import FakeActions, FakePrefs, make_hand, run, hold, controller  # noqa: F401


def clicks(act):
    return len(act.of("mouse_down"))


def mouse(act):
    return [n for n in act.names() if n in ("mouse_down", "mouse_up")]


def feed_at(ctrl, frames, fps, t0=0.0, drop=0.0, rng=None):
    """Feeds a list of hands at `fps`, dropping a share of frames like a busy laptop does."""
    t = t0
    for h in frames:
        if not (rng and rng.random() < drop):
            ctrl.feed([h] if h is not None else [], t)
        t += 1.0 / fps
    return t


def bent_pinch(cx=0.5, cy=0.5, s=0.15):
    """A pinch that curls the index finger so far it reads as a fist on its own."""
    lm = [list(p) for p in make_hand("pinch", cx=cx, cy=cy, s=s).landmarks]
    for i, (px, py) in ((7, (-0.2, -0.3)), (8, (-0.15, -0.15)), (4, (-0.17, -0.12))):
        lm[i] = [cx + px * s, cy + py * s, 0.0]
    return g.Hand(tuple(tuple(p) for p in lm), "Right", 0.95)


# ============================================================================== clicking

def test_the_bent_pinch_really_reads_as_a_fist_alone():
    lm = bent_pinch().landmarks
    assert g.classify_pose(lm) == "fist" and g.pinching(lm)
    assert not g.pinching(make_hand("fist").landmarks)          # a real fist is not a pinch


def test_a_quick_two_frame_tap_clicks():
    ctrl, act = controller()
    point, pinch = make_hand("point"), make_hand("pinch")
    feed_at(ctrl, [point] * 15 + [pinch] * 2 + [point] * 10, fps=30)
    assert mouse(act) == ["mouse_down", "mouse_up"]


def test_a_one_frame_tap_clicks_when_the_camera_is_slow():
    for fps in (10, 12, 15, 20):
        ctrl, act = controller()
        point, pinch = make_hand("point"), make_hand("pinch")
        feed_at(ctrl, [point] * 10 + [pinch] + [point] * 8, fps=fps)
        assert mouse(act) == ["mouse_down", "mouse_up"], fps


def test_a_one_frame_flicker_at_full_speed_still_does_not_click():
    ctrl, act = controller()
    point, pinch = make_hand("point"), make_hand("pinch")
    feed_at(ctrl, [point] * 15 + [pinch] + [point] * 15, fps=30)
    assert clicks(act) == 0


def test_a_shallow_one_frame_touch_on_a_slow_camera_does_not_click():
    """The thumb only brushing the finger (gap just under the click line) needs a second frame."""
    ctrl, act = controller()
    point = make_hand("point")
    lm = [list(p) for p in make_hand("pinch").landmarks]
    scale = g.hand_scale(lm)
    tip = lm[g.INDEX_TIP]
    lm[g.THUMB_TIP] = [tip[0] + 0.95 * g.THUMB_CLOSE * scale, tip[1], 0.0]   # just under the line
    brush = g.Hand(tuple(tuple(p) for p in lm), "Right", 0.95)
    assert g.TAP_DEEP * g.THUMB_CLOSE < g.thumb_gap(brush.landmarks) < g.THUMB_CLOSE
    feed_at(ctrl, [point] * 10 + [brush] + [point] * 8, fps=12)
    assert clicks(act) == 0


def test_a_pinch_that_bends_the_finger_into_a_fist_shape_still_clicks():
    ctrl, act = controller()
    point = make_hand("point")
    feed_at(ctrl, [point] * 15 + [make_hand("pinch")] * 2 + [bent_pinch()] * 8 + [point] * 10, fps=30)
    assert mouse(act) == ["mouse_down", "mouse_up"]


def test_making_a_real_fist_after_pointing_never_clicks_or_drags():
    ctrl, act = controller()
    t = run(ctrl, hold("point"), 0.0, 0.5)
    t = run(ctrl, lambda r: make_hand("fist", cx=0.5 - 0.1 * r), t, 0.8)
    run(ctrl, hold("point"), t, 0.4)
    assert clicks(act) == 0 and ctrl.pose() == "point"


def test_taps_click_reliably_on_a_shaky_hand_slow_camera_and_dropped_frames():
    """200 tries: random camera speed (10-30 fps), 15% dropped frames, a shaky hand, taps of
    90-300 ms. Every tap clicks exactly once, and the pointing in between never clicks."""
    rng = random.Random(42)
    missed = doubled = seen_taps = 0
    for trial in range(200):
        fps = rng.uniform(10, 30)
        ctrl, act = controller()
        # pointing for a second first: a thumb never yet seen off the finger doesn't click (someone
        # who points with the thumb tucked), and a slow camera needs a few frames to see it off
        frames = [("p", make_hand("point", jitter=0.002, rng=rng)) for _ in range(int(fps * 0.4))]
        for _ in range(3):
            frames += [("p", make_hand("point", jitter=0.002, rng=rng)) for _ in range(int(fps * 0.6))]
            k = max(1, int(fps * rng.uniform(0.09, 0.3)))
            frames += [("T", make_hand("pinch", jitter=0.002, rng=rng)) for _ in range(k)]
        frames += [("p", make_hand("point", jitter=0.002, rng=rng)) for _ in range(int(fps * 0.6))]
        t, fed = 0.0, []
        for tag, h in frames:
            if rng.random() >= 0.15:                              # 15% of frames dropped
                ctrl.feed([h], t)
                fed.append(tag)
            t += 1.0 / fps
        want = len("".join(fed).replace("p", " ").split())      # taps the camera saw at all
        n = clicks(act)
        seen_taps += want
        missed += max(0, want - n)
        doubled += max(0, n - want)
        assert mouse(act)[-1:] in (["mouse_up"], [])            # never left holding the button
    assert doubled == 0
    assert seen_taps > 550 and missed == 0, f"{missed} of {seen_taps} taps missed"


def test_pointing_alone_on_a_shaky_hand_never_clicks():
    rng = random.Random(9)
    for fps in (12, 20, 30):
        ctrl, act = controller()
        frames = [make_hand("point", cx=0.5 + 0.1 * math.sin(i / 9), jitter=0.003, rng=rng)
                  for i in range(int(fps * 6))]
        feed_at(ctrl, frames, fps=fps, drop=0.1, rng=rng)
        assert clicks(act) == 0, fps


# ============================================================================== scrolling

def scrolled(act):
    return sum(c[1] for c in act.of("scroll"))


def test_scroll_steps_are_small_and_smooth():
    ctrl, act = controller()
    run(ctrl, lambda r: make_hand("two", cy=0.6 - 0.15 * min(r / 0.6, 1)), 0.0, 0.9)
    steps = [c[1] for c in act.of("scroll")]
    assert steps and all(0 < n <= g.SCROLL_MAX for n in steps)
    assert all(abs(n / g.SCROLL_QUANTUM - round(n / g.SCROLL_QUANTUM)) < 1e-9 for n in steps)
    assert max(steps) <= 1.0                                        # a slow move: no jumps
    assert len(steps) >= 10                                         # many small steps, not a few big ones


def test_a_quicker_stroke_scrolls_farther_than_a_slow_one():
    slow, a1 = controller()
    run(slow, lambda r: make_hand("two", cy=0.65 - 0.2 * min(r / 1.6, 1)), 0.0, 2.0)
    quick, a2 = controller()
    run(quick, lambda r: make_hand("two", cy=0.65 - 0.2 * min(max(r - 0.3, 0) / 0.3, 1)), 0.0, 1.0)
    assert scrolled(a2) > 1.4 * scrolled(a1) > 0


def test_holding_two_fingers_up_keeps_scrolling_and_coming_back_stops_it():
    ctrl, act = controller()
    t = run(ctrl, hold("two", cy=0.65), 0.0, 0.4)
    t = run(ctrl, lambda r: make_hand("two", cy=0.65 - 0.22 * min(r / 0.5, 1)), t, 0.5)
    after_move = scrolled(act)
    t = run(ctrl, hold("two", cy=0.43), t, 2.0)                    # held up there, still
    held = scrolled(act) - after_move
    assert held > 3 and all(c[1] > 0 for c in act.of("scroll"))    # kept going up, never down
    assert ctrl.last().get("held") is True
    t = run(ctrl, lambda r: make_hand("two", cy=0.43 + 0.22 * min(r / 0.6, 1)), t, 0.6)   # back
    before = scrolled(act)
    run(ctrl, hold("two", cy=0.65), t, 1.5)
    assert all(c[1] > 0 for c in act.of("scroll"))                 # coming back never scrolled down
    assert scrolled(act) - before < 0.3                            # and it stopped


def test_a_short_scroll_then_a_pause_does_not_keep_going():
    ctrl, act = controller()
    t = run(ctrl, hold("two", cy=0.6), 0.0, 0.4)
    t = run(ctrl, lambda r: make_hand("two", cy=0.6 - 0.08 * min(r / 0.4, 1)), t, 0.5)
    mid = scrolled(act)
    assert mid > 0
    run(ctrl, hold("two", cy=0.52), t, 2.5)                        # reading: hand stays put
    assert scrolled(act) - mid < 0.3


def test_keep_scrolling_down_too():
    ctrl, act = controller()
    t = run(ctrl, hold("two", cy=0.35), 0.0, 0.4)
    t = run(ctrl, lambda r: make_hand("two", cy=0.35 + 0.22 * min(r / 0.5, 1)), t, 0.5)
    run(ctrl, hold("two", cy=0.57), t, 2.0)
    assert scrolled(act) < -3 and all(c[1] < 0 for c in act.of("scroll"))


def test_relaxing_the_hand_ends_holding():
    ctrl, act = controller()
    t = run(ctrl, hold("two", cy=0.65), 0.0, 0.4)
    t = run(ctrl, lambda r: make_hand("two", cy=0.65 - 0.22 * min(r / 0.5, 1)), t, 0.5)
    t = run(ctrl, hold("two", cy=0.43), t, 1.2)
    n = len(act.of("scroll"))
    run(ctrl, hold("relaxed", cy=0.43), t, 1.5)
    assert len(act.of("scroll")) == n


def test_holding_still_jitter_never_scrolls():
    rng = random.Random(4)
    ctrl, act = controller()
    run(ctrl, lambda r: make_hand("two", jitter=0.003, rng=rng), 0.0, 4.0)
    assert act.calls == []


def test_keep_scrolling_is_blocked_while_jarvis_asks():
    state = {"s": "idle"}
    ctrl, act = controller(state=lambda: state["s"])
    t = run(ctrl, hold("two", cy=0.65), 0.0, 0.4)
    t = run(ctrl, lambda r: make_hand("two", cy=0.65 - 0.22 * min(r / 0.5, 1)), t, 0.5)
    t = run(ctrl, hold("two", cy=0.43), t, 1.0)
    state["s"] = "confirm"
    n = len(act.of("scroll"))
    run(ctrl, hold("two", cy=0.43), t, 1.5)
    assert len(act.of("scroll")) == n


# ============================================================================== where the hand sits
# A real camera check (2026-12-10) found taps missed while the hand was very close to the camera and
# cut off at the bottom of the picture: the tracker guessed the thumb short of the finger. The
# Gestures page now says how to move the hand.

def test_a_hand_well_in_the_picture_needs_no_hint():
    assert g.hand_fit(make_hand("point", cx=0.5, cy=0.5, s=0.15).landmarks) == ""


def test_too_close_cut_off_and_far_are_told_apart():
    assert g.hand_fit(make_hand("point", s=0.5).landmarks) == "close"
    assert g.hand_fit(make_hand("point", cy=0.92, s=0.15).landmarks) == "low"
    assert g.hand_fit(make_hand("point", cy=0.05, s=0.15).landmarks) == "high"
    assert g.hand_fit(make_hand("point", cx=0.03, s=0.15).landmarks) == "side"
    assert g.hand_fit(make_hand("point", s=0.04).landmarks) == "far"


def test_the_hint_needs_most_recent_frames_and_goes_away():
    ctrl, _ = controller()
    t = run(ctrl, hold("point", s=0.15), 0.0, 1.0)
    assert ctrl.fit() == ""
    odd = lambda tt: make_hand("point", s=0.5) if int(tt * 30) % 5 == 0 else make_hand("point", s=0.15)
    t = run(ctrl, odd, t, 1.0)
    assert ctrl.fit() == ""                       # a few odd frames don't show a hint
    t = run(ctrl, hold("point", s=0.5), t, 1.0)
    assert ctrl.fit() == "close"
    t = run(ctrl, lambda _t: None, t, 1.5)
    assert ctrl.fit() == ""                       # hand gone: nothing to fix
    run(ctrl, hold("point", cy=0.92, s=0.15), t, 1.0)
    assert ctrl.fit() == "low"


def test_the_gestures_page_has_words_for_every_hint():
    from pathlib import Path
    js = (Path(g.__file__).parent / "app" / "web" / "app.js").read_text(encoding="utf-8")
    words = js[js.index("const FIT_WORDS"):js.index("};", js.index("const FIT_WORDS"))]
    for kind in ("close", "low", "high", "side", "far"):
        assert f"\n    {kind}: " in words, kind
