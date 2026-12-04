"""`python -m jarvis voice-match <clip>`: tune JARVIS's voice to the *style* of a reference clip.

Measures the clip's pitch, pitch range, speaking pace and tone colour (long-term spectrum), then picks
the closest Microsoft neural voice and the pitch / rate / EQ settings that bring it closest. This is
style matching with a stock voice, not voice cloning: no model of anyone's voice is trained or copied.
"""
from __future__ import annotations

import asyncio
import math
import os
import re
from dataclasses import dataclass, field

import numpy as np

SR = 16000
# JARVIS is British: only British (en-GB) male neural voices are considered.
CANDIDATES = ["en-GB-RyanNeural", "en-GB-ThomasNeural"]


def british_candidates() -> list[str]:
    """Every British male neural voice the service offers today (falls back to the known two)."""
    try:
        import edge_tts
        found = [v["ShortName"] for v in asyncio.run(edge_tts.list_voices())
                 if v.get("Locale") == "en-GB" and v.get("Gender") == "Male"]
        return found or CANDIDATES
    except Exception:
        return CANDIDATES
# Band centres (Hz) for the tone-colour profile and EQ.
BANDS = [125, 250, 500, 1000, 2000, 3000, 4000, 6000]
SAMPLE_TEXT = ("Good evening, sir. I've finished reviewing your schedule for the week. You have a "
               "chemistry test on Thursday, and the history essay is due on Friday at midnight. "
               "Shall I set a reminder for tomorrow afternoon?")


@dataclass
class Profile:
    f0: float                      # median pitch, Hz
    f0_spread: float               # pitch range, semitones (10th-90th percentile)
    wpm: float                     # speaking pace, syllables per minute of talking
    bands: list[float] = field(default_factory=list)   # tone colour, dB per band (mean-removed)
    seconds: float = 0.0           # speech analysed

    def describe(self) -> str:
        return (f"pitch {self.f0:.0f} Hz (range {self.f0_spread:.1f} semitones), "
                f"pace {self.wpm:.0f} syllables/min, {self.seconds:.0f} s of speech")


# ---------------------------------------------------------------------------- measuring

def load_audio(path: str, start: float | None = None, end: float | None = None) -> np.ndarray:
    """Any audio or video file (mp4, mkv, mov, mp3, wav...) -> 16 kHz mono float32.
    Decodes with PyAV directly: faster-whisper's decode_audio passes an argument newer PyAV
    releases removed (TypeError: unexpected keyword 'metadata_errors')."""
    import av
    chunks = []
    with av.open(path) as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise ValueError(f"{os.path.basename(path)} has no sound track")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=SR)
        for frame in container.decode(stream):
            for out in resampler.resample(frame):
                chunks.append(out.to_ndarray().reshape(-1))
        for out in resampler.resample(None):
            chunks.append(out.to_ndarray().reshape(-1))
    a = (np.concatenate(chunks).astype(np.float32) / 32768.0) if chunks else np.zeros(0, np.float32)
    s = int((start or 0) * SR)
    e = int(end * SR) if end else len(a)
    return a[s:e].astype(np.float32)


def pitch_track(a: np.ndarray, sr: int = SR, fmin: float = 60, fmax: float = 400) -> np.ndarray:
    """Per-frame pitch (Hz) of voiced frames, by normalised autocorrelation."""
    n, hop = 1024, 256
    if len(a) < n:
        return np.zeros(0)
    frames = np.lib.stride_tricks.sliding_window_view(a, n)[::hop]
    rms = np.sqrt((frames ** 2).mean(axis=1))
    loud = rms > max(1e-4, 0.3 * np.median(rms[rms > 0]) if (rms > 0).any() else 1)
    lo, hi = int(sr / fmax), int(sr / fmin)
    out = []
    win = np.hanning(n)
    for f in frames[loud]:
        f = (f - f.mean()) * win
        spec = np.fft.rfft(f, 2 * n)
        ac = np.fft.irfft(np.abs(spec) ** 2)[:n]
        if ac[0] <= 0:
            continue
        ac = ac / ac[0]
        k = lo + int(np.argmax(ac[lo:hi]))
        if ac[k] < 0.5:                       # not clearly periodic: unvoiced or noise
            continue
        if 1 <= k < len(ac) - 1:              # parabolic interpolation for sub-sample accuracy
            y0, y1, y2 = ac[k - 1], ac[k], ac[k + 1]
            d = 0.5 * (y0 - y2) / (y0 - 2 * y1 + y2) if (y0 - 2 * y1 + y2) else 0
            k = k + d
        out.append(sr / k)
    return np.array(out)


