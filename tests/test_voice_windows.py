"""Stage 5: voice on Windows (no microphone, speakers or network needed)."""
import subprocess
import sys
import types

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


class V:
    def __init__(self, name, id_=""):
        self.name, self.id, self.languages = name, id_ or name, []


def test_only_british_neural_voices(monkeypatch):
    monkeypatch.delenv("JARVIS_ALLOW_NON_BRITISH", raising=False)
    assert voice.british_voice("en-GB-ThomasNeural") == "en-GB-ThomasNeural"
    assert voice.british_voice("en-US-AndrewNeural") == "en-GB-RyanNeural"
    assert voice.british_voice("en-AU-WilliamMultilingualNeural") == "en-GB-RyanNeural"
    assert voice.british_voice("") == "en-GB-RyanNeural"
    monkeypatch.setenv("JARVIS_ALLOW_NON_BRITISH", "1")
    assert voice.british_voice("en-US-AndrewNeural") == "en-US-AndrewNeural"


def test_offline_voice_is_never_american():
    """This laptop only has David, Zira and Mark; the old hint matched 'English' and picked David."""
    us = [V("Microsoft David Desktop - English (United States)", r"HKEY\TTS_MS_EN-US_DAVID_11.0"),
          V("Microsoft Zira Desktop - English (United States)"), V("Microsoft Mark - English (United States)")]
    assert voice.pick_british_windows_voice(us) is None
    george = V("Microsoft George - English (United Kingdom)", r"HKEY\MSTTS_V110_enGB_GeorgeM")
    hazel = V("Microsoft Hazel Desktop - English (Great Britain)", r"HKEY\TTS_MS_EN-GB_HAZEL_11.0")
    assert voice.pick_british_windows_voice(us + [george]) is george
    assert voice.pick_british_windows_voice(us + [hazel, george], hint="george") is george


def test_speaker_falls_silent_rather_than_american(tmp_path, monkeypatch):
    import sys
    import types
    fake = types.SimpleNamespace(init=lambda: types.SimpleNamespace(
        getProperty=lambda k: [V("Microsoft David Desktop - English (United States)")]))
    monkeypatch.setitem(sys.modules, "pyttsx3", fake)
    sp = voice.Speaker(cache_dir=tmp_path)
    assert sp._speak_local("Hello") is False


def test_british_phrases_saved_for_offline(tmp_path):
    sp = voice.Speaker(cache_dir=tmp_path)
    assert sp._from_cache("Very well, I'll leave it.") is None
    sp.cache.mkdir(parents=True)
    np.save(sp._cache_path("Very well, I'll leave it."), np.ones(10, dtype=np.int16))
    pcm, sr = sp._from_cache("Very well, I'll leave it.")
    assert sr == 24000 and len(pcm) == 10
    sp.voice = "en-GB-ThomasNeural"                      # a different voice never reuses Ryan's audio
    assert sp._from_cache("Very well, I'll leave it.") is None


def test_voice_match_only_recommends_british(monkeypatch):
    from jarvis import voicematch as vm
    tried = []
    monkeypatch.setattr(vm, "synthesize", lambda v, *a, **k: tried.append(v) or np.zeros(10))
    monkeypatch.setattr(vm, "measure", lambda a, model=None: vm.Profile(120, 8, 400, [0] * 8, 10))
    target = vm.Profile(110, 8, 380, [0] * 8, 30)
    ranked = vm.best_match(target, voices=["en-US-AndrewNeural", "en-GB-ThomasNeural", "en-IE-ConnorNeural"],
                           log=lambda *a: None)
    assert tried == ["en-GB-ThomasNeural"] and [m.voice for m in ranked] == ["en-GB-ThomasNeural"]
    assert all(v.startswith("en-GB-") for v in vm.CANDIDATES)


def test_wake_threshold_above_near_miss():
    assert voice.WAKE_THRESHOLD > 0.47      # "Hey Travis" scored 0.47 with the real model


def test_voice_style_finishes_the_neural_voice_and_caches_separately(monkeypatch, tmp_path):
    sr = 24000
    raw = (0.3 * np.sin(2 * np.pi * 150 * np.arange(sr) / sr) * 32767).astype(np.int16)
    pcm_raw = np.concatenate([np.zeros(sr // 2, np.int16), raw, np.zeros(sr // 2, np.int16)])

    class Communicate:
        def __init__(self, *a, **k):
            pass

        async def stream(self):
            yield {"type": "audio", "data": b"mp3"}

    monkeypatch.setitem(sys.modules, "edge_tts", types.SimpleNamespace(Communicate=Communicate))
    monkeypatch.setitem(sys.modules, "miniaudio", types.SimpleNamespace(
        SampleFormat=types.SimpleNamespace(SIGNED16=1),
        decode=lambda *a, **k: types.SimpleNamespace(samples=pcm_raw.tobytes())))
    monkeypatch.delenv("JARVIS_VOICE_STYLE", raising=False)
    plain = voice.Speaker(cache_dir=tmp_path)
    assert plain.style == "" and np.array_equal(plain._synth_neural("Good evening, sir.")[0], pcm_raw)

    monkeypatch.setenv("JARVIS_VOICE_STYLE", "Crisp")
    styled = voice.Speaker(cache_dir=tmp_path)
    assert styled._cache_path("Good evening, sir.") != plain._cache_path("Good evening, sir.")
    out, _ = styled._synth_neural("Good evening, sir.")
    assert len(out) < len(pcm_raw)                       # finished: the long silences were trimmed

    monkeypatch.setenv("JARVIS_VOICE_STYLE", "robot")    # unknown style: the plain voice, not an error
    assert np.array_equal(voice.Speaker(cache_dir=tmp_path / "x")._synth_neural("Hi.")[0], pcm_raw)


def test_echo_filter_lets_the_user_pick_an_option_jarvis_offered():
    """Regression: 'play the top one' was thrown away as an echo of 'Shall I play the top one...'."""
    now = [100.0]
    e = voice.EchoFilter(clock=lambda: now[0])
    e.spoke("I've opened a YouTube search for day trading for beginners, sir. It's the results page, "
            "not a video yet. Shall I play the top one, or would you like to pick?")
    now[0] += 3
    assert not e.is_echo("play the top one")
    assert not e.is_echo("You play the top one.")          # Whisper often adds a stray 'You'
    assert not e.is_echo("Play the top day trading video.")
    assert e.is_echo("shall I play the top one or would you like to pick")   # the real echo
    assert e.is_echo("it's the results page not a video yet")


def test_echo_window_is_short():
    now = [100.0]
    e = voice.EchoFilter(clock=lambda: now[0])
    e.spoke("You have three things due this week.")
    now[0] += 13
    assert not e.is_echo("you have three things due this week")


def test_end_of_speech_pause_is_snappy_and_configurable(monkeypatch):
    assert voice.END_SILENCE == 0.7
    monkeypatch.setenv("JARVIS_END_SILENCE", "1.1")
    assert voice._float_env("JARVIS_END_SILENCE", 0.7, 0.4, 2.0) == 1.1
    monkeypatch.setenv("JARVIS_END_SILENCE", "0.05")
    assert voice._float_env("JARVIS_END_SILENCE", 0.7, 0.4, 2.0) == 0.4      # never cuts people off
    monkeypatch.setenv("JARVIS_END_SILENCE", "soon")
    assert voice._float_env("JARVIS_END_SILENCE", 0.7, 0.4, 2.0) == 0.7
