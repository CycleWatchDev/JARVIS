"""The launch music: an original hard-rock intro, synthesized with numpy (no samples, no recordings).

About 11 seconds at 100 bpm, in E:
  0.0 - 2.4   power-up: low drone, a rising whine, four stick clicks
  2.4 - 7.2   the riff: distorted, double-tracked power chords, bass and drums
  7.2 - 7.5   drum fill
  7.5         THE HIT (crash, kick, open E chord, sub boom): the arc reactor ignites here
  7.5 - 11.0  the chord rings out

The page's animation is timed to these marks (IGNITION)."""
from __future__ import annotations

import io
import wave
from pathlib import Path

SR = 44100
BPM = 100
BEAT = 60 / BPM            # 0.6 s
E8 = BEAT / 2              # an eighth note, 0.3 s
RIFF_START = 4 * BEAT      # 2.4 s
IGNITION = 12.5 * BEAT     # 7.5 s
LENGTH = 11.0
VERSION = 3                # bump when the music changes, so the cached file is rebuilt

E2, G2, A2, BB2, C3, D3 = 82.41, 98.00, 110.00, 116.54, 130.81, 146.83


def _np():
    import numpy as np
    return np


def _filter(x, lo: float | None = None, hi: float | None = None, order: int = 2, peak=None):
    """Zero-phase filtering in the frequency domain: high-pass at `lo`, low-pass at `hi`, and an
    optional (freq, gain_db, width_octaves) bump."""
    np = _np()
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(x.size, 1 / SR) + 1e-9
    H = np.ones_like(f)
    if hi:
        H /= np.sqrt(1 + (f / hi) ** (2 * order))
    if lo:
        H /= np.sqrt(1 + (lo / f) ** (2 * order))
    if peak:
        pf, gdb, width = peak
        H *= 1 + (10 ** (gdb / 20) - 1) * np.exp(-0.5 * (np.log2(f / pf) / width) ** 2)
    return np.fft.irfft(X * H, n=x.size)


def _saw(freq, t, phase=0.0):
    np = _np()
    # band-limited-ish saw: a handful of harmonics is plenty under distortion
    out = np.zeros_like(t)
    for k in range(1, 14):
        out += ((-1) ** (k + 1)) * np.sin(2 * np.pi * k * freq * t + phase * k) / k
    return out


class _Track:
    def __init__(self, n):
        self.x = _np().zeros(n)

    def add(self, start: float, sig):
        i0 = int(start * SR)
        if i0 >= self.x.size:
            return
        sig = sig[: self.x.size - i0]
        self.x[i0:i0 + sig.size] += sig


def _power_chord(root, dur, detune, muted, rng):
    np = _np()
    ring = dur + (0.05 if muted else 0.5)
    t = np.arange(int(ring * SR)) / SR
    sig = sum(_saw(root * m * (1 + detune * k), t, rng.uniform(0, 6.28))
              for k, m in enumerate((1.0, 1.4983, 2.0)))
    if muted:
        env = np.exp(-t / 0.09) * np.minimum(1, t / 0.002)
    else:
        env = np.minimum(1, t / 0.004) * np.where(t < dur, 1.0, np.exp(-(t - dur) / 0.25)) * (0.85 + 0.15 * np.exp(-t / 0.3))
        sig *= 1 + 0.004 * np.sin(2 * np.pi * 5.5 * t)   # a touch of vibrato on held chords
    return sig * env


def _kick(rng):
    np = _np()
    t = np.arange(int(0.45 * SR)) / SR
    f = 45 + 95 * np.exp(-t / 0.035)
    body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t / 0.16)
    click = rng.normal(0, 1, t.size) * np.exp(-t / 0.004) * 0.4
    return body + click


def _snare(rng):
    np = _np()
    t = np.arange(int(0.35 * SR)) / SR
    noise = _filter(rng.normal(0, 1, t.size), lo=1200, hi=9000) * np.exp(-t / 0.09)
    tone = np.sin(2 * np.pi * 190 * t) * np.exp(-t / 0.05)
    return 0.8 * noise + 0.6 * tone


def _hat(rng, open_=False):
    np = _np()
    t = np.arange(int((0.25 if open_ else 0.06) * SR)) / SR
    return _filter(rng.normal(0, 1, t.size), lo=7000) * np.exp(-t / (0.08 if open_ else 0.015)) * 0.35


def _crash(rng, seconds=3.2):
    np = _np()
    t = np.arange(int(seconds * SR)) / SR
    return _filter(rng.normal(0, 1, t.size), lo=3500, hi=15000) * np.exp(-t / 0.9) * 0.55


def _tom(rng, freq):
    np = _np()
    t = np.arange(int(0.4 * SR)) / SR
    f = freq * (1 + 0.5 * np.exp(-t / 0.03))
    return np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t / 0.18)


# the riff, in eighth notes from RIFF_START: (eighth index, root, eighths long, muted?)
RIFF = (
    # bar 1: chug, then climb
    (0, E2, 1, True), (1, E2, 1, True), (2, E2, 1, True), (3, G2, 1, False),
    (4, E2, 1, True), (5, E2, 1, True), (6, A2, 1, False), (7, G2, 1, False),
    # bar 2: chug, the dark push, and the climb into the fill
    (8, E2, 1, True), (9, E2, 1, True), (10, BB2, 1, False), (11, A2, 1, False),
    (12, E2, 1, True), (13, C3, 1, False), (14, D3, 2, False),
)


