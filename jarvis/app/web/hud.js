/* HUD mode. Everything from outside (calendar titles, song names, the city) is set with textContent.
   Closes on Escape or any click; Python closes it on "close HUD", the timeout and (camera on) looking away. */
(function () {
  const $ = (id) => document.getElementById(id);
  const api = () => window.pywebview && window.pywebview.api;
  const WX = {
    sun: '<circle cx="32" cy="32" r="11"/><path d="M32 8v6M32 50v6M8 32h6M50 32h6M15 15l4 4M45 45l4 4M15 49l4-4M45 19l4-4"/>',
    moon: '<path d="M42 44a18 18 0 0 1-20-28 18 18 0 1 0 20 28z"/>',
    cloud: '<path d="M20 46h26a10 10 0 0 0 0-20 14 14 0 0 0-27 3 9 9 0 0 0 1 17z"/>',
    "cloud-sun": '<circle cx="24" cy="22" r="8"/><path d="M24 6v4M8 22h4M12 10l3 3M36 10l-3 3"/><path d="M24 50h22a9 9 0 0 0 0-18 12 12 0 0 0-23 3 8 8 0 0 0 1 15z"/>',
    rain: '<path d="M20 38h26a10 10 0 0 0 0-20 14 14 0 0 0-27 3 9 9 0 0 0 1 17z"/><path d="M24 44l-3 8M34 44l-3 8M44 44l-3 8"/>',
    snow: '<path d="M20 38h26a10 10 0 0 0 0-20 14 14 0 0 0-27 3 9 9 0 0 0 1 17z"/><path d="M24 46v6M21 49h6M36 46v6M33 49h6"/>',
    sleet: '<path d="M20 38h26a10 10 0 0 0 0-20 14 14 0 0 0-27 3 9 9 0 0 0 1 17z"/><path d="M24 44l-3 8M36 46v6M33 49h6"/>',
    storm: '<path d="M20 36h26a10 10 0 0 0 0-20 14 14 0 0 0-27 3 9 9 0 0 0 1 17z"/><path d="M34 38l-6 9h7l-5 9"/>',
    fog: '<path d="M14 26h36M10 34h44M16 42h32M22 50h20"/>',
  };
  const icon = (name) => `<svg viewBox="0 0 64 64">${WX[name] || WX.cloud}</svg>`;
  let open = false, data = null, poll = null, timer = null;

  // ------------------------------------------------------------------ clock
  function tick() {
    const d = new Date();
    let h = d.getHours(); const ampm = h >= 12 ? "PM" : "AM"; h = h % 12 || 12;
    $("hh").textContent = String(h); $("mm").textContent = String(d.getMinutes()).padStart(2, "0"); $("ampm").textContent = ampm;
    $("date").textContent = d.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" });
    $("ss").textContent = "SEC " + String(d.getSeconds()).padStart(2, "0");
    const circ = 2 * Math.PI * 174; $("secRing").style.strokeDasharray = `${(circ * d.getSeconds() / 60).toFixed(1)} 1100`;
    if (data && data.left_at) {
      const left = Math.max(0, Math.round((data.left_at - Date.now()) / 1000));
      $("left").textContent = left ? "CLOSES IN " + left + "S" : "";
    }
  }

  // ------------------------------------------------------------------ tiles
  function show(id, on) { const e = $(id); if (e) e.classList.toggle("hidden", !on); }
  function gauge(id, value, warnBelow, badBelow, invert) {
    const g = $(id); const v = value == null ? null : Math.max(0, Math.min(100, value));
    g.querySelector(".n").textContent = v == null ? "--" : v + "%";
    g.querySelector(".gv").style.strokeDasharray = `${((v || 0) / 100 * 264).toFixed(1)} 264`;
    const level = v == null ? 0 : invert ? (v <= badBelow ? 2 : v <= warnBelow ? 1 : 0) : (v >= badBelow ? 2 : v >= warnBelow ? 1 : 0);
    g.classList.toggle("warn", level === 1); g.classList.toggle("bad", level === 2);
  }
  function render(d) {
    data = d;
    document.documentElement.style.setProperty("--a", String(d.anim == null ? 0.7 : d.anim));
    if (d.left) data.left_at = Date.now() + d.left * 1000; else { data.left_at = 0; $("left").textContent = ""; }
    const tiles = new Set(d.tiles || []);
    show("tWeather", tiles.has("weather")); show("tCal", tiles.has("calendar")); show("tMusic", tiles.has("music"));
    show("tSys", tiles.has("battery") || tiles.has("cpu") || tiles.has("memory"));
    show("gBattery", tiles.has("battery")); show("gCpu", tiles.has("cpu")); show("gMemory", tiles.has("memory"));
    document.querySelector(".core").style.visibility = tiles.has("clock") ? "" : "hidden";

    const w = d.weather;
    if (w) {
      $("wUnit").textContent = "°" + (d.units || "F");
      if (w.ok) {
        $("wIcon").innerHTML = icon(w.icon);
        $("wTemp").textContent = w.temp == null ? "--" : w.temp; $("wText").textContent = (w.text || "") + (w.feels != null ? " · feels " + w.feels + "°" : "");
        $("wHigh").textContent = w.high == null ? "--" : w.high + "°"; $("wLow").textContent = w.low == null ? "--" : w.low + "°";
        $("wRain").textContent = w.rain == null ? "--" : w.rain + "%"; $("wWind").textContent = w.wind == null ? "--" : w.wind + " " + (w.wind_units || "");
        $("wPlace").textContent = (w.place || "").toUpperCase(); $("wWhy").textContent = "";
      } else { $("wIcon").innerHTML = icon("cloud"); $("wWhy").textContent = w.why || ""; $("wPlace").textContent = ""; }
    }
    if (d.calendar) {
      const ul = $("cList"); ul.textContent = "";
      $("cCount").textContent = d.calendar.length ? d.calendar.length + (d.calendar.length === 1 ? " THING" : " THINGS") : "";
      if (!d.calendar.length) { const li = document.createElement("li"); li.className = "none"; li.textContent = "Nothing on today. Clear skies."; ul.append(li); }
      d.calendar.forEach((c) => {
        const li = document.createElement("li");
        const tm = document.createElement("span"); tm.className = "tm"; tm.textContent = c.time || "Today";
        const tt = document.createElement("span"); tt.className = "tt"; tt.textContent = c.title;
        li.append(tm, tt);
        if (c.course) { const cs = document.createElement("span"); cs.className = "cs"; cs.textContent = c.course; li.append(cs); }
        ul.append(li);
      });
    }
    const s = d.system || {};
    if (d.system) {
      const b = s.battery;
      gauge("gBattery", b ? b.percent : null, 30, 15, true);
      gauge("gCpu", s.cpu, 70, 90, false); gauge("gMemory", s.memory, 75, 90, false);
      $("bNote").textContent = b ? (b.plugged ? "" : (b.percent <= 15 ? "Battery low: plug in soon." : "")) : "";
      $("gBattery").querySelector(".k").textContent = b && b.plugged ? "CHARGING" : "BATTERY";
    }
    const m = d.music;
    if (m) {
      $("mEq").classList.toggle("on", !!m.playing);
      $("mTitle").textContent = m.title || "Nothing playing";
      $("mArtist").textContent = m.title ? (m.artist || "") + (m.paused ? (m.artist ? " · " : "") + "Paused" : "") : "";
      $("mApp").textContent = (m.app || "").toUpperCase();
    }
  }
  async function refresh() {
    const a = api(); if (!a || !open) return;
    try { render(await a.hud_data()); } catch (e) { /* keep the last picture */ }
  }

  // ------------------------------------------------------------------ open / close
  let openedAt = 0;
  function doOpen() {
    open = true; openedAt = Date.now();
    document.body.classList.remove("leaving", "on");
    void document.body.offsetWidth;                       // restart the slide-in
    refresh().then(() => requestAnimationFrame(() => document.body.classList.add("on")));
    clearInterval(poll); poll = setInterval(refresh, 2000);
    clearInterval(timer); timer = setInterval(tick, 250); tick();
    window.focus();
  }
  function doClose() {
    open = false; clearInterval(poll);
    document.body.classList.add("leaving");
    setTimeout(() => { document.body.classList.remove("on", "leaving"); clearInterval(timer); }, 500);
  }
  function askClose() { if (open && api()) api().hud_close(); }
  window.HUD = { msg(m) { if (m.type === "open") doOpen(); else if (m.type === "close") doClose(); } };
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") askClose(); });
  document.addEventListener("pointerdown", askClose);          // a click or a tap
  // Switching away (Windows key, Alt+Tab, clicking another screen) closes it too, so the full-screen
  // HUD can never be left covering the taskbar. Ignored for a moment after opening while focus settles.
  window.addEventListener("blur", () => { if (Date.now() - openedAt > 1200) askClose(); });
  tick();
})();
