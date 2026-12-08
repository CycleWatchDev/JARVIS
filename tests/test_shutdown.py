"""Stopping JARVIS leaves nothing behind, so starting it again works straight away.

A stopped JARVIS used to linger for minutes (threads left by the window, microphone and camera
libraries), still holding the webcam and the window engine, and the next start failed.
"""
from __future__ import annotations

import ast
import time
from pathlib import Path

from jarvis import camera as camera_mod
from jarvis.prefs import Prefs
from tests.test_app import ui  # noqa: F401  (the fake-window AppUI fixture)
from tests.test_presence_stage3 import make_camera, wait_for

ROOT = Path(__file__).resolve().parents[1]


def test_a_shut_down_camera_never_opens_again(tmp_path):
    opened = []
    prefs, cam, _ = make_camera(tmp_path, opened=opened)
    prefs.set("camera", True)
    assert wait_for(cam.running)
    cam.shutdown(wait=1.0)
    assert not cam.running() and cam.on is False
    n = len(opened)
    cam.start()
    cam.sync()
    prefs.set("gestures", True)                          # a late settings change during the shutdown
    time.sleep(0.05)
    assert len(opened) == n and not cam.running() and cam.on is False


def test_a_plain_stop_can_still_be_started_again(tmp_path):
    prefs, cam, _ = make_camera(tmp_path)
    prefs.set("camera", True)
    assert wait_for(cam.running)
    cam.stop()
    cam.start()
    assert wait_for(cam.running)
    cam.shutdown()


def test_closing_the_app_shuts_the_camera_for_good(ui):
    ui.close()
    assert ui.camera._shut is True
    ui.prefs.set("gestures", True)
    time.sleep(0.05)
    assert not ui.camera.running()


def test_a_closing_app_does_not_start_the_camera(ui, monkeypatch):
    calls = []
    monkeypatch.setattr(ui.camera, "sync", lambda: calls.append(1))
    ui.close()
    try:
        ui._started()
    except Exception:
        pass
    time.sleep(0.05)
    assert calls == []


def test_running_jarvis_ends_the_process_for_real():
    src = (ROOT / "jarvis" / "__main__.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    guard = [n for n in tree.body if isinstance(n, ast.If) and "__main__" in ast.unparse(n.test)]
    assert guard and "_end(main())" in ast.unparse(guard[0])
    end = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_end")
    body = ast.unparse(end)
    assert "os._exit" in body and "logging.shutdown" in body


def test_the_exit_code_is_kept(monkeypatch):
    import jarvis.__main__ as cli
    got = []
    monkeypatch.setattr(cli.os, "_exit", got.append)
    cli._end(0)
    cli._end(2)
    cli._end(None)
    cli._end("bad")
    assert got == [0, 2, 0, 1]
