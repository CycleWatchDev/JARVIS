/* The arc-reactor core, drawn on a canvas at the screen's full pixel density (sharp on 4K).
   Used by the full app, the orb and the launch sequence. Original design. */
(function () {
  const PALETTE = {
    idle:      { a: [79, 209, 255],  b: [190, 244, 255] },
    listening: { a: [110, 225, 255], b: [235, 252, 255] },
    thinking:  { a: [255, 184, 92],  b: [255, 232, 196] },
    speaking:  { a: [125, 240, 255], b: [240, 254, 255] },
    confirm:   { a: [255, 98, 110],  b: [255, 214, 218] },
    offline:   { a: [90, 110, 122],  b: [170, 186, 196] },
  };
  const rgba = (c, a) => `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${a})`;
  const mix = (x, y, k) => [x[0] + (y[0] - x[0]) * k, x[1] + (y[1] - x[1]) * k, x[2] + (y[2] - x[2]) * k];

  class Reactor {
    constructor(canvas, opts = {}) {
      this.c = canvas;
      this.ctx = canvas.getContext("2d");
      this.state = "idle";
      this.level = 0;
      this.smooth = 0;
      this.power = opts.power ?? 1;          // 0..1, the launch sequence spins it up
      this.detail = opts.detail ?? 1;         // fewer details when small (the orb)
      this.col = PALETTE.idle;
      this.colA = PALETTE.idle.a.slice();
      this.colB = PALETTE.idle.b.slice();
      this.bars = new Array(72).fill(0);
      this.t0 = performance.now();
      this.flash = 0;
      this.resize();
      new ResizeObserver(() => this.resize()).observe(canvas);
    }
    resize() {
      const r = this.c.getBoundingClientRect();
      const d = window.devicePixelRatio || 1;
      this.w = Math.max(1, r.width); this.h = Math.max(1, r.height);
      this.c.width = Math.round(this.w * d); this.c.height = Math.round(this.h * d);
      this.ctx.setTransform(d, 0, 0, d, 0, 0);
    }
    setState(s) { this.state = PALETTE[s] ? s : "idle"; }
    pulse() { this.flash = 1; }
    draw(now = performance.now()) {
      const ctx = this.ctx, t = (now - this.t0) / 1000;
      const target = PALETTE[this.state] || PALETTE.idle;
      this.colA = mix(this.colA, target.a, 0.08);
      this.colB = mix(this.colB, target.b, 0.08);
      const A = this.colA, B = this.colB, P = this.power;
      this.smooth += (this.level - this.smooth) * 0.25;
      const lv = (this.state === "speaking" || this.state === "listening") ? this.smooth : 0;
      this.flash *= 0.9;
      const w = this.w, h = this.h, cx = w / 2, cy = h / 2;
      const R = Math.min(w, h) / 2 * 0.96;
      ctx.clearRect(0, 0, w, h);
      if (P <= 0.001) return;
      ctx.save();
      ctx.globalCompositeOperation = "lighter";

      // soft bloom behind everything
      const bloom = ctx.createRadialGradient(cx, cy, 0, cx, cy, R);
      bloom.addColorStop(0, rgba(A, 0.22 * P + 0.25 * lv + 0.3 * this.flash));
      bloom.addColorStop(0.45, rgba(A, 0.06 * P));
      bloom.addColorStop(1, rgba(A, 0));
      ctx.fillStyle = bloom;
      ctx.fillRect(0, 0, w, h);

      const spin = this.state === "thinking" ? 2.4 : 0.35;
      const ring = (r, width, alpha, dash, rot) => {
        ctx.beginPath();
        ctx.setLineDash(dash || []);
        ctx.lineDashOffset = 0;
        ctx.strokeStyle = rgba(A, alpha * P);
        ctx.lineWidth = width;
        ctx.arc(cx, cy, r, rot || 0, (rot || 0) + Math.PI * 2);
        ctx.stroke();
        ctx.setLineDash([]);
      };

      // outer scale: fine ticks
      if (this.detail > 0.5) {
        const n = 120;
        for (let i = 0; i < n; i++) {
          const a = (i / n) * Math.PI * 2 + t * 0.05;
          const long = i % 10 === 0;
          const r1 = R * (long ? 0.9 : 0.93), r2 = R * 0.965;
          ctx.strokeStyle = rgba(A, (long ? 0.55 : 0.22) * P);
          ctx.lineWidth = long ? 1.4 : 0.8;
          ctx.beginPath();
          ctx.moveTo(cx + Math.cos(a) * r1, cy + Math.sin(a) * r1);
          ctx.lineTo(cx + Math.cos(a) * r2, cy + Math.sin(a) * r2);
          ctx.stroke();
        }
      }
      ring(R * 0.985, 1, 0.35);

      // rotating arc segments
      const segs = [[0.84, 3, 3, 0.55, 1], [0.78, 1.5, 6, 0.35, -1.6]];
      segs.forEach(([rr, lw, count, len, dir]) => {
        for (let i = 0; i < count; i++) {
          const a0 = t * spin * dir + (i / count) * Math.PI * 2;
          ctx.beginPath();
          ctx.strokeStyle = rgba(B, 0.75 * P);
          ctx.lineWidth = lw * (this.detail > 0.5 ? 1 : 1.6);
          ctx.arc(cx, cy, R * rr, a0, a0 + len);
          ctx.stroke();
        }
      });

      // voice bars around the core
      const n = this.bars.length;
      for (let i = 0; i < n; i++) {
        const target = lv * (0.55 + 0.45 * Math.sin(i * 1.7 + t * 9)) + (this.state === "listening" ? 0.04 : 0);
        this.bars[i] += (target - this.bars[i]) * 0.3;
        const a = (i / n) * Math.PI * 2 - Math.PI / 2;
        const r1 = R * 0.64, r2 = r1 + R * (0.02 + 0.13 * this.bars[i]);
        ctx.strokeStyle = rgba(B, (0.25 + 0.6 * this.bars[i]) * P);
        ctx.lineWidth = this.detail > 0.5 ? 2 : 2.4;
        ctx.beginPath();
        ctx.moveTo(cx + Math.cos(a) * r1, cy + Math.sin(a) * r1);
        ctx.lineTo(cx + Math.cos(a) * r2, cy + Math.sin(a) * r2);
        ctx.stroke();
      }

      // the reactor ring: ten coil blocks
      const coilR = R * 0.5, coils = 10;
      ring(coilR * 1.18, 1.2, 0.5);
      for (let i = 0; i < coils; i++) {
        const a0 = (i / coils) * Math.PI * 2 + t * 0.12;
        const a1 = a0 + (Math.PI * 2 / coils) * 0.72;
        ctx.beginPath();
        ctx.arc(cx, cy, coilR * 1.08, a0, a1);
        ctx.arc(cx, cy, coilR * 0.84, a1, a0, true);
        ctx.closePath();
        ctx.fillStyle = rgba(A, (0.16 + 0.1 * Math.sin(t * 2 + i)) * P + 0.25 * lv);
        ctx.strokeStyle = rgba(B, 0.6 * P);
        ctx.lineWidth = 1;
        ctx.fill();
        ctx.stroke();
      }
      ring(coilR * 0.78, 1.5, 0.6);

      // the core
      const pulse = 0.5 + 0.5 * Math.sin(t * (this.state === "listening" ? 5 : this.state === "confirm" ? 7 : 1.6));
      const cr = coilR * (0.5 + 0.06 * pulse + 0.22 * lv + 0.15 * this.flash) * (0.4 + 0.6 * P);
      const core = ctx.createRadialGradient(cx, cy, 0, cx, cy, cr * 1.9);
      core.addColorStop(0, rgba([255, 255, 255], 0.95 * P));
      core.addColorStop(0.28, rgba(B, 0.9 * P));
      core.addColorStop(0.55, rgba(A, 0.45 * P));
      core.addColorStop(1, rgba(A, 0));
      ctx.fillStyle = core;
      ctx.beginPath();
      ctx.arc(cx, cy, cr * 1.9, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }
  }
  window.Reactor = Reactor;
})();
