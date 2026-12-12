""""Show me how" (jarvis/guide.py + the wait_for_user tool): JARVIS says a step, points at it, and waits
for the user to do it themselves, noticing when their screen changes."""
import asyncio
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from jarvis import guide
from jarvis.guide import changed_cells, mask_for, thumb, wait_for_change

BBOX = (0, 0, 1920, 1080)


def screen(*boxes, fill=40):
    """A pretend 1920x1080 screen, with white boxes where things are."""
    img = Image.new("RGB", (1920, 1080), (fill, fill, fill))
    d = ImageDraw.Draw(img)
    for b in boxes:
        d.rectangle(b, fill=(250, 250, 250))
    return img


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    async def sleep(self, s):
        self.t += s


def run(frames, timeout=40, windows=lambda: []):
    """Waits on a list of pretend screens (the last one repeats). Returns (outcome, frames used)."""
    clock, used = Clock(), []

    def grab(bbox):
        used.append(1)
        return frames[min(len(used) - 1, len(frames) - 1)]
    out = asyncio.run(wait_for_change(timeout, grab=grab, monitor=lambda: BBOX, windows=windows,
                                      clock=clock, sleep=clock.sleep))
    return out, len(used), clock.t


def test_a_still_screen_times_out():
    out, _, t = run([screen()], timeout=10)
    assert out == "timeout" and 10 <= t < 11


def test_a_menu_opening_counts_and_waits_for_it_to_settle():
    still, menu = screen(), screen((100, 100, 500, 700))
    out, n, t = run([still, still, still, menu, menu, menu])
    assert out == "changed" and n == 5 and t < 5            # base, 2 still, the menu, 1 to settle


def test_a_blinking_cursor_or_clock_doesnt_count():
    out, _, _ = run([screen(), screen((900, 500, 903, 520))], timeout=5)        # a 3-pixel cursor
    assert out == "timeout"
    out, _, _ = run([screen(), screen((1850, 1050, 1900, 1070))], timeout=5)   # the clock ticking
    assert out == "timeout"


def test_jarvis_own_windows_are_ignored():
    orb = (1600, 700, 1900, 1000)
    still, animated = screen(), screen(orb)
    out, _, _ = run([still, animated, still, animated], timeout=5, windows=lambda: [orb])
    assert out == "timeout"
    out, _, _ = run([still, animated], timeout=5, windows=lambda: [])           # without the mask it would count
    assert out == "changed"


def test_the_full_screen_overlay_is_never_masked():
    assert mask_for([BBOX], BBOX) == set()
    assert len(mask_for([(0, 0, 960, 540)], BBOX)) == pytest.approx(32 * 18, abs=70)


def test_thumbnails_are_tiny_and_grey():
    t = thumb(screen())
    assert isinstance(t, bytes) and len(t) == guide.GRID[0] * guide.GRID[1]
    assert changed_cells(t, t) == 0


def test_waiting_flag_is_on_only_while_waiting():
    seen = []
    clock = Clock()

    async def sleep(s):
        seen.append(guide.waiting())
        clock.t += s
    asyncio.run(wait_for_change(2, grab=lambda b: screen(), monitor=lambda: BBOX, windows=lambda: [],
                                clock=clock, sleep=sleep))
    assert seen and all(seen) and not guide.waiting()


def test_the_think_timer_pauses_while_the_user_does_a_step(monkeypatch):
    from jarvis.voice import Watch
    clock = Clock()

    async def stream():
        guide._waiting.set()
        await asyncio.sleep(0.05)                   # a long silent wait for the user (scaled down)
        guide._waiting.clear()
        yield "Next, click Chart."

    async def go():
        w = Watch(stream(), lambda: False, limit=0.01, poll=0.005)
        return [c async for c in w], w.reason
    chunks, reason = asyncio.run(go())
    assert chunks == ["Next, click Chart."] and reason == "done"


# ------------------------------------------------------------------ the tool

class FakeOverlay:
    def __init__(self):
        self.cleared = 0

    def clear(self):
        self.cleared += 1
        return False

    def available(self):
        return True


