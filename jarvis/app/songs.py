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
            "overdrive": overdrive, "trailer": trailer, "reactor_ignition": reactor_ignition}[name]()


# ------------------------------------------------------------------------- Reactor Ignition
# Written to the user's own spec (2026-12-06): 152 bpm, D minor, drop D, 7 bars, 11.05 s.
# 0-1.58 reactor ignition + heavy guitar; 1.58-4.74 blues-metal riff; 4.74-6.32 rising;
# 6.32-9.47 heroic theme (the arc reactor ignites at 6.32, on the bar-5 crash); 9.47-11.05 the end.

RI_BPM = 152
RI_BEAT = 60 / RI_BPM
RI_BAR = 4 * RI_BEAT
RI_LENGTH = 7 * RI_BAR + 0.9                 # the last chord rings out a little past 11.05 s

_NOTE = {"C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4, "F": 5, "F#": 6, "Gb": 6,
         "G": 7, "G#": 8, "Ab": 8, "A": 9, "A#": 10, "Bb": 10, "B": 11}


def note_freq(name: str) -> float:
    pitch, octave = name[:-1], int(name[-1])
    return 440.0 * 2 ** ((_NOTE[pitch] + 12 * (octave + 1) - 69) / 12)


RI_D5, RI_F5, RI_G5 = ["D2", "A2", "D3"], ["F2", "C3", "F3"], ["G2", "D3", "G3"]
RI_AB5, RI_BB5, RI_C5 = ["Ab2", "Eb3", "Ab3"], ["Bb2", "F3", "Bb3"], ["C3", "G3", "C4"]
RI_GUITAR = {
    1: [(0, 1.5, RI_D5), (2, .25, ["D2"]), (2.5, .25, ["D2"]), (3, .75, RI_F5)],
    2: [(0, .25, ["D2"]), (.5, .25, ["D2"]), (1, .5, RI_F5), (1.5, .25, ["D2"]),
        (2, .5, RI_G5), (2.5, .25, ["D2"]), (3, .5, RI_AB5), (3.5, .5, RI_G5)],
    3: [(0, .25, ["D2"]), (.5, .25, ["D2"]), (1, .5, RI_F5), (1.5, .25, ["D2"]),
        (2, .5, RI_G5), (3, 1, RI_D5)],
    4: [(0, .5, RI_D5), (.75, .5, RI_D5), (1.5, .5, RI_F5), (2, .5, RI_G5),
        (2.75, .5, RI_AB5), (3.5, .5, RI_C5)],
    5: [(0, 2, RI_D5), (2, 2, RI_BB5)],
    6: [(0, 2, RI_F5), (2, 2, RI_C5)],
    7: [(0, .5, RI_BB5), (1, .5, RI_C5), (2, 2, RI_D5)],
}
RI_LEAD = {
    3: [(2, .5, "D4"), (2.5, .5, "F4"), (3, 1, "G4")],
    4: [(0, .5, "A4"), (.5, .5, "C5"), (1, 1, "D5"), (2, .5, "C5"), (2.5, .5, "A4"), (3, 1, "G4")],
    5: [(0, 1.5, "D5"), (1.5, .5, "C5"), (2, 1, "Bb4"), (3, 1, "F5")],
    6: [(0, 1, "A4"), (1, 1, "C5"), (2, 1, "G5"), (3, 1, "E5")],
    7: [(0, 1, "F5"), (1, 1, "G5"), (2, 2, "D5")],
}
RI_KICK, RI_SNARE = (0, 0.5, 1.5, 2, 2.5, 3.5), (1, 3)
RI_HATS = (0, .5, 1, 1.5, 2, 2.5, 3, 3.5)
RI_CRASH_BARS = (1, 2, 5, 7)
# strings, rising in bars 3-7: (bar, beat, beats, chord)
RI_STRINGS = [(3, 0, 8, ["D4", "F4", "A4"]), (5, 0, 2, ["D4", "F4", "A4"]), (5, 2, 2, ["D4", "F4", "Bb4"]),
              (6, 0, 2, ["F4", "A4", "C5"]), (6, 2, 2, ["E4", "G4", "C5"]), (7, 0, 1, ["D4", "F4", "Bb4"]),
              (7, 1, 1, ["E4", "G4", "C5"]), (7, 2, 2.6, ["D4", "F4", "A4", "D5"])]


