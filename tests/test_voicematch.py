"""voice-match: measuring a reference clip and tuning JARVIS's stock voice (no network needed)."""
import numpy as np
import pytest

from jarvis import voicematch as vm


def voiced(f0, seconds=3.0, sr=vm.SR):
    """A buzzy vowel-like tone at pitch f0 (harmonics with falling strength), with syllable-ish bursts."""
    t = np.arange(int(sr * seconds)) / sr
    x = sum(np.sin(2 * np.pi * f0 * k * t) / k for k in range(1, 15))
    bursts = 0.5 + 0.5 * np.sign(np.sin(2 * np.pi * 4 * t))
    return (0.2 * x / np.abs(x).max() * bursts).astype(np.float32)


@pytest.mark.parametrize("f0", [90, 120, 180])
def test_pitch_is_measured(f0):
    est = np.median(vm.pitch_track(voiced(f0)))
    assert abs(est - f0) / f0 < 0.03


def test_tone_colour_profile_sees_a_treble_boost():
    a = voiced(120)
    boosted = vm.apply_eq((a * 32767).astype(np.int16), vm.SR, "125:-4,250:-2,2000:+3,4000:+6,6000:+6")
    plain, bright = vm.band_profile(a), vm.band_profile(boosted.astype(np.float32) / 32768)
    assert bright[-1] - plain[-1] > 4 and bright[0] - plain[0] < -2


def test_eq_text_round_trip_and_limits():
    s = vm.format_eq([1.0, -2.5, 0, 0, 0, 0, 3, 6])
    assert s.startswith("125:+1.0,250:-2.5")
    assert vm.parse_eq("100:+30, junk, 2000:-3") == [(100.0, 12.0), (2000.0, -3.0)]   # clamped, junk skipped


def test_eq_never_clips_and_is_a_no_op_when_unset():
    loud = (np.sin(np.linspace(0, 2000, 24000)) * 32000).astype(np.int16)
    assert vm.apply_eq(loud, 24000, None) is loud
    out = vm.apply_eq(loud, 24000, "125:+12,6000:+12")
    assert out.dtype == np.int16 and np.abs(out.astype(np.int32)).max() <= 32767 * 0.99


def test_plan_moves_the_voice_towards_the_reference_within_natural_limits():
    base = vm.Profile(f0=130, f0_spread=10, wpm=400, bands=[0] * 8)
    m = vm.plan(vm.Profile(f0=110, f0_spread=8, wpm=360, bands=[2, 1, 0, 0, 0, 0, -1, -2]), "v", base)
    assert m.pitch_hz == -20 and m.rate_pct == -10 and m.eq[0] == 2.0
    extreme = vm.plan(vm.Profile(f0=60, f0_spread=8, wpm=100, bands=[20] + [0] * 7), "v", base)
    assert extreme.pitch_hz == -25 and extreme.rate_pct == -30 and extreme.eq[0] == 6.0
    assert m.settings()["JARVIS_VOICE_RATE"] == "-10%" and m.settings()["JARVIS_VOICE_PITCH"] == "-20Hz"


def test_syllables():
    # A rough count is enough: the same counter is used for the clip and for the stock voices.
    assert [vm.syllables(w) for w in ("sir", "assignment", "chemistry", "reminder", "make", "41")] == [1, 3, 3, 3, 1, 2]


def test_load_audio_decodes_files_on_windows(tmp_path):
    """faster-whisper's decode_audio crashes with the installed PyAV ('metadata_errors')."""
    from scipy.io import wavfile
    p = tmp_path / "clip.wav"
    wavfile.write(p, 44100, (voiced(120, 2.0, 44100) * 32767).astype(np.int16))
    a = vm.load_audio(str(p))
    assert abs(len(a) / vm.SR - 2.0) < 0.05 and a.dtype == np.float32
    assert abs(len(vm.load_audio(str(p), start=0.5, end=1.5)) / vm.SR - 1.0) < 0.05


def test_file_without_sound_is_explained(tmp_path):
    p = tmp_path / "notes.txt"
    p.write_text("not audio", encoding="utf-8")
    with pytest.raises(Exception):
        vm.load_audio(str(p))
