"""The HUD's x hides it; it never shuts JARVIS down by accident (Stage 7 finding, 2026-12-04:
clicking the x quietly ended JARVIS, which looked like JARVIS dying on its own)."""
import pytest

tk = pytest.importorskip("tkinter")


@pytest.fixture
def hud():
    from jarvis.hud import HUD
    try:
        h = HUD()
    except tk.TclError as exc:
        pytest.skip(f"no display: {exc}")
    yield h
    h.close()


def pump(h, n=5):
    for _ in range(n):
        h.root.update()
        h._tick()


def test_x_hides_the_hud_and_jarvis_keeps_running(hud, capsys):
    hud.hide()
    pump(hud)
    assert hud.hidden and not hud.closed
    assert hud.root.state() == "withdrawn"
    assert "still running" in capsys.readouterr().out


def test_waking_jarvis_brings_the_hud_back(hud):
    hud.hide()
    pump(hud)
    hud.set("idle")
    pump(hud)
    assert hud.hidden                                   # idle alone doesn't pop it up
    hud.set("listening")
    pump(hud)
    assert not hud.hidden and hud.root.state() == "normal"


def test_shutdown_asks_first(hud, monkeypatch):
    from tkinter import messagebox
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: False)
    hud.ask_shutdown()
    assert not hud.closed and hud.stop_reason == ""
    monkeypatch.setattr(messagebox, "askyesno", lambda *a, **k: True)
    hud.ask_shutdown()
    assert hud.closed and hud.stop_reason == "shut down from the HUD"


def test_the_x_button_is_wired_to_hide_not_close(hud):
    buttons = [w for w in hud.root.winfo_children()
               if w.winfo_class() == "Button" and w.cget("text") == "x"]
    assert buttons and all(str(b.cget("command")).endswith("hide") for b in buttons)
