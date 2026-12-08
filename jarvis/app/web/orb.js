(function () {
  const $ = (id) => document.getElementById(id);
  const TEXT = { idle: "Standing by", listening: "Listening", thinking: "Working", speaking: "JARVIS", confirm: "Needs your yes", offline: "Offline" };
  const IDLE_LINE = "Say “Hey Jarvis”";
  let reactor, state = "idle", said = "";
  function setState(s, line) {
    state = s;
    reactor.setState(s);
    $("k").textContent = TEXT[s] || s;
    $("k").className = "k " + s;
    if (s === "thinking") { said = ""; $("line").textContent = line && line.trim() ? line.trim() : "On it…"; }
    else if (s === "confirm") $("line").textContent = line || "Waiting for your yes or no";
    else if (s === "listening") $("line").textContent = "Go ahead…";
    else if (s === "idle") $("line").textContent = said ? said.slice(-120) : IDLE_LINE;
    $("stop").hidden = s === "idle" || s === "offline";
  }
  window.J = {
    batch(msgs) {
      for (const m of msgs) {
        if (m.type === "state") setState(m.state, m.line);
        else if (m.type === "say") { said = (said + m.text).slice(-400); $("line").textContent = said.slice(-90); }
        else if (m.type === "level") reactor.level = m.level;
        else if (m.type === "camera") $("cam").hidden = !m.on;
        else if (m.type === "gestures") $("gest").classList.toggle("on", !!m.on);
      }
    },
  };
  function loop() { reactor.draw(); requestAnimationFrame(loop); }
  function start() {
    reactor = new Reactor($("orb"), { detail: 0 });
    loop();
    const api = window.pywebview.api;
    $("orb").onclick = () => api.expand();
    $("open").onclick = () => api.expand();
    $("talk").onclick = () => api.listen();
    $("hud").onclick = () => api.hud_open();
    $("gest").onclick = async () => { const p = await api.gestures_toggle(); $("gest").classList.toggle("on", !!p.gestures); };
    $("cam").onclick = (e) => { e.stopPropagation(); api.camera_off(); };
    $("screen").onclick = () => { setState("thinking", "Looking at your screen…"); api.screen_help(); };
    $("stop").onclick = () => api.stop();
    api.hello().then((h) => setState(h.state || "idle", ""));
  }
  if (window.pywebview && window.pywebview.api) start();
  else window.addEventListener("pywebviewready", start, { once: true });
})();
