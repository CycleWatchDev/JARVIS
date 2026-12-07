"""The HUD window must never sit invisibly over the screen.

pywebview shows and activates every *transparent* window when its page loads, even a hidden one. A
see-through, screen-sized, always-on-top HUD therefore covered everything: taps on the taskbar and
scrolling in the app stopped working, and redrawing it froze the laptop's graphics (black screens,
forced restarts). These tests keep it opaque, hidden until asked, and easy to get rid of."""
import re
import threading

from jarvis.app import WEB, AppUI

SRC = (WEB.parent / "__init__.py").read_text(encoding="utf-8")


def _hud_create_call() -> str:
    m = re.search(r'create_window\(\s*"J\.A\.R\.V\.I\.S\. HUD".*?\)\n', SRC, re.S)
    assert m, "the HUD window should still be created in AppUI"
    return m.group(0)


def test_the_hud_window_is_not_see_through_and_starts_small():
    call = _hud_create_call()
    assert "transparent=False" in call and "transparent=True" not in call
    w = int(re.search(r"width=(\d+)", call).group(1))
    h = int(re.search(r"height=(\d+)", call).group(1))
    assert w <= 640 and h <= 480                 # only hud_open makes it screen-sized
    assert "hidden=True" in call


class FakeWin:
    def __init__(self):
        self.hidden = 0

    def hide(self):
        self.hidden += 1


def _ui(open_now: bool) -> AppUI:
    ui = AppUI.__new__(AppUI)
    ui.hudwin, ui.hud_open_now = FakeWin(), open_now
    ui._ready = {"hud": threading.Event()}
    return ui


def test_a_hud_that_shows_itself_on_load_is_hidden_again():
    ui = _ui(open_now=False)
    ui._hud_loaded()
    assert ui._ready["hud"].is_set() and ui.hudwin.hidden == 1


def test_an_open_hud_is_left_open_when_it_reloads():
    ui = _ui(open_now=True)
    ui._hud_loaded()
    assert ui.hudwin.hidden == 0


def test_the_hud_page_is_opaque_and_closes_when_you_switch_away():
    css = (WEB / "hud.css").read_text(encoding="utf-8")
    assert not re.search(r"html, body \{[^}]*background: transparent", css)
    js = (WEB / "hud.js").read_text(encoding="utf-8")
    assert 'addEventListener("blur"' in js and '"pointerdown", askClose' in js and "Escape" in js
