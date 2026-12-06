"""More launch songs, all original and synthesized like score.py, and all timed the same way so the
launch animation fits every one: power-up until 2.4 s, the main part until 7.2 s, THE HIT at 7.5 s
(the arc reactor ignites), ring-out to 11 s.

  thunderstrike  fast and aggressive: galloping riff, double kick, 150 bpm
  iron_anthem    slow and huge: half-time power chords, brass stabs, a choir, war drums
  overdrive      the Ignition riff with a screaming lead guitar on top and a pinch squeal into the hit
  trailer        cinematic: deep brass braams, a ticking clock, a riser, then a rock hit"""
from __future__ import annotations

from .score import (IGNITION, LENGTH, RIFF_START, SR, _crash, _filter, _hat, _kick, _np,
                    _power_chord, _saw, _snare, _tom, _Track)

E1, E2, F2, G2, A2, BB2, B2, C3, D3 = 41.20, 82.41, 87.31, 98.00, 110.00, 116.54, 123.47, 130.81, 146.83
E4, G4, A4, B4, D5, E5 = 329.63, 392.00, 440.00, 493.88, 587.33, 659.25


def _t(n):
    return _np().arange(int(n)) / SR


def _env(n, attack, release_from=None, release=0.3):
    np = _np()
    t = _t(n)
    e = np.minimum(1, t / max(attack, 1e-4))
    if release_from is not None:
        e = e * np.where(t < release_from, 1.0, np.exp(-(t - release_from) / release))
    return e


def _powerup(n, rng, fx, drums, beat):
    np = _np()
    t = _t(n)
    swell = np.clip(t / RIFF_START, 0, 1) ** 2 * (t < RIFF_START + 0.05)
    fx.x += 0.35 * swell * np.sin(2 * np.pi * E2 / 2 * t)
    whine = 300 + 2600 * np.clip(t / RIFF_START, 0, 1) ** 2
    fx.x += 0.05 * swell * np.sin(2 * np.pi * np.cumsum(whine) / SR)
    fx.x += 0.12 * swell * _filter(rng.normal(0, 1, n), lo=2000, hi=8000)
    for i in range(4):
        tt = _t(0.05 * SR)
        drums.add(RIFF_START - (4 - i) * beat, 0.5 * _filter(rng.normal(0, 1, tt.size), lo=2500) * np.exp(-tt / 0.008))


def _amp(open_, muted, drive=9.0, bright=5200):
    np = _np()
    x = open_ + _filter(muted, hi=900, order=1) * 1.4
    x = np.tanh(drive * _filter(x, lo=120))
    return _filter(x, lo=90, hi=bright, order=3, peak=(1800, 4.0, 0.8)) * 0.32


def _mixdown(left, right, bass, drums, fx, extra=None):
    np = _np()
    t = _t(left.size)
    b = _filter(bass, hi=1800) * 0.28
    L = left + 0.35 * right + b + drums * 0.55 + fx
    R = right + 0.35 * left + b + drums * 0.55 + fx
    if extra is not None:
        L, R = L + extra[0], R + extra[1]
    fade = np.clip((LENGTH - t) / 1.6, 0, 1)
    mix = np.tanh(1.3 * np.stack([L * fade, R * fade], axis=1))
    return mix / (np.max(np.abs(mix)) + 1e-9) * 0.9


def _hit(n, rng, gl, gr, bass, drums, fx, root=E2):
    np = _np()
    hold = LENGTH - IGNITION - 0.6
    for track, det, lag in ((gl, 0.0012, 0.0), (gr, -0.0010, 0.006)):
        track.add(IGNITION + lag, 1.1 * _power_chord(root, hold, det, False, rng))
    tb = _t(hold * SR)
    bass.add(IGNITION, np.tanh(2.0 * np.sin(2 * np.pi * root / 2 * tb)) * np.exp(-tb / 2.2))
    drums.add(IGNITION, _kick(rng))
    drums.add(IGNITION, _crash(rng, LENGTH - IGNITION))
    tt = _t(2.5 * SR)
    fx.add(IGNITION, 0.6 * np.sin(2 * np.pi * (38 + 30 * np.exp(-tt / 0.08)) * tt) * np.exp(-tt / 0.9))


