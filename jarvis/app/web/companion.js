// JARVIS on your phone (jarvis/companion.py). The QR code's link carries this phone's key after the
// "#", which the browser never sends. The key stays on the phone; every request is signed with it
// (HMAC-SHA256 of the time, a counter, the path and the body) and the laptop checks the signature.
// Phone browsers only offer their own crypto on https pages, so SHA-256 is written out here.
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const STORE = "jarvis-phone";

  // ---------------------------------------------------------------- SHA-256 and HMAC (FIPS 180-4)
  const ror = (x, n) => (x >>> n) | (x << (32 - n));
  const primes = [];
  for (let c = 2; primes.length < 64; c++) if (primes.every((p) => c % p)) primes.push(c);
  const frac = (x) => ((x - Math.floor(x)) * 4294967296) >>> 0;
  const K = new Uint32Array(primes.map((p) => frac(Math.cbrt(p))));
  const H0 = primes.slice(0, 8).map((p) => frac(Math.sqrt(p)));
  function sha256(bytes) {
    const len = bytes.length, n = ((len + 9 + 63) >> 6) << 6;
    const m = new Uint8Array(n); m.set(bytes); m[len] = 0x80;
    const dv = new DataView(m.buffer);
    dv.setUint32(n - 4, (len * 8) >>> 0); dv.setUint32(n - 8, Math.floor(len / 536870912));
    const H = new Uint32Array(H0), W = new Uint32Array(64);
    for (let off = 0; off < n; off += 64) {
      for (let i = 0; i < 16; i++) W[i] = dv.getUint32(off + i * 4);
      for (let i = 16; i < 64; i++) {
        const x = W[i - 15], y = W[i - 2];
        W[i] = W[i - 16] + (ror(x, 7) ^ ror(x, 18) ^ (x >>> 3)) + W[i - 7] + (ror(y, 17) ^ ror(y, 19) ^ (y >>> 10));
      }
      let a = H[0], b = H[1], c = H[2], d = H[3], e = H[4], f = H[5], g = H[6], h = H[7];
      for (let i = 0; i < 64; i++) {
        const t1 = (h + (ror(e, 6) ^ ror(e, 11) ^ ror(e, 25)) + ((e & f) ^ (~e & g)) + K[i] + W[i]) | 0;
        const t2 = ((ror(a, 2) ^ ror(a, 13) ^ ror(a, 22)) + ((a & b) ^ (a & c) ^ (b & c))) | 0;
        h = g; g = f; f = e; e = (d + t1) | 0; d = c; c = b; b = a; a = (t1 + t2) | 0;
      }
      H[0] += a; H[1] += b; H[2] += c; H[3] += d; H[4] += e; H[5] += f; H[6] += g; H[7] += h;
    }
    const out = new Uint8Array(32), odv = new DataView(out.buffer);
    H.forEach((v, i) => odv.setUint32(i * 4, v));
    return out;
  }
  function hmac(key, msg) {
    const k = new Uint8Array(64); k.set(key.length > 64 ? sha256(key) : key);
    const inner = new Uint8Array(64 + msg.length), outer = new Uint8Array(96);
    for (let i = 0; i < 64; i++) { inner[i] = k[i] ^ 0x36; outer[i] = k[i] ^ 0x5c; }
    inner.set(msg, 64); outer.set(sha256(inner), 64);
    return sha256(outer);
  }
  const hex = (b) => Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
  const utf8 = (s) => new TextEncoder().encode(s);
  function unb64url(s) {
    const t = atob(s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4));
    return Uint8Array.from(t, (ch) => ch.charCodeAt(0));
  }
  window.__jarvisSign = (key, msg) => hex(hmac(unb64url(key), utf8(msg)));   // checked by the tests

  // ---------------------------------------------------------------- this phone's key
  // The key in the QR code is used once: the laptop answers the first request with a new key, wrapped in
  // the old one (takeKey), and the old key stops working. me.f is a fingerprint of the link's old key, so
  // opening that link again keeps the new key instead of going back to the dead one.
  const fp = (k) => hex(sha256(utf8("jarvis-link\n" + k))).slice(0, 32);
  const save = () => { try { localStorage.setItem(STORE, JSON.stringify(me)); } catch (e) { /* private browsing */ } };
  let me = null, pc = 0;          // pc: the poll counter (in memory; a replayed poll is refused)
  try { me = JSON.parse(localStorage.getItem(STORE) || "null"); } catch (e) { me = null; }
  const h = new URLSearchParams(location.hash.slice(1));
  if (h.get("d") && h.get("k") && !(me && me.d === h.get("d") && (me.k === h.get("k") || me.f === fp(h.get("k"))))) {
    me = { d: h.get("d"), k: h.get("k"), c: Date.now() };     // the counter starts high and only goes up
    save();
  }
  // A key stays after the "#" (browsers never send that part). On an iPhone, a page added to the Home
  // Screen gets its own storage, empty, and opens the link it was added from: without a key there, the
  // home-screen JARVIS would start unpaired. So the address keeps one, but always the phone's current
  // key: once the QR key is replaced, the address shows the new one, and the code, a photo of it or the
  // link in a history list is useless.
  function linkKey() {
    const now = new URLSearchParams(location.hash.slice(1));
    if (me && me.k && now.get("k") && now.get("k") !== me.k)
      history.replaceState(null, "", location.pathname + location.search + "#d=" + encodeURIComponent(me.d) + "&k=" + encodeURIComponent(me.k));
  }
  linkKey();
  const unhex = (s) => Uint8Array.from(s.match(/../g) || [], (x) => parseInt(x, 16));
  function joined(...parts) {
    const out = new Uint8Array(parts.reduce((n, p) => n + p.length, 0)); let o = 0;
    parts.forEach((p) => { out.set(p, o); o += p.length; });
    return out;
  }
  // The laptop's new key, as companion.py wrap_key() sends it: nonce.ciphertext.tag (hex). The tag proves
  // it came from the laptop (only it and this phone know the old key); the pad hides the new key.
  function takeKey(wrapped) {
    const p = String(wrapped || "").split(".");
    if (p.length !== 3 || !/^[0-9a-f]{32}$/.test(p[0]) || !/^[0-9a-f]{64}$/.test(p[1])) return false;
    const old = unb64url(me.k), nonce = unhex(p[0]), ct = unhex(p[1]);
    if (hex(hmac(old, joined(utf8("jarvis-rekey-tag\n" + me.d + "\n"), nonce, ct))) !== p[2]) return false;
    const pad = hmac(old, joined(utf8("jarvis-rekey\n" + me.d + "\n"), nonce));
    const raw = ct.map((b, i) => b ^ pad[i]);
    me.f = fp(me.k);
    me.k = btoa(String.fromCharCode.apply(null, Array.from(raw))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
    save(); linkKey();
    return true;
  }

  function unpaired(why) {
    document.body.classList.add("unpaired");
    if (why) $("unpairedWhy").textContent = why;
    $("status").textContent = "Not paired"; $("dot").className = "dot";
  }

  // Every request is signed: the time, a counter, the path and the body's bytes. "X-Jarvis-Rekey" says
  // this page can take a new key: the laptop then answers with one (X-Jarvis-New-Key) instead, and the
  // request goes again, signed with it.
  async function signed(path, bytes, type, again) {
    const ts = Math.floor(Date.now() / 1000);
    let count = 0;
    // Each action's number only goes up. It follows the clock, so the Safari JARVIS and the home-screen
    // JARVIS (same key, separate storage) never reuse each other's numbers. Polls count on their own.
    if (path !== "/api/poll") { me.c = Math.max(me.c + 1, Date.now()); count = me.c; save(); }
    else { pc = Math.max(pc + 1, Date.now()); count = pc; }
    const head = utf8(`${ts}\n${count}\n${path}\n`), msg = new Uint8Array(head.length + bytes.length);
    msg.set(head); msg.set(bytes, head.length);
    const r = await fetch(path, { method: "POST", body: bytes, headers: { "Content-Type": type, "X-Jarvis-Rekey": "1",
      "X-Jarvis-Device": me.d, "X-Jarvis-Time": String(ts), "X-Jarvis-Count": String(count), "X-Jarvis-Sig": hex(hmac(unb64url(me.k), msg)) } });
    const nk = r.headers.get("X-Jarvis-New-Key");
    if (nk && !again && takeKey(nk)) return signed(path, bytes, type, true);
    return r;
  }
  async function api(path, obj, retry, raw) {
    const r = await signed(path, raw || utf8(JSON.stringify(obj || {})), raw ? "application/octet-stream" : "application/json");
    const data = await r.json().catch(() => ({ ok: false, error: "The laptop sent something odd." }));
    if (r.status === 409 && !retry) { if (data.count) pc = Math.max(pc, data.count); return api(path, obj, true, raw); }
    if (r.status === 401) { if (/paired/.test(data.error || "")) { localStorage.removeItem(STORE); unpaired(data.error); } throw new Error(data.error); }
    if (!r.ok) { const e = new Error(data.error || "The laptop said no."); e.why = data.why; e.secure = data.secure || ""; e.moved = !!data.moved; throw e; }
    return data;
  }
  // Once this phone uses the secure address, this plain-http copy forgets the key it kept, so nobody on
  // the Wi-Fi can lift it from here later. The key stays in memory just long enough for “Switch to the
  // secure address” to carry it across; what's left behind only says where JARVIS went.
  let movedAway = false;
  function forgetHere(url) {
    if (location.protocol === "https:") return;
    try { localStorage.setItem(STORE, JSON.stringify({ moved: /^https:\/\//.test(url || "") ? url : "" })); } catch (e) { /* private browsing */ }
    if (location.hash) history.replaceState(null, "", location.pathname + location.search);
    movedAway = true; clearInterval(timer);
  }
  function needSecure(url, moved, text) {
    if (url) secureUrl = url;
    $("secureCard").hidden = !secureUrl || window.isSecureContext;
    if (moved) forgetHere(secureUrl);
    banner(text);
  }

  // ---------------------------------------------------------------- the page
  let since = 0, timer = null, answered = null, session = null, secureUrl = "", speakNext = false;
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  function banner(text) { $("banner").textContent = text || ""; $("banner").classList.toggle("show", !!text); }
  function addMsg(who, text) {
    $("empty").hidden = true;
    const m = el("div", "msg " + who, text);
    $("chat").append(m);
    window.scrollTo(0, document.body.scrollHeight);
    return m;
  }
  const mb = (n) => n > 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB";
  // A file JARVIS sent from the laptop: fetched (signed) only when you tap it, then saved by the phone.
  function fileButton(f) {
    const b = el("button", "get", "⬇ " + f.name + " · " + mb(f.size)); b.type = "button";
    b.onclick = async () => {
      b.disabled = true; b.textContent = "Getting " + f.name + "…";
      try {
        const r = await signed("/api/file/" + f.id, new Uint8Array(0), "application/octet-stream");
        if (!r.ok) throw new Error(((await r.json().catch(() => ({}))).error) || "The laptop said no.");
        const url = URL.createObjectURL(await r.blob());
        const a = el("a"); a.href = url; a.download = f.name; document.body.append(a); a.click(); a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 60000);
        b.textContent = "✓ " + f.name;
      } catch (e) { banner(e.message); b.textContent = "⬇ " + f.name + " · " + mb(f.size); }
      b.disabled = false;
    };
    return b;
  }
  function linkButton(l) {
    const a = el("a", "get", "↗ " + (l.title || l.url));
    if (/^https?:\/\//i.test(l.url)) { a.href = l.url; a.target = "_blank"; a.rel = "noopener noreferrer"; }
    return a;
  }
  function show(d) {
    if (d.session && d.session !== session) {     // JARVIS restarted: its message numbers began again
      const fresh = session !== null; session = d.session;
      if (fresh && since) { since = 0; poll(); return; }
    }
    if (d.shared) {
      (d.shared.files || []).forEach((f) => { if (tray.length < 5) tray.push(Object.assign({ done: true }, f)); });
      if (d.shared.text) $("askIn").value = ($("askIn").value + " " + d.shared.text).trim();
      drawTray();
    }
    const st = d.status || {};
    const busy = d.working || st.busy;
    $("dot").className = "dot " + (busy ? "busy" : st.online ? "on" : "");
    $("status").textContent = busy ? "Working" : st.online ? "Online" : "Offline";
    (d.messages || []).forEach((m) => {
      if (m.id <= since) return;
      since = m.id;
      if (m.fresh) $("chat").querySelectorAll(".msg").forEach((x) => x.remove());   // a new conversation
      const box = addMsg(m.who === "you" ? "you" : "jarvis", m.text);
      if (m.where === "laptop") box.classList.add("laptop");                      // said on the laptop
      if (m.file) box.append(fileButton(m.file));
      if (m.link) box.append(linkButton(m.link));
      if (m.who !== "you") {
        const s = el("button", "say", "🔊"); s.type = "button"; s.setAttribute("aria-label", "Read it out");
        s.onclick = () => { audio(); say(m.text, s); };
        box.append(el("br"), s);
        if (speakNext && m.where !== "laptop") { speakNext = false; say(m.text, s); }     // you asked out loud: JARVIS answers out loud
      }
    });
    secureUrl = d.secure || "";
    $("secureCard").hidden = !secureUrl || window.isSecureContext;
    if (d.moved) needSecure(d.secure, true, "This phone now uses JARVIS's secure address: tap “Switch to the secure address” above (Tailscale on).");
    const q = d.question;
    $("question").classList.toggle("show", !!q && q.id !== answered);
    if (q) $("qText").textContent = "Allow: " + q.text + "?", $("question").dataset.id = q.id;
    const builds = d.builds || [];
    $("buildsCard").hidden = !builds.length;
    const box = $("builds"); box.textContent = "";
    builds.forEach((b) => {
      const row = el("div", "build"), t = el("div", "t");
      t.append(el("div", "n", b.name), el("div", "s", b.status === "working" ? (b.step || "Starting…") : (b.summary || "")));
      row.append(t, el("span", "tag", { working: "Building", done: "Ready", stopped: "Stopped", failed: "Problem" }[b.status] || b.status));
      if (b.status === "working") {
        const s = el("button", "mini", "Stop"); s.type = "button";
        s.onclick = () => api("/api/stop_build", { id: b.id }).then(poll, (e) => banner(e.message));
        row.append(s);
      }
      box.append(row);
    });
  }
  async function poll() {
    if (!me || document.hidden || movedAway) return;
    try { const d = await api("/api/poll", { since }); show(d); if (!d.moved) banner(""); }
    catch (e) {
      if (e.why === "https") { needSecure(e.secure, e.moved, e.message); $("dot").className = "dot"; $("status").textContent = "Secure address only"; return; }
      const reach = e instanceof TypeError || !e.message;          // no answer at all
      if (me) banner(reach ? "Can't reach the laptop. Is it on, and on the same Wi-Fi as this phone?" : e.message);
      $("dot").className = "dot";
      $("status").textContent = e.why === "not_home" ? "Not home Wi-Fi" : "Offline";
    }
  }
  function every() { clearInterval(timer); timer = setInterval(poll, 1500); poll(); }

  // ---------------------------------------------------------------- photos, files and videos
  // Picked files wait as chips above the box and go with the next message, in signed 1 MB pieces.
  let tray = [], sending = false;
  function drawTray() {
    const t = $("tray"); t.textContent = "";
    tray.forEach((f, i) => {
      const c = el("div", "att");
      const kind = f.done ? f.kind : f.type.startsWith("image/") ? "photo" : f.type.startsWith("video/") ? "video" : "file";
      c.append(el("span", "nm", (kind === "photo" ? "🖼 " : kind === "video" ? "🎬 " : "📄 ") + f.name),
        el("span", "pc", f.pct != null ? f.pct + "%" : mb(f.size)));
      if (!sending) { const x = el("button", null, "×"); x.type = "button"; x.onclick = () => { tray.splice(i, 1); drawTray(); }; c.append(x); }
      t.append(c);
    });
  }
  async function upload(f) {
    const s = await api("/api/upload_start", { name: f.name, size: f.size });
    if (!s.ok) throw new Error(s.error);
    for (let off = 0; off < f.size;) {
      const piece = new Uint8Array(await f.slice(off, off + s.chunk).arrayBuffer());
      const r = await api(`/api/upload/${s.id}/${off}`, null, false, piece);
      if (!r.ok) throw new Error(r.error);
      off += piece.length; f.pct = Math.floor((off / f.size) * 100); drawTray();
    }
    const d = await api("/api/upload_done", { id: s.id });
    if (!d.ok) throw new Error(d.error);
    return d.file.id;
  }
  // The chat box wraps onto new lines as you type and grows up to `lines` lines, then scrolls.
  // Setting .value from code (clearing it after sending, shared text) resizes it too.
  function autoGrow(box, lines) {
    const fit = () => {
      box.style.height = "auto";
      const cs = getComputedStyle(box);
      const max = (parseFloat(cs.lineHeight) || 22) * lines + parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom);
      const h = Math.max(48, Math.min(box.scrollHeight + 2, max));
      box.style.height = h + "px";
      box.style.overflowY = box.scrollHeight > max ? "auto" : "hidden";
      document.documentElement.style.setProperty("--askh", h + "px");
    };
    const d = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value");
    Object.defineProperty(box, "value", { configurable: true, get() { return d.get.call(this); }, set(v) { d.set.call(this, v); fit(); } });
    box.addEventListener("input", fit);
    window.addEventListener("resize", fit);
    fit();
  }
  async function send(text) {
    text = (text || "").trim();
    if ((!text && !tray.length) || sending) return;
    sending = true; drawTray();
    try {
      const files = [];
      for (const f of tray) files.push(f.done ? f.id : await upload(f));
      const r = await api("/api/send", { text, files });
      if (!r.ok) banner(r.error); else { tray = []; $("askIn").value = ""; }
    } catch (e) { banner(e.message); tray.forEach((f) => { f.pct = null; }); }
    sending = false; drawTray();
    poll();
  }
  // ---------------------------------------------------------------- talking (hold 🎙) and listening
  // The phone records while you hold 🎙 (or from one tap to the next), the laptop writes down the words,
  // and they go to JARVIS like a typed message. Phones only allow the microphone on https pages.
  let rec = null, downAt = 0, recTimer = null, actx = null, playing = null, talkingUntil = 0;
  function audio() {               // made during a tap, so the phone lets JARVIS's answer play later
    try {
      actx = actx || new (window.AudioContext || window.webkitAudioContext)();
      if (actx.state === "suspended") actx.resume();
    } catch (e) { actx = null; }
    return actx;
  }
  function micUi(state) {
    $("mic").classList.toggle("rec", state === "rec"); $("mic").classList.toggle("wait", state === "wait");
    if (state === "rec") $("listening").textContent = "Listening… let go (or tap 🎙) to send";
    $("listening").classList.toggle("show", state === "rec");
    $("listening").classList.remove("hands");
  }
  async function startRec() {
    if (!window.isSecureContext || !navigator.mediaDevices || !window.MediaRecorder) {
      banner(secureUrl ? "Talking needs the secure address: tap “Switch to the secure address” above."
        : "Talking needs the laptop's secure address. On the laptop, switch on HTTPS in Tailscale, then pair this phone again.");
      return;
    }
    audio();
    let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: true }); }
    catch (e) { banner("JARVIS can't use the microphone. Allow it for this page (Settings › Apps › Safari › Microphone), then try again."); return; }
    const type = ["audio/mp4", "audio/webm;codecs=opus", "audio/webm"].find((t) => MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(t));
    const r = new MediaRecorder(stream, type ? { mimeType: type } : undefined), parts = [];
    r.ondataavailable = (ev) => { if (ev.data && ev.data.size) parts.push(ev.data); };
    r.onstop = () => { stream.getTracks().forEach((t) => t.stop()); hear(new Blob(parts, { type: r.mimeType || "audio/mp4" })); };
    rec = r; r.start(); downAt = Date.now(); micUi("rec"); banner("");
    recTimer = setTimeout(stopRec, 60000);                    // one minute at most
  }
  function stopRec() {
    clearTimeout(recTimer);
    if (rec && rec.state === "recording") { rec.stop(); micUi("wait"); }
    rec = null;
  }
  async function hear(blob) {
    try {
      if (blob.size < 1500) { banner("Hold 🎙 while you speak."); return; }
      const r = await api("/api/voice", null, false, new Uint8Array(await blob.arrayBuffer()));
      if (!r.ok) { banner(r.error); return; }
      speakNext = true;
      await send(r.text);
    } catch (e) { banner(e.message); }
    finally { micUi(""); }
  }
  async function say(text, btn) {
    const ctx = audio();
    if (!ctx || !text) return;
    if (btn) btn.textContent = "…";
    try {
      const r = await signed("/api/speak", utf8(JSON.stringify({ text })), "application/json");
      if (!r.ok) throw new Error(((await r.json().catch(() => ({}))).error) || "JARVIS's voice isn't available right now.");
      const buf = await ctx.decodeAudioData(await r.arrayBuffer());
      if (playing) { try { playing.stop(); } catch (e) { /* already ended */ } }
      playing = ctx.createBufferSource(); playing.buffer = buf; playing.connect(ctx.destination);
      talkingUntil = Date.now() + buf.duration * 1000 + 600;     // hands-free doesn't listen to JARVIS himself
      playing.start();
    } catch (e) { banner(e.message); }
    if (btn) btn.textContent = "🔊";
  }

  // ---------------------------------------------------------------- hands-free: "Hey Jarvis"
  // With 👂 on, this phone watches how loud the microphone is (on the phone itself). When someone speaks,
  // that burst is recorded and sent to the laptop, which only acts on it if it starts with "Jarvis".
  // It turns itself off after five quiet minutes, or when the page is hidden.
  const HANDS_IDLE = 5 * 60000;
  let hands = null;
  function handsUi(text) {
    $("listening").textContent = text || "";
    $("listening").classList.toggle("show", !!text);
    $("listening").classList.toggle("hands", !!hands);
    const chip = $("handsChip"); if (chip) chip.classList.toggle("on", !!hands);
  }
  async function handsOn() {
    if (!window.isSecureContext || !navigator.mediaDevices || !window.MediaRecorder) {
      banner(secureUrl ? "Hands-free needs the secure address: tap “Switch to the secure address” above." : "Hands-free needs the laptop's secure address (HTTPS in Tailscale).");
      return;
    }
    const ctx = audio();
    let stream;
    try { stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } }); }
    catch (e) { banner("JARVIS can't use the microphone. Allow it for this page, then try again."); return; }
    const an = ctx.createAnalyser(); an.fftSize = 1024;
    ctx.createMediaStreamSource(stream).connect(an);
    hands = { stream, an, data: new Float32Array(an.fftSize), floor: 0.01, loud: 0, rec: null, lastLoud: 0, start: 0,
      follow: 0, active: Date.now(), busy: false };
    hands.timer = setInterval(handsTick, 50);
    handsUi("Hands-free: say “Hey Jarvis…”");
  }
  function handsOff(why) {
    if (!hands) return;
    clearInterval(hands.timer);
    if (hands.rec && hands.rec.state === "recording") { hands.rec.onstop = null; hands.rec.stop(); }
    hands.stream.getTracks().forEach((t) => t.stop());
    hands = null; handsUi("");
    if (why) banner(why);
  }
  function handsTick() {
    const h = hands; if (!h) return;
    if (Date.now() - h.active > HANDS_IDLE) { handsOff("Hands-free turned off after five quiet minutes. Tap 👂 to turn it on again."); return; }
    h.an.getFloatTimeDomainData(h.data);
    let sum = 0; for (let i = 0; i < h.data.length; i++) sum += h.data[i] * h.data[i];
    const rms = Math.sqrt(sum / h.data.length), now = Date.now();
    const busy = h.busy || sending || rec || now < talkingUntil;
    if (!h.rec) {
      if (busy) { h.loud = 0; return; }
      if (rms < h.floor * 2.5) h.floor = h.floor * 0.97 + rms * 0.03;     // learn the room's quiet
      h.loud = rms > Math.max(0.02, h.floor * 3.5) ? h.loud + 1 : 0;
      if (h.loud >= 3) {                                                  // 150 ms of speech: record it
        const type = ["audio/mp4", "audio/webm;codecs=opus", "audio/webm"].find((t) => MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(t));
        const r = new MediaRecorder(h.stream, type ? { mimeType: type } : undefined), parts = [];
        r.ondataavailable = (ev) => { if (ev.data && ev.data.size) parts.push(ev.data); };
        r.onstop = () => handsHeard(new Blob(parts, { type: r.mimeType || "audio/mp4" }));
        h.rec = r; h.start = h.lastLoud = now; r.start();
        handsUi(now < h.follow ? "Listening…" : "Hands-free: hearing something…");
      }
      return;
    }
    if (rms > Math.max(0.015, h.floor * 2.5)) h.lastLoud = now;
    if (now - h.lastLoud > 1100 || now - h.start > 12000) { const r = h.rec; h.rec = null; h.busy = true; r.stop(); }
  }
  async function handsHeard(blob) {
    const h = hands; if (!h) return;
    const follow = Date.now() < h.follow;
    try {
      if (blob.size < 1500) return;
      if (follow) {                                       // just said "Hey Jarvis": this is the question
        const r = await api("/api/voice", null, false, new Uint8Array(await blob.arrayBuffer()));
        h.follow = 0;
        if (r.ok && r.text) { h.active = Date.now(); speakNext = true; await send(r.text); }
        return;
      }
      const r = await api("/api/hear", null, false, new Uint8Array(await blob.arrayBuffer()));
      if (!r.ok) { handsOff(r.error); return; }
      if (!r.wake) return;                                 // not for JARVIS: dropped
      h.active = Date.now();
      if (r.text) { speakNext = true; await send(r.text); }
      else { h.follow = Date.now() + 8000; chime(); }      // "Hey Jarvis" on its own: listen for the question
    } catch (e) { banner(e.message); }
    finally {
      if (hands) { hands.busy = false; handsUi(Date.now() < hands.follow ? "Yes? Listening…" : "Hands-free: say “Hey Jarvis…”"); }
    }
  }
  function chime() {
    const ctx = audio(); if (!ctx) return;
    const o = ctx.createOscillator(), g = ctx.createGain();
    o.frequency.value = 880; g.gain.setValueAtTime(0.0001, ctx.currentTime);
    g.gain.exponentialRampToValueAtTime(0.2, ctx.currentTime + 0.02); g.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + 0.25);
    o.connect(g); g.connect(ctx.destination); o.start(); o.stop(ctx.currentTime + 0.3);
    talkingUntil = Date.now() + 350;
  }

  // ---------------------------------------------------------------- the Today card
  let todayAt = 0;
  async function drawToday(force) {
    if (!force && Date.now() - todayAt < 60000) return;
    todayAt = Date.now();
    let d;
    try { d = await api("/api/today", {}); } catch (e) { return; }
    if (!d.ok) return;
    const wx = $("tWx"); wx.textContent = "";
    if (d.weather && d.weather.temp != null) {
      wx.append(d.weather.temp + "°" + (d.weather.units || ""));
      const s = el("small", null, [d.weather.text, d.weather.high != null ? "H " + d.weather.high + "° L " + d.weather.low + "°" : ""].filter(Boolean).join(" · "));
      wx.append(s);
    }
    const box = $("tDue"); box.textContent = "";
    if (!d.calendar) box.append(el("div", "c", "Your school calendar isn't connected on the laptop."));
    else if (!d.due.length) box.append(el("div", "c", d.error || "Nothing due today."));
    d.due.forEach((x) => {
      const row = el("div", "due"), t = el("div", "t");
      t.append(el("div", null, x.title)); if (x.course) t.append(el("div", "c", x.course));
      row.append(t, el("div", "w", x.when || "")); box.append(row);
    });
    if (d.more) box.append(el("div", "c", "and " + d.more + " more"));
    $("tLate").hidden = !d.late; $("tLate").textContent = d.late ? "⚠ " + d.late + " overdue" : "";
    $("tNext").hidden = !d.next;
    if (d.next) $("tNext").textContent = "Next: " + d.next.title + (d.next.day ? " · " + d.next.day : "") + (d.next.when && d.next.when !== "All day" ? " " + d.next.when : "");
    $("today").hidden = false;
    drawFocus(d.focus || { on: false });
    drawNudges(d.nudges || []);
    drawStudyPlan(d.study || [], d.tests || []);
  }

  // ---------------------------------------------------------------- study copilot (stage 1.9)
  function drawStudyPlan(blocks, tests) {
    const sp = $("tStudy"); sp.textContent = ""; sp.hidden = !blocks.length;
    if (blocks.length) {
      sp.append(el("b", null, "📚 Study today"));
      blocks.forEach((b) => sp.append(el("div", null, b.title + " · " + b.minutes + " min")));
    }
    const tt = $("tTests"); tt.textContent = ""; tt.hidden = !tests.length;
    if (tests.length) {
      tt.append(el("b", null, "⏳ Tests"));
      tests.forEach((t) => tt.append(el("div", null, t.title + (t.course ? " (" + t.course + ")" : "") + " · " +
        (t.days_left <= 0 ? "today" : t.days_left === 1 ? "tomorrow" : "in " + t.days_left + " days"))));
    }
  }
  let reviewDeck = null, reviewCard = null;
  function studyHint(t) { $("studyHint").textContent = t || ""; }
  async function drawDecks() {
    $("review").hidden = true; reviewDeck = null;
    let r;
    try { r = await api("/api/study", { action: "decks" }); } catch (e) { studyHint(e.message); return; }
    const box = $("deckList"); box.textContent = ""; box.hidden = false;
    if (!r.ok) { studyHint(r.error); return; }
    studyHint(r.decks.length ? "" : "No decks yet. Send JARVIS your notes or a photo of a page and say “make flashcards from this”.");
    r.decks.forEach((d) => {
      const row = el("div", "due"), t = el("div", "t");
      t.append(el("div", null, d.name), el("div", "c", d.cards + " cards · " + d.known + " known"));
      const acts = el("div", "acts");
      const go = el("button", "mini", d.due ? "Review " + d.due : "Nothing due"); go.type = "button"; go.disabled = !d.due;
      go.onclick = () => reviewStart(d);
      const del = el("button", "mini", "Delete"); del.type = "button";
      del.onclick = async () => {
        if (!confirm("Delete the deck “" + d.name + "” and its " + d.cards + " cards? This can't be undone.")) return;
        try { const x = await api("/api/study", { action: "delete", deck: d.id }); flash(x.ok ? x.note : x.error); } catch (e) { flash(e.message); }
        drawDecks();
      };
      acts.append(go, del); row.append(t, acts); box.append(row);
    });
  }
  function reviewStart(d) { reviewDeck = d; $("deckList").hidden = true; $("review").hidden = false; nextCard(); }
  async function nextCard() {
    let c;
    try { c = await api("/api/study", { action: "next", deck: reviewDeck.id }); } catch (e) { studyHint(e.message); return; }
    if (!c.ok) { studyHint(c.error); return; }
    $("rvDeck").textContent = c.deck;
    if (c.done) { reviewCard = null; flash("All caught up on " + c.deck + "."); drawDecks(); return; }
    reviewCard = c;
    $("rvLeft").textContent = c.left + " left";
    $("rvFront").textContent = c.front; $("rvAns").textContent = c.back;
    $("rvAns").hidden = true; $("rvShowRow").hidden = false; $("rvGrade").hidden = true;
  }
  function showAnswer() { $("rvAns").hidden = false; $("rvShowRow").hidden = true; $("rvGrade").hidden = false; }
  async function gradeCard(g) {
    if (!reviewCard) return;
    try { const r = await api("/api/study", { action: "grade", id: reviewCard.id, result: g }); if (!r.ok) studyHint(r.error); } catch (e) { studyHint(e.message); }
    nextCard();
  }

  // ---------------------------------------------------------------- nudges and focus mode (stage 1.8)
  let focusEnd = 0, focusSubject = "";
  function flash(t) { banner(t); setTimeout(() => { if ($("banner").textContent === t) banner(""); }, 3500); }
  function drawFocus(f) {
    focusEnd = f.on ? Date.now() + f.left * 1000 : 0; focusSubject = f.subject || "";
    focusTick();
  }
  function focusTick() {
    const left = Math.max(0, focusEnd - Date.now());
    $("tFocus").hidden = !left;
    if (!left) return;
    const m = Math.floor(left / 60000), s = Math.floor(left / 1000) % 60;
    $("tFocusText").textContent = "🎯 " + (focusSubject ? focusSubject + " · " : "") + m + ":" + String(s).padStart(2, "0") + " left";
  }
  async function focusStop() {
    try { const r = await api("/api/focus", { action: "stop" }); if (r.note) flash(r.note); } catch (e) { flash(e.message); }
    drawToday(true);
  }
  function drawNudges(list) {
    const box = $("nudgeList"); box.textContent = "";
    $("nudgesCard").hidden = !list.length;
    list.forEach((n) => {
      const row = el("div", "nudge");
      row.append(el("div", "t1", n.title), el("div", "t2", n.body));
      const acts = el("div", "acts");
      const btn = (text, action) => { const b = el("button", "mini", text); b.type = "button"; b.onclick = () => nudgeAct(n, action); acts.append(b); };
      if (n.can_done) btn("✓ Done", "done");
      btn("Snooze 1 h", "snooze");
      btn("Dismiss", "dismiss");
      btn("Not this kind", "never");
      row.append(acts); box.append(row);
    });
  }
  async function nudgeAct(n, action) {
    if (action === "never" && !confirm("Stop all “" + n.label + "” nudges? You can turn them back on under 🔔 Notifications.")) return;
    try { const r = await api("/api/nudge", { id: n.id, action }); flash(r.ok ? r.note : r.error); } catch (e) { flash(e.message); }
    drawToday(true);
  }
  async function drawNudgeSettings() {
    let s;
    try { s = await api("/api/nudge_settings", {}); } catch (e) { return; }
    if (!s.ok) { $("nudgeKinds").textContent = s.error || ""; return; }
    const box = $("nudgeKinds"); box.textContent = "";
    s.kinds.forEach((k) => {
      const lab = el("label", "check"), inp = el("input"); inp.type = "checkbox"; inp.checked = k.on;
      inp.setAttribute("aria-label", k.label);
      inp.onchange = () => nudgeSet(k.key, inp.checked);
      lab.append(inp, " " + k.label); box.append(lab);
    });
    const sel = $("recapTime");
    if (!sel.options.length) s.times.forEach((t) => sel.append(new Option(label12(t), t)));
    sel.value = s.recap_time; $("recapOn").checked = s.recap;
  }
  async function nudgeSet(key, value) {
    try { const r = await api("/api/nudge_settings", { key, value }); notifyHint(r.ok ? "Saved." : r.error); } catch (e) { notifyHint(e.message); }
  }

  // ---------------------------------------------------------------- notifications and the morning brief
  const standalone = () => window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
  const label12 = (t) => { const [h, m] = t.split(":").map(Number); return ((h + 11) % 12 + 1) + ":" + String(m).padStart(2, "0") + (h < 12 ? " AM" : " PM"); };
  function notifyHint(t) { $("notifyHint").textContent = t || ""; }
  async function worker() {
    if (!("serviceWorker" in navigator) || !window.isSecureContext) return null;
    try { await navigator.serviceWorker.register("/sw.js"); return await navigator.serviceWorker.ready; } catch (e) { return null; }
  }
  async function drawNotify() {
    let info;
    try { info = await api("/api/brief_get", {}); } catch (e) { $("notifyState").textContent = e.message; return; }
    const sel = $("briefTime");
    if (!sel.options.length) info.times.forEach((t) => sel.append(new Option(label12(t), t)));
    sel.value = info.time; $("briefOn").checked = info.on;
    drawNudgeSettings();
    const btn = $("notifyBtn"), can = window.isSecureContext && "PushManager" in window && "Notification" in window;
    let state;
    if (!window.isSecureContext) state = "Notifications need the laptop's secure address" + (secureUrl ? ": tap “Switch to the secure address” above." : " (HTTPS in Tailscale).");
    else if (!can) state = /iPhone|iPad/.test(navigator.userAgent) && !standalone()
      ? "On iPhone, notifications work from the Home Screen: tap Share › Add to Home Screen, open JARVIS from there, and turn them on here."
      : "This browser can't show notifications.";
    else if (!info.allowed) state = "Phone notifications are turned off on the laptop (Pair your phone, under the gauges).";
    else if (!info.push_ready) state = "The laptop can't send notifications yet (run Setup JARVIS again).";
    else state = info.push ? "On: reminders, finished builds, JARVIS's questions and answers while this page is closed, and the morning brief." : "Off.";
    $("notifyState").textContent = state;
    btn.disabled = !can || !info.allowed || !info.push_ready;
    btn.textContent = info.push ? "Turn off" : "Turn on notifications";
    btn.dataset.on = info.push ? "1" : "";
    $("notifyTest").disabled = !info.push;
  }
  async function notifyToggle() {
    const btn = $("notifyBtn");
    notifyHint("");
    try {
      if (btn.dataset.on) {
        const reg = await worker(), sub = reg && await reg.pushManager.getSubscription();
        if (sub) await sub.unsubscribe();
        await api("/api/push_off", {});
      } else {
        const perm = await Notification.requestPermission();         // first, straight from the tap
        if (perm !== "granted") { notifyHint("Notifications are blocked for JARVIS. Allow them in the phone's Settings › Notifications › JARVIS."); return; }
        const key = await api("/api/push_key", {});
        if (!key.ok) { notifyHint(key.error); return; }
        const reg = await worker();
        if (!reg) { notifyHint("This phone couldn't set up notifications. Try again from the Home Screen JARVIS."); return; }
        const sub = (await reg.pushManager.getSubscription()) || await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: unb64url(key.key) });
        const r = await api("/api/push_on", { sub: sub.toJSON() });
        if (!r.ok) { notifyHint(r.error); return; }
        const t = await api("/api/push_test", {});
        notifyHint(t.ok ? "Done. A test notification is on its way." : t.error);
      }
    } catch (e) { notifyHint(e.message); }
    drawNotify();
  }
  async function briefSave() {
    try {
      const r = await api("/api/brief_set", { on: $("briefOn").checked, time: $("briefTime").value });
      notifyHint(r.ok ? ($("briefOn").checked ? "The brief comes every morning at " + label12($("briefTime").value) + "." : "Morning brief off.") : r.error);
    } catch (e) { notifyHint(e.message); }
  }

  // iPhone photos are HEIC, which the laptop may not open: send a JPEG instead when the phone can make one.
  async function jpegOf(f) {
    if (!/^image\/hei[cf]/i.test(f.type) && !/\.hei[cf]$/i.test(f.name)) return f;
    try {
      const bmp = await createImageBitmap(f);
      const cv = document.createElement("canvas"); cv.width = bmp.width; cv.height = bmp.height;
      cv.getContext("2d").drawImage(bmp, 0, 0);
      const blob = await new Promise((ok) => cv.toBlob(ok, "image/jpeg", 0.9));
      return blob ? new File([blob], f.name.replace(/\.[^.]+$/, "") + ".jpg", { type: "image/jpeg" }) : f;
    } catch (e) { return f; }
  }

  // ---------------------------------------------------------------- the remote and the clipboard
  async function press(button) {
    if (button === "lock" && !confirm("Lock the laptop?")) return;
    try {
      const r = await api("/api/remote", { button });
      if (!r.ok) banner(r.error); else if (navigator.vibrate) navigator.vibrate(10);
    } catch (e) { banner(e.message); }
  }
  function hint(t) { $("clipHint").textContent = t || ""; }
  async function clipSet() {
    const text = $("clipText").value;
    if (!text.trim()) { hint("Paste or type some text first."); return; }
    try {
      const r = await api("/api/clip_set", { text });
      if (!r.ok) hint(r.error); else { hint("On the laptop's clipboard. Paste it there with Ctrl+V (⌘V on a Mac)."); $("clipText").value = ""; }
    } catch (e) { hint(e.message); }
  }
  async function clipGet() {
    try {
      const r = await api("/api/clip_get", {});
      if (!r.ok) { hint(r.error); return; }
      if (!r.text) { hint("The laptop's clipboard has no text."); return; }
      const t = $("clipText"); t.value = r.text;
      const copied = await copyText(r.text, t);
      hint(copied ? "Copied to this phone." : "Here it is. Tap and hold the text, then Select All and Copy.");
    } catch (e) { hint(e.message); }
  }
  async function copyText(text, box) {
    try { await navigator.clipboard.writeText(text); return true; } catch (e) { /* not on plain http */ }
    box.value = text; box.focus(); box.select(); box.setSelectionRange(0, text.length);
    try { return document.execCommand("copy"); } catch (e) { return false; }
  }
  async function shareLink() {
    try {
      const r = await api("/api/share_setup", {});
      if (!r.ok) { $("shareHint").textContent = r.error; return; }
      const t = el("textarea"); t.readOnly = true; t.rows = 2; t.style.width = "100%";
      $("shareHint").textContent = ""; $("shareHint").append(t);
      const ok = await copyText(r.link, t);
      $("shareHint").prepend(ok ? "Copied. Paste it into the Shortcut. " : "Tap and hold the link below, Select All, Copy. ");
    } catch (e) { $("shareHint").textContent = e.message; }
  }
  async function screen() {
    try {
      const r = await api("/api/screen", {});
      if (!r.ok) { banner(r.error); return; }
      const box = addMsg("jarvis shot", "The laptop's screen just now:");
      const img = el("img"); img.alt = "The laptop's screen"; img.src = r.image;
      img.onload = () => window.scrollTo(0, document.body.scrollHeight);
      box.append(img);
    } catch (e) { banner(e.message); }
  }
  async function answer(yes) {
    const id = $("question").dataset.id; answered = id;
    $("question").classList.remove("show");
    try { await api("/api/answer", { id, yes }); } catch (e) { banner(e.message); }
  }

  // ---------------------------------------------------------------- what I remember, new conversation (1.10)
  // JARVIS's memories, with Edit and Forget (Forget asks here first, and the laptop checks it did).
  // "New conversation" starts fresh on the laptop and the phone alike (jarvis/companion_memory.py).
  function memHint(t) { $("memHint").textContent = t || ""; }
  async function drawMemory() {
    const box = $("memList");
    let d;
    try { d = await api("/api/memory_list", {}); } catch (e) { memHint(e.message); return; }
    if (!d.ok) { memHint(d.error); return; }
    box.textContent = "";
    const items = d.items || [];
    if (!items.length) box.append(el("div", "empty", "Nothing yet. Tell JARVIS about your classes, teachers, or how you like answers."));
    items.forEach((m) => {
      const row = el("div", "mem"), t = el("div", "t", m.text);
      const tools = el("div", "row");
      const ed = el("button", "btn", "Edit"), rm = el("button", "btn", "Forget");
      ed.type = rm.type = "button";
      ed.onclick = () => {
        const inp = el("input", "memIn"); inp.value = m.text; inp.maxLength = 300;
        const save = el("button", "btn yes", "Save"), no = el("button", "btn", "Cancel");
        save.type = no.type = "button";
        save.onclick = async () => {
          try { const r = await api("/api/memory_edit", { id: m.id, text: inp.value }); if (!r.ok) { memHint(r.error); return; } memHint("Saved."); drawMemory(); }
          catch (e) { memHint(e.message); }
        };
        no.onclick = drawMemory;
        tools.textContent = ""; tools.append(no, save); t.replaceWith(inp); inp.focus();
      };
      rm.onclick = () => {
        const sure = el("div", "q", "Forget this? JARVIS won't know it any more.");
        const no = el("button", "btn", "No"), yes = el("button", "btn yes", "Yes, forget it");
        no.type = yes.type = "button";
        no.onclick = drawMemory;
        yes.onclick = async () => {
          try { const r = await api("/api/memory_forget", { id: m.id, sure: true }); memHint(r.ok ? "Forgotten." : r.error); drawMemory(); }
          catch (e) { memHint(e.message); }
        };
        tools.textContent = ""; tools.append(no, yes); row.insertBefore(sure, tools);
      };
      tools.append(ed, rm);
      row.append(t, el("div", "s", m.source === "you" ? "You added" : m.source === "learned" ? "JARVIS picked this up" : "JARVIS saved"), tools);
      box.append(row);
    });
    const ps = d.projects || [];
    $("memProjects").textContent = ps.length ? "Projects: " + ps.map((p) => p.name).join(", ") + ". Ask JARVIS about one, or open Memory › Projects on the laptop." : "";
  }
  async function memoryAdd() {
    const v = $("memAdd").value.trim();
    if (!v) return;
    try { const r = await api("/api/memory_add", { text: v }); if (!r.ok) { memHint(r.error); return; } $("memAdd").value = ""; memHint(r.already ? "JARVIS already remembers that." : "Remembered."); drawMemory(); }
    catch (e) { memHint(e.message); }
  }
  function rememberStart() {
    const b = el("button", "chip", "🧠 What I remember"); b.type = "button";
    b.onclick = () => {
      const c = $("memoryCard"); c.hidden = !c.hidden; b.classList.toggle("on", !c.hidden);
      if (!c.hidden) { memHint(""); drawMemory(); c.scrollIntoView({ block: "nearest" }); }
    };
    menuAdd("Trust", b, "memoryCard");
    const n = el("button", "chip", "✨ New conversation"); n.type = "button";
    let armed = 0;
    n.onclick = async () => {
      if (Date.now() - armed > 4000) { armed = Date.now(); n.textContent = "✨ Tap again to start fresh"; setTimeout(() => { n.textContent = "✨ New conversation"; }, 4000); return; }
      armed = 0; n.textContent = "✨ New conversation";
      try { const r = await api("/api/conversation_new", {}); if (!r.ok) banner(r.error); poll(); } catch (e) { banner(e.message); }
    };
    menuAdd("Talk", n, null, true);                 // stays open: it asks for a second tap
    $("memAddBtn").onclick = memoryAdd;
    $("memAdd").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); memoryAdd(); } };
  }

  // ---------------------------------------------------------------- Safety (1.12): the stop button, today, areas
  function safeHint(t) { $("safeHint").textContent = t || ""; }
  async function stopAll() {
    try { const r = await api("/api/stop_all", {}); banner(r.say || "Stopped everything."); setTimeout(() => banner(""), 4000); poll(); if (!$("safetyCard").hidden) drawSafety(); }
    catch (e) { banner(e.message); }
  }
  const SAFE_KIND = { allowed: "Did", approved: "You said yes", declined: "You said no", refused: "Refused", stopped: "Stopped", routine: "Routine" };
  async function drawSafety() {
    let d;
    try { d = await api("/api/safety", {}); } catch (e) { safeHint(e.message); return; }
    const c = (d.today && d.today.counts) || {};
    const st = $("safeStats"); st.textContent = "";
    [["allowed", "Did"], ["approved", "Yes"], ["declined", "No"], ["refused", "Refused"]].forEach(([k, label]) => {
      const box = el("div"); box.append(el("b", null, String(c[k] || 0)), document.createTextNode(label)); st.append(box);
    });
    const list = $("safeList"); list.textContent = "";
    const items = (d.today && d.today.items) || [];
    if (!items.length) list.append(el("div", "hint", "Nothing yet today."));
    items.slice(0, 25).forEach((it) => {
      const r = el("div", "srow"); r.append(el("span", "k", SAFE_KIND[it.kind] || it.kind), document.createTextNode(it.what || ""));
      if (it.why && it.kind !== "allowed") r.append(el("div", "hint", "Why: " + it.why));
      list.append(r);
    });
    const box = $("safeAreas"); box.textContent = "";
    (d.areas || []).forEach((a) => {
      const row = el("div", "area");
      const sel = el("select"); sel.setAttribute("aria-label", a.label);
      (d.modes || []).forEach(([m, label]) => { const o = el("option", null, label); o.value = m; o.selected = m === a.mode; sel.append(o); });
      sel.onchange = async () => {
        try { const r = await api("/api/trust_set", { area: a.key, mode: sel.value }); safeHint(r.ok ? `${a.label}: ${sel.options[sel.selectedIndex].text}` : r.error); }
        catch (e) { safeHint(e.message); sel.value = a.mode; }
      };
      row.append(el("div", "t", a.label), el("div", "s", a.about), sel);
      box.append(row);
    });
  }
  function safetyStart() {
    $("estop").hidden = false;
    $("estop").onclick = stopAll;
    $("stopAll").onclick = stopAll;
    const b = el("button", "chip", "🛡 Safety"); b.type = "button";
    b.onclick = () => {
      const c = $("safetyCard"); c.hidden = !c.hidden; b.classList.toggle("on", !c.hidden);
      if (!c.hidden) { safeHint(""); drawSafety(); c.scrollIntoView({ block: "nearest" }); }
    };
    menuAdd("Trust", b, "safetyCard");
  }

  // ---------------------------------------------------------------- Routines (1.13): when X happens, JARVIS does Y
  // Your own taps only (jarvis/routines.py): JARVIS can't make or change a routine. Steps that need a yes
  // still ask, here when you're on this page, and are skipped if nobody answers.
  let rtData = null, rtEdit = null, rtTimer = null;
  function rtHint(t) { $("rtHint").textContent = t || ""; }
  const rtSel = (opts, val) => {
    const s = el("select"); opts.forEach(([v, t]) => { const o = el("option", null, t); o.value = v; o.selected = v === val; s.append(o); }); return s;
  };
  const rtIn = (val, ph, max) => { const i = el("input", "memIn"); i.value = val == null ? "" : val; i.placeholder = ph || ""; if (max) i.maxLength = max; return i; };
  async function rtCall(body) {
    try { const r = await api("/api/routines", body); if (!r.ok) rtHint(r.error || "That didn't work."); return r; }
    catch (e) { rtHint(e.message); return { ok: false }; }
  }
  async function drawRoutines() {
    const r = await rtCall({ action: "list" });
    if (!r.ok) return;
    rtData = r;
    const run = (r.running || {}).running;
    $("rtRunning").hidden = !run;
    $("rtRunning").textContent = run ? `Running “${run.name}”: step ${run.step || 1} of ${run.of}. ■ Stop at the top ends it.` : "";
    clearTimeout(rtTimer);
    if ((run || (r.running || {}).queued) && !$("routinesCard").hidden) rtTimer = setTimeout(() => { if (!rtEdit) drawRoutines(); }, 2500);
    const box = $("rtList"); box.textContent = "";
    if (rtEdit === "new") rtEditor(box, null);
    if (!(r.routines || []).length && rtEdit !== "new") box.append(el("div", "hint", "No routines yet. Switch on a ready-made one below."));
    (r.routines || []).forEach((x) => {
      if (rtEdit === x.id) { rtEditor(box, x); return; }
      const row = el("div", "mem rt" + (x.enabled ? "" : " off"));
      row.append(el("div", "t", x.name), el("div", "s", x.when + (x.enabled ? "" : " · off")));
      x.steps.forEach((s, i) => row.append(el("div", "rtstep", `${i + 1}. ${s.text}${s.note ? " · " + s.note : ""}`)));
      if (x.last_result) row.append(el("div", "s", "Last run: " + x.last_result));
      const tools = el("div", "row");
      const go = el("button", "btn yes", "Run now"), onoff = el("button", "btn", x.enabled ? "Turn off" : "Turn on");
      const ed = el("button", "btn", "Edit"), rm = el("button", "btn", "Delete"), dry = el("button", "btn", "Dry run");
      [go, onoff, ed, rm, dry].forEach((b) => { b.type = "button"; });
      dry.onclick = async () => {
        const q = await rtCall({ action: "dry_run", id: x.id });
        if (q.ok) rtHint(`Dry run of “${q.name}” (nothing was done): ` + q.steps.map((s, i) => `${i + 1}. ${s.text}: ${s.will}`).join(" · "));
      };
      go.onclick = async () => { const q = await rtCall({ action: "run", id: x.id }); if (q.ok) rtHint(q.note); drawRoutines(); };
      onoff.onclick = async () => { const q = await rtCall({ action: "enable", id: x.id, on: !x.enabled }); if (q.ok) rtHint(`“${x.name}” switched ${x.enabled ? "off" : "on"}.`); drawRoutines(); };
      ed.onclick = () => { rtEdit = x.id; drawRoutines(); };
      rm.onclick = () => {
        const sure = el("div", "q", `Delete “${x.name}”? Are you sure? This can't be undone.`);
        const no = el("button", "btn", "No"), yes = el("button", "btn yes", "Yes, delete it");
        no.type = yes.type = "button";
        no.onclick = drawRoutines;
        yes.onclick = async () => { const q = await rtCall({ action: "delete", id: x.id, sure: true }); if (q.ok) rtHint(`Deleted “${x.name}”.`); drawRoutines(); };
        tools.textContent = ""; tools.append(no, yes); row.insertBefore(sure, tools);
      };
      tools.append(go, onoff, ed, rm);
      const tools2 = el("div", "row"); tools2.append(dry);
      row.append(tools, tools2); box.append(row);
    });
    const tp = $("rtTemplates"); tp.textContent = "";
    (r.templates || []).forEach((t) => {
      const row = el("div", "mem");
      const b = el("button", "btn" + (t.added ? "" : " yes"), t.added ? "Added" : "Switch on"); b.type = "button"; b.disabled = !!t.added;
      b.onclick = async () => { const q = await rtCall({ action: "template", key: t.key }); if (q.ok) rtHint(q.note || `“${t.name}” is on.`); drawRoutines(); };
      const tools = el("div", "row"); tools.append(b);
      row.append(el("div", "t", t.name), el("div", "s", t.about), tools); tp.append(row);
    });
  }
  function rtStep(s, box) {
    box.textContent = "";
    const k = s.kind;
    const bind = (i, key) => { i.oninput = () => { s[key] = i.value; }; box.append(i); };
    if (k === "say" || k === "phone_note") bind(rtIn(s.text, k === "say" ? "What JARVIS says" : "The note for your phone", 200), "text");
    else if (k === "open_app") bind(rtIn(s.target, "App, file or folder (e.g. notepad)", 200), "target");
    else if (k === "open_link") bind(rtIn(s.url, "https://example.com", 500), "url");
    else if (k === "music") bind(rtIn(s.query, "YouTube search, or empty to press play", 100), "query");
    else if (k === "ask") bind(rtIn(s.task, "Ask JARVIS to… (it asks before anything risky)", 300), "task");
    else if (k === "due") { const sel = rtSel([["today", "today"], ["tonight", "tonight"], ["tomorrow", "tomorrow"]], s.when || "today"); s.when = sel.value; sel.onchange = () => { s.when = sel.value; }; box.append(sel); }
    else if (k === "focus") {
      const m = rtIn(s.minutes || 25, "Minutes"); m.type = "number"; m.min = 5; m.max = 180; s.minutes = Number(m.value) || 25;
      m.oninput = () => { s.minutes = Number(m.value) || 0; }; box.append(m); bind(rtIn(s.subject, "On what (optional)", 60), "subject");
    }
  }
  function rtEditor(box, start) {
    const d = rtData || {};
    const r = JSON.parse(JSON.stringify(start || { name: "", trigger: { kind: "phrase", phrase: "" }, steps: [{ kind: "say", text: "" }] }));
    const w = el("div", "mem rtedit");
    w.append(el("div", "t", start ? "Edit “" + start.name + "”" : "New routine"));
    const nm = rtIn(r.name, "Its name, e.g. After school", 40); nm.oninput = () => { r.name = nm.value; }; w.append(nm);
    const kinds = rtSel(d.triggers || [], r.trigger.kind); w.append(kinds);
    const tb = el("div"); w.append(tb);
    const drawT = () => {
      tb.textContent = ""; const t = r.trigger;
      if (t.kind === "time") {
        if (!t.time) t.time = "15:30";
        if (!Array.isArray(t.days) || !t.days.length) t.days = [0, 1, 2, 3, 4];
        const tm = rtIn(t.time); tm.type = "time"; tm.oninput = () => { t.time = tm.value; }; tb.append(tm);
        const days = el("div", "rtdays");
        const drawD = () => {
          days.textContent = "";
          (d.days || []).forEach((n, i) => { const b = el("button", "mini" + (t.days.includes(i) ? " on" : ""), n); b.type = "button"; b.onclick = () => { t.days = t.days.includes(i) ? t.days.filter((x) => x !== i) : t.days.concat([i]).sort(); drawD(); }; days.append(b); });
        };
        drawD(); tb.append(days);
      } else if (t.kind === "phrase") {
        const p = rtIn(t.phrase, "Say “Jarvis, …”: e.g. homework time", 60); p.oninput = () => { t.phrase = p.value; }; tb.append(p);
      } else if (t.kind === "calendar") {
        const sel = rtSel(d.events || [], t.event || "new_work"); t.event = sel.value; sel.onchange = () => { t.event = sel.value; }; tb.append(sel);
      } else tb.append(el("div", "s", "Each time JARVIS starts on the laptop."));
    };
    kinds.onchange = () => { r.trigger = { kind: kinds.value }; drawT(); };
    drawT();
    const steps = el("div"); w.append(steps);
    const drawS = () => {
      steps.textContent = "";
      r.steps.forEach((s, i) => {
        const one = el("div", "rtstepedit");
        const sel = rtSel(d.kinds || [], s.kind); sel.onchange = () => { r.steps[i] = { kind: sel.value }; drawS(); };
        const f = el("div");
        const rm = el("button", "mini", "Remove"); rm.type = "button"; rm.disabled = r.steps.length < 2; rm.onclick = () => { r.steps.splice(i, 1); drawS(); };
        const up = el("button", "mini", "↑ Move up"); up.type = "button"; up.disabled = i === 0;
        up.onclick = () => { [r.steps[i - 1], r.steps[i]] = [r.steps[i], r.steps[i - 1]]; drawS(); };
        const acts = el("div", "rtdays"); acts.append(up, rm);
        one.append(el("div", "s", "Step " + (i + 1)), sel, f, acts); rtStep(s, f); steps.append(one);
      });
      if (r.steps.length < (d.max_steps || 8)) { const add = el("button", "mini", "+ Add a step"); add.type = "button"; add.onclick = () => { r.steps.push({ kind: "say", text: "" }); drawS(); }; steps.append(add); }
    };
    drawS();
    const tools = el("div", "row");
    const no = el("button", "btn", "Cancel"), save = el("button", "btn yes", "Save");
    no.type = save.type = "button";
    no.onclick = () => { rtEdit = null; drawRoutines(); };
    save.onclick = async () => { const q = await rtCall({ action: "save", routine: r }); if (q.ok) { rtHint(`Saved “${q.routine.name}”.`); rtEdit = null; drawRoutines(); } };
    tools.append(no, save); w.append(tools); box.append(w);
  }
  function routinesStart() {
    const b = el("button", "chip", "🔁 Routines"); b.type = "button";
    b.onclick = () => {
      const c = $("routinesCard"); c.hidden = !c.hidden; b.classList.toggle("on", !c.hidden);
      if (!c.hidden) { rtHint(""); rtEdit = null; drawRoutines(); c.scrollIntoView({ block: "nearest" }); }
    };
    menuAdd("Automations", b, "routinesCard");
    $("rtNew").onclick = () => { rtEdit = "new"; rtHint(""); drawRoutines(); };
  }

  // ---------------------------------------------------------------- 🛒 Shopping (shopping.py, 2.2)
  // Best deals are asked in the chat; price watches and recent finds live here. JARVIS never buys:
  // the links (tracking already taken off on the laptop) open in the phone's browser and you buy it.
  function shopHint(t) { $("shopHint").textContent = t || ""; }
  const shopMoney = (v) => (v == null ? "?" : "$" + Number(v).toLocaleString("en-US", { minimumFractionDigits: v % 1 ? 2 : 0, maximumFractionDigits: 2 }));
  function shopWords(t) {
    t = (t || "").trim();
    if (!t) return "";
    return /^(find|get|search|look|what'?s|where)\b/i.test(t) || /\bdeals?\b/i.test(t) ? t : "Find me the best deal on " + t;
  }
  function shopLink(url) {
    if (!/^https:\/\//i.test(url || "")) return null;
    const a = el("a", "btn", "Open"); a.href = url; a.target = "_blank"; a.rel = "noopener noreferrer"; return a;
  }
  async function shopCall(body) {
    try { const r = await api("/api/shopping", body); if (!r.ok) shopHint(r.error || "That didn't work."); return r; }
    catch (e) { shopHint(e.message); return { ok: false }; }
  }
  function shopOffer(box, tag, o) {
    if (!o) return;
    const row = el("div", "mem");
    row.append(el("div", "t", `${tag}: ${o.store} · ${shopMoney(o.total)}`), el("div", "s", [o.title].concat(o.flags || []).filter(Boolean).join(" · ")));
    if (o.deal && o.deal.says) row.append(el("div", "shopdeal", "Deal check: " + o.deal.says));
    const a = shopLink(o.url); if (a) { const tools = el("div", "row"); tools.append(a); row.append(tools); }
    box.append(row);
  }
  async function drawShopping() {
    const r = await shopCall({ action: "list" });
    if (!r.ok) return;
    const wb = $("shopWatches"); wb.textContent = "";
    if (!(r.watches || []).length) wb.append(el("div", "hint", "No price watches yet. Add one below, or say “tell me if it drops below $150”."));
    (r.watches || []).forEach((w) => {
      const row = el("div", "mem" + (w.enabled ? "" : " off"));
      row.append(el("div", "t", w.name + (w.enabled ? "" : " · paused")), el("div", "s", w.line));
      const tools = el("div", "row");
      const a = shopLink(w.url); if (a) tools.append(a);
      const chk = el("button", "btn", "Check now"), onoff = el("button", "btn", w.enabled ? "Pause" : "Resume"), rm = el("button", "btn", "Delete");
      [chk, onoff, rm].forEach((b) => { b.type = "button"; });
      chk.onclick = async () => { chk.disabled = true; chk.textContent = "Checking…"; const q = await shopCall({ action: "check", id: w.id }); if (q.ok) shopHint(q.note); drawShopping(); };
      onoff.onclick = async () => { await shopCall({ action: "enable", id: w.id, on: !w.enabled }); drawShopping(); };
      rm.onclick = () => {
        const sure = el("div", "q", `Stop watching “${w.name}”? Are you sure?`);
        const no = el("button", "btn", "No"), yes = el("button", "btn yes", "Yes, delete it");
        no.type = yes.type = "button";
        no.onclick = drawShopping;
        yes.onclick = async () => { const q = await shopCall({ action: "delete", id: w.id, sure: true }); if (q.ok) shopHint(`Stopped watching “${w.name}”.`); drawShopping(); };
        tools.textContent = ""; tools.append(no, yes); row.insertBefore(sure, tools);
      };
      if (w.url) tools.append(chk);
      tools.append(onoff, rm); row.append(tools); wb.append(row);
    });
    const fb = $("shopFinds"); fb.textContent = "";
    if (!(r.finds || []).length) fb.append(el("div", "hint", "Nothing yet. Ask above, or in the chat."));
    (r.finds || []).slice(0, 6).forEach((x) => {
      fb.append(el("div", "label", (x.product || x.query) + ` · ${x.checked} offers`));
      if (!x.best) fb.append(el("div", "hint", "Nothing fit: " + (x.left_out || []).map((o) => `${o.store} (${o.out})`).join(", ")));
      shopOffer(fb, "Best pick", x.best);
      shopOffer(fb, "Cheaper", x.cheaper);
    });
  }
  function shoppingStart() {
    const b = el("button", "chip", "🛒 Shopping"); b.type = "button";
    b.onclick = () => {
      const c = $("shopCard"); c.hidden = !c.hidden; b.classList.toggle("on", !c.hidden);
      if (!c.hidden) { shopHint(""); drawShopping(); c.scrollIntoView({ block: "nearest" }); }
    };
    menuAdd("Shopping", b, "shopCard");
    $("shopAsk").onkeydown = (e) => {
      if (e.key !== "Enter" || !$("shopAsk").value.trim()) return;
      const words = shopWords($("shopAsk").value); $("shopAsk").value = "";
      shopHint("Asked JARVIS. The answer shows in the chat, and here under Recent finds.");
      send(words);
    };
    $("shopAdd").onclick = async () => {
      if (!$("shopName").value.trim()) { $("shopName").focus(); return; }
      const q = await shopCall({ action: "add", name: $("shopName").value, target: $("shopTarget").value, url: $("shopUrl").value });
      if (q.ok) { shopHint(q.note); $("shopName").value = $("shopTarget").value = $("shopUrl").value = ""; drawShopping(); }
    };
  }

  // ---------------------------------------------------------------- 🎯 Missions (jarvis/missions.py, 2.3)
  // Goals that take days. Plan one here, press Start, and JARVIS works on it on the laptop a few steps a day.
  // Steps that need your yes wait here ("Waiting on you"). Deleting asks "are you sure?" first.
  function msHint(t) { $("msHint").textContent = t || ""; }
  async function msCall(body) {
    try { const r = await api("/api/missions", body); if (!r.ok) msHint(r.error || "That didn't work."); else if (r.note) msHint(r.note); return r; }
    catch (e) { msHint(e.message); return { ok: false }; }
  }
  async function drawMissions() {
    const r = await msCall({ action: "list" });
    if (!r.ok) return;
    const box = $("msList"); box.textContent = "";
    const ms = r.missions || [];
    if (r.running) box.append(el("div", "rtrun", `Working on “${r.running.goal}”: ${r.running.text}`));
    if (ms.some((m) => m.status === "active")) {
      const all = el("button", "btn", "Pause all missions"); all.type = "button"; all.style.width = "100%";
      all.onclick = async () => { await msCall({ action: "pause_all" }); drawMissions(); };
      box.append(all);
    }
    if (!ms.length) box.append(el("div", "hint", "No missions yet. Type a goal above."));
    ms.forEach((m) => {
      const row = el("div", "mem" + (m.status === "paused" || m.status === "done" ? " off" : ""));
      row.append(el("div", "t", m.goal), el("div", "s", [m.status_text, m.due_text ? (m.late ? "was due " : "due ") + m.due_text : "", `${m.done} of ${m.total} steps`].filter(Boolean).join(" · ")));
      if (m.waiting.length) row.append(el("span", "mstag", "Waiting on you"));
      if (m.late) row.append(el("span", "mstag", "Past its date")); else if (m.close) row.append(el("span", "mstag", "Due soon"));
      if (m.note) row.append(el("div", "s", m.note));
      m.waiting.forEach((w) => {
        const wb = el("div", "mswait"); wb.append(el("div", null, w.ask || w.text));
        const t = el("div", "row");
        const y = el("button", "btn yes", w.kind === "you" ? "Done" : "Yes, go ahead"), n = el("button", "btn", "Skip"); y.type = n.type = "button";
        y.onclick = async () => { await msCall({ action: "answer", id: m.id, n: w.n, yes: true }); drawMissions(); };
        n.onclick = async () => { await msCall({ action: "answer", id: m.id, n: w.n, yes: false }); drawMissions(); };
        t.append(y, n); wb.append(t); row.append(wb);
      });
      m.steps.forEach((s) => {
        const st = el("div", "msstep" + (s.state === "done" ? " done" : ""), `${s.state === "done" ? "✓" : s.n + "."} ${s.text} · ${s.when_text}` + (s.state !== "todo" ? ` · ${s.state_text}` : s.how ? ` · ${s.how}` : ""));
        if (s.result && s.state === "done") st.append(el("span", "msres", s.result));
        row.append(st);
      });
      (m.found || []).slice(0, 3).forEach((f) => row.append(el("div", "msfound", `Found (${f.from}): ${f.text}`)));
      const tools = el("div", "row");
      const b = (t, fn, cls) => { const x = el("button", "btn" + (cls ? " " + cls : ""), t); x.type = "button"; x.onclick = async () => { await fn(); drawMissions(); }; tools.append(x); };
      if (m.status === "proposed") b("Start", () => msCall({ action: "approve", id: m.id }), "yes");
      if (m.status === "active") { b("Work now", () => msCall({ action: "run", id: m.id })); b("Pause", () => msCall({ action: "pause", id: m.id })); }
      if (m.status === "paused") b("Resume", () => msCall({ action: "resume", id: m.id }), "yes");
      if (m.status !== "done") b("Done", () => msCall({ action: "done", id: m.id }));
      const rm = el("button", "btn", "Delete"); rm.type = "button";
      rm.onclick = () => {
        const sure = el("div", "q", `Delete “${m.goal}”? Are you sure?`);
        const no = el("button", "btn", "No"), yes = el("button", "btn yes", "Yes, delete it");
        no.type = yes.type = "button";
        no.onclick = drawMissions;
        yes.onclick = async () => { const q = await msCall({ action: "delete", id: m.id, sure: true }); if (q.ok) msHint("Deleted."); drawMissions(); };
        tools.textContent = ""; tools.append(no, yes); row.insertBefore(sure, tools);
      };
      tools.append(rm); row.append(tools); box.append(row);
    });
  }
  function missionsStart() {
    const b = el("button", "chip", "🎯 Missions"); b.type = "button";
    b.onclick = () => {
      const c = $("missionCard"); c.hidden = !c.hidden; b.classList.toggle("on", !c.hidden);
      if (!c.hidden) { msHint(""); drawMissions(); c.scrollIntoView({ block: "nearest" }); }
    };
    menuAdd("Automations", b, "missionCard");
    $("msPlan").onclick = async () => {
      if (!$("msGoal").value.trim()) { $("msGoal").focus(); return; }
      const q = await msCall({ action: "plan", goal: $("msGoal").value, due: $("msDue").value });
      if (q.ok) { msHint("Here's the plan. Nothing happens until you press Start."); $("msGoal").value = $("msDue").value = ""; drawMissions(); }
    };
  }

  // ---------------------------------------------------------------- the menu (☰): everything the phone can do, in groups
  // It took the place of a long row of chips. Opening a card from it closes the others, so one thing
  // shows at a time under the chat; "Chat and today" closes them all.
  const MENU_SECTIONS = ["Talk", "Laptop", "Study", "Shopping", "Automations", "Trust", "This phone"];
  const menuCards = [];                               // [card id, its menu item]
  function menuSection(name) {
    let s = document.querySelector(`#menuList [data-sec="${name}"]`);
    if (!s) { s = el("div", "mgroup"); s.dataset.sec = name; s.append(el("div", "msec", name)); $("menuList").append(s); }
    return s;
  }
  function menuAdd(section, b, card, keepOpen) {
    const orig = b.onclick;
    if (card) menuCards.push([card, b]);
    b.onclick = async (e) => {
      if (card && $(card).hidden) menuCards.forEach(([c, x]) => { if (c !== card && !$(c).hidden) { $(c).hidden = true; x.classList.remove("on"); } });
      if (!keepOpen) menuClose();
      if (orig) await orig.call(b, e);
      menuMark();
    };
    menuSection(section).append(b);
  }
  function menuMark() {                                // "Chat and today" is lit when no card is open
    const home = $("menuHome"); if (home) home.classList.toggle("on", menuCards.every(([c]) => $(c).hidden));
  }
  // Saved chats (2.2, jarvis/companion_memory.py): the newest ones, at the top of the menu. Tap one to carry
  // on with it, here and on the laptop. Renaming and deleting are on the laptop's sidebar.
  async function drawMenuChats() {
    const box = $("menuChats"); if (!box) return;
    let r; try { r = await api("/api/chats_list", {}); } catch (e) { r = null; }
    box.textContent = "";
    const items = ((r && r.items) || []).slice(0, 12);
    if (!items.length) { box.append(el("div", "mempty", r && r.ok === false ? r.error : "Your conversations will show up here.")); return; }
    items.forEach((c) => {
      const b = el("button", "chip mchat" + (c.current ? " on" : ""), c.title); b.type = "button";
      b.onclick = async () => {
        if (c.current) { $("menuHome").click(); return; }
        try { const q = await api("/api/chat_open", { conv: c.conv }); if (!q.ok) { banner(q.error); return; } }
        catch (e) { banner(e.message); return; }
        $("menuHome").click(); since = 0; poll();
      };
      box.append(b);
    });
  }
  function menuOpen() {
    drawMenuChats();
    menuMark(); document.body.classList.add("menu-open"); $("scrim").hidden = false;
    $("menu").setAttribute("aria-hidden", "false"); $("menuBtn").setAttribute("aria-expanded", "true");
  }
  function menuClose() {
    document.body.classList.remove("menu-open"); $("scrim").hidden = true;
    $("menu").setAttribute("aria-hidden", "true"); $("menuBtn").setAttribute("aria-expanded", "false");
  }
  function menuStart() {
    $("menuBtn").hidden = false;
    const home = el("button", "chip", "💬 Chat and today"); home.type = "button"; home.id = "menuHome";
    home.onclick = () => {
      menuCards.forEach(([c, x]) => { $(c).hidden = true; x.classList.remove("on"); });
      menuClose(); menuMark(); window.scrollTo({ top: 0, behavior: "smooth" });
    };
    $("menuList").append(home);
    const chats = menuSection("Chats"); const cl = el("div", "mchats"); cl.id = "menuChats"; chats.append(cl);
    MENU_SECTIONS.forEach(menuSection);
    $("menuBtn").onclick = () => { if (document.body.classList.contains("menu-open")) menuClose(); else menuOpen(); };
    $("menuClose").onclick = menuClose; $("scrim").onclick = menuClose;
    document.addEventListener("keydown", (e) => { if (e.key === "Escape") menuClose(); });
  }

  function start() {
    if (me && me.moved && !me.k) {                 // this copy handed its key to the secure address
      unpaired("JARVIS on this phone moved to the laptop's secure address (Tailscale on).");
      const a = el("a", "btn yes", "🔒 Open the secure address"); a.href = me.moved; $("unpaired").append(a);
      return;
    }
    if (!me || !me.d || !me.k) { unpaired(); return; }
    menuStart();
    const shot = el("button", "chip", "🖥 Show me the screen"); shot.type = "button"; shot.onclick = screen; menuAdd("Laptop", shot);
    const ear = el("button", "chip", "👂 Hands-free"); ear.type = "button"; ear.id = "handsChip";
    ear.onclick = () => { if (hands) handsOff(); else handsOn(); }; menuAdd("Talk", ear);
    [["🃏 Flashcards", "studyCard", "Study"], ["🎛 Remote", "remoteCard", "Laptop"], ["📋 Clipboard", "clipCard", "Laptop"],
     ["🔔 Notifications and briefs", "notifyCard", "Automations"]].forEach(([label, card, sec]) => {
      const b = el("button", "chip", label); b.type = "button";
      b.onclick = () => {
        const c = $(card); c.hidden = !c.hidden; b.classList.toggle("on", !c.hidden);
        if (!c.hidden) { c.scrollIntoView({ block: "nearest" }); if (card === "notifyCard") drawNotify(); if (card === "studyCard") drawDecks(); }
      };
      menuAdd(sec, b, card);
    });
    rememberStart();
    safetyStart();
    routinesStart();
    shoppingStart();
    missionsStart();
    document.querySelectorAll("#remoteCard [data-b]").forEach((b) => { b.onclick = () => press(b.dataset.b); });
    const hw = el("button", "chip", "📚 Homework help"); hw.type = "button";
    hw.onclick = () => { $("askIn").value = "Help me with this homework. Hints and the next step, not the answer."; $("pick").click(); };
    menuAdd("Study", hw);
    const sh = el("button", "chip", "📤 Share from other apps"); sh.type = "button";
    sh.onclick = () => { const c = $("shareCard"); c.hidden = !c.hidden; sh.classList.toggle("on", !c.hidden); if (!c.hidden) c.scrollIntoView({ block: "nearest" }); };
    menuAdd("This phone", sh, "shareCard");
    $("rvShow").onclick = showAnswer; $("rvDecks").onclick = drawDecks;
    document.querySelectorAll("#rvGrade [data-g]").forEach((b) => { b.onclick = () => gradeCard(b.dataset.g); });
    $("clipSet").onclick = clipSet;
    $("shareOpen").onclick = () => { const c = $("shareCard"); c.hidden = !c.hidden; if (!c.hidden) c.scrollIntoView({ block: "nearest" }); };
    $("shareCopy").onclick = shareLink;
    $("clipGet").onclick = clipGet;
    ["What's due this week?", "Summarize my unread email"].forEach((s) => {
      const b = el("button", "chip", s); b.type = "button"; b.onclick = () => send(s); $("chips").append(b);
    });
    $("ask").onsubmit = (e) => { e.preventDefault(); send($("askIn").value); };
    $("askIn").addEventListener("keydown", (e) => {   // Enter (the keyboard's send key) sends; long messages wrap on their own
      if (e.key !== "Enter" || e.shiftKey || e.isComposing) return;
      e.preventDefault(); send($("askIn").value);
    });
    autoGrow($("askIn"), 5);
    $("pick").onchange = async () => {
      const picked = Array.from($("pick").files); $("pick").value = "";
      tray = tray.concat(await Promise.all(picked.map(jpegOf))).slice(0, 5); drawTray();
    };
    $("mic").onpointerdown = (e) => { e.preventDefault(); if (rec) stopRec(); else { handsOff(); startRec(); } };
    $("mic").onpointerup = () => { if (rec && Date.now() - downAt > 450) stopRec(); };   // held: let go to send
    $("mic").oncontextmenu = (e) => e.preventDefault();
    $("secureGo").onclick = () => { if (secureUrl) location.href = secureUrl + "#d=" + encodeURIComponent(me.d) + "&k=" + encodeURIComponent(me.k); };
    $("notifyBtn").onclick = notifyToggle;
    $("notifyTest").onclick = () => api("/api/push_test", {}).then((r) => notifyHint(r.ok ? "Sent. It should show in a few seconds." : r.error), (e) => notifyHint(e.message));
    $("briefOn").onchange = briefSave;
    $("recapOn").onchange = () => nudgeSet("recap", $("recapOn").checked);
    $("recapTime").onchange = () => { nudgeSet("recap_time", $("recapTime").value); if (!$("recapOn").checked) { $("recapOn").checked = true; nudgeSet("recap", true); } };
    $("tFocusStop").onclick = focusStop;
    setInterval(focusTick, 1000);
    $("briefTime").onchange = briefSave;
    $("briefNow").onclick = () => api("/api/brief_now", {}).then(poll, (e) => notifyHint(e.message));
    if (window.isSecureContext) worker();
    $("qYes").onclick = () => answer(true);
    $("qNo").onclick = () => answer(false);
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) handsOff(); else { poll(); drawToday(); }
    });
    setInterval(() => { if (!document.hidden) drawToday(); }, 60000);
    api("/api/hello", {}).then(() => { every(); drawToday(true); }, (e) => { banner(e.message); every(); });
  }
  start();
})();
