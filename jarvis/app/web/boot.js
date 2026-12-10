/* The launch: a suit powering up. Timed to the intro music (jarvis/app/score.py):
   0-2.4 s power-up, 2.4-7.2 s riff (checks, helmet scan), 7.2 lock, 7.5 s THE HIT (reactor ignites).
   Every check line is a real startup check reported by JARVIS. */
(function () {
  let RIFF = 2400, LOCK = 7200, HIT = 7500, MIN_END = 9800;
  const MAX_WAIT = 45000;
  const $ = (id) => document.getElementById(id);
  const queue = [], shown = [];
  let ready = false, t0 = 0, running = false, done = null, finished = false, lastCheck = 0;
  let core = null, raf = 0, hitDone = false, skipped = false;
  let beats = [];                        // the beat between power-up and the hit, for flashes
  function setTiming(tm) {
    if (tm) { RIFF = tm.riff; LOCK = tm.lock; HIT = tm.hit; }
    MIN_END = Math.max(9800, HIT + 2300);
    beats = [];
    const step = (tm && tm.beat) || 600;
    for (let b = RIFF; b < LOCK; b += step) beats.push(b);
  }

  function line(label, value, ok) {
    const el = document.createElement("div");
    el.className = "ln";
    const a = document.createElement("span"); a.textContent = label;
    const d = document.createElement("span"); d.className = "dots"; d.textContent = " ".padEnd(80, ".");
    const b = document.createElement("span"); b.className = ok ? "ok" : "bad"; b.textContent = value;
    el.append(a, d, b);
    return el;
  }

  function report(label, value, ok) { queue.push([label, value, ok]); }
  function setReady() { ready = true; }

  function helmetPaths() { return [...document.querySelectorAll("#helmet .hp")]; }

  function prepHelmet() {
    helmetPaths().forEach((p) => {
      const L = p.getTotalLength ? p.getTotalLength() : 1000;
      p.style.strokeDasharray = L;
      p.style.strokeDashoffset = L;
      p.dataset.len = L;
    });
  }

  function drawFx(ctx, w, h, t) {
    ctx.clearRect(0, 0, w, h);
    const cx = w / 2, cy = h / 2, R = Math.min(w, h) * 0.32;
    // grid fading in
    const g = Math.min(1, t / 2000) * (t > HIT ? Math.max(0, 1 - (t - HIT) / 1200) : 1);
    ctx.strokeStyle = `rgba(79,209,255,${0.05 * g})`;
    ctx.lineWidth = 1;
    for (let x = (cx % 60); x < w; x += 60) { ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke(); }
    for (let y = (cy % 60); y < h; y += 60) { ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke(); }
    // scan line sweeping down during power-up and riff
    if (t < HIT) {
      const sy = ((t % 2400) / 2400) * h;
      const grad = ctx.createLinearGradient(0, sy - 80, 0, sy);
      grad.addColorStop(0, "rgba(79,209,255,0)");
      grad.addColorStop(1, `rgba(79,209,255,${0.12 * g})`);
      ctx.fillStyle = grad; ctx.fillRect(0, sy - 80, w, 80);
      ctx.fillStyle = `rgba(191,244,255,${0.5 * g})`; ctx.fillRect(0, sy, w, 1);
    }
    // targeting reticle around the helmet
    if (t > 1200 && t < HIT + 600) {
      const a = Math.min(1, (t - 1200) / 1200) * (t > HIT ? Math.max(0, 1 - (t - HIT) / 600) : 1);
      const locking = t > LOCK;
      const r = R * (locking ? 1.0 : 1.18 - 0.18 * Math.min(1, (t - RIFF) / (LOCK - RIFF)));
      ctx.save(); ctx.translate(cx, cy);
      ctx.strokeStyle = locking ? `rgba(255,184,92,${a})` : `rgba(79,209,255,${0.7 * a})`;
      ctx.lineWidth = 1.5;
      ctx.setLineDash([2, 10]);
      ctx.rotate(t / 1400);
      ctx.beginPath(); ctx.arc(0, 0, r * 1.08, 0, Math.PI * 2); ctx.stroke();
      ctx.setLineDash([]);
      ctx.rotate(-t / 700);
      for (let i = 0; i < 4; i++) {
        ctx.rotate(Math.PI / 2);
        ctx.beginPath(); ctx.arc(0, 0, r, -0.25, 0.25); ctx.stroke();
        ctx.beginPath(); ctx.moveTo(r * 1.12, 0); ctx.lineTo(r * 1.22, 0); ctx.stroke();
      }
      ctx.restore();
      if (locking) {
        ctx.fillStyle = `rgba(255,184,92,${a})`;
        ctx.font = "500 12px 'Cascadia Mono', Consolas, 'SF Mono', Menlo, monospace";
        ctx.textAlign = "center";
        ctx.fillText("T A R G E T   L O C K", cx, cy - r * 1.3);
      }
    }
    // beat flashes
    for (const b of beats) {
      const d = t - b;
      if (d >= 0 && d < 160) {
        ctx.fillStyle = `rgba(79,209,255,${0.06 * (1 - d / 160)})`;
        ctx.fillRect(0, 0, w, h);
      }
    }
    // the hit: white flash and shockwaves
    if (t >= HIT) {
      const d = t - HIT;
      if (d < 500) { ctx.fillStyle = `rgba(230,250,255,${0.85 * (1 - d / 500)})`; ctx.fillRect(0, 0, w, h); }
      for (let k = 0; k < 3; k++) {
        const dd = d - k * 140;
        if (dd > 0 && dd < 1600) {
          const rr = R * 0.4 + (Math.max(w, h)) * (dd / 1600);
          ctx.strokeStyle = `rgba(110,225,255,${0.5 * (1 - dd / 1600)})`;
          ctx.lineWidth = 2 + 4 * (1 - dd / 1600);
          ctx.beginPath(); ctx.arc(cx, cy, rr, 0, Math.PI * 2); ctx.stroke();
        }
      }
    }
  }

  function frame() {
    if (!running) return;
    const now = performance.now(), t = now - t0;
    const fx = $("bootfx"), ctx = fx.getContext("2d"), d = window.devicePixelRatio || 1;
    const w = fx.clientWidth, h = fx.clientHeight;
    if (fx.width !== Math.round(w * d)) { fx.width = Math.round(w * d); fx.height = Math.round(h * d); }
    ctx.setTransform(d, 0, 0, d, 0, 0);
    drawFx(ctx, w, h, t);

    // header, side, power bar
    if (t > 300) $("bHead").style.opacity = 1;
    if (t > RIFF) { $("bSide").style.opacity = 1; $("bPower").style.opacity = 1; }
    const pct = Math.max(0, Math.min(100, Math.round(((t - RIFF) / (HIT - RIFF)) * 100)));
    $("bPct").textContent = pct + "%";
    $("bFill").style.width = pct + "%";

    // the helmet draws itself in, then hands over to the reactor
    const draw = Math.max(0, Math.min(1, (t - 400) / 5200));
    helmetPaths().forEach((p, i) => {
      const k = Math.max(0, Math.min(1, draw * 1.4 - i * 0.06));
      p.style.strokeDashoffset = (1 - k) * +p.dataset.len;
    });
    if (t > 4000) $("callouts").setAttribute("opacity", Math.min(1, (t - 4000) / 600));
    $("helmet").style.opacity = t < HIT ? 1 : Math.max(0, 1 - (t - HIT) / 400);

    // real checks, one every 320 ms from the riff on
    if (t > RIFF - 600 && queue.length && now - lastCheck > 320) {
      lastCheck = now;
      const [label, value, ok] = queue.shift();
      const el = line(label, value, ok);
      $("bChecks").append(el);
      requestAnimationFrame(() => el.classList.add("in"));
      shown.push(label);
      const lines = $("bChecks").children;
      if (lines.length > 12) lines[0].remove();
    }

    // the reactor ignites on the hit
    if (t >= HIT && !hitDone) { hitDone = true; core.pulse(); }
    core.power = t < HIT ? 0 : Math.min(1, (t - HIT) / 700);
    core.draw(now);

    if (t > HIT + 900) {
      $("bFinal").style.opacity = 1;
      if (!ready) $("bFinal").firstChild.textContent = "CORE ONLINE · FINISHING START-UP";
      else $("bFinal").firstChild.textContent = "ALL SYSTEMS ONLINE";
    }
    if ((t > MIN_END && ready && !queue.length) || t > MAX_WAIT) return finish();
    raf = requestAnimationFrame(frame);
  }

  function finish() {
    if (finished) return;
    finished = true; running = false;
    cancelAnimationFrame(raf);
    $("boot").classList.add("gone");
    setTimeout(() => { $("boot").style.display = "none"; }, 1200);
    if (done) done(skipped);
  }

  function skip() {
    if (!running) return;
    skipped = true;
    if (window.pywebview) window.pywebview.api.stop_intro();
    finish();
  }

  async function run(opts) {
    done = opts.onDone;
    setTiming(opts.timing);
    $("bFinalSub").textContent = opts.greeting || "";
    prepHelmet();
    core = new Reactor($("bootCore"), { power: 0 });
    fillSide(opts.side || {});
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") skip(); });
    $("boot").addEventListener("click", skip);
    if (opts.intro && window.pywebview) {
      try { await window.pywebview.api.play_intro(); } catch (e) { /* silent launch */ }
    }
    t0 = performance.now();
    running = true;
    raf = requestAnimationFrame(frame);
  }

  function fillSide(s) {
    const el = $("bSide");
    const rows = [];
    const d = new Date();
    rows.push(["DATE", d.toLocaleDateString(undefined, { weekday: "short", day: "numeric", month: "short" }).toUpperCase()]);
    rows.push(["TIME", d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })]);
    if (s.battery) rows.push(["POWER CELL", s.battery.percent + "%" + (s.battery.plugged ? " · CHARGING" : "")]);
    if (s.wifi) rows.push(["UPLINK", s.wifi.connected ? (s.wifi.name || "CONNECTED").toUpperCase() : "NONE"]);
    if (s.cpu !== undefined) rows.push(["PROCESSOR", s.cpu + "% LOAD"]);
    if (s.memory !== undefined) rows.push(["MEMORY", s.memory + "% IN USE"]);
    el.textContent = "";
    rows.forEach(([k, v]) => {
      const r = document.createElement("div");
      const b = document.createElement("b"); b.textContent = v;
      r.append(k + "  ", b);
      el.append(r);
    });
  }

  window.Boot = { run, report, ready: setReady, skip };
})();