def compose(seed: int = 7):
    """Stereo float array, shape (n, 2), peak about 0.9."""
    np = _np()
    rng = np.random.default_rng(seed)
    n = int(LENGTH * SR)
    t = np.arange(n) / SR
    gl, gr, mutel, muter, bass, drums, fx = (_Track(n) for _ in range(7))

    # --- power-up (0 - 2.4 s) ---
    swell = np.clip(t / RIFF_START, 0, 1) ** 2 * (t < RIFF_START + 0.05)
    fx.x += 0.35 * swell * np.sin(2 * np.pi * E2 / 2 * t)                              # low drone
    whine_f = 300 + 2600 * np.clip(t / RIFF_START, 0, 1) ** 2
    fx.x += 0.05 * swell * np.sin(2 * np.pi * np.cumsum(whine_f) / SR)                # the suit spinning up
    fx.x += 0.12 * swell * _filter(rng.normal(0, 1, n), lo=2000, hi=8000)            # air
    for i in range(4):                                                                 # stick clicks
        tt = np.arange(int(0.05 * SR)) / SR
        drums.add(i * BEAT, 0.5 * _filter(rng.normal(0, 1, tt.size), lo=2500) * np.exp(-tt / 0.008))

    # --- the riff (2.4 - 7.2 s) ---
    for idx, root, length, muted in RIFF:
        start = RIFF_START + idx * E8
        dur = length * E8 * (0.92 if not muted else 0.8)
        for track, mtrack, det, lag in ((gl, mutel, 0.0012, 0.0), (gr, muter, -0.0010, 0.006)):
            sig = _power_chord(root, dur, det, muted, rng)
            (mtrack if muted else track).add(start + lag, sig)
        tb = np.arange(int((dur + 0.08) * SR)) / SR
        bass.add(start, np.tanh(2.0 * np.sin(2 * np.pi * root / 2 * tb)) * np.exp(-tb / (0.12 if muted else 0.5))
                 * np.minimum(1, (dur + 0.08 - tb) / 0.03))
    for bar in range(2):
        b0 = RIFF_START + bar * 4 * BEAT
        for k in (0, 1.5, 2):
            drums.add(b0 + k * BEAT, 0.9 * _kick(rng))
        for k in (1, 3):
            drums.add(b0 + k * BEAT, 0.75 * _snare(rng))
        for e in range(8):
            drums.add(b0 + e * E8, _hat(rng, open_=(e == 7)))
    drums.add(RIFF_START, _crash(rng, 2.0) * 0.8)

    # --- fill (7.2 - 7.5 s) ---
    fill0 = RIFF_START + 8 * BEAT
    for k, f in enumerate((220, 180, 140, 110)):
        drums.add(fill0 + k * E8 / 4 * 1.0, 0.7 * _tom(rng, f))
    drums.add(fill0, 0.5 * _snare(rng))

    # --- THE HIT (7.5 s) and ring-out ---
    hold = LENGTH - IGNITION - 0.6
    for track, det, lag in ((gl, 0.0012, 0.0), (gr, -0.0010, 0.006)):
        track.add(IGNITION + lag, 1.1 * _power_chord(E2, hold, det, False, rng))
    tb = np.arange(int(hold * SR)) / SR
    bass.add(IGNITION, np.tanh(2.0 * np.sin(2 * np.pi * E2 / 2 * tb)) * np.exp(-tb / 2.2))
    drums.add(IGNITION, 1.0 * _kick(rng))
    drums.add(IGNITION, _crash(rng, LENGTH - IGNITION))
    tt = np.arange(int(2.5 * SR)) / SR
    fx.add(IGNITION, 0.6 * np.sin(2 * np.pi * (38 + 30 * np.exp(-tt / 0.08)) * tt) * np.exp(-tt / 0.9))  # reactor boom

    # --- the amp: palm mutes darker before the drive, then drive, then the cabinet ---
    def amp(open_, muted):
        x = open_ + _filter(muted, hi=900, order=1) * 1.4
        x = np.tanh(9.0 * _filter(x, lo=120))
        return _filter(x, lo=90, hi=5200, order=3, peak=(1800, 4.0, 0.8)) * 0.32
    left, right = amp(gl.x, mutel.x), amp(gr.x, muter.x)
    b = _filter(bass.x, hi=1800) * 0.28
    d = drums.x * 0.55
    f = fx.x
    L = left + 0.35 * right + b + d + f
    R = right + 0.35 * left + b + d + f
    fade = np.clip((LENGTH - t) / 1.6, 0, 1)
    mix = np.stack([L * fade, R * fade], axis=1)
    mix = np.tanh(1.3 * mix)                                    # gentle bus glue
    return mix / (np.max(np.abs(mix)) + 1e-9) * 0.9


def wav_bytes(mix=None) -> bytes:
    """A stereo float mix (default: this file's song) as 16-bit WAV bytes."""
    np = _np()
    pcm = ((compose() if mix is None else mix) * 32767).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    return buf.getvalue()


def ensure_intro(folder: Path, song: str = "ignition") -> Path:
    """The launch song as a WAV in `folder`, built once per song and VERSION."""
    from .songs import SONGS, compose_song
    song = song if song in SONGS else "ignition"
    p = Path(folder) / f"intro-{song}-v{VERSION}.wav"
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        for old in list(p.parent.glob(f"intro-{song}-v*.wav")) + list(p.parent.glob("intro-v*.wav")):
            old.unlink(missing_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_bytes(wav_bytes(compose_song(song)))
        tmp.replace(p)
    return p