def _ri_at(bar, beat):
    return (bar - 1) * RI_BAR + beat * RI_BEAT


def _chord(notes, dur, muted, rng, detune):
    np = _np()
    ring = dur + (0.05 if muted else 0.45)
    t = _t(ring * SR)
    sig = sum(_saw(note_freq(nm) * (1 + detune * (k - 1)), t, rng.uniform(0, 6.28)) for k, nm in enumerate(notes))
    if muted:
        env = np.exp(-t / 0.075) * np.minimum(1, t / 0.002)
    else:
        env = np.minimum(1, t / 0.004) * np.where(t < dur, 1.0, np.exp(-(t - dur) / 0.22))
        sig *= 1 + 0.004 * np.sin(2 * np.pi * 5.5 * t)
    return sig * env


def _strings(notes, dur, rng, grow):
    np = _np()
    n = int((dur + 0.6) * SR)
    t = _t(n)
    x = np.zeros(n)
    for nm in notes:
        f = note_freq(nm)
        for d in (-0.004, -0.0015, 0.0015, 0.004):
            vib = np.sin(2 * np.pi * 5.2 * t + rng.uniform(0, 6.28)) * 0.003
            x += _saw(f * (1 + d), t * (1 + vib.mean()), rng.uniform(0, 6.28))
    x = _filter(x, lo=180, hi=4200, peak=(1400, 3, 0.8))
    swell = np.clip(t / max(dur, 0.1), 0, 1) ** 1.2 if grow else 1.0
    return x * _env(n, 0.25, dur, 0.5) * (0.35 + 0.65 * swell) * 0.05


def _metal_hit(rng, seconds=3.0, base=1.0):
    """A huge metallic impact: inharmonic partials, a sub boom and a noise burst."""
    np = _np()
    n = int(seconds * SR)
    t = _t(n)
    partials = (1.0, 2.76, 5.40, 8.93, 13.34, 17.8)
    x = sum(np.sin(2 * np.pi * 180 * base * p * t + rng.uniform(0, 6.28)) * np.exp(-t / (1.4 / (1 + i * 0.6))) / (1 + i)
            for i, p in enumerate(partials))
    boom = np.sin(2 * np.pi * (34 + 40 * np.exp(-t / 0.06)) * t) * np.exp(-t / 1.1)
    burst = _filter(rng.normal(0, 1, n), lo=800, hi=9000) * np.exp(-t / 0.12)
    return 0.45 * x + 0.9 * boom + 0.35 * burst


def _reactor_spinup(rng, seconds):
    """Mechanical reactor ignition: servo whine, clanks, a pulsing spin-up."""
    np = _np()
    n = int(seconds * SR)
    t = _t(n)
    k = np.clip(t / seconds, 0, 1)
    whine = np.sin(2 * np.pi * np.cumsum(120 + 1600 * k ** 1.6) / SR) * 0.06
    pulse = (0.5 + 0.5 * np.sign(np.sin(2 * np.pi * (4 + 22 * k ** 2) * t))) * 0.1
    hum = np.sin(2 * np.pi * 73.4 * t) * pulse
    out = whine + hum
    for at in (0.0, 0.35, 0.62, 0.84, 1.02):                      # clanks, closer together
        i0 = int(at * SR)
        if i0 < n:
            c = _metal_hit(rng, 0.4, base=2.2)[: n - i0] * 0.25
            out[i0:i0 + c.size] += c
    return out * np.minimum(1, (seconds + 0.05 - t) / 0.1)


