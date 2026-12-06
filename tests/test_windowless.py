"""No console windows for the programs JARVIS starts when it runs from its icon (pythonw)."""
import subprocess
import sys

import pytest

from jarvis import windowless as w


def test_flags_hide_the_window_but_respect_an_own_console():
    assert w.flags_for(0) == w.CREATE_NO_WINDOW
    assert w.flags_for(0x200) == 0x200 | w.CREATE_NO_WINDOW
    assert w.flags_for(w.CREATE_NEW_CONSOLE) == w.CREATE_NEW_CONSOLE
    assert w.flags_for(w.DETACHED_PROCESS) == w.DETACHED_PROCESS


def test_nothing_changes_when_jarvis_has_a_console(monkeypatch):
    monkeypatch.setattr(w, "_patched", False)
    monkeypatch.setattr(w, "has_console", lambda: True)
    before = subprocess.Popen.__init__
    assert w.hide_child_consoles() is False
    assert subprocess.Popen.__init__ is before


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_children_get_no_window_and_still_talk_through_pipes(monkeypatch):
    monkeypatch.setattr(w, "_patched", False)
    monkeypatch.setattr(subprocess.Popen, "__init__", subprocess.Popen.__init__)   # restored after
    seen = {}
    original = subprocess.Popen.__init__

    def spy(self, *a, **k):
        seen["flags"] = k.get("creationflags", 0)
        original(self, *a, **k)
    monkeypatch.setattr(subprocess.Popen, "__init__", spy)
    assert w.hide_child_consoles(force=True)
    out = subprocess.run([sys.executable, "-c", "print('hi')"], capture_output=True, text=True).stdout
    assert out.strip() == "hi" and seen["flags"] & w.CREATE_NO_WINDOW


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_the_claude_sdk_path_is_covered_too(monkeypatch):
    """The SDK starts claude.exe through anyio -> asyncio -> subprocess.Popen."""
    import asyncio
    monkeypatch.setattr(w, "_patched", False)
    monkeypatch.setattr(subprocess.Popen, "__init__", subprocess.Popen.__init__)
    seen = []
    original = subprocess.Popen.__init__

    def spy(self, *a, **k):
        seen.append(k.get("creationflags", 0))
        original(self, *a, **k)
    monkeypatch.setattr(subprocess.Popen, "__init__", spy)
    w.hide_child_consoles(force=True)

    async def go():
        import anyio
        p = await anyio.open_process([sys.executable, "-c", "print(1)"])
        await p.wait()
    asyncio.run(go())
    assert seen and all(f & w.CREATE_NO_WINDOW for f in seen)
