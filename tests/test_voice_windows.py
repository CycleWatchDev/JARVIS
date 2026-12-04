"""Stage 5: voice on Windows (no microphone, speakers or network needed)."""
import subprocess

import numpy as np
import pytest

from jarvis import voice

DEVICES = [
    {"index": 0, "name": "Microsoft Sound Mapper - Input", "api": "MME", "inputs": 2, "outputs": 0},
    {"index": 1, "name": "Microphone Array on SoundWire D", "api": "MME", "inputs": 2, "outputs": 0},
    {"index": 3, "name": "Speakers (Cirrus Logic XU (with", "api": "MME", "inputs": 0, "outputs": 8},
    {"index": 9, "name": "Microphone Array on SoundWire Device (Cirrus Logic XU)", "api": "Windows WASAPI",
     "inputs": 2, "outputs": 0},
    {"index": 15, "name": "Input (iPhone Hands-Free)", "api": "Windows WDM-KS", "inputs": 1, "outputs": 0},
]


def test_pick_device_by_name_or_number():
    assert voice.pick_device("", "input", DEVICES) is None              # Windows default
    assert voice.pick_device("microphone array", "input", DEVICES) == 1  # MME preferred (resamples)
    assert voice.pick_device("9", "input", DEVICES) == 9
    assert voice.pick_device("iphone", "input", DEVICES) == 15
    assert voice.pick_device("cirrus", "output", DEVICES) == 3
    assert voice.pick_device("speakers", "input", DEVICES) is None      # not a microphone
    assert voice.pick_device("3", "input", DEVICES) is None


def test_echo_of_jarvis_is_ignored_but_short_replies_pass():
    now = [100.0]
    e = voice.EchoFilter(clock=lambda: now[0])
    e.spoke("Good afternoon, sir. You have three things due this week.")
    assert e.is_echo("you have three things due this week")
    assert not e.is_echo("yes")                       # short replies always get through
    assert not e.is_echo("stop")
    assert not e.is_echo("what's due in biology tomorrow")
    now[0] += 30
    assert not e.is_echo("you have three things due this week")   # long after: it's the user


def test_spoken_answers():
    q = "I'd like to delete notes.txt. Do I have your permission?"
    assert voice.spoken_answer("Yes", q) is True
    assert voice.spoken_answer("yeah go ahead", q) is True
    assert voice.spoken_answer("no", q) is False
    assert voice.spoken_answer("yes, no wait", q) is False          # 'no' always wins
    assert voice.spoken_answer("hmm", q) is None


@pytest.mark.parametrize("desc", ["delete C:\\notes\\okay.txt", "run a PowerShell command: Get-Date",
                                  "send message in Gmail (to: coach@school.org)", "end a process: 42"])
def test_jarvis_hearing_its_own_question_never_approves(desc):
    """The mic can pick up the question JARVIS just asked; that must never count as a yes."""
    q = f"I'd like to {voice.speakable(desc)}. Do I have your permission?"
    e = voice.EchoFilter()
    e.spoke(q)
    assert voice.spoken_answer(q, q, e) is None
    assert voice.spoken_answer("do I have your permission", q, e) is None
    for fragment in q.replace(".", " ").split():                     # any one-word echo
        assert voice.spoken_answer(fragment, q, e) is not True


def test_yes_word_from_the_question_is_not_a_yes():
    q = "I'd like to delete okay.txt. Do I have your permission?"
    assert voice.spoken_answer("okay", q) is None                    # could be an echo of 'okay.txt'
    assert voice.spoken_answer("yes", q) is True


def test_audio_errors_explained():
    assert "No microphone found" in voice.explain_audio_error(Exception("Error querying device -1 Invalid device"))
    assert "busy or unavailable" in voice.explain_audio_error(Exception("[Errno -9985] Device unavailable"))


def test_model_download_has_a_time_limit(monkeypatch):
    calls = []

    def slow(*a, **k):
        calls.append(k.get("timeout"))
        raise subprocess.TimeoutExpired(a[0], k.get("timeout"))
    monkeypatch.setattr(subprocess, "run", slow)
    msgs = []
    assert voice.prefetch_models("base.en", timeout=5, log_=msgs.append) is False
    assert calls == [5, 5] and len(msgs) == 2                     # one clean retry, then give up


def test_windows_privacy_silence_detected():
    ears = voice.Ears.__new__(voice.Ears)
    ears.np, ears.rec_q, ears.frames_seen, ears.loudest = np, None, 0, 0
    import queue
    ears.wake_q = queue.Queue(maxsize=50)
    silent = np.zeros((voice.FRAME, 1), dtype=np.int16)
    for _ in range(30):
        ears._on_audio(silent, voice.FRAME, None, None)
    assert ears.mic_blocked
    quiet_room = silent.copy()
    quiet_room[5, 0] = -32768                                        # int16 edge case
    ears._on_audio(quiet_room, voice.FRAME, None, None)
    assert not ears.mic_blocked


def test_wake_threshold_above_near_miss():
    assert voice.WAKE_THRESHOLD > 0.47      # "Hey Travis" scored 0.47 with the real model