def reactor_ignition(seed: int = 21):
    np = _np()
    rng = np.random.default_rng(seed)
    n = int(RI_LENGTH * SR)
    gl, gr, ml, mr, bass, drums, fx, lead_t, brass, strings = (_Track(n) for _ in range(10))
    for bar, events in RI_GUITAR.items():
        for beat, dur_b, notes in events:
            start, dur = _ri_at(bar, beat), dur_b * RI_BEAT * 0.92
            muted = len(notes) == 1
            for track, mtrack, det, lag in ((gl, ml, 0.0014, 0.0), (gr, mr, -0.0012, 0.007)):
                (mtrack if muted else track).add(start + lag, _chord(notes, dur, muted, rng, det))
            root = note_freq(notes[0])
            tb = _t((dur + 0.1) * SR)                              # bass doubles the root
            bass.add(start, np.tanh(2.2 * np.sin(2 * np.pi * root * tb)) * np.exp(-tb / (0.1 if muted else 0.6))
                     * np.minimum(1, (dur + 0.1 - tb) / 0.03))
    for bar in range(1, 8):
        for b in RI_KICK:
            drums.add(_ri_at(bar, b), _kick(rng) * 0.95)
        for b in RI_SNARE:
            drums.add(_ri_at(bar, b), _snare(rng) * 0.95)
        for b in RI_HATS:
            drums.add(_ri_at(bar, b), _hat(rng, open_=(b == 3.5)))
        if bar in RI_CRASH_BARS:
            drums.add(_ri_at(bar, 0), _crash(rng, 2.0 if bar != 7 else RI_LENGTH - _ri_at(7, 0)) * 0.7)
    for k in range(4):                                             # rising percussion, bar 4 (4.74-6.32)
        drums.add(_ri_at(4, 3 + k * 0.25), _tom(rng, 110 + 35 * k) * 0.6)
    notes = []
    for bar, events in RI_LEAD.items():
        for beat, dur_b, nm in events:
            notes.append((_ri_at(bar, beat), note_freq(nm), dur_b * RI_BEAT * (0.95 if dur_b < 2 else 1.4), None))
    lead = _lead(notes, rng)
    lead_t.x[: lead.size] += lead[: n]
    for start_bar, beat, root, beats in ((5, 0, "D2", 2), (5, 2, "Bb1", 2), (6, 0, "F2", 2), (6, 2, "C2", 2),
                                         (7, 0, "Bb1", 1), (7, 1, "C2", 1), (7, 2, "D2", 3)):
        brass.add(_ri_at(start_bar, beat), _brass(note_freq(root), beats * RI_BEAT * 0.95, rng) * 0.55)
    for bar, beat, beats, chord in RI_STRINGS:
        strings.add(_ri_at(bar, beat), _strings(chord, beats * RI_BEAT, rng, grow=(bar == 3)))
    spin = _reactor_spinup(rng, RI_BAR)
    fx.x[: spin.size] += spin
    fx.add(_ri_at(5, 0), _metal_hit(rng, 2.5, 0.8) * 0.5)          # the reactor ignites
    fx.add(_ri_at(7, 2), _metal_hit(rng, RI_LENGTH - _ri_at(7, 2), 0.6))   # the final impact
    # mix: distortion .90, guitars panned +-0.85, drums .95, bass .80
    left, right = _amp(gl.x, ml.x, 12.0), _amp(gr.x, mr.x, 12.0)
    pan = 0.85
    L = left * (1 + pan) / 2 + right * (1 - pan) / 2
    R = right * (1 + pan) / 2 + left * (1 - pan) / 2
    b = _filter(bass.x, hi=1600) * 0.3 * 0.8 / 0.8
    common = b + drums.x * 0.55 * 0.95 + fx.x + brass.x * 0.45 + strings.x
    L, R = L * 0.85 * 2 + common + lead_t.x * 0.9, R * 0.85 * 2 + common + lead_t.x
    t = _t(n)
    fade = np.clip((RI_LENGTH - t) / 0.9, 0, 1)
    mix = np.tanh(1.3 * np.stack([L * fade, R * fade], axis=1))
    return mix / (np.max(np.abs(mix)) + 1e-9) * 0.9


SONGS["reactor_ignition"] = ("Reactor Ignition", "Your design: D minor, drop D, 152 bpm")

# when each song's launch beats land (ms): power-up ends, target lock, THE HIT, and the beat length
TIMING = {k: {"riff": 2400, "lock": 7200, "hit": 7500, "beat": 600} for k in SONGS}
TIMING["thunderstrike"]["beat"] = 400
TIMING["iron_anthem"]["beat"] = 750
TIMING["reactor_ignition"] = {"riff": round(RI_BAR * 1000), "lock": round(_ri_at(5, 0) * 1000) - 300,
                              "hit": round(_ri_at(5, 0) * 1000), "beat": round(RI_BEAT * 1000)}
