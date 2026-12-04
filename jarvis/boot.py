"""Full-screen startup sequence: an original holographic boot animation + an original soundtrack
synthesized on the fly, while JARVIS really does start up (each check line is a real check).
Press Esc to skip. Set JARVIS_BOOT=0 to turn it off, or JARVIS_BOOT_MUSIC=<path to a song you own>
to use your own music instead of the generated score."""
from __future__ import annotations

import math
import os
import queue
import random
import time

ACCENT = "#4fd1ff"
GOLD = "#ffb347"
DIM = "#0e3a4a"
BG = "#020508"


# ---------------------------------------------------------------------------
# Soundtrack (original, generated with numpy; about 10 seconds)
# ---------------------------------------------------------------------------

def compose_score(sr: int = 24000, seconds: float = 10.0, seed: int | None = None):
    import numpy as np
    rng = np.random.default_rng(seed)
    n = int(sr * seconds)
    t = np.arange(n) / sr
    out = np.zeros(n, dtype=np.float64)

    def note(freq, start, dur, amp, attack=0.01, release=0.4, harmonics=(1, .5, .25, .12)):
        i0, i1 = int(start * sr), min(n, int((start + dur + release) * sr))
        if i0 >= n:
            return
        tt = np.arange(i1 - i0) / sr
        env = np.minimum(1.0, tt / attack) * np.where(tt < dur, 1.0, np.exp(-(tt - dur) / max(release / 4, 1e-3)))
        wave = sum(h * np.sin(2 * np.pi * freq * (k + 1) * tt) for k, h in enumerate(harmonics))
        out[i0:i1] += amp * env * wave

    # 1) low drone swelling in (A1 + E2)
    swell = np.clip(t / 5.0, 0, 1) ** 2 * np.clip((seconds - t) / 1.5, 0, 1)
    out += 0.16 * swell * (np.sin(2 * np.pi * 55 * t) + 0.6 * np.sin(2 * np.pi * 82.41 * t)
                           + 0.25 * np.sin(2 * np.pi * 110 * t + 0.3 * np.sin(2 * np.pi * 0.25 * t)))
    # 2) filtered-noise riser into the hit at 5.6 s
    noise = rng.standard_normal(n)
    for k in (8, 4, 2):
        noise = np.convolve(noise, np.ones(k) / k, mode="same")
    riser = np.clip((t - 1.0) / 4.6, 0, 1) ** 3 * (t < 5.6)
    out += 0.22 * riser * noise
    # 3) pulsing arpeggio (A minor add9 -> builds), 16ths at 124 bpm
    arp = [220.0, 261.63, 329.63, 493.88, 659.25, 493.88, 329.63, 261.63]
    step = 60 / 124 / 4
    s, i = 1.8, 0
    while s < 5.5:
        note(arp[i % len(arp)] * (2 if s > 4.0 and i % 2 else 1), s, step * 0.6, 0.09 * min(1, (s - 1.5) / 2),
             attack=0.004, release=0.18, harmonics=(1, .35, .1))
        s += step
        i += 1
    # 4) the hit: sub drop + big A major chord + bright pad
    hit = 5.6
    i0 = int(hit * sr)
    tt = np.arange(n - i0) / sr
    sweep = 2 * np.pi * np.cumsum(40 + 90 * np.exp(-tt * 18)) / sr
    out[i0:] += 0.55 * np.sin(sweep) * np.exp(-tt * 3.2)
    for f in (110.0, 164.81, 220.0, 277.18, 329.63, 440.0, 554.37):
        note(f, hit, 2.2, 0.075, attack=0.02, release=1.8, harmonics=(1, .6, .35, .2, .1))
    # 5) shimmer on top
    for k, f in enumerate((1318.5, 1760.0, 2217.5, 2637.0)):
        note(f, hit + 0.15 + k * 0.12, 0.25, 0.025, attack=0.005, release=1.2, harmonics=(1,))
    # simple stereo-ish echo for space
    d = int(0.23 * sr)
    out[d:] += 0.28 * out[:-d]
    out = np.tanh(out * 1.4)
    out /= max(1e-6, np.max(np.abs(out))) / 0.85
    return out.astype(np.float32), sr


def play_score() -> None:
    from .quiet import quiet_now
    if quiet_now():                       # no soundtrack at night or in class
        return
    try:
        import sounddevice as sd
        path = os.environ.get("JARVIS_BOOT_MUSIC")
        if path and os.path.exists(path):
            import miniaudio
            dec = miniaudio.decode_file(path, output_format=miniaudio.SampleFormat.SIGNED16,
                                        nchannels=2, sample_rate=44100)
            import numpy as np
            data = np.frombuffer(dec.samples, dtype=np.int16).reshape(-1, 2)[: 44100 * 14]
            fade = np.linspace(1, 0, 44100 * 2)
            data = data.astype(np.float32) / 32768.0
            data[-len(fade):] *= fade[:, None] if len(data) >= len(fade) else 1
            sd.play(data, 44100)
            return
        audio, sr = compose_score()
        sd.play(audio, sr)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Animation