def _chug(gl, gr, ml, mr, bass, start, root, dur, muted, rng):
    np = _np()
    for track, mtrack, det, lag in ((gl, ml, 0.0012, 0.0), (gr, mr, -0.0010, 0.006)):
        (mtrack if muted else track).add(start + lag, _power_chord(root, dur, det, muted, rng))
    tb = _t((dur + 0.08) * SR)
    bass.add(start, np.tanh(2.0 * np.sin(2 * np.pi * root / 2 * tb)) * np.exp(-tb / (0.12 if muted else 0.5))
             * np.minimum(1, (dur + 0.08 - tb) / 0.03))


def _brass(freq, dur, rng, n_voices=5):
    """A low brass section: detuned saws whose brightness swells in."""
    np = _np()
    n = int((dur + 0.4) * SR)
    t = _t(n)
    x = sum(_saw(freq * (1 + 0.004 * (k - n_voices // 2)), t, rng.uniform(0, 6.28)) for k in range(n_voices))
    dull, bright = _filter(x, hi=350, order=2), _filter(x, hi=2400, order=2)
    k = np.clip(t / (dur * 0.7), 0, 1) ** 1.5
    env = _env(n, 0.12, dur, 0.35)
    return np.tanh(1.5 * (dull * (1 - k) + bright * k)) * env


def _choir(freqs, dur, rng):
    np = _np()
    n = int((dur + 0.8) * SR)
    t = _t(n)
    x = np.zeros(n)
    for f in freqs:
        for d in (-0.003, 0.0, 0.003):
            vib = 1 + 0.004 * np.sin(2 * np.pi * (5 + rng.uniform(-.5, .5)) * t)
            x += _saw(f * (1 + d) * vib.mean(), t, rng.uniform(0, 6.28))
    x = _filter(x, lo=200, hi=3500, peak=(750, 9, 0.35))           # an "ah" vowel
    x = _filter(x, peak=(1150, 6, 0.3))
    return x * _env(n, 0.6, dur, 0.8) * 0.08


def _lead(notes, rng, drive=14.0):
    """A single-note lead guitar line: [(start, freq, dur, bend_to)], with vibrato and a lot of drive."""
    np = _np()
    out = np.zeros(int(LENGTH * SR))
    for start, f, dur, bend in notes:
        n = int((dur + 0.25) * SR)
        t = _t(n)
        target = bend or f
        glide = f + (target - f) * np.clip(t / 0.08, 0, 1)
        vib = 1 + 0.012 * np.sin(2 * np.pi * 6.2 * t) * np.clip((t - 0.15) / 0.2, 0, 1)
        phase = 2 * np.pi * np.cumsum(glide * vib) / SR
        x = sum(np.sin(k * phase) / k for k in range(1, 10))
        x *= _env(n, 0.005, dur, 0.12)
        i0 = int(start * SR)
        seg = out[i0:i0 + n]
        out[i0:i0 + seg.size] += x[:seg.size]
    out = np.tanh(drive * _filter(out, lo=250))
    return _filter(out, lo=200, hi=6500, order=3, peak=(2500, 5, 0.6)) * 0.22


def thunderstrike(seed: int = 11):
    np = _np()
    rng = np.random.default_rng(seed)
    n = int(LENGTH * SR)
    beat = 60 / 150
    gl, gr, ml, mr, bass, drums, fx = (_Track(n) for _ in range(7))
    _powerup(n, rng, fx, drums, beat)
    s16 = beat / 4
    # three bars of gallop: chug (8th) + two 16ths, climbing E-E-F-G per bar
    bar_roots = ((E2, E2, F2, G2), (E2, E2, G2, A2), (E2, E2, BB2, B2))
    for b, roots in enumerate(bar_roots):
        b0 = RIFF_START + b * 4 * beat
        for k, root in enumerate(roots):
            q = b0 + k * beat
            for off, length in ((0, 2), (2, 1), (3, 1)):
                muted = not (k == 3 and off == 0)
                _chug(gl, gr, ml, mr, bass, q + off * s16, root, length * s16 * 0.85, muted, rng)
            drums.add(q, _kick(rng) * 0.85)
            drums.add(q + 2 * s16, _kick(rng) * 0.6)
            drums.add(q + 3 * s16, _kick(rng) * 0.6)
            if k in (1, 3):
                drums.add(q, _snare(rng) * 0.8)
            drums.add(q, _hat(rng))
            drums.add(q + 2 * s16, _hat(rng))
        drums.add(b0, _crash(rng, 1.2) * 0.6)
    for i in range(3):                                            # snare roll into the hit
        drums.add(RIFF_START + 12 * beat + i * 0.1, _snare(rng) * (0.5 + 0.2 * i))
    _hit(n, rng, gl, gr, bass, drums, fx)
    return _mixdown(_amp(gl.x, ml.x, 11), _amp(gr.x, mr.x, 11), bass.x, drums.x, fx.x)


def iron_anthem(seed: int = 5):
    np = _np()
    rng = np.random.default_rng(seed)
    n = int(LENGTH * SR)
    beat = 0.75                                                   # 80 bpm, half-time feel
    gl, gr, ml, mr, bass, drums, fx = (_Track(n) for _ in range(7))
    brass, choir = _Track(n), _Track(n)
    _powerup(n, rng, fx, drums, beat * 0.6)
    plan = ((RIFF_START, E2, (E4, G4, B4)), (RIFF_START + 2 * beat, C3, (E4, G4)),
            (RIFF_START + 4 * beat, D3, (D5 / 2, A4 / 2 * 2, D5)))
    for start, root, voices in plan:
        _chug(gl, gr, ml, mr, bass, start, root, 2 * beat * 0.95, False, rng)
        brass.add(start, _brass(root, 2 * beat * 0.9, rng) * 0.5)
        choir.add(start, _choir(voices, 2 * beat, rng))
        drums.add(start, _kick(rng))
        drums.add(start, _crash(rng, 1.6) * 0.5)
        drums.add(start + beat, _snare(rng) * 0.9)
        for k in range(4):                                         # war toms on the 8ths
            drums.add(start + k * beat / 2, _tom(rng, 95 if k % 2 == 0 else 120) * 0.5)
    # the last bar before the hit: rising toms
    f0 = RIFF_START + 6 * beat
    for k in range(4):
        drums.add(f0 + k * 0.075, _tom(rng, 110 + 30 * k) * 0.6)
    _hit(n, rng, gl, gr, bass, drums, fx)
    brass.add(IGNITION, _brass(E1 * 2, LENGTH - IGNITION - 0.8, rng) * 0.7)
    choir.add(IGNITION, _choir((E4, G4, B4, E5), LENGTH - IGNITION - 1.0, rng) * 1.3)
    extra = (brass.x * 0.5 + choir.x, brass.x * 0.5 + choir.x)
    return _mixdown(_amp(gl.x, ml.x), _amp(gr.x, mr.x), bass.x, drums.x, fx.x, extra)


def overdrive(seed: int = 7):
    np = _np()
    from .score import compose
    base = compose(seed) / 0.9                                    # the Ignition track underneath
    rng = np.random.default_rng(seed + 1)
    e8 = 0.3
    notes = [
        (RIFF_START + 0 * e8, E4, 0.25, None), (RIFF_START + 1 * e8, G4, 0.25, None),
        (RIFF_START + 2 * e8, A4, 0.55, B4), (RIFF_START + 4 * e8, A4, 0.25, None),
        (RIFF_START + 5 * e8, G4, 0.25, None), (RIFF_START + 6 * e8, E4, 0.55, None),
        (RIFF_START + 8 * e8, B4, 0.25, None), (RIFF_START + 9 * e8, D5, 0.25, None),
        (RIFF_START + 10 * e8, E5, 0.85, None), (RIFF_START + 13 * e8, D5, 0.25, None),
        (RIFF_START + 14 * e8, E5, 0.25, None),
        (IGNITION - 0.28, E5 * 2, 0.25, E5 * 2.12),             # pinch-harmonic squeal into the hit
        (IGNITION, E5, 2.6, None),
    ]
    lead = _lead(notes, rng)
    t = _t(base.shape[0])
    fade = np.clip((LENGTH - t) / 1.6, 0, 1)
    mix = base + np.stack([lead * 0.9, lead * 1.0], axis=1) * fade[:, None]
    mix = np.tanh(1.2 * mix)
    return mix / (np.max(np.abs(mix)) + 1e-9) * 0.9


def trailer(seed: int = 3):
    np = _np()
    rng = np.random.default_rng(seed)
    n = int(LENGTH * SR)
    gl, gr, ml, mr, bass, drums, fx = (_Track(n) for _ in range(7))
    brass = _Track(n)
    t = _t(n)
    fx.x += 0.25 * np.clip(t / 2.2, 0, 1) ** 2 * (t < RIFF_START) * np.sin(2 * np.pi * E1 * t)
    for at in (RIFF_START, RIFF_START + 2.4):                     # two braams with timpani
        brass.add(at, _brass(E1, 1.8, rng, 7) * 0.9 + _brass(E2, 1.8, rng, 5) * 0.5)
        tt = _t(1.5 * SR)
        drums.add(at, np.sin(2 * np.pi * (60 + 40 * np.exp(-tt / 0.05)) * tt) * np.exp(-tt / 0.6) * 1.2)
        drums.add(at, _crash(rng, 2.0) * 0.4)
    for k in range(int((IGNITION - RIFF_START) / 0.15)):           # the clock ticking faster
        at = RIFF_START + k * 0.15
        tt = _t(0.03 * SR)
        drums.add(at, _filter(rng.normal(0, 1, tt.size), lo=3000) * np.exp(-tt / 0.004) * (0.25 + 0.2 * (k % 2 == 0)))
    rs, re_ = 5.0, IGNITION - 0.05                                 # the riser
    seg = (t >= rs) & (t < re_)
    k = np.clip((t - rs) / (re_ - rs), 0, 1)
    fx.x += seg * k ** 2 * 0.35 * _filter(rng.normal(0, 1, n), lo=1500, hi=12000)
    fx.x += seg * k ** 2 * 0.12 * np.sin(2 * np.pi * np.cumsum(200 + 1800 * k ** 2) / SR)
    _hit(n, rng, gl, gr, bass, drums, fx)
    brass.add(IGNITION, _brass(E1, LENGTH - IGNITION - 0.8, rng, 7) * 1.0)
    extra = (brass.x * 0.55, brass.x * 0.55)
    return _mixdown(_amp(gl.x, ml.x), _amp(gr.x, mr.x), bass.x, drums.x, fx.x, extra)


SONGS = {
    "ignition": ("Ignition", "Hard-rock riff, the original"),
    "thunderstrike": ("Thunderstrike", "Fast, galloping, double kick"),
    "iron_anthem": ("Iron Anthem", "Slow and huge: brass, choir, war drums"),
    "overdrive": ("Overdrive", "Ignition plus a screaming lead guitar"),
    "trailer": ("Trailer", "Cinematic braams, ticking clock, riser"),
}


def compose_song(name: str):
    from .score import compose
    return {"ignition": compose, "thunderstrike": thunderstrike, "iron_anthem": iron_anthem,
            "overdrive": overdrive, "trailer": trailer}[name]()