def band_profile(a: np.ndarray, sr: int = SR) -> list[float]:
    """Long-term average spectrum in BANDS (dB, mean removed so overall loudness doesn't matter)."""
    n = 2048
    if len(a) < n:
        return [0.0] * len(BANDS)
    frames = np.lib.stride_tricks.sliding_window_view(a, n)[::n // 2]
    rms = np.sqrt((frames ** 2).mean(axis=1))
    frames = frames[rms > 0.3 * np.median(rms)] if len(frames) > 4 else frames
    power = (np.abs(np.fft.rfft(frames * np.hanning(n), axis=1)) ** 2).mean(axis=0)
    freqs = np.fft.rfftfreq(n, 1 / sr)
    out = []
    for c in BANDS:
        m = (freqs >= c / math.sqrt(2)) & (freqs < c * math.sqrt(2))
        out.append(10 * math.log10(power[m].mean() + 1e-12))
    mean = sum(out) / len(out)
    return [round(v - mean, 2) for v in out]


def syllables(word: str) -> int:
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return max(1, len(re.sub(r"\D", "", word)))      # "41" ~ two syllables-ish per digit pair
    n = len(re.findall(r"[aeiouy]+", w))
    if w.endswith("e") and not w.endswith(("le", "ee")) and n > 1:
        n -= 1
    return max(1, n)


def talk_time(a: np.ndarray, sr: int = SR) -> float:
    """Seconds spent actually talking (pauses excluded), from the speech-band loudness envelope."""
    from scipy.signal import butter, sosfiltfilt
    if len(a) < sr // 2:
        return 0.0
    b = sosfiltfilt(butter(4, [300, 2500], btype="band", fs=sr, output="sos"), a)
    hop = int(0.01 * sr)
    env = np.sqrt(np.convolve(b ** 2, np.ones(hop * 3) / (hop * 3), mode="same")[::hop] + 1e-12)
    db = 20 * np.log10(env)
    return float((db > np.percentile(db, 95) - 25).sum() * 0.01)


def speaking_rate(a: np.ndarray, model=None) -> tuple[float, float]:
    """(syllables per minute of talking, seconds of talking). Syllables are counted from the words
    heard and time from loudness: measured on the stock voices this varies only 2-4% between
    different sentences, and tracks a 10% speed change as 8-10% (Whisper's word timings didn't)."""
    from .voice import load_whisper
    model = model or load_whisper("base.en")
    segs, _ = model.transcribe(a, language="en", vad_filter=True)
    words = re.findall(r"[A-Za-z0-9']+", " ".join(s.text for s in segs))
    talk = talk_time(a)
    syl = sum(syllables(w) for w in words)
    return (60 * syl / talk if talk > 1 and syl else 0.0), talk


def measure(a: np.ndarray, model=None) -> Profile:
    f0 = pitch_track(a)
    if len(f0) < 20:
        raise ValueError("couldn't find enough voiced speech in that clip (is it music or silence?)")
    wpm, talk = speaking_rate(a, model)
    p10, p50, p90 = np.percentile(f0, [10, 50, 90])
    return Profile(f0=float(p50), f0_spread=float(12 * math.log2(p90 / p10)), wpm=wpm,
                   bands=band_profile(a), seconds=talk)


# ---------------------------------------------------------------------------- the stock voices

def synthesize(voice: str, text: str = SAMPLE_TEXT, rate: str = "+0%", pitch: str = "+0Hz") -> np.ndarray:
    import edge_tts
    import miniaudio

    async def go():
        b = bytearray()
        async for c in edge_tts.Communicate(text, voice, rate=rate, pitch=pitch).stream():
            if c.get("type") == "audio":
                b.extend(c["data"])
        return bytes(b)
    dec = miniaudio.decode(asyncio.run(go()), output_format=miniaudio.SampleFormat.SIGNED16,
                           nchannels=1, sample_rate=SR)
    return np.frombuffer(dec.samples, dtype=np.int16).astype(np.float32) / 32768.0


@dataclass
class Match:
    voice: str
    rate_pct: int
    pitch_hz: int
    eq: list[float]
    distance: float
    base: Profile

    def settings(self) -> dict[str, str]:
        return {"JARVIS_VOICE": self.voice,
                "JARVIS_VOICE_RATE": f"{self.rate_pct:+d}%",
                "JARVIS_VOICE_PITCH": f"{self.pitch_hz:+d}Hz",
                "JARVIS_VOICE_EQ": format_eq(self.eq)}


def tone_distance(a: list[float], b: list[float]) -> float:
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)) / len(a))