# ---------------------------------------------------------------------------

class BootSequence:
    """Draws on a full-screen Toplevel. Feed it check results with .report(label, value, ok)."""

    MIN_SECONDS = 9.0
    MAX_SECONDS = 40.0

    def __init__(self, root, on_done, title: str = "J.A.R.V.I.S."):
        import tkinter as tk
        self.tk, self.on_done, self.title = tk, on_done, title
        self.q: queue.Queue = queue.Queue()
        self.lines: list[tuple[str, str, bool, float]] = []
        self.ready = False
        self.done = False
        w = self.win = tk.Toplevel(root)
        w.configure(bg=BG)
        w.attributes("-topmost", True)
        try:
            w.attributes("-fullscreen", True)
        except tk.TclError:
            w.geometry(f"{w.winfo_screenwidth()}x{w.winfo_screenheight()}+0+0")
        w.bind("<Escape>", lambda e: self.finish())
        self.W, self.H = w.winfo_screenwidth(), w.winfo_screenheight()
        self.c = tk.Canvas(w, width=self.W, height=self.H, bg=BG, highlightthickness=0)
        self.c.pack(fill="both", expand=True)
        rnd = random.Random(7)
        self.hexes = [(rnd.random(), rnd.random(), rnd.random()) for _ in range(90)]
        self.particles = [(rnd.random() * 6.283, rnd.uniform(0.2, 1.0), rnd.uniform(0.3, 1.2)) for _ in range(140)]
        self.t0 = time.time()
        play_score()
        self._tick()

    def report(self, label: str, value: str, ok: bool = True) -> None:
        self.q.put(("line", label, value, ok))

    def all_ready(self) -> None:
        self.q.put(("ready", "", "", True))

    def finish(self) -> None:
        if self.done:
            return
        self.done = True
        try:
            import sounddevice as sd
            sd.stop()
        except Exception:
            pass
        try:
            self.win.destroy()
        except Exception:
            pass
        self.on_done()

    # drawing -------------------------------------------------------------------
    def _tick(self):
        if self.done:
            return
        t = time.time() - self.t0
        try:
            while True:
                kind, label, value, ok = self.q.get_nowait()
                if kind == "ready":
                    self.ready = True
                else:
                    self.lines.append((label, value, ok, t))
        except queue.Empty:
            pass
        self._draw(t)
        if (t > self.MIN_SECONDS and self.ready) or t > self.MAX_SECONDS:
            if t > self.MAX_SECONDS or getattr(self, "_out", None) is not None and t - self._out > 1.0:
                self.finish()
                return
            if getattr(self, "_out", None) is None:
                self._out = t
        self.win.after(16, self._tick)

    def _draw(self, t: float):
        c, W, H = self.c, self.W, self.H
        cx, cy = W // 2, int(H * 0.46)
        c.delete("all")
        fade_out = max(0.0, 1 - (t - self._out) / 1.0) if getattr(self, "_out", None) is not None else 1.0
        R = min(W, H) * 0.24

        def col(hexcolor, a):
            a = max(0.0, min(1.0, a * fade_out))
            r, g, b = (int(hexcolor[i:i + 2], 16) for i in (1, 3, 5))
            br, bg_, bb = (int(BG[i:i + 2], 16) for i in (1, 3, 5))
            return f"#{int(br + (r - br) * a):02x}{int(bg_ + (g - bg_) * a):02x}{int(bb + (b - bb) * a):02x}"

        # hex grid background
        grid_a = min(1, max(0, (t - 0.8) / 2)) * 0.35
        for hx, hy, ph in self.hexes:
            x, y = hx * W, hy * H
            a = grid_a * (0.4 + 0.6 * math.sin(t * 1.5 + ph * 6.283) ** 2)
            s = 14
            pts = [coord for k in range(6) for coord in
                   (x + s * math.cos(k * math.pi / 3), y + s * math.sin(k * math.pi / 3))]
            c.create_polygon(pts, outline=col(ACCENT, a), fill="", width=1)
        # scan line
        sy = (t * 0.45 % 1.0) * H
        c.create_line(0, sy, W, sy, fill=col(ACCENT, 0.25), width=2)
        # particles converging on the core
        conv = min(1.0, t / 5.6)
        for ang, rad, spd in self.particles:
            r = R * (2.6 - 1.9 * conv) * rad + 8 * math.sin(t * spd * 3)
            a2 = ang + t * spd * 0.6
            x, y = cx + r * math.cos(a2), cy + r * math.sin(a2)
            c.create_oval(x - 1.5, y - 1.5, x + 1.5, y + 1.5, fill=col(ACCENT, 0.7 * conv), outline="")
        # rings assembling
        ring_t = max(0.0, t - 1.2)
        for k, (rr, w, speed, ext, color) in enumerate((
                (1.00, 2, 25, 300, ACCENT), (0.86, 6, -60, 80, ACCENT), (0.74, 2, 90, 200, GOLD),
                (0.62, 10, -35, 40, ACCENT), (0.50, 3, 140, 260, ACCENT))):
            appear = min(1.0, max(0.0, (ring_t - k * 0.45) / 0.8))
            if appear <= 0:
                continue
            r = R * rr
            for seg in range(3):
                start = (t * speed + seg * 120) % 360
                c.create_arc(cx - r, cy - r, cx + r, cy + r, start=start, extent=ext / 3 * appear,
                             style="arc", outline=col(color, appear), width=w)
        # tick marks
        tick_a = min(1.0, max(0.0, (t - 2.5) / 1.0))
        for k in range(72):
            a3 = k * math.pi / 36 + t * 0.15
            r1, r2 = R * 1.08, R * (1.13 if k % 6 else 1.2)
            c.create_line(cx + r1 * math.cos(a3), cy + r1 * math.sin(a3), cx + r2 * math.cos(a3),
                          cy + r2 * math.sin(a3), fill=col(ACCENT, tick_a * 0.8))
        # core ignition at the music hit
        ign = min(1.0, max(0.0, (t - 5.6) / 0.5))
        flash = max(0.0, 1 - abs(t - 5.7) / 0.35)
        core = R * (0.18 + 0.06 * math.sin(t * 4) * ign)
        if ign > 0:
            for k, a4 in enumerate((0.15, 0.3, 0.55, 1.0)):
                rr = core * (2.2 - k * 0.4)
                c.create_oval(cx - rr, cy - rr, cx + rr, cy + rr, fill=col(ACCENT, ign * a4), outline="")
            c.create_oval(cx - core * 0.5, cy - core * 0.5, cx + core * 0.5, cy + core * 0.5,
                          fill=col("#f4feff", ign), outline="")
        if flash > 0:
            c.create_rectangle(0, 0, W, H, fill=col("#bff4ff", flash * 0.35), outline="")
        # title
        if t > 5.8:
            ta = min(1.0, (t - 5.8) / 0.8)
            shown = self.title[: int(len(self.title) * min(1, (t - 5.8) / 0.6)) + 1]
            c.create_text(cx, cy + R * 1.42, text=shown, fill=col("#e8fdff", ta),
                          font=("Segoe UI Light", max(28, int(R * 0.26))))
            c.create_text(cx, cy + R * 1.68, text="PERSONAL INTELLIGENCE SYSTEM", fill=col(ACCENT, ta * 0.8),
                          font=("Consolas", max(10, int(R * 0.06))))
        # boot log (real checks), lower left
        x0, y0 = int(W * 0.05), int(H * 0.62)
        intro = ["INITIALIZING CORE", "LOADING NEURAL VOICE", "CALIBRATING AUDIO", "ESTABLISHING LINKS"]
        lines = [(s, "", True, 0.4 + i * 0.5) for i, s in enumerate(intro)] + self.lines
        for i, (label, value, ok, at) in enumerate(lines[-12:]):
            age = t - at
            if age < 0:
                continue
            txt = label if not value else f"{label:<26}{value}"
            shown = txt[: int(age * 60) + 1]
            color = ACCENT if ok else "#ff6b6b"
            c.create_text(x0, y0 + i * 20, text="> " + shown, anchor="w", fill=col(color, 0.9),
                          font=("Consolas", 11))
        # status, lower right
        if self.ready and t > self.MIN_SECONDS - 1:
            msg, blink = "ALL SYSTEMS ONLINE", 1.0
        else:
            msg, blink = "STARTING UP", 0.5 + 0.5 * math.sin(t * 6)
        c.create_text(int(W * 0.95), int(H * 0.92), text=msg, anchor="e", fill=col(GOLD, blink),
                      font=("Consolas", 14, "bold"))
        c.create_text(int(W * 0.95), int(H * 0.95), text="ESC to skip", anchor="e", fill=col("#3b6b7a", 0.8),
                      font=("Consolas", 9))
