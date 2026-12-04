import os
import subprocess
import sys
import textwrap

import pytest

from jarvis.instance import AlreadyRunning, SingleInstance

HOLD = textwrap.dedent("""
    import sys, time
    from jarvis.instance import SingleInstance
    lock = SingleInstance(sys.argv[1], sys.argv[2]).acquire()
    print("held", flush=True)
    time.sleep(30)
""")


def test_second_copy_is_refused_and_told_who_is_running(tmp_path):
    name = f"JARVIS-test-{tmp_path.name}"
    # the base interpreter, not the venv launcher (killing the launcher leaves its child holding the lock)
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))
    other = subprocess.Popen([getattr(sys, "_base_executable", sys.executable), "-c", HOLD, str(tmp_path), name], stdout=subprocess.PIPE, text=True, env=env)
    try:
        assert other.stdout.readline().strip() == "held"
        with pytest.raises(AlreadyRunning, match="already running"):
            SingleInstance(tmp_path, name).acquire()
    finally:
        other.kill()
        other.wait()
    # the lock dies with its process, even when killed: no stale lock to clean up
    SingleInstance(tmp_path, name).acquire().release()


def test_release_lets_the_next_copy_start(tmp_path):
    name = f"JARVIS-test2-{tmp_path.name}"
    with SingleInstance(tmp_path, name):
        assert (tmp_path / f"{name}.running").exists()
    with SingleInstance(tmp_path, name):
        pass


def test_voice_refuses_to_start_twice(monkeypatch, tmp_path, capsys):
    from jarvis import __main__ as cli
    from jarvis import instance
    monkeypatch.setenv("JARVIS_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(instance.SingleInstance, "acquire",
                        lambda self: (_ for _ in ()).throw(AlreadyRunning("JARVIS is already running.")))
    monkeypatch.setattr(cli, "run_voice", lambda *a: pytest.fail("a second JARVIS started"))
    assert cli.main(["voice", "--no-hud"]) == 2
    assert "already running" in capsys.readouterr().out