def plan(target: Profile, voice: str, base: Profile) -> Match:
    # Pitch: edge-tts shifts in Hz; keep it within what still sounds natural.
    pitch = int(round(max(-25, min(25, target.f0 - base.f0))))
    rate = int(round(max(-30, min(30, 100 * (target.wpm / base.wpm - 1))))) if target.wpm and base.wpm else 0
    eq = [round(max(-6.0, min(6.0, t - b)), 1) for t, b in zip(target.bands, base.bands)]
    # Prefer the voice whose own tone colour and pitch are already closest (less processing needed).
    d = tone_distance(target.bands, base.bands) + abs(12 * math.log2(target.f0 / base.f0)) * 0.8
    return Match(voice, rate, pitch, eq, round(d, 2), base)


def best_match(target: Profile, voices=None, model=None, log=print) -> list[Match]:
    out = []
    for v in voices or british_candidates():
        if not v.lower().startswith("en-gb-"):
            continue                                    # never recommend a non-British voice
        try:
            base = measure(synthesize(v), model)
        except Exception as exc:
            log(f"  (skipped {v}: {exc})")
            continue
        m = plan(target, v, base)
        log(f"  {v:<34} {base.describe()}  -> difference {m.distance}")
        out.append(m)
    return sorted(out, key=lambda m: m.distance)


# ---------------------------------------------------------------------------- natural finish

def trim_silence(x: np.ndarray, sr: int, keep: float = 0.03, floor_db: float = -45) -> np.ndarray:
    """Cut the synthesizer's uneven leading/trailing silence (part of what makes it sound robotic)."""
    if x.size == 0:
        return x
    hop = max(1, int(0.01 * sr))
    env = np.sqrt(np.convolve(x ** 2, np.ones(hop) / hop, mode="same") + 1e-12)
    loud = np.where(20 * np.log10(env / (env.max() + 1e-12)) > floor_db)[0]
    if loud.size == 0:
        return x
    k = int(keep * sr)
    return x[max(0, loud[0] - k): min(len(x), loud[-1] + k)]


STYLES = {
    # warmth, edge(2.5-4.5k), air(5-10k), room mix, room decay s, sheen mix, gap s, high-pass Hz
    "natural": dict(warm=0.25, edge=-0.2, air=0.0, room=0.06, decay=0.06, sheen=0.0, gap=0.22, hp=70),
    # crisp, precise, close-mic'd: the film assistant's clarity, tighter "helmet" space
    "crisp":   dict(warm=0.05, edge=0.15, air=0.35, room=0.05, decay=0.02, sheen=0.0, gap=0.16, hp=110),
    # crisp + a faint electronic sheen, as heard over the suit's comms (kept low: not robotic)
    "suit":    dict(warm=0.0, edge=0.2, air=0.4, room=0.05, decay=0.02, sheen=0.14, gap=0.16, hp=130),
}


def natural_finish(pcm: np.ndarray, sr: int, style: str = "natural", room: float | None = None,
                   gap: float | None = None) -> np.ndarray:
    """Finish the stock neural voice so it sounds less synthetic, without changing whose voice it
    is: even pauses, the same loudness every sentence, tone shaping per STYLES, gentle compression
    and a faint ambience. int16 in, int16 out."""
    from scipy.signal import butter, sosfilt, fftconvolve
    st = dict(STYLES.get(style, STYLES["natural"]))
    if room is not None:
        st["room"] = room
    if gap is not None:
        st["gap"] = gap
    x = trim_silence(pcm.astype(np.float32) / 32768.0, sr)
    if x.size == 0:
        return pcm
    x = sosfilt(butter(2, st["hp"], btype="highpass", fs=sr, output="sos"), x)
    warm = sosfilt(butter(2, [150, 400], btype="bandpass", fs=sr, output="sos"), x)
    edge = sosfilt(butter(2, [2500, 4500], btype="bandpass", fs=sr, output="sos"), x)
    air = sosfilt(butter(2, [5000, min(10000, sr / 2 - 500)], btype="bandpass", fs=sr, output="sos"), x)
    x = x + st["warm"] * warm + st["edge"] * edge + st["air"] * air
    if st["sheen"]:
        # two very short, slightly moving delays: a faint electronic halo, not a robot voice
        n = np.arange(len(x))
        out = x.copy()
        for base_ms, rate_hz in ((6.0, 0.3), (9.5, 0.23)):
            d = (base_ms + 0.6 * np.sin(2 * np.pi * rate_hz * n / sr)) * sr / 1000
            idx = np.clip(n - d, 0, len(x) - 1)
            lo = np.floor(idx).astype(int)
            frac = idx - lo
            hi = np.minimum(lo + 1, len(x) - 1)
            out += st["sheen"] * ((1 - frac) * x[lo] + frac * x[hi])
        x = out
    # gentle compression: smooth the loud peaks so syllables sit evenly, like a voice recorded well
    hop = int(0.005 * sr)
    env = np.sqrt(np.convolve(x ** 2, np.ones(hop * 4) / (hop * 4), mode="same") + 1e-9)
    thr = np.percentile(env, 90) * 0.6
    gain = np.where(env > thr, (thr / env) ** (1 - 1 / 2.5), 1.0)                # 2.5:1 above threshold
    x = x * np.convolve(gain, np.ones(hop * 2) / (hop * 2), mode="same")
    # faint small-room ambience (decaying noise impulse ~0.25 s), mixed low so it's felt, not heard
    if st["room"] > 0:
        n = int(0.25 * sr)
        rng = np.random.default_rng(7)
        ir = rng.standard_normal(n) * np.exp(-np.arange(n) / (st["decay"] * sr))
        ir = sosfilt(butter(2, 3000, btype="lowpass", fs=sr, output="sos"), ir)
        ir /= np.sqrt((ir ** 2).sum()) + 1e-12
        x = x + st["room"] * fftconvolve(x, ir)[: len(x)]
    # same loudness every sentence (about -20 dBFS RMS), never clipping, and an even pause after
    rms = float(np.sqrt(np.mean(x ** 2))) or 1e-6
    x = x * (0.1 / rms)
    peak = float(np.abs(x).max())
    if peak > 0.95:
        x *= 0.95 / peak
    x = np.concatenate([x, np.zeros(int(st["gap"] * sr), dtype=np.float32)])
    return (x * 32767).astype(np.int16)