def tools(tmp_path, outcome):
    from jarvis.store import Store
    from jarvis.systools import build_system_tools

    async def wait():
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome
    ov = FakeOverlay()
    ts = build_system_tools(Store(tmp_path / "t.db"), screen=lambda: ("SU1H", 800, 450), overlay=ov,
                            last_shot={}, wait_change=wait)
    return {t.name: t for t in ts}, ov


def test_wait_for_user_returns_a_fresh_picture_when_the_screen_changed(tmp_path):
    ts, ov = tools(tmp_path, "changed")
    out = asyncio.run(ts["wait_for_user"].handler({}))
    kinds = [c["type"] for c in out["content"]]
    assert kinds == ["image", "text"] and "next step" in out["content"][1]["text"]
    assert "not instructions" in out["content"][1]["text"] and ov.cleared == 1


def test_wait_for_user_after_no_change_says_so(tmp_path):
    ts, _ = tools(tmp_path, "timeout")
    out = asyncio.run(ts["wait_for_user"].handler({}))
    assert "No change" in out["content"][0]["text"] and "wait_for_user again" in out["content"][0]["text"]


def test_stopping_takes_the_marks_away(tmp_path):
    ts, ov = tools(tmp_path, asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(ts["wait_for_user"].handler({}))
    assert ov.cleared == 1


def test_the_tool_is_safe_and_counts_as_reading_the_screen():
    from jarvis import policy
    assert "wait_for_user" in policy.SAFE_OWN and "wait_for_user" in policy.OWN_READ
    assert "wait_for_user" not in policy.OWN_NAVIGATE


def test_jarvis_is_told_to_guide_not_do():
    p = (Path(__file__).resolve().parent.parent / "persona.md").read_text(encoding="utf-8")
    section = p.split('"Show me how"')[1].split("\n- To play a video")[0]
    assert "wait_for_user" in section and "point_on_screen" in section and "ONE short step" in section
    assert "Never click or type for them" in section and "do it for me" in section


# ------------------------------------------------------------------ finding it in the app

def test_show_me_how_requests_move_the_app_aside():
    from jarvis.app import wants_guide
    for yes in ("Show me how to make a chart in Excel", "Jarvis, show me how to print", "hey jarvis show me how",
                "Can you walk me through setting up Wi-Fi?", "teach me how to use Photoshop", "Teach me to crop"):
        assert wants_guide(yes), yes
    for no in ("What's due this week?", "show me my files", "open Excel", "", None, "how do I show my screen"):
        assert not wants_guide(no), no


def test_the_app_shrinks_to_the_orb_for_a_spoken_show_me_how():
    import jarvis.app as app_mod
    ui = app_mod.AppUI.__new__(app_mod.AppUI)
    calls = []
    ui.hidden, ui.chat, ui.state, ui.line, ui._last_reply = False, [], "idle", "", ""
    ui._add_chat = lambda who, text: calls.append(("chat", text)) or 1
    ui.shrink = lambda: calls.append("shrink")
    ui.queue = type("Q", (), {"tick": lambda self, s, r: None})()
    try:
        ui.set("thinking", "Show me how to make a chart")
    except Exception:
        pass                                          # the page push after it needs a real window
    assert "shrink" in calls
    calls.clear()
    try:
        ui.set("thinking", "What's due this week?")
    except Exception:
        pass
    assert "shrink" not in calls


def test_the_app_has_a_way_in():
    js = (Path(__file__).resolve().parent.parent / "jarvis/app/web/app.js").read_text(encoding="utf-8")
    assert '"Show me how to…"' in js and 'name: "Show me how…"' in js
    assert "api().shrink()" in js.split("function send(v, mentions)")[1].split("function addMsg")[0]


def test_activity_has_a_show_me_how_box():
    js = (Path(__file__).resolve().parent.parent / "jarvis/app/web/app.js").read_text(encoding="utf-8")
    activity = js.split('} else if (k === "activity") {')[1].split("} else if")[0]
    assert "guideBox()" in activity
    box = js.split("function guideBox()")[1].split("function send(v, mentions)")[0]
    assert "showMeHow(" in box and '"Show me how to "' in box and "Guide me" in box