# ---------------------------------------------------------------------------- EQ for playback

def format_eq(gains: list[float]) -> str:
    return ",".join(f"{f}:{g:+.1f}" for f, g in zip(BANDS, gains))


def parse_eq(text: str | None) -> list[tuple[float, float]]:
    pts = []
    for part in (text or "").split(","):
        m = re.match(r"\s*(\d+(?:\.\d+)?)\s*:\s*([+-]?\d+(?:\.\d+)?)\s*$", part)
        if m:
            pts.append((float(m.group(1)), max(-12.0, min(12.0, float(m.group(2))))))
    return sorted(pts)


def apply_eq(pcm: np.ndarray, sr: int, eq_text: str | None) -> np.ndarray:
    """Gentle linear-phase EQ for JARVIS's speech (int16 in, int16 out). No-op when unset."""
    pts = parse_eq(eq_text)
    if not pts or all(abs(g) < 0.05 for _, g in pts):
        return pcm
    from scipy.signal import firwin2, fftconvolve
    nyq = sr / 2
    freqs = [0.0] + [f / nyq for f, _ in pts if f < nyq] + [1.0]
    gains_db = [pts[0][1]] + [g for f, g in pts if f < nyq] + [pts[-1][1]]
    taps = firwin2(511, freqs, [10 ** (g / 20) for g in gains_db])
    x = pcm.astype(np.float32) / 32768.0
    y = fftconvolve(x, taps, mode="same")
    peak = float(np.abs(y).max()) if y.size else 0
    if peak > 0.98:                                     # never clip
        y *= 0.98 / peak
    return (y * 32767).astype(np.int16)


# ---------------------------------------------------------------------------- command

def run(clips: list[str], start: float | None, end: float | None, apply: bool, env_file=None) -> int:
    from .voice import load_whisper
    model = load_whisper("base.en")
    parts = []
    for c in clips:
        if not os.path.exists(c):
            print(f"Can't find {c}")
            return 1
        parts.append(load_audio(c, start, end))
    a = np.concatenate(parts)
    print(f"Analysing {len(a) / SR:.0f} s of audio...")
    try:
        target = measure(a, model)
    except ValueError as exc:
        print(exc)
        return 1
    print(f"Reference: {target.describe()}")
    if target.seconds < 20:
        print("  (tip: 30-120 s of the voice alone, without music or other people, gives the best match)")
    print("Comparing the British neural voices:")
    ranked = best_match(target, model=model)
    if not ranked:
        print("Couldn't reach the voice service (internet needed).")
        return 1
    best = ranked[0]
    print(f"\nClosest: {best.voice}")
    for k, v in best.settings().items():
        print(f"  {k}={v}")
    if apply:
        from pathlib import Path
        from .config import default_env_path
        from .setup_wizard import write_env
        path = Path(env_file or os.environ.get("JARVIS_ENV_FILE") or default_env_path())
        write_env(path, best.settings())
        print(f"Saved to {path.name}. Restart JARVIS to hear it (or: python -m jarvis audio --speak).")
    else:
        print("Add --apply to save these to settings.cfg.")
    return 0
