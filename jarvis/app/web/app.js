/* The JARVIS app. Everything on screen that came from outside (emails, file names, replies) is set
   with textContent, never as HTML. */
(function () {
  const $ = (id) => document.getElementById(id);
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const api = () => window.pywebview.api;
  const IS_MAC = /Mac/i.test(navigator.platform || navigator.userAgent || "");   // WebKit on a Mac
  let camOn = false, reactor, state = "idle", lastJarvis = null, chatEmpty = true, panel = null, panelData = [], prefs = {};
  let pal = { items: [], sel: 0, apps: [], files: [], windows: [] };
  const seen = new Set();                 // chat ids already on screen

  const ICONS = {
    search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-3.5-3.5"/>',
    chev: '<path d="M9 6l6 6-6 6"/>',
    side: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M9 4v16"/>',
    newchat: '<path d="M12 20H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v6"/><path d="M18 15v6M15 18h6"/>',
    more: '<circle cx="5" cy="12" r="1.3"/><circle cx="12" cy="12" r="1.3"/><circle cx="19" cy="12" r="1.3"/>',
    chats: '<path d="M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.6A8 8 0 1 1 21 12z"/>',
    apps: '<rect x="4" y="4" width="6" height="6" rx="1.5"/><rect x="14" y="4" width="6" height="6" rx="1.5"/><rect x="4" y="14" width="6" height="6" rx="1.5"/><rect x="14" y="14" width="6" height="6" rx="1.5"/>',
    files: '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z"/><path d="M14 3v5h5M9 13h6M9 17h4"/>',
    downloads: '<path d="M12 4v11M7 10l5 5 5-5M5 20h14"/>',
    windows: '<rect x="3" y="5" width="13" height="10" rx="2"/><path d="M8 19h11a2 2 0 0 0 2-2V9"/>',
    gmail: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 7l9 6 9-6"/>',
    queue: '<path d="M8 6h12M8 12h12M8 18h12"/><circle cx="4" cy="6" r="1"/><circle cx="4" cy="12" r="1"/><circle cx="4" cy="18" r="1"/>',
    activity: '<path d="M3 12h4l3-8 4 16 3-8h4"/>',
    builds: '<path d="M8 8l-4 4 4 4M16 8l4 4-4 4M13 5l-2 14"/>',
    setup: '<path d="M9 6h11M9 12h11M9 18h11"/><path d="M3 6l1.5 1.5L7 5M3 12l1.5 1.5L7 11M3 18l1.5 1.5L7 17"/>',
    settings: '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
    power: '<path d="M12 3v9M6.3 7.3a8 8 0 1 0 11.4 0"/>',
    ask: '<path d="M4 5h16v11H9l-5 4z"/>',
    stop: '<rect x="7" y="7" width="10" height="10" rx="2"/>',
    send: '<path d="M5 12h13M13 6l6 6-6 6"/>',
    folder: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    x: '<path d="M7 7l10 10M17 7L7 17"/>',
    text: '<path d="M4 5h16v11H9l-5 4z"/><path d="M8 9h8M8 12h5"/>',
    play: '<path d="M8 5l11 7-11 7z"/>',
    safety: '<path d="M12 3l7 3v5c0 4.5-3 8.3-7 10-4-1.7-7-5.5-7-10V6z"/><path d="M9 12l2 2 4-4"/>',
    voice: '<path d="M4 10v4M8 7v10M12 4v16M16 8v8M20 11v2"/>',
    hud: '<circle cx="12" cy="12" r="8"/><circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3"/>',
    gestures: '<path d="M8 13V6a1.5 1.5 0 0 1 3 0v6M11 11V4.5a1.5 1.5 0 0 1 3 0V11M14 11V6a1.5 1.5 0 0 1 3 0v7c0 4-2.5 7-6 7s-5-2-6.5-5L3 11.5a1.5 1.5 0 0 1 2.5-1.5L8 13"/>',
    g_palm: '<path d="M8 13V6a1.5 1.5 0 0 1 3 0v6M11 11V4.5a1.5 1.5 0 0 1 3 0V11M14 11V6a1.5 1.5 0 0 1 3 0v7c0 4-2.5 7-6 7s-5-2-6.5-5L3 11.5a1.5 1.5 0 0 1 2.5-1.5L8 13"/>',
    g_point: '<path d="M10 21v-4l-3-4a1.5 1.5 0 0 1 2.4-1.8L11 13V4.5a1.5 1.5 0 0 1 3 0V12h2.5a2.5 2.5 0 0 1 2.5 2.5V17c0 2.2-1.8 4-4 4z"/>',
    g_fist: '<rect x="6" y="6" width="12" height="9" rx="3"/><path d="M10 6v4M14 6v4M6 11h3M8 15v2a4 4 0 0 0 4 4h0a4 4 0 0 0 4-4v-2"/>',
    g_two: '<path d="M9 12V4.5a1.5 1.5 0 0 1 3 0V11M12 11V5.5a1.5 1.5 0 0 1 3 0V12h1.5a2.5 2.5 0 0 1 2.5 2.5V17c0 2.2-1.8 4-4 4h-4l-4-5a1.5 1.5 0 0 1 2.4-1.8L9 15"/>',
    phone: '<rect x="7" y="2.5" width="10" height="19" rx="2.5"/><path d="M11 18.5h2"/>',
    presence: '<path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>',
    memory: '<path d="M9.5 4A3 3 0 0 0 6.5 7v.3A3 3 0 0 0 4.5 10.2a3 3 0 0 0 .9 4.6A3 3 0 0 0 9 19a2.7 2.7 0 0 0 3-1.2V6a2.2 2.2 0 0 0-2.5-2z"/><path d="M14.5 4A3 3 0 0 1 17.5 7v.3a3 3 0 0 1 2 2.9 3 3 0 0 1-.9 4.6A3 3 0 0 1 15 19a2.7 2.7 0 0 1-3-1.2"/>',
    projects: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><path d="M8 13h8M8 16h5"/>',
    backup: '<rect x="5" y="10" width="14" height="10" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3M12 14v2"/>',
    routines: '<path d="M17 2l3 3-3 3"/><path d="M4 11V9a4 4 0 0 1 4-4h12"/><path d="M7 22l-3-3 3-3"/><path d="M20 13v2a4 4 0 0 1-4 4H4"/>',
    shopping: '<path d="M6 7h12l-1 13H7z"/><path d="M9 7a3 3 0 0 1 6 0"/>',
    missions: '<circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="4.5"/><circle cx="12" cy="12" r="1"/>',
  };
  const icon = (name) => `<svg class="ic" viewBox="0 0 24 24">${ICONS[name] || ""}</svg>`;

  const PANELS = [
    ["text", "Text someone", ""],
    ["memory", "Memory", "What JARVIS remembers about you"],
    ["projects", "Projects", "Notes, files and deadlines for each project"],
    ["backup", "Backup", "Move JARVIS's memory to a new laptop"],
    ["voice", "Voice", "How JARVIS sounds, and cutting in"],
    ["hud", "HUD", "The full-screen heads-up display"],
    ["presence", "Presence", "The camera: welcome back and auto-lock"],
    ["gestures", "Gestures", "Control the laptop with your hand"],
    ["safety", "Safety", "Stop everything, what JARVIS did today, and what it may do"],
    ["routines", "Routines", "When something happens, JARVIS does a few things for you"],
    ["apps", "Apps", "Every app on this laptop"],
    ["files", "Recent files", ""],
    ["downloads", "Downloads", ""],
    ["windows", "Open windows", ""],
    ["gmail", "Gmail", ""],
    ["queue", "Task queue", ""],
    ["builds", "Builds", "What Build mode is making, in your JARVIS Projects folder"],
    ["shopping", "Shopping", "Best deals, and prices JARVIS watches for you. You buy things yourself"],
    ["missions", "Missions", "Goals that take days. JARVIS plans them and works on them in the background"],
    ["phone", "Your phone", "Use JARVIS from your phone"],
    ["setup", "Setup steps", "Get JARVIS ready, one step at a time"],
  ];
  // Pages with no sidebar button: each opens from one place (the + menu, or the phone box).
  const OFF_RAIL = ["queue", "builds", "shopping", "missions", "phone", "setup"];
  // The sidebar shows groups, not every page: each group's pages are tabs at the top of the drawer.
  // [key, sidebar label, icon, [[page, tab label], ...]]
  const GROUPS = [
    ["talk", "Messages", "text", [["text", "Text"], ["gmail", "Gmail"]]],
    ["memory", "Memory", "memory", [["memory", "Memory"], ["projects", "Projects"], ["backup", "Backup"]]],
    ["computer", "This computer", "apps", [["apps", "Apps"], ["files", "Files"], ["downloads", "Downloads"], ["windows", "Windows"]]],
    ["camera", "Camera & gestures", "gestures", [["presence", "Camera"], ["gestures", "Gestures"]]],
    ["hud", "HUD", "hud", [["hud", "HUD"]]],
    ["settings", "Settings", "settings", [["settings", "General"], ["voice", "Voice"], ["safety", "Safety"], ["routines", "Routines"]]],
  ];
  const groupOf = (k) => GROUPS.find((g) => g[3].some((t) => t[0] === k)) || null;
  const lastTab = {};
  const STATE_TEXT = { idle: "Standing by", listening: "Listening", thinking: "Working", speaking: "Speaking", confirm: "Needs your yes", offline: "Offline" };

  // ------------------------------------------------------------------ helpers
  // The chat box wraps onto new lines as you type and grows up to `lines` lines, then scrolls.
  // Setting .value from code (a suggestion, clearing it after sending) resizes it too.
  function autoGrow(box, lines) {
    const fit = () => {
      box.style.height = "auto";
      const cs = getComputedStyle(box);
      const max = (parseFloat(cs.lineHeight) || 22) * lines + parseFloat(cs.paddingTop) + parseFloat(cs.paddingBottom);
      box.style.height = Math.min(box.scrollHeight, max) + "px";
      box.style.overflowY = box.scrollHeight > max + 1 ? "auto" : "hidden";
    };
    const d = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value");
    Object.defineProperty(box, "value", { configurable: true, get() { return d.get.call(this); }, set(v) { d.set.call(this, v); fit(); } });
    box.addEventListener("input", fit);
    window.addEventListener("resize", fit);
    fit();
  }
  function toast(text) {
    const t = el("div", "toast", text);
    $("toasts").append(t);
    setTimeout(() => t.remove(), 3500);
  }
  function confirmBox(title, text, yes = "OK") {
    return new Promise((res) => {
      $("mTitle").textContent = title; $("mText").textContent = text; $("mYes").textContent = yes;
      $("modal").classList.add("open");
      const close = (v) => { $("modal").classList.remove("open"); $("mYes").onclick = $("mNo").onclick = null; res(v); };
      $("mYes").onclick = () => close(true); $("mNo").onclick = () => close(false);
    });
  }
  function ago(sec) {
    const d = Date.now() / 1000 - sec;
    if (d < 60) return "now";
    if (d < 3600) return Math.floor(d / 60) + "m";
    if (d < 86400) return Math.floor(d / 3600) + "h";
    return Math.floor(d / 86400) + "d";
  }
  function glyph(name) { const m = (name || "?").replace(/[^A-Za-z0-9]/g, ""); return (m[0] || "?").toUpperCase(); }
  function greeting() {
    const h = new Date().getHours();
    return h < 12 ? "Good morning, sir" : h < 18 ? "Good afternoon, sir" : "Good evening, sir";
  }

  // ------------------------------------------------------------------ conversation
  function chatHello() {
    const box = $("chat"); box.textContent = "";
    const hello = el("div", "hello");
    hello.append(el("h1", null, greeting() + "."), el("p", null, "Ask me anything, give me a job, or say “Hey Jarvis”."));
    const sug = el("div", "suggest");
    ["What's due this week?", "Summarize my unread email", "Plan my week"].forEach((s) => {
      const b = el("button", null, s);
      b.onclick = () => { $("askIn").value = s; $("askIn").focus(); };
      sug.append(b);
    });
    hello.append(sug);
    box.append(hello);
    chatEmpty = true;
  }
  // "Show me how" (jarvis/guide.py): JARVIS guides you step by step on your own screen. It looks at
  // the screen the mouse is on, so the app shrinks to the orb first instead of covering it.
  const SHOW_ME = /^\s*(jarvis,?\s*)?(show me how|walk me through|teach me (how )?to)\b/i;
  function showMeHow(task) {
    if (task && task.trim()) { send(task.trim()); return; }
    $("askIn").value = "Show me how to "; $("askIn").focus();
    toast("Say what you want to learn, e.g. \"make a chart in Excel\". JARVIS will step aside and point.");
  }
  // Activity > Builds (jarvis/bigtask.py): ask for a build, see each one, open its folder or stop it.
  const BUILD_STATUS = { working: "Building", done: "Ready", stopped: "Stopped", failed: "Problem" };
  function renderBuilds(body) {
    const box = el("div", "guide-box");
    box.append(el("div", "t1", "Build something"),
      el("div", "t2", "Describe a website, app, game or tool. JARVIS asks you once, then builds it in your JARVIS Projects folder while you carry on."));
    const f = el("form", "guide-form");
    const inp = el("input"); inp.id = "buildIn"; inp.placeholder = "e.g. a website for my chess club";
    inp.setAttribute("aria-label", "What should JARVIS build?");
    const go = el("button", "mini", "Build it"); go.type = "submit";
    f.append(inp, go);
    f.onsubmit = (e) => {
      e.preventDefault();
      const t = inp.value.trim();
      if (!t) { inp.focus(); return; }
      inp.value = "";
      send("Build mode: build me " + t.replace(/^(build( me)?|make( me)?)\s+/i, ""));
      toast("JARVIS will ask you before it starts.");
    };
    box.append(f);
    body.append(box);
    const items = panelData || [];
    if (!items.length) { body.append(el("div", "empty", "Nothing built yet.")); return; }
    items.forEach((b) => {
      const r = el("div", "row"); r.style.alignItems = "flex-start";
      const tx = el("div", "txt");
      tx.append(el("div", "t1", b.name));
      const line = b.status === "working" ? (b.step || "Starting…") : (b.summary || "");
      const t2 = el("div", "t2", line); t2.style.whiteSpace = "normal"; tx.append(t2);
      if (b.needs) tx.append(el("div", "t2", "Needs installing: " + b.needs + " (ask JARVIS)"));
      tx.append(el("div", "t2", "JARVIS Projects › " + b.folder + " · " + ago(b.started) + " ago"));
      r.append(tx, el("span", "chip " + (b.status === "done" ? "done" : b.status === "working" ? "running" : "queued"), BUILD_STATUS[b.status] || b.status));
      const open = el("button", "mini", "Open folder");
      open.onclick = async () => { if (!(await api().build_open(b.id))) toast("That folder isn't there any more."); };
      r.append(open);
      if (b.status === "working") {
        const s = el("button", "mini danger", "Stop");
        s.onclick = async () => { await api().build_stop(b.id); setTimeout(() => openPanel("builds", true), 600); };
        r.append(s);
      }
      body.append(r);
    });
    if (items.some((b) => b.status === "working")) setTimeout(() => { if (panel === "builds") openPanel("builds", true); }, 5000);
  }
  function send(v, mentions, files) {
    if (state !== "idle" && state !== "offline") {
      if (files && files.length) { toast("JARVIS is busy. Send the attachment again in a moment."); return false; }
      api().queue_add(v); toast("JARVIS is busy, so that's queued next"); return true;
    }
    if (SHOW_ME.test(v)) { toast("Guiding you on your screen. Say \"Hey Jarvis\" to stop."); api().shrink(); }
    api().submit(v, mentions || [], files || []);
    return true;
  }
  // The paperclip: files you pick sit as chips in the chat bar and go with the next message. JARVIS
  // can look at those (attachments.py) and nothing else on the laptop.
  let attached = [];
  function drawTray() {
    const t = $("tray"); t.textContent = "";
    attached.forEach((f, i) => {
      const c = el("span", "file-chip"); c.title = f.name;
      const x = el("b", null, "×"); x.title = "Remove";
      x.onclick = () => { attached.splice(i, 1); drawTray(); };
      c.append(el("span", null, (f.kind === "photo" ? "🖼 " : f.kind === "video" ? "🎬 " : "📄 ") + f.name), x);
      t.append(c);
    });
  }
  async function pickFiles() {
    const r = (await api().attach_pick()) || {};
    if (r.error) toast(r.error);
    attached = attached.concat(r.files || []).slice(0, 5); drawTray(); $("askIn").focus();
  }

  // ------------------------------------------------------------------ the + menu and @
  // + picks what the next message is (an everyday chat, a hard question, a build, a lesson on your
  // screen) and the model for it. The model buttons are the same setting as Settings > Brain. After
  // sending, it goes back to Chat. "@" points JARVIS at one app, account, file or contact.
  const MODES = [
    { k: "chat", name: "Chat", sub: "Everyday questions and jobs", pref: "model", hint: "Ask JARVIS anything, or say “Hey Jarvis”" },
    { k: "think", name: "Think hard", sub: "One hard question, with the most thinking", pref: "big_model", hint: "What should JARVIS think hard about?" },
    { k: "build", name: "Build", sub: "A website, app, game or tool, made in your JARVIS Projects folder", pref: "big_model", hint: "What should JARVIS build?" },
    { k: "show", name: "Show me how", sub: "JARVIS points at each step on your screen; you do it", pref: "model", hint: "What do you want to learn?" },
    { k: "shop", name: "Find a deal", sub: "JARVIS compares stores and prices; you buy it yourself", pref: "model", hint: "What are you shopping for? e.g. AirPods Pro under $200" },
    { k: "mission", name: "Start a mission", sub: "A goal that takes days: JARVIS plans it, then works on it", pref: "model", hint: "What's the goal? e.g. get my science fair project done by Friday" },
  ];
  const MODEL_CHOICES = [["sonnet", "Sonnet"], ["opus", "Opus"], ["fable", "Fable"]];
  let askMode = "chat", mentionPicks = [];
  const modeOf = (k) => MODES.find((m) => m.k === k) || MODES[0];
  function setMode(k) {
    askMode = modeOf(k).k;
    $("askIn").placeholder = modeOf(k).hint;
    $("modeChip").hidden = askMode === "chat";
    $("modeChip").querySelector("span").textContent = modeOf(k).name;
  }
  function asMode(v) {                       // the words JARVIS already understands for each mode
    if (askMode === "think") return /^think hard/i.test(v) ? v : "Think hard: " + v;
    if (askMode === "build") return /^build mode/i.test(v) ? v : "Build mode: build me " + v.replace(/^(build( me)?|make( me)?)\s+/i, "");
    if (askMode === "show") return SHOW_ME.test(v) ? v : "Show me how to " + v.replace(/^to\s+/i, "");
    if (askMode === "shop") return shopWords(v);
    if (askMode === "mission") return missionWords(v);
    return v;
  }
  function drawPlus() {
    const box = $("plusMenu"); box.textContent = "";
    MODES.forEach((m) => {
      const b = el("button", "pm-item" + (m.k === askMode ? " on" : "")); b.type = "button";
      b.append(el("span", "t1", m.name), el("span", "t2", m.sub));
      b.onclick = () => { setMode(m.k); box.classList.remove("open"); $("askIn").focus(); };
      box.append(b);
    });
    const m = modeOf(askMode), big = m.pref === "big_model";
    const row = el("div", "pm-model"); row.append(el("span", "t2", big ? "Model for big tasks" : "Model for everyday"));
    const seg = el("div", "seg");
    MODEL_CHOICES.forEach(([v, t]) => {
      const b = el("button", prefs[m.pref] === v ? "on" : "", t); b.type = "button";
      b.onclick = async () => { await setPref(m.pref, v); drawPlus(); toast(t + (big ? " for big tasks" : " for everyday answers")); };
      seg.append(b);
    });
    row.append(seg); box.append(row);
    const more = el("div", "pm-links");
    [["missions", "Missions"], ["shopping", "Shopping"], ["builds", "Builds"], ["queue", "Task queue"]].forEach(([k, t]) => {
      const b = el("button", null, t); b.type = "button";
      b.onclick = () => { box.classList.remove("open"); openPanel(k); };
      more.append(b);
    });
    box.append(more);
  }
  function togglePlus() {
    const box = $("plusMenu"); closeMentions();
    if (box.classList.contains("open")) { box.classList.remove("open"); return; }
    drawPlus(); box.classList.add("open");
  }
  const KIND_LABEL = { app: "App", account: "Account", file: "File", contact: "Contact" };
  let mentionData = null, mentionAt = 0, mentionSel = 0, mentionHits = [];
  async function mentionItems() {             // names only; fetched when you first type @, kept a minute
    if (!mentionData || Date.now() - mentionAt > 60000) {
      const d = (await api().mentions()) || {}; mentionAt = Date.now();
      mentionData = [].concat((d.accounts || []).map((n) => ({ name: n, kind: "account" })),
        (d.apps || []).map((n) => ({ name: n, kind: "app" })),
        (d.contacts || []).map((n) => ({ name: n, kind: "contact" })),
        (d.files || []).map((n) => ({ name: n, kind: "file" })));
    }
    return mentionData;
  }
  function mentionQuery() {                   // the words after an @ just before the cursor, or null
    const inp = $("askIn"); const m = inp.value.slice(0, inp.selectionStart).match(/(^|\s)@([^@]{0,40})$/);
    return m ? m[2] : null;
  }
  async function updateMentions() {
    const q = mentionQuery();
    if (q === null) { closeMentions(); return; }
    const items = await mentionItems(), ql = q.toLowerCase();
    if (mentionQuery() !== q) return;          // you kept typing while the list loaded
    const starts = items.filter((i) => i.name.toLowerCase().startsWith(ql)).sort((a, b) => a.name.length - b.name.length);
    const within = items.filter((i) => !i.name.toLowerCase().startsWith(ql) && i.name.toLowerCase().includes(ql));
    mentionHits = starts.concat(within).slice(0, 8);
    if (!mentionHits.length) { closeMentions(); return; }
    mentionSel = 0; $("plusMenu").classList.remove("open"); drawMentions();
  }
  function drawMentions() {
    const box = $("mentionList"); box.textContent = "";
    mentionHits.forEach((it, i) => {
      const b = el("button", "pm-item" + (i === mentionSel ? " on" : "")); b.type = "button";
      b.setAttribute("role", "option");
      b.append(el("span", "t1", it.name), el("span", "kind", KIND_LABEL[it.kind]));
      b.onmousedown = (e) => { e.preventDefault(); pickMention(it); };
      box.append(b);
    });
    box.classList.add("open");
  }
  function closeMentions() { $("mentionList").classList.remove("open"); mentionHits = []; }
  function pickMention(it) {
    const inp = $("askIn"), pos = inp.selectionStart;
    const before = inp.value.slice(0, pos).replace(/@([^@]{0,40})$/, "@" + it.name + " ");
    inp.value = before + inp.value.slice(pos);
    inp.setSelectionRange(before.length, before.length);
    if (!mentionPicks.some((m) => m.name === it.name)) mentionPicks.push(it);
    closeMentions(); inp.focus();
  }
  function mentionKeys(e) {
    if (!$("mentionList").classList.contains("open")) {
      if (e.key === "Escape" && $("plusMenu").classList.contains("open")) { e.stopPropagation(); $("plusMenu").classList.remove("open"); }
      return;
    }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      mentionSel = (mentionSel + (e.key === "ArrowDown" ? 1 : -1) + mentionHits.length) % mentionHits.length; drawMentions();
    } else if (e.key === "Enter" || e.key === "Tab") { e.preventDefault(); pickMention(mentionHits[mentionSel]); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeMentions(); }
  }
  function addMsg(who, text) {
    const box = $("chat");
    if (chatEmpty) { box.textContent = ""; chatEmpty = false; document.querySelector(".stage").classList.add("talking"); }
    const m = el("div", "msg " + who, text);
    box.append(m);
    while (box.children.length > 60) box.firstChild.remove();
    box.scrollTop = box.scrollHeight;
    return m;
  }
  function setState(s, line, id) {
    if (s === "thinking") {
      lastJarvis = null;
      if (line && line.trim() && !(id && seen.has(id))) { addMsg("you", line.trim()); if (id) seen.add(id); }
    }
    state = s;
    reactor.setState(s);
    $("pill").className = "status-pill " + s;
    $("pillText").textContent = STATE_TEXT[s] || s;
    const lab = $("coreLabel");
    lab.textContent = "";
    lab.append(STATE_TEXT[s] || "");
    if (s === "confirm" && line) { lab.textContent = ""; const b = el("b", null, line); lab.append(b); }
    const busy = s !== "idle" && s !== "offline";
    const send = $("send");
    send.className = "round " + (busy ? "stop" : "primary");
    send.title = busy ? "Stop (Esc)" : "Send";
    send.innerHTML = icon(busy ? "stop" : "send");
    $("mic").classList.toggle("live", s === "listening");
    if (s === "idle") { $("hint").textContent = ""; if (started) { clearTimeout(chatFindTimer); chatFindTimer = setTimeout(loadChats, 400); } }
  }
  function say(text, id) {
    if (id && seen.has(id) && !lastJarvis) return;        // already shown in full by hello()
    if (id) seen.add(id);
    if (!lastJarvis) lastJarvis = addMsg("jarvis", "");
    lastJarvis.textContent += text;
    $("chat").scrollTop = $("chat").scrollHeight;
  }

  // ------------------------------------------------------------------ messages from Python
  window.J = {
    batch(msgs) {
      for (const m of msgs) {
        switch (m.type) {
          case "state": setState(m.state, m.line, m.id); break;
          case "say": say(m.text, m.id); break;
          case "line": sharedLine(m); break;            // the phone's answers (one conversation, 1.10)
          case "newchat": newChatShown(); loadChats(); break;
          case "chatload": chatLoaded(m); break;
          case "chats": loadChats(); break;
          case "level": reactor.level = m.level; break;
          case "activity": if (m.text) $("hint").textContent = "› " + m.text; break;
          case "boot": window.Boot.report(m.label, m.value, m.ok); break;
          case "ready": window.Boot.ready(); break;
          case "expanded": refreshCards(); break;
          case "queue": if (panel === "queue") renderPanel(); break;
          case "camera": camOn = !!m.on; $("camLight").hidden = !camOn; if (panel === "presence") { const r = document.querySelector(".pres"); if (r) presRefresh(r); } break;
        }
      }
    },
  };

  // ------------------------------------------------------------------ cards
  let dueData = null, dueTab = "today";
  async function loadDue() {
    try { dueData = await api().due(); } catch (e) { dueData = null; }
    renderDue();
  }
  function renderDue() {
    const list = $("dueList"); list.textContent = "";
    const items = (dueData && dueData[dueTab]) || [];
    const late = (dueData && dueData.overdue) || [];
    const lateBtn = document.querySelector('#dueTabs [data-k="overdue"]');
    lateBtn.textContent = late.length ? `Late ${late.length}` : "Late";
    if (!items.length) { list.append(el("div", "empty", dueTab === "overdue" ? "Nothing late. Well done." : "Nothing due. Enjoy it.")); return; }
    items.forEach((it) => {
      const row = el("div", "due-item" + (dueTab === "overdue" ? " overdue" : ""));
      row.append(el("div", "bar"));
      const tx = el("div");
      tx.append(el("div", "t1", it.title));
      let when = "";
      if (it.due && !it.all_day) { const d = new Date(it.due.replace(" ", "T")); if (!isNaN(d)) when = d.toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" }); }
      tx.append(el("div", "t2", [it.course, when].filter(Boolean).join(" · ")));
      row.append(tx);
      row.onclick = () => api().open_due(it.id);
      list.append(row);
    });
  }
  function ringSvg(pct, color) {
    const r = 26, c = 2 * Math.PI * r, v = Math.max(0, Math.min(100, pct || 0));
    return `<svg viewBox="0 0 64 64"><circle cx="32" cy="32" r="${r}" stroke="rgba(110,220,255,.12)" stroke-width="4" fill="none"/>
      <circle cx="32" cy="32" r="${r}" stroke="${color}" stroke-width="4" fill="none" stroke-linecap="round"
      stroke-dasharray="${(c * v) / 100} ${c}" transform="rotate(-90 32 32)" style="filter:drop-shadow(0 0 4px ${color})"/></svg>`;
  }
  async function loadSystem() {
    let s;
    try { s = await api().system(); } catch (e) { return; }
    const g = $("gauges"); g.textContent = "";
    const add = (k, pct, val, color) => {
      const box = el("div", "gauge"); box.innerHTML = ringSvg(pct, color);
      box.append(el("div", "v", val), el("div", "k", k)); g.append(box);
    };
    const bat = s.battery;
    add("Battery", bat ? bat.percent : 0, bat ? bat.percent + "%" : "—", bat && bat.percent < 20 && !bat.plugged ? "#ff626e" : "#5effc4");
    add("CPU", s.cpu, s.cpu + "%", s.cpu > 85 ? "#ffb85c" : "#4fd1ff");
    add("Memory", s.memory, s.memory + "%", s.memory > 85 ? "#ffb85c" : "#4fd1ff");
    add("Wi-Fi", s.wifi && s.wifi.connected ? s.wifi.signal : 0, s.wifi && s.wifi.connected ? s.wifi.signal + "%" : "Off", "#bff4ff");
    const net = $("net"); net.textContent = "";
    net.append(s.wifi && s.wifi.connected ? "Connected to " : "No Wi-Fi", el("b", null, s.wifi && s.wifi.connected ? s.wifi.name : ""));
    if (s.disk_free_gb != null) net.append(el("span", null, ` · ${s.disk_free_gb} GB free`));
    $("upChip").textContent = bat && bat.plugged ? "Charging" : `Up ${s.uptime_h}h`;
  }
  function refreshCards() { loadDue(); loadSystem(); phoneTile(); loadNudges(); loadStudy(); }

  // study copilot (stage 1.9): today's blocks, the test countdown, the decks
  async function loadStudy() {
    let d; try { d = await api().study(); } catch (e) { return; }
    const list = $("studyList"); list.textContent = "";
    const row = (t1, t2, btn) => {
      const r = el("div", "nudge-item"); r.append(el("div", "t1", t1)); if (t2) r.append(el("div", "t2", t2));
      if (btn) { const a = el("div", "acts"); a.append(btn); r.append(a); }
      list.append(r);
    };
    (d.blocks || []).forEach((b) => row("📚 " + b.title, b.minutes + " min · " + b.why));
    (d.tests || []).forEach((t) => row("⏳ " + t.title + (t.course ? " (" + t.course + ")" : ""),
      t.when + " · " + (t.days_left <= 0 ? "today" : t.days_left === 1 ? "tomorrow" : "in " + t.days_left + " days")));
    (d.decks || []).forEach((k) => {
      const del = el("button", "mini", "Delete");
      del.onclick = async () => {
        if (!confirm("Delete the deck “" + k.name + "” and its " + k.cards + " cards? This can't be undone.")) return;
        try { await api().delete_deck(k.id); } catch (e) { /* shown by the reload */ }
        loadStudy();
      };
      row("🃏 " + k.name, k.cards + " cards · " + k.due + " due · " + k.known + " known. Say “quiz me on " + k.name + "”, or review on the phone.", del);
    });
    $("studyCard").hidden = !list.children.length;
  }

  // nudges and focus mode (stage 1.8)
  let nudgeData = null, focusEnd = 0;
  async function loadNudges() {
    try { nudgeData = await api().nudges(); } catch (e) { nudgeData = null; }
    renderNudges();
  }
  function renderNudges() {
    const list = $("nudgeList"); list.textContent = "";
    const items = (nudgeData && nudgeData.nudges) || [], f = (nudgeData && nudgeData.focus) || { on: false };
    focusEnd = f.on ? Date.now() + f.left * 1000 : 0;
    focusChipTick();
    items.forEach((n) => {
      const row = el("div", "nudge-item");
      row.append(el("div", "t1", n.title), el("div", "t2", n.body));
      const acts = el("div", "acts");
      const btn = (text, action) => { const b = el("button", "mini", text); b.onclick = () => nudgeAct(n, action); acts.append(b); };
      if (n.can_done) btn("Done", "done");
      btn("Snooze 1 h", "snooze"); btn("Dismiss", "dismiss"); btn("Not this kind", "never");
      row.append(acts); list.append(row);
    });
    $("nudgeCard").hidden = !items.length && !focusEnd;
  }
  async function nudgeAct(n, action) {
    if (action === "never" && !confirm("Stop all “" + n.label + "” nudges? You can turn them back on in Settings.")) return;
    const r = await api().nudge_act(n.id, action);
    toast(r && r.ok ? r.note : (r && r.error) || "Couldn't do that");
    loadNudges(); loadDue();
  }
  function focusChipTick() {
    const left = Math.max(0, focusEnd - Date.now()), chip = $("focusChip");
    chip.hidden = !left;
    if (left) chip.textContent = "🎯 " + Math.floor(left / 60000) + ":" + String(Math.floor(left / 1000) % 60).padStart(2, "0");
    else if (focusEnd) { focusEnd = 0; loadNudges(); }
  }
  // The fifth box under the gauges: pair a phone, or how the paired one is doing.
  let phonePaired = false;                     // Files and Downloads rows get a "Send to phone" button
  async function phoneTile() {
    let p; try { p = await api().phone_brief(); } catch (e) { return; }
    if (!p) return;
    phonePaired = p.paired > 0 && p.running !== false;
    const st = document.querySelector("#railPhone .st");
    if (st) {
      st.textContent = p.blocked ? "Can't connect: click to fix" : p.paired ? (p.connected ? "Connected" : "Paired") : "Pair it to use JARVIS anywhere";
      st.className = "st" + (p.blocked ? " warn" : p.paired && p.connected ? " ok" : "");
    }
    const b = document.querySelector('.actions [data-act="phone"]'); if (!b) return;
    if (p.blocked) {
      b.querySelector(".t1").textContent = "Your phone can't connect";
      b.querySelector(".t2").textContent = "This Wi-Fi isn't marked as home. Click to fix.";
      return;
    }
    b.querySelector(".t1").textContent = p.paired ? (p.connected ? "Your phone · connected" : "Your phone") : "Pair your phone";
    b.querySelector(".t2").textContent = p.paired ? "Ask it “What's due this week?”" : "Then ask “What's due this week?” from the couch";
  }

  // ------------------------------------------------------------------ the sidebar and the drawer
  // The sidebar names every group. A group with several pages opens in place to list them, so any page
  // is one click away and you can see where you are; the drawer still shows the open page, with the
  // group's pages as tabs on top. "Find a page" filters the list (Enter opens the first match). The
  // button at the bottom shrinks it to icons, with names on hover (prefs.sidebar_small).
  const railOpen = new Set();                         // groups showing their pages
  const pageInfo = (t) => (PANELS.find((p) => p[0] === t) || [t, t, ""])[2];
  function railItem(ic, label, tip) {
    const b = el("button", "rail-item"); b.type = "button";
    b.innerHTML = icon(ic); b.append(el("span", "lbl", label));
    b.dataset.tip = label;                             // the name, on hover, when the sidebar is small
    if (tip) b.title = tip;
    b.setAttribute("aria-label", label);
    return b;
  }
  function railGroup(g) {
    const [key, label, ic, tabs] = g;
    const many = tabs.length > 1;
    const wrap = el("div", "rail-group" + (many ? "" : " single")); wrap.dataset.group = key;
    const head = railItem(ic, label, many ? tabs.map((t) => t[1]).join(", ") : pageInfo(tabs[0][0]));
    if (many) {
      const ch = el("span", "chev"); ch.innerHTML = icon("chev"); head.append(ch);
      head.setAttribute("aria-expanded", "false");
    }
    head.onclick = () => {
      const cur = groupOf(panel);
      if (cur && cur[0] === key) { railOpen.delete(key); closePanel(); return; }   // a second click folds it and closes its page
      if (many) railOpen.add(key);
      openPanel(lastTab[key] || tabs[0][0]);
    };
    wrap.append(head);
    if (many) {
      const sub = el("div", "rail-sub");
      tabs.forEach(([t, tl]) => {
        const b = el("button", "rail-page", tl); b.type = "button"; b.dataset.page = t;
        if (pageInfo(t)) b.title = pageInfo(t);
        b.onclick = () => { if (panel === t) closePanel(); else openPanel(t); };
        sub.append(b);
      });
      wrap.append(sub);
    }
    return wrap;
  }
  function buildRail() {
    const rail = $("rail"); rail.textContent = "";
    const find = el("label", "rail-find"); find.innerHTML = icon("search");
    const q = el("input"); q.id = "railFind"; q.placeholder = "Find a page or chat"; q.spellcheck = false; q.setAttribute("aria-label", "Find a page or chat");
    q.oninput = filterRail;
    q.onkeydown = (e) => {
      if (e.key === "Enter") { const hit = rail.querySelector(".rail-page.hit, .rail-group.hit.single > .rail-item, .rail-chat"); if (hit) hit.click(); }
      else if (e.key === "Escape") { e.stopPropagation(); q.value = ""; filterRail(); q.blur(); }
    };
    find.append(q);
    const list = el("div", "rail-list");
    GROUPS.filter((g) => g[0] !== "settings").forEach((g) => list.append(railGroup(g)));
    list.append(el("div", "rail-empty", "No page by that name."));
    const chats = el("div", "rail-chats"); chats.id = "railChats";
    const ch = el("div", "rail-head"); ch.append(el("span", null, "Chats"));
    chats.append(ch, el("div", "rail-chatlist"));
    list.append(chats);
    const nc = railItem("newchat", "New chat", "Start a new conversation, here and on your phone"); nc.id = "railNew"; nc.classList.add("rail-new");
    nc.onclick = () => $("newChat").click();
    const phone = railItem("phone", "", "Use JARVIS from your phone"); phone.id = "railPhone"; phone.classList.add("rail-phone");
    phone.querySelector(".lbl").append("Your phone", el("span", "st", "Pair it to use JARVIS anywhere"));
    phone.dataset.tip = "Your phone";
    phone.onclick = () => { if (panel === "phone") closePanel(); else openPanel("phone"); };
    const tools = el("div", "rail-tools");
    const power = railItem("power", "Shut down JARVIS", "Shut down JARVIS"); power.onclick = askShutdown;
    const small = railItem("side", "Shrink the sidebar"); small.id = "railSize";
    small.onclick = async () => { await setPref("sidebar_small", !prefs.sidebar_small); railSize(); };
    tools.append(small, power);
    rail.append(nc, find, list, phone, railGroup(GROUPS.find((g) => g[0] === "settings")), tools);
    $("rail").querySelector(".rail-empty").hidden = true;
    window.addEventListener("resize", railSize);
    drawRail();
  }
  // Icons only when you chose that, or for now when an open page would leave the chat too narrow.
  function railSize() {
    const chosen = !!(prefs && prefs.sidebar_small), d = $("drawer");
    const drawerW = d.classList.contains("open") ? (d.classList.contains("wide") ? 560 : 380) : 0;
    const tight = window.innerWidth - 220 - drawerW - 360 < 440;
    document.body.classList.toggle("rail-small", chosen || tight);
    const b = $("railSize"); if (!b) return;
    b.hidden = tight && !chosen;                      // the window decides for now
    const t = chosen ? "Show page names" : "Shrink the sidebar to icons";
    b.dataset.tip = t; b.setAttribute("aria-label", t); b.title = t;
  }
  function filterRail() {
    const q = ($("railFind").value || "").trim().toLowerCase();
    let any = false;
    document.querySelectorAll("#rail .rail-list .rail-group").forEach((w) => {
      const g = GROUPS.find((x) => x[0] === w.dataset.group);
      const gHit = !q || g[1].toLowerCase().includes(q);
      let pHit = false;
      w.querySelectorAll(".rail-page").forEach((b) => {
        const hit = !!q && (b.textContent.toLowerCase().includes(q) || pageInfo(b.dataset.page).toLowerCase().includes(q));
        b.classList.toggle("hit", hit); b.hidden = !!q && !hit && !gHit; pHit = pHit || hit;
      });
      w.hidden = !!q && !gHit && !pHit;
      w.classList.toggle("hit", !!q && (gHit || pHit));
      w.classList.toggle("open", q ? (pHit || (gHit && g[3].length > 1)) : railOpen.has(g[0]));
      any = any || !w.hidden;
    });
    $("rail").querySelector(".rail-empty").hidden = any || !q;
    if (!q) drawRail();
    clearTimeout(chatFindTimer); chatFindTimer = setTimeout(loadChats, q ? 200 : 0);   // chats are searched on the laptop
  }

  // ------------------------------------------------------------------ saved chats (2.2), like chats in the Claude app
  // jarvis/conversation.py keeps every conversation. Click one to carry on with it (here and on the phone);
  // ⋯ renames or deletes it (delete asks first, and is for good).
  let chatFindTimer = 0, chatsLoading = 0, chatMenuFor = null;
  const CHAT_DAY = 86400000;
  function chatWhen(t) {
    const d = new Date(t * 1000), now = new Date();
    const today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    if (d.getTime() >= today) return "Today";
    if (d.getTime() >= today - CHAT_DAY) return "Yesterday";
    if (d.getTime() >= today - 7 * CHAT_DAY) return "Previous 7 days";
    if (d.getTime() >= today - 30 * CHAT_DAY) return "Previous 30 days";
    return "Older";
  }
  async function loadChats() {
    const box = document.querySelector("#railChats .rail-chatlist"); if (!box) return;
    const q = ($("railFind").value || "").trim();
    const mine = ++chatsLoading;
    let r; try { r = await api().chats_list(q); } catch (e) { r = null; }
    if (mine !== chatsLoading) return;                 // a newer search already answered
    box.textContent = "";
    const items = (r && r.items) || [];
    const noPage = document.querySelector("#rail .rail-list > .rail-empty");
    if (noPage && q && items.length) noPage.hidden = true;   // a matching chat is answer enough
    if (!items.length) {
      box.append(el("div", "rail-empty", q ? "No chat mentions that." : (r && r.ok === false ? r.error : "Your conversations will show up here.")));
      return;
    }
    let last = "";
    items.forEach((c) => {
      const when = chatWhen(c.t);
      if (when !== last && !q) { box.append(el("div", "rail-when", when)); last = when; }
      box.append(chatRow(c));
    });
  }
  function chatRow(c) {
    const row = el("div", "rail-chatrow" + (c.current ? " on" : "")); row.dataset.conv = c.conv;
    const b = el("button", "rail-chat", c.title); b.type = "button";
    b.title = c.title + (c.place === "phone" ? " (last used on your phone)" : "");
    if (c.current) b.setAttribute("aria-current", "true");
    b.onclick = () => openChat(c);
    const more = el("button", "rail-more"); more.type = "button"; more.innerHTML = icon("more");
    more.title = "Rename or delete"; more.setAttribute("aria-label", "Rename or delete " + c.title);
    more.onclick = (e) => { e.stopPropagation(); chatMenu(row, c); };
    row.append(b, more);
    return row;
  }
  async function openChat(c) {
    if (c.current) { closePanel(); return; }
    if (state !== "idle" && state !== "offline") { toast("JARVIS is busy. Try again when he's finished."); return; }
    const r = await api().chat_open(c.conv);
    if (!r || !r.ok) toast((r && r.error) || "Couldn't open that chat.");
  }
  function chatMenuClose() {
    document.querySelectorAll("#railChats .rail-menu").forEach((m) => m.remove());
    chatMenuFor = null;
  }
  function chatMenu(row, c) {
    const was = chatMenuFor; chatMenuClose();
    if (was === c.conv) return;
    chatMenuFor = c.conv;
    const m = el("div", "rail-menu");
    const ren = el("button", null, "Rename"); ren.type = "button";
    ren.onclick = () => { chatMenuClose(); chatRename(row, c); };
    const del = el("button", "danger", "Delete"); del.type = "button";
    let armed = false;
    del.onclick = async () => {
      if (!armed) { armed = true; del.textContent = "Delete for good?"; return; }
      const r = await api().chat_delete(c.conv);
      chatMenuClose();
      if (r && r.ok) { toast("Chat deleted."); loadChats(); } else toast((r && r.error) || "Couldn't delete that chat.");
    };
    m.append(ren, del);
    row.after(m);
  }
  function chatRename(row, c) {
    const inp = el("input", "rail-rename"); inp.value = c.title; inp.maxLength = 80; inp.setAttribute("aria-label", "Chat name");
    const b = row.querySelector(".rail-chat"); b.hidden = true; row.prepend(inp); inp.focus(); inp.select();
    let done = false;
    const finish = async (keep) => {
      if (done) return; done = true;
      if (keep && inp.value.trim() !== c.title) {
        const r = await api().chat_rename(c.conv, inp.value);
        if (!r || !r.ok) toast((r && r.error) || "Couldn't rename that chat.");
      }
      loadChats();
    };
    inp.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); finish(true); } else if (e.key === "Escape") { e.stopPropagation(); finish(false); } };
    inp.onblur = () => finish(true);
  }
  function chatLoaded(m) {                             // a saved chat was opened (here or on the phone)
    lastJarvis = null;
    const list = m.chat || [];
    if (!list.length) { newChatShown(); loadChats(); return; }
    $("chat").textContent = ""; chatEmpty = true;
    list.forEach((x) => { if (x.id) seen.add(x.id); if (x.text) addMsg(x.who, x.text); });
    loadChats();
  }
  function drawRail() {                               // which group is open and which page is showing
    const g = groupOf(panel);
    if (g && g[3].length > 1) railOpen.add(g[0]);
    document.querySelectorAll("#rail .rail-group").forEach((w) => {
      const open = railOpen.has(w.dataset.group);
      w.classList.toggle("open", open);
      w.classList.toggle("on", !!g && g[0] === w.dataset.group);
      const h = w.querySelector(".rail-item");
      if (h.hasAttribute("aria-expanded")) h.setAttribute("aria-expanded", String(open));
    });
    document.querySelectorAll("#rail .rail-page").forEach((b) => {
      const on = b.dataset.page === panel;
      b.classList.toggle("on", on);
      if (on) b.setAttribute("aria-current", "page"); else b.removeAttribute("aria-current");
    });
    const ph = $("railPhone"); if (ph) ph.classList.toggle("on", panel === "phone");
    railSize();
  }
  function buildTabs(k) {
    const box = $("dTabs"); box.textContent = "";
    const g = groupOf(k);
    box.style.display = g && g[3].length > 1 ? "" : "none";
    if (!g || g[3].length < 2) return;
    g[3].forEach(([t, label]) => {
      const b = el("button", "dtab" + (t === k ? " on" : ""), label);
      b.onclick = () => { if (panel !== t) openPanel(t); };
      box.append(b);
    });
  }
  function closePanel() {
    panel = null; $("drawer").classList.remove("open");
    drawRail();
  }
  async function openPanel(k, quiet) {
    panel = k;
    const g = groupOf(k);
    if (g) lastTab[g[0]] = k;
    drawRail();
    $("drawer").classList.add("open");
    const title = g && g[3].length > 1 ? g[1] : (PANELS.find((p) => p[0] === k) || [k, k === "settings" ? "Settings" : k])[1];
    $("dTitle").textContent = title;
    buildTabs(k);
    $("dSearchWrap").style.display = ["apps", "files", "downloads", "windows"].includes(k) ? "" : "none";
    $("drawer").classList.toggle("wide", k === "settings" || k === "setup" || k in FEATURE_PAGES);
    railSize();
    if (!quiet) { $("dSearch").value = ""; $("dBody").textContent = ""; $("dBody").append(el("div", "empty", "Loading…")); }
    try {
      const a = api();
      panelData = k === "apps" ? await a.apps() : k === "files" ? await a.files() : k === "downloads" ? await a.downloads()
        : k === "windows" ? await a.windows() : k === "gmail" ? await a.gmail(false) : k === "queue" ? await a.queue_list()
        : k === "phone" ? await a.phone_info() : k === "setup" ? await a.setup_state() : k === "builds" ? await a.builds() : k === "settings" ? { ...(await a.about()), songs: await a.songs() }
        : k in FEATURE_PAGES ? await FEATURE_PAGES[k].load()
        : k === "text" ? await a.text_contacts() : k === "memory" ? await a.memory_list() : k === "safety" ? await a.safety_log() : [];
    } catch (e) { panelData = []; }
    if (panel === k) renderPanel();
    if (!quiet && ["apps", "files", "downloads", "windows"].includes(k)) $("dSearch").focus();
  }
  function rowEl(g, t1, t2, meta, onClick) {
    const r = el("div", "row");
    const gl = el("div", "glyph", g); r.append(gl);
    const tx = el("div", "txt"); tx.append(el("div", "t1", t1)); if (t2) tx.append(el("div", "t2", t2)); r.append(tx);
    if (meta) r.append(el("div", "meta", meta));
    if (onClick) r.onclick = onClick;
    return r;
  }
  function renderMemory(body) {
    const d = panelData || {};
    const items = d.items || [];
    const reload = async () => { panelData = await api().memory_list(); renderPanel(); };
    body.append(el("div", "hint-text", "JARVIS uses these in every conversation. Say “remember that…”, or add one here. Passwords, codes and account numbers are never kept."));
    const add = el("label", "field"); add.style.margin = "0 4px 12px";
    const inp = el("input"); inp.placeholder = "Add something for JARVIS to remember, then Enter"; inp.maxLength = 300;
    inp.onkeydown = async (e) => {
      if (e.key !== "Enter" || !inp.value.trim()) return;
      const r = await api().memory_add(inp.value);
      if (!r.ok) { toast(r.error); return; }
      toast(r.already ? "JARVIS already remembers that." : "Remembered.");
      inp.value = ""; reload();
    };
    add.append(inp); body.append(add);
    if (d.error) { body.append(el("div", "empty", d.error)); return; }
    if (!items.length) { body.append(el("div", "empty", "Nothing yet. Tell JARVIS about your classes, teachers, or how you like answers.")); return; }
    const find = el("label", "field"); find.style.margin = "0 4px 8px";
    const fi = el("input"); fi.placeholder = "Find a memory"; find.append(fi);
    if (items.length > 8) body.append(find);
    const list = el("div"); body.append(list);
    const draw = () => {
      list.textContent = "";
      const q = fi.value.trim().toLowerCase();
      items.filter((m) => !q || m.text.toLowerCase().includes(q)).forEach((m) => {
        const r = el("div", "row"); r.style.alignItems = "flex-start"; r.style.cursor = "default";
        const tx = el("div", "txt");
        const t1 = el("div", "t1", m.text); t1.style.whiteSpace = "normal";
        const when = m.created ? ago(Date.parse(m.created) / 1000) : "";
        tx.append(t1, el("div", "t2", (m.source === "you" ? "You added" : m.source === "learned" ? "JARVIS picked this up" : "JARVIS saved") + (when ? " · " + when : "")));
        const ed = el("button", "mini act", "Edit");
        ed.onclick = () => {
          const f = el("div"); f.style.cssText = "display:flex;gap:6px;padding:4px 4px 10px";
          const e = el("input", "slim"); e.value = m.text; e.maxLength = 300;
          const ok = el("button", "mini", "Save"), no = el("button", "mini", "Cancel");
          ok.onclick = async () => { const res = await api().memory_update(m.id, e.value); if (!res.ok) { toast(res.error); return; } toast("Saved."); reload(); };
          e.onkeydown = (ev) => { if (ev.key === "Enter") ok.onclick(); if (ev.key === "Escape") f.remove(); };
          no.onclick = () => f.remove();
          f.append(e, ok, no); r.after(f); e.focus();
        };
        const rm = el("button", "mini danger act", "Forget");
        rm.onclick = async () => {
          if (!(await confirmBox("Forget this?", "“" + m.text + "”\n\nJARVIS won't know it any more.", "Forget"))) return;
          const res = await api().memory_delete(m.id);
          if (!res.ok) { toast(res.error); return; }
          toast("Forgotten."); reload();
        };
        r.append(tx, ed, rm);
        list.append(r);
      });
    };
    fi.oninput = draw;
    draw();
    const all = el("button", "mini danger", "Forget everything"); all.style.margin = "14px 10px";
    all.onclick = async () => {
      if (!(await confirmBox("Forget everything?", `JARVIS will forget all ${items.length} things it remembers about you. This can't be undone.`, "Forget all"))) return;
      await api().memory_clear(); toast("JARVIS's memory is empty."); reload();
    };
    body.append(all);
  }

  function safetyRow(it, TAG) {
    const r = el("div", "row safety-row"); r.style.alignItems = "flex-start"; r.style.cursor = "default";
    const tx = el("div", "txt");
    const [tagText, tagCls] = TAG[it.kind] || [it.kind, ""];
    const head = el("div", "t1"); head.style.whiteSpace = "normal";
    head.append(el("span", "safety-tag " + tagCls, tagText), document.createTextNode(" " + it.what));
    tx.append(head);
    const chain = [];
    if (it.request) chain.push("You asked: “" + it.request + "”");
    if (it.tainted) chain.push("It had read " + it.tainted);
    if (it.why) chain.push("Why: " + it.why);
    chain.forEach((c) => { const t = el("div", "t2", c); t.style.whiteSpace = "normal"; tx.append(t); });
    r.append(tx, el("div", "meta", it.t ? ago(Date.parse(it.t) / 1000) : ""));
    return r;
  }

  function renderSafety(body) {
    const d = panelData || {};
    const items = d.items || [], sum = d.summary || {}, today = d.today || { counts: {}, items: [] };
    const TAG = { refused: ["Refused", "bad"], approved: ["You said yes", "ok"], declined: ["You said no", "warn"],
                  allowed: ["Did", "did"], stopped: ["Stopped", "bad"], routine: ["Routine", "did"] };
    if (d.error) { body.append(el("div", "empty", d.error)); return; }

    // the emergency stop
    const stopBox = el("div", "estop");
    const stopBtn = el("button", "estop-btn", "■  Stop everything");
    stopBtn.onclick = async () => { await api().stop_all(); toast("Stopped everything"); panelData = await api().safety_log(); if (panel === "safety") renderPanel(); };
    stopBox.append(stopBtn, el("div", "hint-text", `Ends what JARVIS is doing right now: its answer, builds, focus mode, speech and any question waiting on your phone. Also ${d.hotkey || "Ctrl+Alt+."} anywhere, the button on your phone, or say “Jarvis, stop everything”.`));
    body.append(stopBox);

    // today
    section(body, "Today", "What JARVIS did, what it asked you, and what it refused since midnight.");
    const c = today.counts || {};
    const stats = el("div", "safety-stats five");
    [["allowed", "Did on its own"], ["approved", "You said yes"], ["declined", "You said no"], ["refused", "Refused"], ["stopped", "Stops"]].forEach(([k, label]) => {
      const box = el("div", "safety-stat " + k);
      box.append(el("div", "n", String(c[k] || 0)), el("div", "l", label));
      stats.append(box);
    });
    body.append(stats);
    const tabs = el("div", "seg"); tabs.style.margin = "0 4px 8px";
    const list = el("div");
    let show = "all";
    const FILTERS = [["all", "All"], ["allowed", "Did"], ["asked", "Asked"], ["refused", "Refused"]];
    const drawToday = () => {
      list.textContent = "";
      const rows = (today.items || []).filter((it) => show === "all" || (show === "asked" ? ["approved", "declined"].includes(it.kind) : show === "refused" ? ["refused", "stopped"].includes(it.kind) : it.kind === show));
      if (!rows.length) list.append(el("div", "empty", "Nothing here yet today."));
      rows.slice(0, 120).forEach((it) => list.append(safetyRow(it, TAG)));
    };
    FILTERS.forEach(([k, t]) => {
      const b = el("button", k === show ? "on" : "", t);
      b.onclick = () => { show = k; tabs.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b)); drawToday(); };
      tabs.append(b);
    });
    body.append(tabs, list);
    drawToday();

    // permissions per area
    section(body, "What JARVIS may do", "Each area can only be made stricter than JARVIS's normal rules. Money and passwords are always off, with no switch. Only you can change these: JARVIS can't.");
    const MODES = d.modes || [["normal", "Normal"], ["once", "Ask once per session"], ["ask", "Ask every time"], ["off", "Off"]];
    const SHORT = { normal: "Normal", once: "Ask once", ask: "Always ask", off: "Off" };
    (d.areas || []).forEach((a) => {
      const r = settingRow(body, a.label, a.about + (a.mode === "once" && a.approved ? " (You've said yes once this session.)" : ""));
      const seg = el("div", "seg");
      MODES.forEach(([m, full]) => {
        const b = el("button", a.mode === m ? "on" : "", SHORT[m] || full); b.title = full;
        b.onclick = async () => {
          const res = await api().trust_set(a.key, m);
          if (res && res.ok) { seg.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b)); toast(`${a.label}: ${full}`); }
          else toast((res && res.error) || "Couldn't change that");
        };
        seg.append(b);
      });
      r.append(seg);
    });
    body.append(el("div", "hint-text", "Normal: JARVIS's usual rules (it asks before sending, deleting, running commands or changing settings). Ask once per session: the first time it does something in that area it checks with you, until JARVIS restarts or you press Stop everything. Ask every time: everything in that area asks first. Off: JARVIS refuses and tells you."));

    // the history
    section(body, "History", "Every time JARVIS refused something or checked with you first, and why.");
    const hstats = el("div", "safety-stats");
    [["checked", "Actions checked"], ["refused", "Refused"], ["approved", "You said yes"], ["declined", "You said no"]].forEach(([k, label]) => {
      const box = el("div", "safety-stat " + k);
      box.append(el("div", "n", String(sum[k] || 0)), el("div", "l", label));
      hstats.append(box);
    });
    body.append(hstats);
    if (sum.after_outside) body.append(el("div", "hint-text", `${sum.after_outside} of these happened after JARVIS had read outside content (a page, an email, the screen), when the rules get stricter.`));
    if (!items.length) { body.append(el("div", "empty", "Nothing yet. When JARVIS refuses something or asks before doing it, it shows up here.")); return; }
    const find = el("label", "field"); find.style.margin = "0 4px 8px";
    const fi = el("input"); fi.placeholder = "Find in the log"; find.append(fi);
    if (items.length > 8) body.append(find);
    const hist = el("div"); body.append(hist);
    const draw = () => {
      hist.textContent = "";
      const q = fi.value.trim().toLowerCase();
      items.filter((it) => !q || [it.what, it.why, it.request, it.tainted].join(" ").toLowerCase().includes(q)).forEach((it) => hist.append(safetyRow(it, TAG)));
    };
    fi.oninput = draw;
    draw();
  }

  function renderPanel() {
    const body = $("dBody"); body.textContent = "";
    const q = $("dSearch").value.trim().toLowerCase();
    const match = (s) => !q || (s || "").toLowerCase().includes(q);
    const k = panel;
    if (k === "apps") {
      let lastGroup = null;
      const apps = panelData.filter((a) => match(a.name) || match(a.group));
      if (!apps.length) body.append(el("div", "empty", "No apps match."));
      apps.forEach((a) => {
        const letter = glyph(a.name);
        if (!q && letter !== lastGroup) { body.append(el("div", "group-label", letter)); lastGroup = letter; }
        body.append(rowEl(letter, a.name, a.group, "", async () => { await api().launch_app(a.id); toast("Opening " + a.name); }));
      });
    } else if (k === "files" || k === "downloads") {
      const items = panelData.filter((f) => match(f.name));
      if (!items.length) body.append(el("div", "empty", "Nothing here yet."));
      items.forEach((f) => {
        const ext = (f.name.split(".").pop() || "").slice(0, 4).toUpperCase();
        const size = f.size != null ? (f.size > 1e6 ? (f.size / 1e6).toFixed(1) + " MB" : Math.max(1, Math.round(f.size / 1e3)) + " KB") : "";
        const r = rowEl(ext || "•", f.name, size, ago(f.when), () => (k === "files" ? api().open_file(f.id) : api().open_download(f.id, false)));
        if (phonePaired) {
          const p = el("button", "mini act"); p.innerHTML = icon("phone"); p.title = "Send to phone";
          p.onclick = async (e) => { e.stopPropagation(); const r = await api().phone_push(k, f.id); toast(r && r.ok ? "Sent to your phone" : (r && r.error) || "Couldn't send it"); };
          r.append(p);
        }
        if (k === "downloads") {
          const b = el("button", "mini act"); b.innerHTML = icon("folder"); b.title = "Show in folder";
          b.onclick = (e) => { e.stopPropagation(); api().open_download(f.id, true); };
          r.append(b);
        }
        body.append(r);
      });
    } else if (k === "windows") {
      const items = panelData.filter((w) => match(w.title));
      if (!items.length) body.append(el("div", "empty", "No other windows open."));
      items.forEach((w) => body.append(rowEl(glyph(w.title), w.title, "", "", () => api().focus_window(w.id))));
    } else if (k === "gmail") {
      const head = el("div", "setting");
      const b1 = el("button", "mini", "Open Gmail"); b1.onclick = () => api().open_gmail();
      const b2 = el("button", "mini", "Refresh"); b2.onclick = async () => { body.textContent = ""; body.append(el("div", "empty", "Asking JARVIS to check your inbox…")); panelData = await api().gmail(true); renderPanel(); };
      const tx = el("div", "txt", "Unread, read-only"); tx.style.color = "var(--muted)"; tx.style.fontSize = "12px";
      head.append(tx, b2, b1); body.append(head);
      const d = panelData || {};
      if (d.items && d.items.length) {
        d.items.forEach((m) => body.append(rowEl(glyph(m.from), m.subject, m.from + " — " + m.gist, "", null)));
      } else {
        body.append(el("div", "empty", d.summary || "No unread email."));
      }
    } else if (k === "queue") {
      const add = el("label", "field"); add.style.margin = "0 4px 12px";
      const inp = el("input"); inp.placeholder = "Add a job for JARVIS, then Enter";
      inp.onkeydown = async (e) => { if (e.key === "Enter" && inp.value.trim()) { panelData = await api().queue_add(inp.value); inp.value = ""; renderPanel(); } };
      add.append(inp); body.append(add);
      const jobs = (panelData || []).slice().reverse();
      if (!jobs.length) body.append(el("div", "empty", "No jobs. Add several and JARVIS works through them one by one."));
      jobs.forEach((j) => {
        const r = el("div", "row"); r.style.alignItems = "flex-start";
        const tx = el("div", "txt"); tx.append(el("div", "t1", j.text));
        if (j.result) { const t2 = el("div", "t2", j.result); t2.style.whiteSpace = "normal"; tx.append(t2); }
        r.append(tx, el("span", "chip " + j.status, j.status));
        if (j.status === "queued" || j.status === "running") {
          const b = el("button", "mini danger", j.status === "running" ? "Stop" : "Remove");
          b.onclick = async () => { panelData = await api().queue_cancel(j.id); renderPanel(); };
          r.append(b);
        }
        body.append(r);
      });
      if (jobs.some((j) => !["queued", "running"].includes(j.status))) {
        const c = el("button", "mini", "Clear finished"); c.style.margin = "12px 10px";
        c.onclick = async () => { panelData = await api().queue_clear(); renderPanel(); };
        body.append(c);
      }
    } else if (k === "phone") {
      renderPhone(body);
    } else if (k === "setup") {
      renderSetup(body);
    } else if (k === "builds") {
      renderBuilds(body);
    } else if (k === "text") {
      renderText(body);
    } else if (k === "memory") {
      renderMemory(body);
    } else if (k === "safety") {
      renderSafety(body);
    } else if (k === "settings") {
      renderSettings(body);
    } else if (k in FEATURE_PAGES) {
      FEATURE_PAGES[k].render(body, panelData, false);
    }
  }

  // ------------------------------------------------------------------ settings
  // Reusable controls: every one stores through set_pref, which only takes known keys and values.
  const setPref = async (key, value) => {
    const r = await api().set_pref(key, value);
    if (r && r.error) { toast(r.error); delete r.error; }      // e.g. a setting this computer can't use
    prefs = r; return prefs;
  };
  function settingRow(body, label, sub) {
    const r = el("div", "setting"); const tx = el("div", "txt"); tx.append(el("div", "t1", label));
    if (sub) tx.append(el("div", "t2 wrap", sub)); r.append(tx); body.append(r); return r;
  }
  function toggleCtl(body, key, label, sub, after) {
    const r = settingRow(body, label, sub);
    const t = el("button", "toggle" + (prefs[key] ? " on" : ""));
    t.onclick = async () => { await setPref(key, !prefs[key]); t.classList.toggle("on", !!prefs[key]); if (after) after(prefs[key]); };
    r.append(t); return r;
  }
  function sliderCtl(body, key, label, sub, min, max, step, fmt) {
    const r = settingRow(body, label, sub);
    const out = el("span", "range-val", fmt(prefs[key]));
    const inp = el("input", "range"); inp.type = "range"; inp.min = min; inp.max = max; inp.step = step; inp.value = prefs[key];
    inp.oninput = () => { out.textContent = fmt(Number(inp.value)); };
    inp.onchange = () => setPref(key, Number(inp.value));
    r.append(inp, out); return r;
  }
  function choiceCtl(body, key, label, sub, options) {
    const r = settingRow(body, label, sub); const seg = el("div", "seg");
    options.forEach(([value, text]) => {
      const b = el("button", prefs[key] === value ? "on" : "", text);
      b.onclick = async () => { await setPref(key, value); seg.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b)); };
      seg.append(b);
    });
    r.append(seg); return r;
  }
  function textCtl(body, key, label, sub, placeholder) {
    const r = settingRow(body, label, sub); const f = el("label", "field small"); const inp = el("input");
    inp.placeholder = placeholder || ""; inp.value = prefs[key] || ""; inp.maxLength = 80;
    const save = async () => { try { await setPref(key, inp.value); toast("Saved"); } catch (e) { toast("That doesn't look like a place name"); } };
    inp.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); inp.blur(); } };
    inp.onchange = save; f.append(inp); r.append(f); return r;
  }
  function buttonCtl(body, label, sub, text, onclick) {
    const r = settingRow(body, label, sub); const b = el("button", "mini", text); b.onclick = onclick; r.append(b); return r;
  }
  // The phone page, opened from the box under the gauges (jarvis/companion.py): switch it on, mark this network as home, pair a phone.
  function qrSvg(rows) {                      // rows of "0"/"1" from jarvis/qr.py, drawn without any HTML
    const NS = "http://www.w3.org/2000/svg", n = rows.length + 8;
    const s = document.createElementNS(NS, "svg");
    s.setAttribute("viewBox", `0 0 ${n} ${n}`); s.setAttribute("shape-rendering", "crispEdges");
    const bg = document.createElementNS(NS, "rect"); bg.setAttribute("width", n); bg.setAttribute("height", n); bg.setAttribute("fill", "#fff");
    let d = "";
    rows.forEach((r, y) => { for (let x = 0; x < r.length; x++) if (r[x] === "1") d += `M${x + 4},${y + 4}h1v1h-1z`; });
    const p = document.createElementNS(NS, "path"); p.setAttribute("d", d); p.setAttribute("fill", "#000");
    s.append(bg, p);
    return s;
  }
  function renderPhone(body) {
    body.append(el("div", "hint-text", "Your phone gets its own JARVIS page. Ask things like “What's due this week?” or “Summarize my unread email”, "
      + "answer JARVIS's yes/no questions, and watch your builds. It only works on networks you mark as home, or anywhere over Tailscale."));
    const box = el("div", "phone-box"); body.append(box);
    drawPhone(box, panelData && "on" in panelData ? panelData : null);
  }
  async function drawPhone(box, info, qr) {
    info = info || (await api().phone_info()) || {};
    box.textContent = "";
    if (info.error) toast(info.error);
    const on = settingRow(box, "Use JARVIS from your phone", info.on ? (info.running ? "On. Your phone talks to this laptop directly; nothing goes through the internet." : "Couldn't start: " + (info.error || "try again.")) : "Off. Nothing listens for a phone.");
    const t = el("button", "toggle" + (info.on ? " on" : ""));
    t.onclick = async () => drawPhone(box, await api().phone_set(!info.on));
    on.append(t);
    if (!info.on || !info.available) return;
    const net = info.network || {};
    const here = settingRow(box, "This network", net.label ? net.label + (net.home ? " · marked as home" : " · not marked as home") : "JARVIS can't tell which network this is. Tailscale still works.");
    if (net.label && !net.home) {
      if (info.blocked) here.querySelector(".t2").textContent = net.label + " · not marked as home. Your phone just tried to connect here: if this is your home Wi-Fi, mark it as home.";
      const b = el("button", "mini", "Mark as home");
      b.onclick = async () => drawPhone(box, await api().phone_allow_network());
      here.append(b);
    }
    if (info.firewall === "missing" || info.firewall === "update") {
      const fw = info.firewall === "update"
        ? settingRow(box, "Update the firewall rule", "JARVIS's firewall rule still lets in any 100.x address, which some hotel, school and "
          + "hotspot networks use too. This narrows it to phones reaching this laptop's own Tailscale address. Windows asks you first.")
        : settingRow(box, "Phone can't connect?", "Windows' firewall may be blocking it. This adds one rule: phones on your home networks "
          + "and Tailscale may reach JARVIS's phone page, nothing else. Windows asks you first.");
      const b = el("button", "mini", info.firewall === "update" ? "Update" : "Allow");
      b.onclick = async () => {
        const r = await api().phone_firewall();
        if (r && r.error) toast(r.error);
        setTimeout(async () => drawPhone(box, await api().phone_info()), 2500);
      };
      fw.append(b);
    } else if (info.firewall === "ok") settingRow(box, "Firewall", "Phones on your home networks are allowed through.");
    settingRow(box, "Secure address", info.secure
      ? "On, over Tailscale. Phones paired from now on can talk to JARVIS and get notifications."
      : "Off. " + (info.secure_why || "") + " Talking from the phone and notifications need it.");
    toggleCtl(box, "phone_https_only", "Secure address only", (info.secure ? "" : "Waits until the secure address is on. ")
      + "Phones must use the secure address (Tailscale on the phone); plain Wi-Fi links stop working, so nobody else on the Wi-Fi can read the chat or copy a phone's key.");
    toggleCtl(box, "phone_screen", "Let my phone see the screen", "“Show me the screen” on the phone shows a snapshot of this laptop's screen. The laptop notes each time.");
    toggleCtl(box, "phone_remote", "Phone remote", "Play/pause, volume, next and previous slide, and Lock. It can't type, click or unlock.");
    toggleCtl(box, "phone_notifications", "Notifications on my phone", "Reminders, finished builds, JARVIS's questions, and the morning brief, on phones that turned them on (🔔 on the phone). Only that phone can read them.");
    toggleCtl(box, "phone_clipboard", "Share the clipboard with my phone", "Copy text from your phone to this laptop, or from this laptop to your phone when you ask on the phone. The laptop notes each time.");
    (info.networks || []).filter((n) => n.id !== net.id).forEach((n) => {
      const r = settingRow(box, "Home network", n.label);
      const b = el("button", "mini danger", "Forget"); b.onclick = async () => drawPhone(box, await api().phone_forget_network(n.id));
      r.append(b);
    });
    (info.devices || []).forEach((d) => {
      const from = d.ip ? " · from " + d.ip + (d.via === "tailscale" ? " (Tailscale)" : d.via === "lan" ? " (Wi-Fi)" : d.via === "local" ? " (this laptop)" : "") : "";
      const r = settingRow(box, d.name, d.pending ? "Waiting for the phone to scan the code" : "Paired · last used " + (!d.last ? "never" : ago(d.last) === "now" ? "just now" : ago(d.last) + " ago") + from);
      if (from) r.title = "Where this phone last asked from. An address you don't recognise? Remove the phone and pair it again.";
      const b = el("button", "mini danger", d.pending ? "Cancel" : "Remove");
      b.onclick = async () => drawPhone(box, await api().phone_remove(d.id));
      r.append(b);
    });
    const pr = settingRow(box, "Pair a phone", "Shows a code to scan with the phone's camera. It works for 10 minutes. The phone then gets its own new key, and the code stops working.");
    const pb = el("button", "mini", "Pair a phone");
    pb.onclick = async () => {
      const r = await api().phone_pair();
      if (!r || !r.ok) { toast((r && r.error) || "Couldn't make a code."); return; }
      drawPhone(box, await api().phone_info(), r);
    };
    pr.append(pb);
    if (qr && qr.codes) {
      const wrap = el("div", "phone-qr");
      qr.codes.forEach((c) => {
        const card = el("div", "qr-card");
        const pic = el("div", "qr-pic"); pic.append(qrSvg(c.rows));
        card.append(pic, el("div", "t1", c.label), el("div", "t2", "Scan with " + qr.name + "'s camera, open the link, then Add to Home Screen."));
        wrap.append(card);
      });
      box.append(wrap);
    }
  }

  function section(body, title, sub) {
    body.append(el("div", "group-label", title));
    if (sub) { const d = el("div", "t2 wrap section-note", sub); body.append(d); }
  }

  // ------------------------------------------------------------------ feature pages
  // Voice, HUD, presence and gestures each have a page; GROUPS says where each one's tab is.
  const FEATURE_PAGES = {};
  function hero(body, kicker, title, sub, viz) {
    const h = el("div", "hero"); const v = el("div", "hero-viz"); if (viz) viz(v);
    const t = el("div", "hero-txt"); t.append(el("div", "kicker", kicker), el("div", "hero-title", title));
    const subEl = el("div", "hero-sub", sub); t.append(subEl);
    h.append(v, t); body.append(h); return { el: h, title: t.children[1], sub: subEl };
  }
  function panelBox(body, title, note) {
    const p = el("div", "hud-panel"); p.append(el("div", "hud-panel-title", title));
    if (note) p.append(el("div", "section-note", note));
    body.append(p); return p;
  }
  function bars(v, n, cls) {
    for (let i = 0; i < n; i++) { const b = el("i", cls || ""); b.style.setProperty("--i", i); b.style.setProperty("--h", (0.25 + 0.75 * Math.abs(Math.sin(i * 1.7))).toFixed(2)); v.append(b); }
  }

  // --- voice
  let voicePoll = null;
  const ENGINE_TAG = { kokoro: "Kokoro · laptop", piper: "Piper · laptop · fast", edge: "Online · Microsoft" };
  function voiceState(v, current) {
    if (v.downloading) return el("span", "chip running", "Downloading " + Math.round((v.progress || 0) * 100) + "%");
    if (!v.ready) return el("span", "chip", v.error ? "Retry download" : "Download · " + (v.size_mb || "") + " MB");
    return el("span", "chip" + (v.key === current ? " done" : ""), v.key === current ? "Selected" : "Ready");
  }
  function renderVoiceCards(grid, d) {
    grid.textContent = "";
    d.voices.forEach((v) => {
      const c = el("div", "vcard" + (v.key === d.current ? " sel" : "") + (v.ready ? "" : " dim"));
      const play = el("button", "vplay"); play.innerHTML = icon("play"); play.title = "Hear " + v.label;
      play.onclick = (e) => {
        e.stopPropagation();
        if (!v.ready && v.engine !== "edge") { api().voice_download(v.key); toast(v.label + " is downloading first."); refreshVoices(grid); return; }
        api().preview_voice(v.key); c.classList.add("playing"); setTimeout(() => c.classList.remove("playing"), 4000);
      };
      const tx = el("div", "vtxt"); tx.append(el("div", "vname", v.label), el("div", "vnote", v.note));
      const foot = el("div", "vfoot"); foot.append(el("span", "tag", ENGINE_TAG[v.engine] || v.engine), voiceState(v, d.current));
      c.append(play, tx, foot);
      c.onclick = async () => {
        await setPref("voice", v.key);
        if (!v.ready) { api().voice_download(v.key); toast(v.label + " is downloading. Until it's ready, Ryan speaks."); }
        else toast(v.label + " selected.");
        refreshVoices(grid);
      };
      grid.append(c);
    });
  }
  async function refreshVoices(grid) {
    let d; try { d = await api().voice_options(); } catch (e) { return; }
    if (!grid.isConnected) return;
    renderVoiceCards(grid, d);
    const h = grid.closest(".drawer-body") && grid.closest(".drawer-body").querySelector(".hero");
    if (h) { const cur = d.voices.find((v) => v.key === d.current) || {}; h.querySelector(".hero-title").textContent = cur.label || "";
      h.querySelector(".hero-sub").textContent = voiceSub(cur, d); }
    clearTimeout(voicePoll);
    if (d.voices.some((v) => v.downloading)) voicePoll = setTimeout(() => refreshVoices(grid), 1500);
  }
  function voiceSub(cur, d) {
    if (d.fell_back) return "Right now " + d.fell_back + ", so Ryan is speaking.";
    if (cur.engine === "edge") return "Microsoft's online voice · needs the internet";
    return (cur.engine === "piper" ? "Piper" : "Kokoro") + " · runs on this laptop · works offline";
  }
  FEATURE_PAGES.voice = {
    load: () => api().voice_options(),
    render(body, d, compact) {
      d = d || { voices: [] };
      const cur = d.voices.find((v) => v.key === d.current) || {};
      if (!compact) hero(body, "Voice synthesis", cur.label || "JARVIS", voiceSub(cur, d), (v) => bars(v, 28, "wave"));
      const grid = el("div", "vgrid"); body.append(grid); renderVoiceCards(grid, d);
      clearTimeout(voicePoll);
      if (d.voices.some((v) => v.downloading)) voicePoll = setTimeout(() => refreshVoices(grid), 1500);
      const del = panelBox(body, "Delivery");
      buttonCtl(del, "Test voice", "A sentence in the chosen voice, at this speed and volume.", "Test voice", () => api().test_voice());
      sliderCtl(del, "voice_speed", "Speed", "How fast JARVIS talks.", 0.7, 1.4, 0.05, (v) => Number(v).toFixed(2) + "×");
      sliderCtl(del, "voice_volume", "Volume", "JARVIS's voice only; the laptop's volume is separate.", 0.1, 1, 0.05, (v) => Math.round(v * 100) + "%");
      choiceCtl(del, "voice_finish", "Finish", "The polish on the voice. 'As set up' is what voice-match chose; 'Suit' is JARVIS through the suit's speakers.",
        [["auto", "As set up"], ["none", "None"], ["natural", "Natural"], ["crisp", "Crisp"], ["suit", "Suit"]]);
      toggleCtl(del, "voice_fallback", "Ryan as backup", "If you pick a laptop voice and it can't speak (still downloading, or a fault), Ryan fills in instead of going quiet.");
      const cut = panelBox(body, "Cutting in", "Talk over JARVIS (\"no, wait…\") and he stops and listens.");
      const demo = el("div", "cutin-demo");
      const row1 = el("div", "cut-row"); row1.append(el("span", "cut-lbl", "JARVIS")); const w1 = el("div", "cut-wave"); bars(w1, 26, "j"); row1.append(w1);
      const row2 = el("div", "cut-row"); row2.append(el("span", "cut-lbl you", "You")); const w2 = el("div", "cut-wave"); bars(w2, 26, "u"); row2.append(w2);
      demo.append(row1, row2, el("div", "cut-line")); cut.append(demo);
      cut.append(el("div", "section-note", "Headphones: a normal voice is enough. Laptop speakers: JARVIS hears himself too, so he only stops "
        + "when you're clearly louder than his echo (the amber line). Speak up over him or turn him down. \"Hey Jarvis\" and Stop always work."));
      toggleCtl(cut, "barge_in", "Cut in by talking", "Off: only \"Hey Jarvis\" or Stop interrupts him.");
      sliderCtl(cut, "barge_sensitivity", "Sensitivity", "Higher reacts to quieter, shorter speech; lower it if JARVIS stops on his own.", 0, 1, 0.05, (v) => Math.round(v * 100) + "%");
    },
  };

  // --- HUD
  let hudPoll = null;
  const HUD_TILES = [
    { k: "clock", n: "Clock", d: "Time, date and the seconds ring in the middle" },
    { k: "weather", n: "Weather", d: "Open-Meteo, free and no account. Set the city below." },
    { k: "calendar", n: "Today", d: "Your calendar for today, from JARVIS's planner" },
    { k: "battery", n: "Battery", d: "Charge, and whether it's plugged in" },
    { k: "cpu", n: "CPU", d: "How hard the processor is working" },
    { k: "memory", n: "Memory", d: "How much RAM is in use" },
    { k: "music", n: "Now playing", d: IS_MAC ? "What's playing in Music or Spotify" : "Whatever Windows says is playing" },
  ];
  function hudValue(k, d) {
    const on = (d.tiles || []).includes(k);
    if (!on) return "Off";
    const s = d.system || {};
    if (k === "clock") return new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
    if (k === "weather") { const w = d.weather; if (!w) return "…"; return w.ok ? (w.temp + "°" + (d.units || "F") + " · " + (w.text || "")) : (w.why || "No weather"); }
    if (k === "calendar") { const c = d.calendar || []; return c.length ? c.length + (c.length === 1 ? " thing · " : " things · ") + c[0].title : "Nothing today"; }
    if (k === "battery") return s.battery ? s.battery.percent + "%" + (s.battery.plugged ? " · charging" : "") : "No battery";
    if (k === "cpu") return s.cpu == null ? "--" : s.cpu + "%";
    if (k === "memory") return s.memory == null ? "--" : s.memory + "%";
    if (k === "music") { const m = d.music; return m && m.title ? m.title + (m.artist ? " · " + m.artist : "") : "Nothing playing"; }
    return "";
  }
  function hudPreview(box, d) {
    // A small copy of the real HUD: same layout, live values. Click a tile to turn it on or off.
    box.textContent = "";
    const scr = el("div", "hm"); scr.style.setProperty("--a", String(d.anim == null ? 0.7 : d.anim));
    const tile = (k, cls) => {
      const meta = HUD_TILES.find((t) => t.k === k); const t = el("div", "hm-tile " + cls + ((d.tiles || []).includes(k) ? "" : " off"));
      t.dataset.k = k; t.append(el("div", "hm-k", meta.n), el("div", "hm-v", hudValue(k, d))); t.title = "Click to turn " + meta.n + ((d.tiles || []).includes(k) ? " off" : " on");
      t.onclick = () => toggleHudTile(k, box); return t;
    };
    const left = el("div", "hm-col"); left.append(tile("weather", "l"), tile("calendar", "l"));
    const core = el("div", "hm-core" + ((d.tiles || []).includes("clock") ? "" : " off")); core.dataset.k = "clock"; core.onclick = () => toggleHudTile("clock", box);
    "r1 r2 r3".split(" ").forEach((r) => core.append(el("i", "hm-ring " + r)));
    const now = new Date();
    core.append(el("div", "hm-time", now.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })),
      el("div", "hm-date", now.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" }).toUpperCase()));
    const right = el("div", "hm-col"); right.append(tile("battery", "r"), tile("cpu", "r"), tile("memory", "r"), tile("music", "r"));
    scr.append(el("div", "hm-grid"), el("div", "hm-bar", "J.A.R.V.I.S. // HEADS-UP DISPLAY"), left, core, right);
    box.append(scr);
  }
  async function refreshHud(box, cards) {
    let d; try { d = await api().hud_data(); } catch (e) { return; }
    if (!box.isConnected) { clearInterval(box._timer); return; }
    hudPreview(box, d); if (cards) hudCards(cards, d, box);
  }
  async function toggleHudTile(k, box) {
    const cur = new Set(prefs.hud_tiles || []);
    if (cur.has(k)) cur.delete(k); else cur.add(k);
    await setPref("hud_tiles", HUD_TILES.map((t) => t.k).filter((x) => cur.has(x)));
    const cards = box.parentElement && box.parentElement.querySelector(".tgrid");
    refreshHud(box, cards);
  }
  function hudCards(grid, d, box) {
    grid.textContent = "";
    HUD_TILES.forEach(({ k, n: name, d: note }) => {
      const on = (prefs.hud_tiles || []).includes(k);
      const c = el("div", "tcard" + (on ? " sel" : ""));
      const tx = el("div", "vtxt"); tx.append(el("div", "vname", name), el("div", "vnote", note));
      const t = el("span", "toggle" + (on ? " on" : ""));
      c.append(tx, t); c.onclick = () => toggleHudTile(k, box);
      grid.append(c);
    });
  }
  FEATURE_PAGES.hud = {
    load: () => api().hud_data(),
    render(body, d, compact) {
      d = d || { tiles: prefs.hud_tiles || [] };
      if (!compact) {
        const h = hero(body, "Heads-up display", "HUD", "Say “Jarvis, HUD”, or press the target on the orb.", (v) => {
          v.classList.add("hud-rings"); "a b c".split(" ").forEach((r) => v.append(el("i", "hr " + r)));
        });
        const go = el("button", "mini", "Open HUD now"); go.onclick = () => api().hud_open(); h.el.querySelector(".hero-txt").append(go);
      }
      const box = el("div", "hm-wrap"); body.append(box); hudPreview(box, d);
      const tp = panelBox(body, "Tiles", "Click a tile above or a card here to show or hide it.");
      const grid = el("div", "tgrid"); tp.append(grid); hudCards(grid, d, box);
      clearInterval(hudPoll); hudPoll = box._timer = setInterval(() => refreshHud(box, null), 5000);
      const wx = panelBox(body, "Weather");
      textCtl(wx, "hud_city", "City", "Only sent to Open-Meteo to find the forecast; never written to JARVIS's logs.", "e.g. Austin, TX");
      choiceCtl(wx, "hud_units", "Units", "", [["F", "°F"], ["C", "°C"]]);
      const beh = panelBox(body, "Behaviour", "Closes on Esc, a click, “close HUD”, the timer, and (with the camera on) when you look away.");
      sliderCtl(beh, "hud_timeout", "Close after", "How long the HUD stays up on its own.", 0, 300, 5, (v) => Number(v) ? v + " s" : "Never");
      sliderCtl(beh, "hud_animation", "Animation", "How far the tiles slide and how much the rings move. 0 is still.", 0, 1, 0.05, (v) => Math.round(v * 100) + "%");
      if (compact) buttonCtl(beh, "Try it", "Opens the HUD on the screen your mouse is on.", "Open HUD", () => api().hud_open());
    },
  };

  // --- presence (Stage 3)
  let presPoll = null;
  const secs = (v) => { v = Math.round(Number(v)); return v >= 60 ? Math.floor(v / 60) + " min" + (v % 60 ? " " + (v % 60) + " s" : "") : v + " s"; };
  function presWords(d) {
    const cam = d.camera || {}, p = d.presence || {};
    if (!cam.on) return { title: "Camera off", sub: cam.error || "Nothing here is on until you switch it on below.", cam: "Off", you: "—", youCls: "" };
    if (p.error) return { title: "Getting ready", sub: p.error, cam: "On", you: "…", youCls: "" };
    if (p.present === null || p.present === undefined) return { title: "Camera starting", sub: "The light is on; the first pictures are on their way.", cam: "On", you: "…", youCls: "" };
    return p.present
      ? { title: "You're here", sub: "Face check on this laptop · nothing saved", cam: "On", you: "Here", youCls: "green" }
      : { title: "Nobody in view", sub: "Away " + secs(p.away_s) + (d.lock_in != null ? " · locks in " + secs(d.lock_in) : ""), cam: "On", you: "Away " + secs(p.away_s), youCls: "" };
  }
  function lockWords(d) {
    if (!prefs.auto_lock) return "Off";
    if (!(d.camera || {}).on) return "Needs camera";
    return d.lock_in != null ? "In " + secs(d.lock_in) : "Armed · " + secs(prefs.lock_delay);
  }
  function presPaint(root, d) {
    const w = presWords(d);
    const eye = root.querySelector(".eye"); if (eye) { eye.classList.toggle("on", !!(d.camera || {}).on); eye.classList.toggle("here", w.you === "Here"); }
    const h = root.querySelector(".hero"); if (h) { h.querySelector(".hero-title").textContent = w.title; h.querySelector(".hero-sub").textContent = w.sub; }
    const set = (k, v, cls) => { const e = root.querySelector('[data-p="' + k + '"]'); if (e) { e.textContent = v; e.className = "v " + (cls || ""); } };
    set("cam", w.cam, w.cam === "On" ? "red" : ""); set("you", w.you, w.youCls); set("lock", lockWords(d), d.lock_in != null ? "red" : "");
  }
  async function presRefresh(root) {
    let d; try { d = await api().presence_status(); } catch (e) { return; }
    if (!root.isConnected) { clearInterval(root._timer); return; }
    presPaint(root, d);
  }
  FEATURE_PAGES.presence = {
    load: () => api().presence_status(),
    render(body, d, compact) {
      d = d || {};
      const root = el("div", "pres"); body.append(root);
      if (!compact) hero(root, "Presence", "", "", (v) => { v.classList.add("presence-viz"); const e = el("div", "eye"); e.append(el("div", "lens")); v.append(e); });
      const st = el("div", "pstat");
      [["cam", "CAMERA"], ["you", "YOU"], ["lock", "AUTO-LOCK"]].forEach(([k, label]) => {
        const c = el("div"); c.append(el("div", "k", label)); const v = el("div", "v", "—"); v.dataset.p = k; c.append(v); st.append(c);
      });
      root.append(st); presPaint(root, d);
      clearInterval(presPoll); presPoll = root._timer = setInterval(() => presRefresh(root), 1500);
      const again = () => setTimeout(() => presRefresh(root), 600);

      const cam = panelBox(root, "Camera", "The webcam watches for a face so JARVIS knows if you're at the laptop. Gestures use the same camera.");
      toggleCtl(cam, "camera", "Camera", "Off by default. While it's on, a red CAM light shows on the orb and in the title bar; click it to turn the camera off.", again);
      choiceCtl(cam, "camera_index", "Which camera", "0 is the laptop's own webcam.", [[0, "0"], [1, "1"], [2, "2"], [3, "3"]]);
      const pv = el("div", "privacy");
      [["Sees", "only whether a face is in view, never who it is. No face ID, no unlocking."],
       ["Keeps", "nothing. No picture is saved, logged or sent anywhere; it all stays in memory on this laptop."],
       ["Never", "approves anything: yes to a safety question is still your voice or a click."]].forEach(([b, t]) => {
        const r = el("div"); r.append(el("b", "", b), el("span", "", t)); pv.append(r);
      });
      cam.append(pv);
      const gr = panelBox(root, "Welcome back", "“Welcome back, sir. You have 2 things today.” When you come back after a minute or more away.");
      toggleCtl(gr, "presence_greet", "Greet me", `Not while ${IS_MAC ? "the Mac" : "Windows"} is locked, not in quiet hours, and not while JARVIS is busy.`);
      sliderCtl(gr, "greet_cooldown", "At most every", "So he doesn't greet you every time you get a drink.", 1, 240, 1, (v) => v + " min");
      const lk = panelBox(root, "Auto-lock", IS_MAC
        ? "Locks the Mac when you've walked away, by turning the display off. Set System Settings › Lock Screen › Require password to Immediately, or the screen only goes dark."
        : "Locks Windows (like Win+L) when you've walked away.");
      toggleCtl(lk, "auto_lock", "Lock when I leave", "It only ever locks. It never unlocks, signs in or touches a password. If the camera stops, it doesn't lock.", again);
      sliderCtl(lk, "lock_delay", "After", "How long nobody's in view before it locks.", 10, 900, 10, secs);
      const hd = panelBox(root, "HUD");
      toggleCtl(hd, "hud_look_away", "Close the HUD when I look away", "With the camera on, the HUD closes a few seconds after your face leaves the screen.");
    },
  };

  // --- gestures (Stage 4)
  let gestPoll = null;
  const GESTURE_CARDS = [
    { k: "point", icon: "g_point", n: "Point", how: "Index finger up, the others curled. Move your hand.", does: "Moves the pointer. Ask “what's this?” and JARVIS looks where you point." },
    { k: "click", icon: "g_fist", n: "Click", how: "While pointing, close your hand into a fist, then open it again. To drag, close it, move, then open it.", does: "Clicks where you were pointing. Closed and moved, it highlights and drags; opening drops. Lowering a closed hand, or holding a fist still for over a second, does nothing." },
    { k: "scroll", icon: "g_two", n: "Two fingers", how: "Point at what to scroll, then raise your middle finger too and move your hand up or down. To keep going, hold your hand still well above or below where you started; bring it back to stop.", does: "Scrolls what you were pointing at, and only that window: a quicker move goes farther, a slow one is precise. Dropping your hand doesn't scroll." },
    { k: "palm", icon: "g_palm", n: "Open palm", how: "Hold an open hand still for a moment.", does: "Stops JARVIS talking and pauses music." },
    { k: "wave", icon: "g_palm", n: "Wave", how: "Wave an open hand side to side.", does: "Wakes JARVIS, like “Hey Jarvis”." },
  ];
  const POSE_WORDS = { none: "No hand", point: "Pointing", fist: "Fist", palm: "Open palm", scroll: "Two fingers" };
  const GESTURE_NAMES = { drag: "Drag" };
  // Where the hand sits: half out of view or too close, the camera guesses the joints it can't see
  // (a folding finger most of all), so clicks get missed.
  const FIT_WORDS = {
    close: "Your hand is very close to the camera. Move it back a little so all of it is in view.",
    low: "Your hand is cut off at the bottom of the picture. Raise it a little.",
    high: "Your hand is cut off at the top of the picture. Lower it a little.",
    side: "Your hand is cut off at the side of the picture. Move it toward the middle.",
    far: "Your hand is far from the camera. Bring it a little closer.",
  };
  function gestSub(d) {
    if (!d.on) return "Off. Turn it on below, or with the hand button on the orb.";
    const m = d.model || {};
    if (m.downloading) return "Getting the hand model (" + Math.round((m.progress || 0) * 100) + "%)…";
    if (!m.ready) return m.error ? "The hand model didn't download: " + m.error : "Getting the hand model ready…";
    if (!(d.camera || {}).on) return (d.camera || {}).error || "Waiting for the camera…";
    if (FIT_WORDS[d.fit]) return FIT_WORDS[d.fit];
    return "Watching for your hand · nothing saved";
  }
  function gestPaint(root, d) {
    const h = root.querySelector(".hero");
    if (h) { h.querySelector(".hero-title").textContent = d.on ? (POSE_WORDS[d.pose] || "On") : "Gestures off"; h.querySelector(".hero-sub").textContent = gestSub(d); }
    const live = root.querySelector("[data-g=live]");
    if (live) live.textContent = d.last && d.last.gesture ? (GESTURE_CARDS.find((c) => c.k === d.last.gesture) || { n: GESTURE_NAMES[d.last.gesture] || d.last.gesture }).n + " · " + d.last.ago + " s ago" : "Nothing yet";
    const viz = root.querySelector(".gviz"); if (viz) viz.classList.toggle("on", !!d.on);
    const fired = d.last && d.last.ago != null && d.last.ago < 1.5 ? d.last.gesture : "";
    root.querySelectorAll(".gcard").forEach((c) => c.classList.toggle("fired", c.dataset.k === (fired === "drag" ? "click" : fired) || (d.pose === "point" && c.dataset.k === "point")));
  }
  async function gestRefresh(root) {
    let d; try { d = await api().gesture_status(); } catch (e) { return; }
    if (!root.isConnected) { clearInterval(root._timer); return; }
    gestPaint(root, d);
  }
  FEATURE_PAGES.gestures = {
    load: () => api().gesture_status(),
    render(body, d, compact) {
      d = d || {};
      const root = el("div", "gest"); body.append(root);
      if (!compact) hero(root, "Hand gestures", "", "", (v) => { v.classList.add("gviz"); const i = el("div", "ghand"); i.innerHTML = icon("g_palm"); v.append(i); });
      const top = panelBox(root, "Gestures", "Uses the same camera as Presence. The red CAM light shows whenever it's on.");
      toggleCtl(top, "gestures", "Hand gestures", "Off by default. The hand button on the orb flips this too.", () => setTimeout(() => gestRefresh(root), 400));
      toggleCtl(top, "hand_outline", "Show hand outline", "A faint outline of your hand where the pointer is, so you can see what JARVIS sees.");
      const lr = settingRow(top, "Last gesture", "Try one with gestures on: it lights up its card below.");
      lr.append(el("span", "chip", "Nothing yet")); lr.lastChild.dataset.g = "live";
      const grid = el("div", "ggrid"); root.append(grid);
      GESTURE_CARDS.forEach((g) => {
        const on = (prefs.gesture_on || []).includes(g.k);
        const c = el("div", "gcard g-" + g.k + (on ? "" : " off")); c.dataset.k = g.k;
        const art = el("div", "gart"); art.innerHTML = icon(g.icon);
        if (g.k === "click") art.append(el("span", "gsel"));
        const tx = el("div", "vtxt"); tx.append(el("div", "vname", g.n), el("div", "vnote", g.how), el("div", "gdoes", g.does));
        const t = el("span", "toggle" + (on ? " on" : ""));
        c.append(art, tx, t);
        c.onclick = async () => {
          const cur = new Set(prefs.gesture_on || []); if (cur.has(g.k)) cur.delete(g.k); else cur.add(g.k);
          await setPref("gesture_on", GESTURE_CARDS.map((x) => x.k).filter((x) => cur.has(x)));
          const now = (prefs.gesture_on || []).includes(g.k); c.classList.toggle("off", !now); t.classList.toggle("on", now);
        };
        grid.append(c);
      });
      const tune = panelBox(root, "Tuning");
      tune.append(el("div", "section-note", "Saves battery: with no hand in view the camera only looks about 5 times a second, and speeds up when your hand appears."));
      sliderCtl(tune, "gesture_sensitivity", "Sensitivity", "Higher reacts to smaller movements; lower it if gestures fire by accident.", 0, 1, 0.05, (v) => Math.round(v * 100) + "%");
      sliderCtl(tune, "cursor_smoothing", "Pointer smoothing", "More is steadier but a little slower to follow.", 0, 1, 0.05, (v) => Math.round(v * 100) + "%");
      sliderCtl(tune, "cursor_speed", "Pointer speed", "Higher covers the screen with a smaller hand movement.", 0.5, 2.5, 0.1, (v) => Number(v).toFixed(1) + "×");
      choiceCtl(tune, "gesture_hand", "Which hand", "", [["either", "Either"], ["right", "Right"], ["left", "Left"]]);
      const safe = panelBox(root, "Safety");
      safe.append(el("div", "section-note", "A gesture never says yes. When JARVIS asks permission, answer with your voice or a click: "
        + "gestures can only move the pointer then. They never click JARVIS's own windows, and nothing is saved: "
        + "the camera picture is checked for your hand's position and thrown away."));
      gestPaint(root, d);
      clearInterval(gestPoll); gestPoll = root._timer = setInterval(() => gestRefresh(root), 600);
    },
  };

  function renderSettings(body) {
    const s = panelData || {};
    section(body, "App");
    toggleCtl(body, "music", "Launch music", "The hard-rock intro every time JARVIS starts.");
    toggleCtl(body, "follow", "Orb follows you", "The small orb jumps to whichever screen your mouse is on.");
    toggleCtl(body, "update_check", "Check for updates", "Once a day JARVIS asks GitHub whether a new version is out, and tells you. Nothing about you is sent, and nothing installs without your yes.");
    const upd = settingRow(body, "Version", "JARVIS");
    const updBtn = el("button", "mini", "Check now"); updBtn.onclick = checkUpdateNow;
    upd.append(updBtn);
    const steps = settingRow(body, "Setup steps", "Sign in to Claude, pick a voice, test the microphone, pair your phone, and connect your calendar and email. Any step can be skipped.");
    const stepsBtn = el("button", "mini", "Open"); stepsBtn.onclick = () => openPanel("setup");
    steps.append(stepsBtn);
    const chk = settingRow(body, "Check yourself", "JARVIS checks the microphone, speakers, brain, phone link and calendar, and says how to fix any problem. It only looks: nothing is changed. You can also say “Jarvis, check yourself”.");
    const chkBtn = el("button", "mini", "Check");
    const chkOut = el("div", "check-out");
    chkBtn.onclick = () => runSelfCheck(chkOut, chkBtn);
    chk.append(chkBtn); body.append(chkOut);
    const rep = settingRow(body, "Report a problem", "Puts together what's needed to fix it, with private details hidden. You see it all first, and you submit it on GitHub yourself.");
    const repBtn = el("button", "mini", "Report"); repBtn.onclick = reportProblem;
    rep.append(repBtn);
    api().update_info().then((i) => { const t = upd.querySelector(".t2"); if (t && i) t.textContent = "JARVIS " + i.current; }).catch(() => {});

    section(body, "School", "Schoology, Canvas or Google Classroom: homework from any of them shows in your morning brief, on the School card and on your phone.");
    const schoolBox = el("div", "school-box"); body.append(schoolBox); drawSchool(schoolBox);

    section(body, "Nudges", "JARVIS speaks up once when something needs you. Each nudge has Done, Snooze and Not this kind.");
    toggleCtl(body, "nudge_late", "Late work", "Work that just went past its due time and isn't marked done.");
    toggleCtl(body, "nudge_tonight", "Due tonight", "After school, what's still due tonight.");
    toggleCtl(body, "nudge_new_work", "New work posted", "A new assignment or event on your school calendar.");
    toggleCtl(body, "nudge_grade", "Grades posted", "A new grade. Needs the Schoology API keys.");
    toggleCtl(body, "nudge_announcement", "Announcements", "A new course announcement. Needs the Schoology API keys or a Canvas token.");
    const recap = toggleCtl(body, "evening_recap", "Evening recap", "What got done today, what's due tomorrow, and one idea for tonight.");
    const sel = el("select", "recap-time");
    [17, 18, 19, 20, 21, 22].flatMap((h) => [h + ":00", h + ":30"]).forEach((t) => {     // brief.RECAP_TIMES
      const [h, m] = t.split(":").map(Number);
      sel.append(new Option(((h + 11) % 12 + 1) + ":" + String(m).padStart(2, "0") + " PM", t));
    });
    sel.value = prefs.evening_recap_time; sel.onchange = () => setPref("evening_recap_time", sel.value);
    recap.insertBefore(sel, recap.lastChild);

    section(body, "Launch song");
    (s.songs || []).forEach((song) => {
      const r = el("div", "row" + (song.on ? " sel" : ""));
      const play = el("button", "mini"); play.innerHTML = icon("play"); play.title = "Play it";
      play.onclick = (e) => { e.stopPropagation(); api().preview_song(song.key); };
      const tx = el("div", "txt"); tx.append(el("div", "t1", song.title), el("div", "t2", song.desc));
      const mark = el("span", "chip" + (song.on ? " done" : ""), song.on ? "Selected" : "Use");
      r.append(play, tx, mark);
      r.onclick = async () => { await setPref("song", song.key); openPanel("settings", true); toast(song.title + " will play at launch"); };
      body.append(r);
    });
    section(body, "About");
    const info = (k1, v) => { const r = el("div", "setting"); const tx = el("div", "txt"); tx.append(el("div", "t2", k1), el("div", "t1", v)); r.append(tx); body.append(r); };
    info("Wake", s.wake || "");
    info("Quiet hours", s.quiet_now ? "On now (school hours or night)" : "Off right now");
    const mac = s.os === "Mac";
    info(mac ? "Starts at login" : "Starts with Windows", s.starts_with_windows ? "Yes" : "No");
    info("Keys", mac ? "Cmd+Option+J talk · Cmd+K command bar · Esc stop · / type" : "Ctrl+K command bar · Ctrl+Alt+J talk · Esc stop · / type");
  }


  // ------------------------------------------------------------------ texting
  const textDraft = { to: "", msg: "" };
  function renderText(body) {
    const d = panelData || { contacts: [] };
    const contacts = d.contacts || [];
    const onMac = d.app === "Messages";
    const help = el("div", "t2", (onMac ? "Texts go through the Messages app on this Mac. "
      : "Texts go from your phone through Phone Link. ") + "Pick a contact or type a number; "
      + "you'll see exactly who and what before anything is sent.");
    help.style.cssText = "padding:0 6px 12px;white-space:normal;color:var(--muted);font-size:12px";
    body.append(help);

    // To
    body.append(el("div", "group-label", "To"));
    const toWrap = el("label", "field"); toWrap.style.margin = "0 4px";
    const to = el("input"); to.placeholder = contacts.length ? "Name or phone number" : "Phone number (or a saved name)";
    to.value = textDraft.to; toWrap.append(to); body.append(toWrap);
    const sug = el("div"); sug.style.margin = "4px 0 0"; body.append(sug);
    const showSug = () => {
      sug.textContent = "";
      const q = to.value.trim().toLowerCase();
      if (!q || /^[+\d(]/.test(q)) return;
      contacts.filter((c) => c.name.toLowerCase().split(/\s+/).some((w) => w.startsWith(q)) || c.name.toLowerCase().startsWith(q))
        .slice(0, 5).forEach((c) => {
          const r = rowEl(glyph(c.name), c.name, "Mobile ending " + c.ending, "", () => { to.value = c.name; textDraft.to = c.name; sug.textContent = ""; msg.focus(); });
          sug.append(r);
        });
      if (!sug.children.length) {
        const r = el("div", "t2", `“${to.value.trim()}” isn't in your contacts yet. Type their number, or save them below.`);
        r.style.cssText = "padding:6px 10px;white-space:normal;color:var(--amber);font-size:12px";
        sug.append(r);
      }
    };
    to.oninput = () => { textDraft.to = to.value; showSug(); };

    // Message
    body.append(el("div", "group-label", "Message"));
    const msg = el("textarea", "msgbox"); msg.placeholder = "What should it say?"; msg.value = textDraft.msg; msg.maxLength = 1000;
    const count = el("div", "meta", ""); count.style.cssText = "text-align:right;padding:4px 8px 0";
    const upd = () => { textDraft.msg = msg.value; count.textContent = msg.value.length ? `${msg.value.length} / 1000` : ""; };
    msg.oninput = upd; upd();
    body.append(msg, count);
    const err = el("div", "t2"); err.style.cssText = "padding:6px 8px;white-space:normal;color:var(--amber);font-size:12px;min-height:8px";
    const go = el("button", "btn primary-btn", "Review and send");
    go.onclick = async () => {
      err.textContent = ""; go.disabled = true; go.textContent = onMac ? "Checking…" : "Opening Phone Link…";
      let r;
      try { r = await api().text_prepare(to.value, msg.value); } catch (e) { r = { ok: false, error: "Something went wrong. Try again." }; }
      go.disabled = false; go.textContent = "Review and send";
      if (!r.ok) {
        err.textContent = r.error;
        if (r.unknown) { addName.value = to.value.trim(); addNum.focus(); }
        return;
      }
      const yes = await confirmBox("Send this text?", `To: ${r.label}\n\n“${r.message}”`, "Send");
      const done = await api().text_confirm(r.token, yes);
      if (done.ok && done.sent) { toast(done.summary); textDraft.to = textDraft.msg = ""; to.value = msg.value = ""; upd(); }
      else if (done.ok) toast(done.summary);
      else err.textContent = done.error;
    };
    const row = el("div"); row.style.cssText = "display:flex;justify-content:flex-end;padding:4px 4px 0"; row.append(go);
    body.append(err, row);

    // Contacts
    const head = el("div", "group-label", `Contacts · ${contacts.length}`); head.style.marginTop = "22px"; body.append(head);
    const addBox = el("div"); addBox.style.cssText = "display:flex;gap:6px;margin:0 4px 8px";
    const addName = el("input", "slim"); addName.placeholder = "Name";
    const addNum = el("input", "slim"); addNum.placeholder = "Mobile number";
    const addBtn = el("button", "mini", "Save");
    addBtn.onclick = async () => {
      const r = await api().text_add_contact(addName.value, addNum.value);
      if (!r.ok) { toast(r.error); return; }
      toast(`Saved ${r.name}. You can now text them by name, by voice too.`);
      panelData = await api().text_contacts(); renderPanel();
    };
    addBox.append(addName, addNum, addBtn); body.append(addBox);
    const impRow = el("div"); impRow.style.cssText = "display:flex;gap:6px;flex-wrap:wrap;margin:0 4px 10px";
    const doImport = async (replace) => {
      if (replace && contacts.length && !(await confirmBox("Replace all contacts?",
        `Your ${contacts.length} saved contacts will be swapped for the ones in the file you pick. A backup of the old list is kept on the laptop.`, "Pick a file"))) return;
      const r = await api().text_import(replace);
      if (r && r.ok) { toast(replace ? `Replaced: ${r.count} contacts.` : `Added ${r.count} new contacts.`); panelData = await api().text_contacts(); renderPanel(); }
      else if (r && r.error) toast(r.error);
    };
    const impAdd = el("button", "mini", "Import .vcf: add to my contacts"); impAdd.onclick = () => doImport(false);
    const impRep = el("button", "mini danger", "Import .vcf: replace all"); impRep.onclick = () => doImport(true);
    impRow.append(impAdd, impRep);
    if (onMac) {
      const impMac = el("button", "mini", "Import from Contacts");
      impMac.onclick = async () => {
        if (!(await confirmBox("Import from Contacts?", "JARVIS copies the names and phone numbers of the people in "
          + "your Contacts app into its own contacts on this Mac (nothing else). macOS may ask first.", "Import"))) return;
        const r = await api().text_import_mac(false);
        if (r && r.ok) { toast(`Added ${r.count} new contacts.`); panelData = await api().text_contacts(); renderPanel(); }
        else if (r && r.error) toast(r.error);
      };
      impRow.prepend(impMac);
    }
    body.append(impRow);
    if (!contacts.length) {
      const how = el("div", "t2", onMac
        ? "No contacts in JARVIS yet. Press Import from Contacts to bring in the people from this Mac's Contacts app, "
          + "or save people above."
        : "No contacts on this laptop yet. Phone Link keeps your phone's contacts locked, so "
        + "JARVIS can't read them. Save people above, or export your contacts as a .vcf file "
        + "(iPhone: iCloud.com › Contacts › Export vCard; Android: Contacts › Settings › Export) and import it.");
      how.style.cssText = "padding:4px 8px;white-space:normal;color:var(--faint);font-size:12px";
      body.append(how);
    }
    const cf = el("label", "field"); cf.style.margin = "0 4px 6px";
    const cfi = el("input"); cfi.placeholder = "Find a contact"; cf.append(cfi);
    if (contacts.length > 8) body.append(cf);
    const list = el("div"); body.append(list);
    const drawContacts = () => {
      list.textContent = "";
      const q = cfi.value.trim().toLowerCase();
      contacts.filter((c) => !q || c.name.toLowerCase().includes(q)).slice(0, 400).forEach((c) => {
        const r = rowEl(glyph(c.name), c.name, "Mobile ending " + c.ending, "", () => { textDraft.to = c.name; renderPanel(); });
        const ed = el("button", "mini act", "Edit");
        ed.onclick = (e) => { e.stopPropagation(); editRow(r, c); };
        const rm = el("button", "mini danger act", "Remove");
        rm.onclick = async (e) => {
          e.stopPropagation();
          if (!(await confirmBox(`Remove ${c.name}?`, "They'll be taken off JARVIS's contacts on this laptop (not off your phone).", "Remove"))) return;
          const res = await api().text_remove_contact(c.name);
          if (!res.ok) { toast(res.error); return; }
          toast(`Removed ${c.name}`); panelData = await api().text_contacts(); renderPanel();
        };
        r.append(ed, rm);
        list.append(r);
      });
    };
    const editRow = (r, c) => {
      const f = el("div"); f.style.cssText = "display:flex;gap:6px;padding:6px 4px 10px";
      const n = el("input", "slim"); n.value = c.name;
      const num = el("input", "slim"); num.placeholder = `New number (now …${c.ending})`;
      const ok = el("button", "mini", "Save"), no = el("button", "mini", "Cancel");
      ok.onclick = async () => {
        const res = await api().text_edit_contact(c.name, n.value, num.value);
        if (!res.ok) { toast(res.error); return; }
        toast(`Saved ${res.name}`); panelData = await api().text_contacts(); renderPanel();
      };
      no.onclick = () => f.remove();
      f.append(n, num, ok, no);
      r.after(f); n.focus();
    };
    cfi.oninput = drawContacts;
    drawContacts();
    if (textDraft.to) showSug(); else to.focus();
  }

  // ------------------------------------------------------------------ the command bar
  const COMMANDS = [
    { name: "Ask JARVIS", sub: "Send what you typed", run: (q) => q && api().submit(q), needs: true },
    { name: "Add to task queue", sub: "Do it after the current job", run: async (q) => { if (q) { await api().queue_add(q); toast("Added to the queue"); } }, needs: true },
    { name: "Text someone", sub: "You see exactly what's sent first.", run: () => openPanel("text"), prefix: "text" },
    { name: "Think hard about…", sub: "The strongest model and more thinking, for one hard question", prefix: "think",
      run: (q) => { $("askIn").value = /^think hard/i.test(q || "") ? q : "Think hard: "; $("askIn").focus(); } },
    { name: "Build something…", sub: "A website, app or game, built in your JARVIS Projects folder", prefix: "build",
      run: () => openPanel("builds") },
    { name: "Show me how…", sub: "JARVIS guides you step by step on your screen; you do the clicking", prefix: "show me",
      run: (q) => showMeHow(SHOW_ME.test(q || "") ? q : "") },
    { name: "What's due this week?", run: () => api().submit("What's due this week?") },
    { name: "What's on my screen?", run: () => api().submit("What's on my screen?") },
    { name: "Summarize my unread email", run: () => openPanel("gmail") },
    { name: "Talk", sub: "Same as “Hey Jarvis”", run: () => api().listen() },
    { name: "Stop", sub: "Stop what JARVIS is doing", run: () => api().stop() },
    { name: "Shrink to the orb", run: () => api().shrink() },
    { name: "Lock the laptop", run: () => askLock() },
    { name: "Settings", run: () => openPanel("settings") },
    { name: "Shut down JARVIS…", run: () => askShutdown() },
  ];
  async function openPalette(prefill = "") {
    $("palette").classList.add("open");
    $("palIn").value = prefill;
    $("palIn").focus();
    renderPal();
    try {
      const a = api();
      [pal.apps, pal.files, pal.windows] = await Promise.all([a.apps(), a.files(), a.windows()]);
    } catch (e) { /* lists stay empty */ }
    renderPal();
  }
  function closePalette() { $("palette").classList.remove("open"); }
  function score(name, q) {
    const n = name.toLowerCase();
    if (!q) return 1;
    if (n.startsWith(q)) return 3;
    if (n.split(/[\s._-]+/).some((w) => w.startsWith(q))) return 2;
    return n.includes(q) ? 1 : 0;
  }
  function renderPal() {
    const raw = $("palIn").value.trim(), q = raw.toLowerCase();
    const list = $("palList"); list.textContent = "";
    const items = [];
    COMMANDS.forEach((c) => {
      const s = c.needs ? (raw ? 2.5 : 0) : c.prefix && q.startsWith(c.prefix) ? 4 : score(c.name, q);
      if (s) items.push({ group: "JARVIS", g: "J", name: c.needs && raw ? `${c.name}: “${raw}”` : c.name, sub: c.sub || "", s, run: () => c.run(raw) });
    });
    pal.apps.forEach((a) => { const s = score(a.name, q); if (s && q) items.push({ group: "Apps", g: glyph(a.name), name: a.name, sub: a.group, s, run: () => api().launch_app(a.id) }); });
    pal.files.forEach((f) => { const s = score(f.name, q); if (s && q) items.push({ group: "Files", g: (f.name.split(".").pop() || "").slice(0, 3).toUpperCase(), name: f.name, sub: ago(f.when) + " ago", s, run: () => api().open_file(f.id) }); });
    pal.windows.forEach((w) => { const s = score(w.title, q); if (s && q) items.push({ group: "Windows", g: glyph(w.title), name: w.title, sub: "Switch to it", s, run: () => api().focus_window(w.id) }); });
    const order = { JARVIS: 0, Apps: 1, Windows: 2, Files: 3 };
    items.sort((a, b) => order[a.group] - order[b.group] || b.s - a.s);
    const shown = [], per = {};
    for (const it of items) { per[it.group] = (per[it.group] || 0) + 1; if (per[it.group] <= (q ? 6 : 12)) shown.push(it); }
    pal.items = shown; pal.sel = Math.min(pal.sel, Math.max(0, shown.length - 1));
    let last = null;
    shown.forEach((it, i) => {
      if (it.group !== last) { list.append(el("div", "group-label", it.group)); last = it.group; }
      const r = rowEl(it.g, it.name, it.sub, "", () => { closePalette(); it.run(); });
      if (i === pal.sel) r.classList.add("sel");
      r.onmouseenter = () => { pal.sel = i; list.querySelectorAll(".row").forEach((x, j) => x.classList.toggle("sel", j === i)); };
      list.append(r);
    });
    if (!shown.length) list.append(el("div", "empty", "Nothing found. Press Enter to ask JARVIS."));
  }
  $("palIn").addEventListener("input", () => { pal.sel = 0; renderPal(); });
  $("palIn").addEventListener("keydown", async (e) => {
    const raw = $("palIn").value.trim();
    if (e.key === "ArrowDown") { pal.sel = Math.min(pal.items.length - 1, pal.sel + 1); renderPal(); e.preventDefault(); }
    else if (e.key === "ArrowUp") { pal.sel = Math.max(0, pal.sel - 1); renderPal(); e.preventDefault(); }
    else if (e.key === "Enter") { const it = pal.items[pal.sel]; closePalette(); if (it) it.run(); else if (raw) api().submit(raw); }
    else if (e.key === "Tab" && raw) { e.preventDefault(); closePalette(); await api().queue_add(raw); toast("Added to the queue"); }
    else if (e.key === "Escape") closePalette();
  });
  $("palette").addEventListener("mousedown", (e) => { if (e.target.id === "palette") closePalette(); });

  // ------------------------------------------------------------------ actions
  async function askShutdown() {
    if (await confirmBox("Shut down JARVIS?", "It won't listen or remind you until you start it again with Start JARVIS.", "Shut down")) api().shutdown();
  }
  async function askLock() {
    if (await confirmBox("Lock the laptop?", "You'll need your PIN or password to get back in.", "Lock")) api().lock();
  }
  function wire() {
    $("ask").addEventListener("submit", (e) => {
      e.preventDefault();
      if (state !== "idle" && state !== "offline" && !$("askIn").value.trim()) { api().stop(); return; }
      const v = $("askIn").value.trim();
      if (!v && !attached.length) return;
      const picked = mentionPicks.filter((m) => v.toLowerCase().includes("@" + m.name.toLowerCase()));
      if (!send(v ? asMode(v) : "", picked, attached.map((f) => f.id))) return;
      attached = []; drawTray();
      if (askMode === "build") toast("JARVIS will ask you before it starts.");
      $("askIn").value = ""; mentionPicks = []; closeMentions(); $("plusMenu").classList.remove("open");
      setMode("chat");
    });
    $("plus").onclick = togglePlus;
    $("clip").onclick = pickFiles;
    $("modeChip").onclick = () => { setMode("chat"); $("askIn").focus(); };
    $("askIn").addEventListener("keydown", mentionKeys);
    $("askIn").addEventListener("keydown", (e) => {   // Enter sends, Shift+Enter starts a new line
      if (e.key !== "Enter" || e.shiftKey || e.isComposing || e.defaultPrevented) return;
      e.preventDefault();
      if ($("ask").requestSubmit) $("ask").requestSubmit(); else $("send").click();
    });
    autoGrow($("askIn"), 7);
    $("askIn").addEventListener("input", updateMentions);
    $("askIn").addEventListener("blur", () => setTimeout(closeMentions, 150));
    document.addEventListener("mousedown", (e) => {
      if (!e.target.closest("#plusMenu, #plus")) $("plusMenu").classList.remove("open");
    });
    $("send").addEventListener("click", (e) => {
      if (state !== "idle" && state !== "offline" && !$("askIn").value.trim()) { e.preventDefault(); api().stop(); }
    });
    $("mic").onclick = () => api().listen();
    if (IS_MAC) {                                   // the Mac's keys: Cmd+K, Cmd+Option+J
      $("mic").title = "Talk (Cmd+Option+J)";
      const k = $("openPal").querySelector("kbd"); if (k) k.textContent = "⌘K";
    }
    $("coreWrap").onclick = () => api().listen();
    $("bShrink").onclick = () => api().shrink();
    $("bClose").onclick = () => api().shrink();
    $("bMin").onclick = () => api().minimize();
    $("bMax").onclick = () => api().toggle_max();
    $("openPal").onclick = () => openPalette();
    $("camLight").onclick = () => openPanel("presence");
    $("dClose").onclick = closePanel;
    $("dRefresh").onclick = () => openPanel(panel, true);
    $("dSearch").addEventListener("input", renderPanel);
    document.querySelectorAll("#dueTabs button").forEach((b) => b.onclick = () => {
      dueTab = b.dataset.k; document.querySelectorAll("#dueTabs button").forEach((x) => x.classList.toggle("on", x === b)); renderDue();
    });
    document.querySelectorAll(".actions button").forEach((b) => b.onclick = () => {
      const a = b.dataset.act;
      if (a === "apps") openPanel("apps");
      else if (a === "screen") api().submit("What's on my screen?");
      else if (a === "text") openPanel("text");
      else if (a === "lock") askLock();
      else if (a === "phone") openPanel("phone");
    });
    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openPalette(); }
      else if (e.key === "Escape") {
        if ($("plusMenu").classList.contains("open")) $("plusMenu").classList.remove("open");
        else if ($("palette").classList.contains("open")) closePalette();
        else if ($("modal").classList.contains("open")) $("mNo").click();
        else if (state !== "idle" && state !== "offline") api().stop();
        else if (panel) closePanel();
      } else if (e.key === "/" && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) { e.preventDefault(); $("askIn").focus(); }
    });
  }

  // ------------------------------------------------------------------ start
  function loop() { reactor.draw(); requestAnimationFrame(loop); }

  // A call to JARVIS that doesn't answer in time counts as no answer, so the launch screen can never
  // wait forever on one (2026-12-11: on a Mac the first answers never came and it sat there for good).
  const within = (p, ms, fallback) => Promise.race([Promise.resolve(p).catch(() => fallback),
    new Promise((r) => setTimeout(() => r(fallback), ms))]);
  let started = false;

  async function start() {
    if (started) return;
    started = true;
    reactor = new Reactor($("core"));
    buildRail(); wire(); loop();
    let hello;
    try { hello = await within(api().hello(), 8000, null); } catch (e) { hello = null; }
    if (!hello) hello = { chat: [], prefs: {}, state: "idle", boot: false };
    prefs = hello.prefs || {};
    railSize();
    loadChats();
    if (hello.chat && hello.chat.length) hello.chat.forEach((m) => { seen.add(m.id); if (m.text) addMsg(m.who, m.text); });
    else chatHello();
    setState(hello.state || "idle", "");
    lastJarvis = null;
    const showApp = () => { $("app").classList.add("on"); refreshCards(); };
    if (hello.boot) {
      let side = {};
      try { side = (await within(api().system(), 3000, {})) || {}; } catch (e) { /* no side stats */ }
      window.Boot.run({ intro: !!hello.intro, timing: hello.timing, side, greeting: greeting().toUpperCase(), onDone: () => { showApp(); api().boot_done(); } });
    } else {
      $("boot").style.display = "none";
      showApp();
      api().boot_done();
    }
    setInterval(() => { if (!document.hidden) loadSystem(); }, 5000);
    setInterval(() => { if (!document.hidden) loadDue(); }, 300000);
    setInterval(() => { if (!document.hidden) loadNudges(); }, 30000);
    setInterval(() => { if (!document.hidden) loadStudy(); }, 300000);
    setInterval(focusChipTick, 1000);
    $("focusChip").onclick = async () => { const r = await api().focus_stop(); if (r && r.note) toast(r.note); loadNudges(); };
    setTimeout(loadUpdate, 15000);
    setInterval(loadUpdate, 600000);
    setTimeout(firstRun, 2500);
  }

  // ------------------------------------------------------------------ JARVIS remembers (1.10)
  // One conversation everywhere (jarvis/conversation.py): the phone's answers show here too, and
  // "New conversation" starts fresh on the laptop and the phone alike.
  function sharedLine(m) {
    if (m.id && seen.has(m.id)) return;
    if (m.id) seen.add(m.id);
    lastJarvis = null;
    addMsg(m.who === "you" ? "you" : "jarvis", m.text || "");
  }
  function newChatShown() {
    lastJarvis = null;
    document.querySelector(".stage").classList.remove("talking");
    chatHello();
  }
  if ($("newChat")) $("newChat").onclick = async () => {
    if (state !== "idle" && state !== "offline") { toast("JARVIS is busy. Try again when he's finished."); return; }
    const r = await api().new_conversation();
    if (r && r.ok) { newChatShown(); toast("New conversation. JARVIS still remembers what's on the Memory page."); }
    else toast((r && r.error) || "Couldn't start a new conversation.");
  };

  // Memory › Projects (jarvis/projects.py): "the science fair" as one place for its notes, files and deadlines.
  const PKIND = { note: "Note", file: "File", deadline: "Deadline", chat: "Chat" };
  FEATURE_PAGES.projects = {
    load: () => api().projects_list(),
    render(body, d) {
      d = d || {};
      const reload = async () => { panelData = await api().projects_list(); if (panel === "projects") renderPanel(); };
      body.append(el("div", "hint-text", "A project keeps its notes, files, deadlines and what you said about it in one place. Mention it to JARVIS (“the science fair”) and he picks it up. Deadlines also go on your list, with reminders."));
      const add = el("label", "field"); add.style.margin = "0 4px 12px";
      const inp = el("input"); inp.placeholder = "Start a project: its name, then Enter"; inp.maxLength = 60;
      inp.onkeydown = async (e) => {
        if (e.key !== "Enter" || !inp.value.trim()) return;
        const r = await api().project_create(inp.value);
        if (!r.ok) { toast(r.error); return; }
        toast(r.already ? "That project is already here." : "Project started."); inp.value = ""; reload();
      };
      add.append(inp); body.append(add);
      if (d.error) { body.append(el("div", "empty", d.error)); return; }
      const items = d.items || [];
      if (!items.length) { body.append(el("div", "empty", "No projects yet.")); return; }
      items.forEach((p) => {
        const box = panelBox(body, p.name);
        const things = (p.items || []).filter((it) => it.kind !== "chat");
        const chat = (p.items || []).filter((it) => it.kind === "chat").slice(-4);
        if (!things.length) box.append(el("div", "section-note", "Nothing saved yet."));
        things.forEach((it) => {
          const r = el("div", "row"); r.style.alignItems = "flex-start"; r.style.cursor = "default";
          const tx = el("div", "txt");
          const t1 = el("div", "t1", it.text); t1.style.whiteSpace = "normal";
          const sub = it.kind === "deadline" ? "Deadline · due " + it.due : it.kind === "file" ? "File · " + it.path : "Note";
          const t2 = el("div", "t2", sub); t2.style.whiteSpace = "normal";
          tx.append(t1, t2);
          const rm = el("button", "mini danger act", "Remove");
          rm.onclick = async () => {
            if (!(await confirmBox("Remove this?", "“" + it.text + "”\n\nfrom " + p.name + ".", "Remove"))) return;
            const res = await api().project_remove_item(p.id, it.id);
            if (!res.ok) { toast(res.error); return; }
            reload();
          };
          r.append(el("div", "glyph", (PKIND[it.kind] || "?")[0]), tx, rm);
          box.append(r);
        });
        if (chat.length) {
          box.append(el("div", "section-note", "Lately"));
          chat.forEach((c) => { const t = el("div", "t2 wrap", c.text); t.style.padding = "2px 10px"; box.append(t); });
        }
        const f = el("div"); f.style.cssText = "display:flex;gap:6px;padding:8px 4px 2px;flex-wrap:wrap";
        const note = el("input", "slim"); note.placeholder = "Add a note or a deadline"; note.maxLength = 500;
        const due = el("input", "slim"); due.type = "date"; due.style.flex = "none"; due.style.width = "150px"; due.title = "For a deadline: its date";
        const go = el("button", "mini", "Add");
        go.onclick = async () => {
          if (!note.value.trim()) { note.focus(); return; }
          const res = await api().project_add(p.id, due.value ? "deadline" : "note", note.value, due.value || "");
          if (!res.ok) { toast(res.error); return; }
          toast(due.value ? "Deadline added, and on your list." : "Note added."); reload();
        };
        note.onkeydown = (e) => { if (e.key === "Enter") go.onclick(); };
        const file = el("button", "mini", "Add a file…");
        file.onclick = async () => { const res = await api().project_add_file(p.id); if (!res.ok) { if (res.error) toast(res.error); return; } toast("File added (JARVIS keeps where it is, not a copy)."); reload(); };
        const del = el("button", "mini danger", "Delete project");
        del.onclick = async () => {
          if (!(await confirmBox("Delete " + p.name + "?", "Its notes, file list, deadlines and chat go. Your files themselves stay where they are. This can't be undone.", "Delete"))) return;
          const res = await api().project_delete(p.id);
          if (!res.ok) { toast(res.error); return; }
          toast("Deleted " + p.name + "."); reload();
        };
        f.append(note, due, go, file, del);
        box.append(f);
      });
    },
  };

  // Settings › Routines (jarvis/routines.py, 1.13): "when X happens, JARVIS does Y", set up with clicks.
  // Every change here is your own click; JARVIS has no way to make or change a routine itself.
  const RT_DAY_PRESETS = [["Every day", [0, 1, 2, 3, 4, 5, 6]], ["Weekdays", [0, 1, 2, 3, 4]], ["Weekends", [5, 6]]];
  const RT_DUE = [["today", "today"], ["tonight", "tonight"], ["tomorrow", "tomorrow"]];
  function rtSelect(options, value) {
    const s = el("select", "slim rt-sel");
    options.forEach(([v, t]) => { const o = el("option", null, t); o.value = v; o.selected = v === value; s.append(o); });
    return s;
  }
  function rtInput(value, placeholder, max) {
    const i = el("input", "slim"); i.value = value == null ? "" : value; i.placeholder = placeholder || ""; if (max) i.maxLength = max; return i;
  }
  function rtStepFields(box, s) {
    box.textContent = "";
    const k = s.kind;
    if (k === "say" || k === "phone_note") {
      const i = rtInput(s.text, k === "say" ? "What JARVIS says out loud" : "The note for your phone", 200);
      i.oninput = () => { s.text = i.value; }; box.append(i);
    } else if (k === "due") {
      const sel = rtSelect(RT_DUE, s.when || "today"); s.when = sel.value;
      sel.onchange = () => { s.when = sel.value; }; box.append(sel);
    } else if (k === "open_app") {
      const i = rtInput(s.target, "An app, file or folder, e.g. notepad or spotify:", 200);
      i.oninput = () => { s.target = i.value; }; box.append(i);
    } else if (k === "open_link") {
      const i = rtInput(s.url, "A web address, e.g. https://example.com", 500);
      i.oninput = () => { s.url = i.value; }; box.append(i);
    } else if (k === "focus") {
      const m = rtInput(s.minutes || 25, "Minutes"); m.type = "number"; m.min = 5; m.max = 180; m.style.flex = "none"; m.style.width = "80px";
      const sub = rtInput(s.subject, "On what (optional)", 60);
      s.minutes = Number(m.value) || 25;
      m.oninput = () => { s.minutes = Number(m.value) || 0; }; sub.oninput = () => { s.subject = sub.value; };
      box.append(m, el("span", "t2", "minutes"), sub);
    } else if (k === "music") {
      const i = rtInput(s.query, "A YouTube search, or leave empty to press play", 100);
      i.oninput = () => { s.query = i.value; }; box.append(i);
    } else if (k === "ask") {
      const i = rtInput(s.task, "Ask JARVIS to… (it asks first before anything risky)", 300);
      i.oninput = () => { s.task = i.value; }; box.append(i);
    } else {
      box.append(el("span", "t2", "Nothing to fill in."));
    }
  }
  function rtEditor(body, d, start, reload) {
    const r = JSON.parse(JSON.stringify(start || { name: "", trigger: { kind: "time", time: "15:30", days: [0, 1, 2, 3, 4] }, steps: [{ kind: "say", text: "" }] }));
    const box = panelBox(body, start && start.id ? "Edit “" + start.name + "”" : "New routine", "A routine runs a few steps when something happens. Steps that need your yes still ask (here, or on your phone when you're using it); if nobody answers, they're skipped.");
    box.classList.add("rt-editor");
    const line = (label) => { const w = el("div", "rt-line"); w.append(el("div", "rt-label", label)); box.append(w); return w; };
    const nm = rtInput(r.name, "Its name, e.g. After school", 40); nm.oninput = () => { r.name = nm.value; };
    line("Name").append(nm);
    const when = line("When");
    const kinds = rtSelect(d.triggers || [], r.trigger.kind);
    const tbox = el("div", "rt-fields");
    when.append(kinds, tbox);
    const drawTrigger = () => {
      tbox.textContent = "";
      const t = r.trigger;
      if (t.kind === "time") {
        if (!t.time) t.time = "15:30";
        if (!Array.isArray(t.days) || !t.days.length) t.days = [0, 1, 2, 3, 4];
        const tm = el("input", "slim"); tm.type = "time"; tm.value = t.time; tm.style.flex = "none"; tm.style.width = "120px";
        tm.oninput = () => { t.time = tm.value; };
        const days = el("div", "seg rt-days");
        const drawDays = () => {
          days.textContent = "";
          (d.days || []).forEach((name, i) => {
            const b = el("button", t.days.includes(i) ? "on" : "", name); b.type = "button";
            b.onclick = () => { t.days = t.days.includes(i) ? t.days.filter((x) => x !== i) : t.days.concat([i]).sort(); drawDays(); };
            days.append(b);
          });
          RT_DAY_PRESETS.forEach(([label, list]) => {
            const b = el("button", "rt-preset", label); b.type = "button";
            b.onclick = () => { t.days = list.slice(); drawDays(); };
            days.append(b);
          });
        };
        drawDays();
        tbox.append(tm, days);
      } else if (t.kind === "phrase") {
        const i = rtInput(t.phrase, "homework time", 60); i.oninput = () => { t.phrase = i.value; };
        tbox.append(el("span", "t2", "Say or type “Jarvis,”"), i);
      } else if (t.kind === "calendar") {
        const sel = rtSelect(d.events || [], t.event || "new_work"); t.event = sel.value;
        sel.onchange = () => { t.event = sel.value; }; tbox.append(sel);
      } else {
        tbox.append(el("span", "t2", "Each time JARVIS starts, after it says hello."));
      }
    };
    kinds.onchange = () => { r.trigger = { kind: kinds.value }; drawTrigger(); };
    drawTrigger();
    const stepsLine = line("Steps");
    const list = el("div", "rt-steps"); stepsLine.append(list);
    const drawSteps = () => {
      list.textContent = "";
      r.steps.forEach((s, idx) => {
        const row = el("div", "rt-step");
        const sel = rtSelect(d.kinds || [], s.kind);
        const fields = el("div", "rt-fields");
        sel.onchange = () => { r.steps[idx] = { kind: sel.value }; drawSteps(); };
        const up = el("button", "mini", "↑"); up.type = "button"; up.title = "Move up"; up.disabled = idx === 0;
        up.onclick = () => { [r.steps[idx - 1], r.steps[idx]] = [r.steps[idx], r.steps[idx - 1]]; drawSteps(); };
        const rm = el("button", "mini danger", "Remove"); rm.type = "button"; rm.disabled = r.steps.length < 2;
        rm.onclick = () => { r.steps.splice(idx, 1); drawSteps(); };
        row.append(el("span", "rt-n", String(idx + 1)), sel, fields, up, rm);
        rtStepFields(fields, s);
        list.append(row);
      });
      const add = el("button", "mini", "+ Add a step"); add.type = "button"; add.disabled = r.steps.length >= (d.max_steps || 8);
      add.onclick = () => { r.steps.push({ kind: "say", text: "" }); drawSteps(); };
      list.append(add);
    };
    drawSteps();
    const acts = el("div", "rt-acts");
    const save = el("button", "mini primary", start && start.id ? "Save changes" : "Save routine"); save.type = "button";
    const cancel = el("button", "mini", "Cancel"); cancel.type = "button";
    save.onclick = async () => {
      const res = await api().routine_save(r);
      if (!res || !res.ok) { toast((res && res.error) || "Couldn't save that"); return; }
      toast("Saved “" + res.routine.name + "”."); rtEditing = null; reload();
    };
    cancel.onclick = () => { rtEditing = null; reload(false); };
    acts.append(save, cancel); box.append(acts);
    box.scrollIntoView({ block: "nearest" });
  }
  let rtEditing = null, rtPoll = null;
  FEATURE_PAGES.routines = {
    load: () => api().routines_list(),
    render(body, d) {
      d = d || {};
      const reload = async (fetch = true) => { if (fetch) panelData = await api().routines_list(); if (panel === "routines") renderPanel(); };
      body.append(el("div", "hint-text", "When something happens, JARVIS does a few things for you: at a time, when you say a phrase, when JARVIS starts, or when your school calendar changes. A routine can never do more than you could by asking: anything that needs your yes still asks, and if nobody answers it's skipped. Stop everything ends a running routine. Every run shows on the Safety page."));
      if (d.error) { body.append(el("div", "empty", d.error)); return; }
      const run = (d.running || {}).running;
      if (run) {
        const bar = el("div", "rt-running");
        bar.append(el("span", null, `Running “${run.name}”: step ${run.step || 1} of ${run.of}`));
        const st = el("button", "mini danger", "■ Stop everything"); st.type = "button";
        st.onclick = async () => { await api().stop_all(); toast("Stopped everything"); reload(); };
        bar.append(st); body.append(bar);
      }
      clearTimeout(rtPoll);
      if (run || (d.running || {}).queued) rtPoll = setTimeout(() => { if (panel === "routines" && rtEditing == null) reload(); }, 2000);
      const top = el("div", "rt-acts");
      const nb = el("button", "mini primary", "+ New routine"); nb.type = "button";
      nb.onclick = () => { rtEditing = "new"; reload(false); };
      top.append(nb); body.append(top);
      if (rtEditing === "new") rtEditor(body, d, null, reload);
      const mine = d.routines || [];
      section(body, "Your routines", mine.length ? "" : "None yet. Switch on a ready-made one below, or make your own.");
      mine.forEach((r) => {
        if (rtEditing === r.id) { rtEditor(body, d, r, reload); return; }
        const box = panelBox(body, r.name, r.when + (r.enabled ? "" : " · switched off"));
        box.classList.toggle("rt-off", !r.enabled);
        r.steps.forEach((s, i) => {
          const row = el("div", "rt-show");
          row.append(el("span", "rt-n", String(i + 1)), el("span", "rt-t", s.text));
          if (s.note) row.append(el("span", "chip" + (s.note.startsWith("Won't") ? " stopped" : ""), s.note));
          box.append(row);
        });
        if (r.last_run) box.append(el("div", "section-note", "Last run " + ago(Date.parse(r.last_run) / 1000) + " ago: " + r.last_result));
        const acts = el("div", "rt-acts");
        const seg = el("div", "seg");
        [[true, "On"], [false, "Off"]].forEach(([v, t]) => {
          const b = el("button", r.enabled === v ? "on" : "", t); b.type = "button";
          b.onclick = async () => { const res = await api().routine_enable(r.id, v); if (!res.ok) { toast(res.error); return; } toast(`“${r.name}” switched ${v ? "on" : "off"}.`); reload(); };
          seg.append(b);
        });
        const go = el("button", "mini primary", "Run now"); go.type = "button";
        go.onclick = async () => { const res = await api().routine_run(r.id); toast(res.ok ? res.note : res.error); reload(); };
        const dry = el("button", "mini", "Dry run"); dry.type = "button"; dry.title = "What each step would do. Nothing is done.";
        dry.onclick = async () => {
          const res = await api().routine_dry_run(r.id);
          if (!res.ok) { toast(res.error); return; }
          await confirmBox("Dry run: " + res.name, res.when + "\n\n" + res.steps.map((s, i) => `${i + 1}. ${s.text}: ${s.will}`).join("\n") + "\n\nNothing was done.", "OK");
        };
        const ed = el("button", "mini", "Edit"); ed.type = "button";
        ed.onclick = () => { rtEditing = r.id; reload(false); };
        const del = el("button", "mini danger", "Delete"); del.type = "button";
        del.onclick = async () => {
          if (!(await confirmBox("Delete “" + r.name + "”?", "Are you sure? This routine and its steps go. This can't be undone.", "Delete"))) return;
          const res = await api().routine_delete(r.id, true);
          if (!res.ok) { toast(res.error); return; }
          toast("Deleted “" + r.name + "”."); reload();
        };
        acts.append(seg, go, dry, ed, del); box.append(acts);
      });
      section(body, "Ready-made routines", "Switch one on, then edit it to make it yours.");
      (d.templates || []).forEach((t) => {
        const row = settingRow(body, t.name, t.about);
        const b = el("button", "mini" + (t.added ? "" : " primary"), t.added ? "Added" : "Switch on"); b.type = "button"; b.disabled = !!t.added;
        b.onclick = async () => { const res = await api().routine_template(t.key); if (!res.ok) { toast(res.error); return; } toast(res.note || `“${t.name}” is on.`); reload(); };
        row.append(b);
      });
    },
  };

  // Memory › Backup (jarvis/backup.py): one file, locked with a passphrase typed here and nowhere else.
  FEATURE_PAGES.backup = {
    load: async () => ({}),
    render(body) {
      body.append(el("div", "hint-text", "Moving to a new laptop? Make a backup of JARVIS's memories, projects and settings, copy the file over, and restore it there. It's locked with a passphrase you choose; without it nobody can read it. Your private settings file and phone pairings are never in it."));
      const make = panelBox(body, "Make a backup", "Pick a passphrase you'll remember: a few words is best. JARVIS can't recover it for you.");
      const p1 = el("input", "slim"); p1.type = "password"; p1.placeholder = "Passphrase (at least 8 characters)"; p1.autocomplete = "new-password";
      const p2 = el("input", "slim"); p2.type = "password"; p2.placeholder = "Type it again"; p2.autocomplete = "new-password";
      const save = el("button", "mini", "Save backup…");
      save.onclick = async () => {
        if (p1.value !== p2.value) { toast("The two passphrases don't match."); return; }
        save.disabled = true;
        const r = await api().backup_export(p1.value);
        save.disabled = false;
        if (!r.ok) { if (r.error) toast(r.error); return; }
        p1.value = p2.value = "";
        toast(`Saved ${r.file}: ${r.memories} memories and ${r.projects} projects.`);
      };
      const row1 = el("div"); row1.style.cssText = "display:flex;gap:6px;padding:6px 4px;flex-wrap:wrap"; row1.append(p1, p2, save); make.append(row1);
      const back = panelBox(body, "Restore a backup", "Adds what's in the backup to this laptop; nothing here is deleted. The camera, gestures, auto-lock and the phone page stay as they are: switch those on yourself.");
      const p3 = el("input", "slim"); p3.type = "password"; p3.placeholder = "The backup's passphrase"; p3.autocomplete = "off";
      const open = el("button", "mini", "Choose the backup file…");
      open.onclick = async () => {
        open.disabled = true;
        const r = await api().backup_import(p3.value);
        open.disabled = false;
        if (!r.ok) { if (r.error) toast(r.error); return; }
        p3.value = "";
        toast(`Restored ${r.memories} memories, ${r.projects} projects (${r.items} things in them) and ${r.settings} settings.`);
      };
      const row2 = el("div"); row2.style.cssText = "display:flex;gap:6px;padding:6px 4px;flex-wrap:wrap"; row2.append(p3, open); back.append(row2);
    },
  };

  // ------------------------------------------------------------------ Shopping (jarvis/shopping.py, 2.2)
  // Opens from the + menu by the chat box. Ask for the best deal in the chat (or the box here); price
  // watches tell you on the laptop and the phone when a price drops. JARVIS never buys: links open in
  // your browser, without tracking, and you finish the purchase yourself.
  function shopWords(t) {
    t = (t || "").trim();
    if (!t) return "";
    return /^(find|get|search|look|what'?s|where)\b/i.test(t) || /\bdeals?\b/i.test(t) ? t : "Find me the best deal on " + t;
  }
  function shopMoney(v) {
    if (v == null) return "?";
    return "$" + Number(v).toLocaleString("en-US", { minimumFractionDigits: v % 1 ? 2 : 0, maximumFractionDigits: 2 });
  }
  function shopOpen(url, label) {
    const b = el("button", "mini act", label || "Open"); b.type = "button"; b.title = url;
    b.onclick = async (e) => {
      e.stopPropagation();
      const ok = await api().shopping_open(url);
      toast(ok ? "Opened in your browser. You buy it yourself." : "That link can't be opened.");
    };
    return b;
  }
  function shopOffer(box, tag, o) {
    if (!o) return;
    const r = el("div", "row"); r.style.alignItems = "flex-start"; r.style.cursor = "default";
    const tx = el("div", "txt");
    const t1 = el("div", "t1", `${tag}: ${o.store} · ${shopMoney(o.total)}`); t1.style.whiteSpace = "normal";
    const t2 = el("div", "t2", [o.title].concat(o.flags || []).filter(Boolean).join(" · ")); t2.style.whiteSpace = "normal";
    tx.append(t1, t2);
    if (o.deal && o.deal.says) { const d = el("div", "t2", "Deal check: " + o.deal.says); d.style.whiteSpace = "normal"; tx.append(d); }
    r.append(el("div", "glyph", tag[0]), tx);
    if (o.url) r.append(shopOpen(o.url));
    box.append(r);
  }
  let shopPoll = null;
  FEATURE_PAGES.shopping = {
    load: () => api().shopping_list(),
    render(body, d) {
      d = d || {};
      const reload = async () => { panelData = await api().shopping_list(); if (panel === "shopping") renderPanel(); };
      body.append(el("div", "hint-text", "Ask JARVIS for the best deal on anything. He checks several stores, adds shipping and tax, checks whether a sale is real, and gives you the best pick and a cheaper one. JARVIS never buys: you open the link and buy it yourself."));
      const ask = el("label", "field"); ask.style.margin = "0 4px 12px";
      const q = el("input"); q.placeholder = "What are you shopping for? e.g. a desk chair under $150"; q.maxLength = 300;
      q.onkeydown = (e) => {
        if (e.key !== "Enter" || !q.value.trim()) return;
        if (send(shopWords(q.value))) {
          toast("Asked JARVIS. The answer shows in the chat, and here under Recent finds.");
          q.value = "";
          let n = 0; clearInterval(shopPoll);
          shopPoll = setInterval(() => { if (panel !== "shopping" || ++n > 20) { clearInterval(shopPoll); return; } reload(); }, 9000);
        }
      };
      ask.append(q); body.append(ask);
      if (d.error) { body.append(el("div", "empty", d.error)); return; }

      const wbox = panelBox(body, "Price watches", "JARVIS reads each store page every few hours and tells you on the laptop and your phone when the price drops. Some stores hide their price from JARVIS; then ask him “check my price watches”.");
      const f = el("div"); f.style.cssText = "display:flex;gap:6px;padding:4px 4px 10px;flex-wrap:wrap";
      const nm = el("input", "slim"); nm.placeholder = "What to watch, e.g. AirPods Pro 2"; nm.maxLength = 80;
      const tg = el("input", "slim"); tg.placeholder = "Tell me below $"; tg.inputMode = "decimal"; tg.style.flex = "none"; tg.style.width = "130px";
      const ln = el("input", "slim"); ln.placeholder = "The product page's link (https://…)"; ln.maxLength = 2000;
      const go = el("button", "mini", "Watch");
      go.onclick = async () => {
        if (!nm.value.trim()) { nm.focus(); return; }
        const r = await api().shopping_add(nm.value, tg.value, ln.value, 6);
        if (!r.ok) { toast(r.error); return; }
        toast(r.note); reload();
      };
      [nm, tg, ln].forEach((i) => { i.onkeydown = (e) => { if (e.key === "Enter") go.onclick(); }; });
      f.append(nm, tg, ln, go); wbox.append(f);
      const ws = d.watches || [];
      if (!ws.length) wbox.append(el("div", "section-note", "No price watches yet. Say “tell me if the AirPods Pro drop below $180”, or add one here."));
      ws.forEach((w) => {
        const r = el("div", "row"); r.style.alignItems = "flex-start"; r.style.cursor = "default";
        const tx = el("div", "txt");
        const t1 = el("div", "t1", w.name + (w.enabled ? "" : " · paused")); t1.style.whiteSpace = "normal";
        const t2 = el("div", "t2", w.line + (w.last_checked ? " Checked " + ago(Date.parse(w.last_checked) / 1000) + " ago." : "")); t2.style.whiteSpace = "normal";
        tx.append(t1, t2);
        r.append(el("div", "glyph", w.status === "unreadable" ? "?" : "$"), tx);
        if (w.url) r.append(shopOpen(w.url));
        const chk = el("button", "mini act", "Check now");
        chk.onclick = async () => { chk.disabled = true; chk.textContent = "Checking…"; const res = await api().shopping_check(w.id); toast(res.ok ? res.note : res.error); reload(); };
        if (w.url) r.append(chk);
        const tgt = el("button", "mini act", "Target");
        tgt.onclick = () => {
          const g = el("div"); g.style.cssText = "display:flex;gap:6px;padding:4px 4px 10px";
          const i = el("input", "slim"); i.value = w.target == null ? "" : w.target; i.placeholder = "Tell me below $ (empty = any drop)"; i.inputMode = "decimal";
          const ok = el("button", "mini", "Save"), no = el("button", "mini", "Cancel");
          ok.onclick = async () => { const res = await api().shopping_target(w.id, i.value); if (!res.ok) { toast(res.error); return; } toast("Target saved."); reload(); };
          i.onkeydown = (ev) => { if (ev.key === "Enter") ok.onclick(); if (ev.key === "Escape") g.remove(); };
          no.onclick = () => g.remove();
          g.append(i, ok, no); r.after(g); i.focus();
        };
        const onoff = el("button", "mini act", w.enabled ? "Pause" : "Resume");
        onoff.onclick = async () => { await api().shopping_enable(w.id, !w.enabled); reload(); };
        const rm = el("button", "mini danger act", "Delete");
        rm.onclick = async () => {
          if (!(await confirmBox("Stop watching?", "“" + w.name + "”\n\nJARVIS stops checking its price. Are you sure?", "Delete"))) return;
          const res = await api().shopping_delete(w.id, true);
          if (!res.ok) { toast(res.error); return; }
          toast("Stopped watching " + w.name + "."); reload();
        };
        r.append(tgt, onoff, rm);
        wbox.append(r);
      });
      if (ws.some((w) => w.url)) {
        const all = el("button", "mini", "Check all now"); all.style.margin = "8px 4px 2px";
        all.onclick = async () => { all.disabled = true; all.textContent = "Checking…"; const res = await api().shopping_check(null); toast(res.ok ? res.note : res.error); reload(); };
        wbox.append(all);
      }

      const fbox = panelBox(body, "Recent finds", "The best pick and a cheaper option from each deal JARVIS found for you.");
      const finds = d.finds || [];
      if (!finds.length) fbox.append(el("div", "section-note", "Nothing yet. Ask above, or in the chat: “find me the best deal on noise-cancelling headphones”."));
      finds.forEach((x) => {
        const head = el("div", "row"); head.style.cursor = "default";
        const tx = el("div", "txt");
        tx.append(el("div", "t1", x.product || x.query), el("div", "t2", `${x.checked} offers compared` + (x.budget ? ` · budget ${shopMoney(x.budget)}` : "") + (x.created ? " · " + ago(Date.parse(x.created) / 1000) + " ago" : "")));
        const rm = el("button", "mini act", "Forget");
        rm.onclick = async () => { await api().shopping_forget_find(x.id); reload(); };
        head.append(el("div", "glyph", "🛒"), tx, rm); fbox.append(head);
        if (!x.best) fbox.append(el("div", "section-note", "Nothing fit: " + (x.left_out || []).map((o) => `${o.store} (${o.out})`).join(", ")));
        shopOffer(fbox, "Best pick", x.best);
        shopOffer(fbox, "Cheaper", x.cheaper);
      });
    },
  };

  // ------------------------------------------------------------------ Missions (jarvis/missions.py, 2.3)
  // A goal that takes days. Opens from the + menu. JARVIS plans it, waits for your Start, then works on it in
  // the background a few steps a day; anything that needs your yes waits here as "Waiting on you".
  function missionWords(t) {
    t = (t || "").trim();
    if (!t) return "";
    return /^(start|begin|new|plan)\s+(a\s+|me\s+a\s+)?mission\b/i.test(t) ? t : "Start a mission: " + t;
  }
  let msPoll = null, msEditing = null, msFast = 0;
  FEATURE_PAGES.missions = {
    load: () => api().missions_list(),
    render(body, d) {
      d = d || {};
      const reload = async () => { panelData = await api().missions_list(); if (panel === "missions") renderPanel(); };
      const act = async (p, ok) => { const r = await p; if (!r || !r.ok) { toast((r && r.error) || "That didn't work."); return null; } if (ok || r.note) toast(ok || r.note); reload(); return r; };
      body.append(el("div", "hint-text", "A goal that takes days, like “get my science fair project done by Friday” or “find me a used bike under $200 by the weekend”. JARVIS makes a short plan and starts only when you say so. Then he works on it in the background a few steps a day: school deadlines, deal searches, price watches, notes and drafts in its project. He never buys, signs in, texts anyone or moves money, and anything that needs your yes waits here."));
      const form = el("div", "ms-new");
      const goal = el("input", "slim"); goal.placeholder = "What's the goal? e.g. get my science fair project done by Friday"; goal.maxLength = 200;
      const due = el("input", "slim ms-date"); due.type = "date"; due.title = "The deadline (or say it in the goal)";
      const plan = el("button", "mini primary", "Plan it"); plan.type = "button";
      plan.onclick = async () => {
        if (!goal.value.trim()) { goal.focus(); return; }
        plan.disabled = true;
        const r = await act(api().mission_plan(goal.value, due.value), "Here's the plan. Nothing happens until you press Start.");
        plan.disabled = false;
        if (r) goal.value = due.value = "";
      };
      goal.onkeydown = (e) => { if (e.key === "Enter") plan.onclick(); };
      form.append(goal, due, plan); body.append(form);
      const tip = el("div", "section-note", "Want a smarter plan? Pick “Start a mission” in the + menu and ask in the chat."); tip.style.margin = "0 4px 10px"; body.append(tip);
      if (d.error) { body.append(el("div", "empty", d.error)); return; }
      const ms = d.missions || [];
      const run = d.running;
      if (run) {
        const bar = el("div", "rt-running");
        bar.append(el("span", null, `Working on “${run.goal}”: ${run.text}`));
        const st = el("button", "mini danger", "■ Stop everything"); st.type = "button";
        st.onclick = async () => { await api().stop_all(); toast("Stopped everything. Missions are paused."); reload(); };
        bar.append(st); body.append(bar);
      }
      clearTimeout(msPoll);
      if (msFast > 0) msFast--;                         // just after "Work on it now" or a yes: look again soon
      msPoll = setTimeout(() => { if (panel === "missions" && msEditing == null) reload(); }, run || msFast ? 2500 : 30000);
      if (ms.some((m) => m.status === "active")) {
        const top = el("div", "rt-acts");
        const all = el("button", "mini danger", "Pause all missions"); all.type = "button";
        all.onclick = () => act(api().missions_pause_all());
        top.append(all); body.append(top);
      }
      if (!ms.length) { body.append(el("div", "empty", "No missions yet. Type a goal above.")); return; }
      ms.forEach((m) => {
        const box = panelBox(body, m.goal, [m.status_text, m.due_text ? (m.late ? "was due " : "due ") + m.due_text : "", `${m.done} of ${m.total} steps done`].filter(Boolean).join(" · "));
        box.classList.add("ms-box"); box.classList.toggle("rt-off", m.status === "paused" || m.status === "done");
        const tags = el("div", "ms-tags");
        if (m.waiting.length) tags.append(el("span", "chip running", "Waiting on you"));
        if (m.late) tags.append(el("span", "chip running", "Past its date"));
        else if (m.close) tags.append(el("span", "chip running", "Due soon"));
        if (m.all_done) tags.append(el("span", "chip done", "All steps done"));
        if (tags.childNodes.length) box.append(tags);
        if (m.note) box.append(el("div", "section-note", m.note));
        if (msEditing === m.id) {
          const f = el("div", "ms-new");
          const g = el("input", "slim"); g.value = m.goal; g.maxLength = 200;
          const dd = el("input", "slim ms-date"); dd.type = "date"; dd.value = m.due || "";
          const ok = el("button", "mini primary", "Save"), no = el("button", "mini", "Cancel"); ok.type = no.type = "button";
          ok.onclick = async () => { const r = await act(api().mission_edit(m.id, g.value, dd.value), "New plan. Press Start when it looks right."); if (r) msEditing = null; };
          no.onclick = () => { msEditing = null; renderPanel(); };
          f.append(g, dd, ok, no); box.append(f);
        }
        m.waiting.forEach((w) => {
          const row = el("div", "ms-wait");
          row.append(el("span", "rt-t", w.ask || w.text));
          const you = w.kind === "you";
          const y = el("button", "mini primary", you ? "Done" : "Yes, go ahead"), n = el("button", "mini", "Skip"); y.type = n.type = "button";
          y.onclick = () => { msFast = 8; act(api().mission_answer(m.id, w.n, true)); };
          n.onclick = () => act(api().mission_answer(m.id, w.n, false));
          row.append(y, n); box.append(row);
        });
        m.steps.forEach((s) => {
          const row = el("div", "rt-show ms-step ms-" + s.state);
          const tx = el("span", "rt-t"); tx.append(el("span", null, s.text));
          if (s.result && s.state !== "waiting") tx.append(el("span", "ms-res", s.result));
          row.append(el("span", "rt-n", s.state === "done" ? "✓" : String(s.n)), tx, el("span", "ms-when", s.when_text));
          if (s.state !== "todo" || m.status === "proposed") row.append(el("span", "chip" + (s.state === "done" ? " done" : s.state === "waiting" ? " running" : s.state === "todo" ? "" : " stopped"), s.state === "todo" ? (s.how || "Planned") : s.state_text));
          else if (s.how) row.append(el("span", "chip" + (s.how.startsWith("Won't") ? " stopped" : ""), s.how));
          if (m.status === "proposed" && m.steps.length > 1) {
            const x = el("button", "mini", "✕"); x.type = "button"; x.title = "Take this step out of the plan";
            x.onclick = () => act(api().mission_drop_step(m.id, s.n));
            row.append(x);
          }
          box.append(row);
        });
        if (m.found.length) {
          box.append(el("div", "ms-label", "What JARVIS found"));
          m.found.slice(0, 5).forEach((f) => {
            const row = el("div", "ms-found");
            row.append(el("span", "ms-from", f.from + (f.at ? " · " + ago(Date.parse(f.at) / 1000) : "")), el("span", "rt-t", f.text));
            box.append(row);
          });
        }
        const acts = el("div", "rt-acts");
        const b = (t, cls, fn) => { const x = el("button", "mini" + (cls ? " " + cls : ""), t); x.type = "button"; x.onclick = fn; acts.append(x); };
        if (m.status === "proposed") b("Start", "primary", () => act(api().mission_approve(m.id)));
        if (m.status === "active") { b("Work on it now", "primary", () => { msFast = 8; act(api().mission_run(m.id)); }); b("Pause", "", () => act(api().mission_pause(m.id), "Paused.")); }
        if (m.status === "paused") b("Resume", "primary", () => act(api().mission_resume(m.id), "Resumed."));
        if (m.status !== "done") {
          b("Edit", "", () => { msEditing = m.id; renderPanel(); });
          b("Mark done", "", () => act(api().mission_done(m.id), "Marked done."));
        }
        b("Delete", "danger", async () => {
          if (!(await confirmBox("Delete this mission?", "“" + m.goal + "”\n\nIts plan and what JARVIS found go. Its project and price watches stay. Are you sure?", "Delete"))) return;
          act(api().mission_delete(m.id, true), "Deleted.");
        });
        box.append(acts);
      });
    },
  };

  // The first time the installed app opens: the setup steps, and what the last update did.
  async function firstRun() {
    try {
      const n = await within(api().update_note(), 5000, null);
      if (n && n.note) toast(n.note);
      const st = await within(api().setup_state(), 5000, null);
      if (st && st.show && !panel) openPanel("setup");
    } catch (e) { /* nothing to show */ }
  }

  // ------------------------------------------------------------------ "Check yourself" (jarvis/selfcheck.py)
  async function runSelfCheck(out, btn) {
    btn.disabled = true; out.textContent = ""; out.append(el("div", "t2", "Checking..."));
    let r = null;
    try { r = await within(api().self_check(), 90000, null); } catch (e) { r = null; }
    btn.disabled = false; out.textContent = "";
    if (!r) { out.append(el("div", "t2", "The check didn't finish. Try again.")); return; }
    (r.results || []).forEach((c) => {
      const mark = c.ok === true ? "OK" : c.ok === false ? "Problem" : "Not set up";
      const row = settingRow(out, c.name + " · " + mark, c.says + (c.fix && c.ok !== true ? " To fix: " + c.fix : ""));
      row.classList.add(c.ok === false ? "bad" : c.ok === true ? "good" : "off");
    });
  }

  // ------------------------------------------------------------------ Setup steps (jarvis/setup_wizard.py)
  // Six steps, each skippable. Nothing changes until a button in that step is pressed.
  let setupOpen = null;
  function renderSetup(body) {
    const st = panelData && panelData.steps ? panelData : { steps: [] };
    const todo = st.steps.find((s) => s.status === "todo");
    if (!setupOpen || !st.steps.some((s) => s.key === setupOpen)) setupOpen = todo ? todo.key : null;
    body.append(el("div", "hint-text", "A few quick steps to get JARVIS ready. Skip any of them; they stay here in Settings > Setup steps."));
    st.steps.forEach((s, i) => {
      const row = el("div", "row setup-step" + (s.key === setupOpen ? " sel" : ""));
      const tx = el("div", "txt"); tx.append(el("div", "t1", (i + 1) + ". " + s.title));
      const chip = el("span", "chip" + (s.status === "done" ? " done" : ""), s.status === "done" ? "Done" : s.status === "skipped" ? "Skipped" : "To do");
      row.append(tx, chip);
      row.onclick = () => { setupOpen = s.key; renderPanel(); };
      body.append(row);
      if (s.key === setupOpen) {
        const box = el("div", "setup-box"); body.append(box);
        SETUP_STEPS[s.key](box, s);
        const nav = el("div", "setup-nav");
        const skip = el("button", "mini", "Skip");
        skip.onclick = () => setupMark(s.key, "skipped");
        const next = el("button", "mini primary", "Done");
        next.onclick = () => setupMark(s.key, "done");
        nav.append(skip, next); box.append(nav);
      }
    });
    const end = el("div", "setup-nav");
    const fin = el("button", "mini", todo ? "Finish later" : "Finish");
    fin.onclick = async () => {
      if (todo) { closePanel(); toast("The setup steps are in Settings whenever you want them."); return; }
      panelData = await api().setup_finish(); closePanel(); toast("All set. Say “Hey Jarvis” any time.");
    };
    end.append(fin); body.append(end);
  }
  async function setupMark(key, status) {
    panelData = await api().setup_mark(key, status);
    setupOpen = null;
    renderPanel();
  }
  function setupNote(box, text, cls) {
    let n = box.querySelector(".setup-note");
    if (!n) { n = el("div", "t2 wrap setup-note"); box.prepend(n); }
    n.textContent = text; n.className = "t2 wrap setup-note" + (cls ? " " + cls : "");
  }
  // ------------------------------------------------------------------ School: Schoology, Canvas, Google Classroom
  // One box, used by Setup steps > Connect your calendar and by Settings > School. Pick the platform,
  // see where its link is (with a made-up example), paste it. The link goes to settings.cfg only:
  // it's never shown back (jarvis/sources/school.py, setup_wizard.connect_calendar).
  async function drawSchool(box) {
    box.textContent = "";
    let info = null;
    try { info = await within(api().school_sources(), 8000, null); } catch (e) { info = null; }
    const platforms = (info && info.platforms) || [];
    const have = (info && info.connected) || [];
    have.forEach((c) => {
      const r = settingRow(box, c.label, "Connected: " + c.how + ".");
      const rm = el("button", "mini danger", "Remove");
      rm.onclick = async () => {
        rm.disabled = true;
        const res = await api().school_forget(c.platform);
        await drawSchool(box); setupNote(box, res.message, res.ok ? "good" : "bad");
      };
      r.append(rm);
    });
    box.append(el("div", "t2 wrap", "Which does your school use? Pick one, paste its calendar link, and do it again for any others. The link stays on this computer."));
    const seg = el("div", "seg"); box.append(seg);
    const how = el("ol", "t2 wrap"); box.append(how);
    const inp = el("input", "setup-input"); inp.type = "password"; inp.autocomplete = "off"; inp.spellcheck = false;
    const btn = el("button", "mini primary", "Connect");
    box.append(inp, btn);
    const tokRow = el("div"); box.append(tokRow);
    let pick = "";
    const choose = (p, b) => {
      pick = p ? p.key : "";
      seg.querySelectorAll("button").forEach((x) => x.classList.toggle("on", x === b));
      how.textContent = "";
      (p ? p.steps : ["Paste any calendar's secret iCal address (Google Calendar, Outlook, Apple)."]).forEach((t) => how.append(el("li", null, t)));
      inp.placeholder = p ? "Like " + p.example : "https://... or webcal://...";
      tokRow.textContent = "";
      if (pick === "canvas") canvasToken(tokRow, box);
    };
    platforms.forEach((p) => { const b = el("button", "", p.label); b.onclick = () => choose(p, b); seg.append(b); });
    const other = el("button", "", "Other calendar"); other.onclick = () => choose(null, other); seg.append(other);
    if (platforms.length) choose(platforms[0], seg.querySelector("button"));
    btn.onclick = async () => {
      btn.disabled = true; setupNote(box, "Checking the link...");
      let r = null;
      try { r = await within(api().setup_calendar(inp.value, pick || "other"), 45000, null); } catch (e) { r = null; }
      btn.disabled = false;
      if (!r) { setupNote(box, "That took too long. Check the internet and try again.", "bad"); return; }
      if (r.ok) { inp.value = ""; await drawSchool(box); }
      setupNote(box, r.message, r.ok ? "good" : "bad");
    };
  }
  function canvasToken(row, box) {
    row.append(el("div", "t2 wrap", "Optional: a Canvas access token lets JARVIS see what you've turned in and what's been graded. In Canvas: Account, Settings, New Access Token. Some schools turn this off; the calendar link works without it."));
    const inp = el("input", "setup-input"); inp.type = "password"; inp.autocomplete = "off"; inp.spellcheck = false;
    inp.placeholder = "Canvas access token";
    const btn = el("button", "mini", "Save token");
    btn.onclick = async () => {
      btn.disabled = true;
      let r = null;
      try { r = await within(api().school_canvas_token(inp.value), 30000, null); } catch (e) { r = null; }
      btn.disabled = false; inp.value = "";
      setupNote(box, r ? r.message : "That took too long. Try again.", r && r.ok ? "good" : "bad");
    };
    row.append(inp, btn);
  }

  let signInPoll = null;
  const SETUP_STEPS = {
    claude: async (box) => {
      box.append(el("div", "t2 wrap", "JARVIS thinks with your Claude account, the same one as the Claude app. It never asks for an API key."));
      const btn = el("button", "mini primary", "Sign in to Claude");
      const link = el("button", "mini", "Open the sign-in page"); link.style.display = "none";
      link.onclick = () => api().setup_open_sign_in();
      box.append(btn, link);
      const paint = (c) => {
        if (!c) return;
        if (c.signed_in) { setupNote(box, "Signed in to Claude" + (c.email ? " as " + c.email : "") + ".", "good"); btn.style.display = "none"; link.style.display = "none"; return true; }
        if (!c.installed) { setupNote(box, "The Claude engine is missing. Install JARVIS again from the release page.", "bad"); btn.style.display = "none"; return true; }
        if (c.running) { setupNote(box, "A browser page is open: sign in there and approve. This page updates by itself."); link.style.display = c.link ? "" : "none"; }
        else setupNote(box, "Not signed in yet.");
        return false;
      };
      paint(await api().setup_claude());
      btn.onclick = async () => {
        const r = await api().setup_sign_in();
        if (r && r.error) { setupNote(box, r.error, "bad"); return; }
        clearInterval(signInPoll);
        let tries = 0;
        signInPoll = setInterval(async () => {
          tries += 1;
          const c = await api().setup_claude();
          if (paint(c) || tries > 120 || panel !== "setup") clearInterval(signInPoll);
          if (c && c.signed_in && panel === "setup") setupMark("claude", "done");
        }, 2000);
      };
    },
    voice: async (box) => {
      box.append(el("div", "t2 wrap", "Ryan (British) is JARVIS's voice unless you pick another. Press play to hear one; more choices are in Settings > Voice."));
      let d = null;
      try { d = await api().voice_options(); } catch (e) { d = null; }
      ((d && d.voices) || []).filter((v) => v.ready).slice(0, 6).forEach((v) => {
        const r = el("div", "row" + (v.key === d.current ? " sel" : ""));
        const play = el("button", "mini"); play.innerHTML = icon("play"); play.title = "Hear it";
        play.onclick = (e) => { e.stopPropagation(); api().preview_voice(v.key); };
        const tx = el("div", "txt"); tx.append(el("div", "t1", v.label), el("div", "t2", v.note || ""));
        r.append(play, tx, el("span", "chip" + (v.key === d.current ? " done" : ""), v.key === d.current ? "Selected" : "Use"));
        r.onclick = async () => { await setPref("voice", v.key); toast(v.label + " it is."); renderPanel(); };
        box.append(r);
      });
    },
    mic: (box) => {
      box.append(el("div", "t2 wrap", "Press the button, then say something for three seconds. JARVIS only listens while you test; nothing is kept."));
      const btn = el("button", "mini primary", "Test the microphone");
      btn.onclick = async () => {
        btn.disabled = true; setupNote(box, "Listening... say something.");
        let r = null;
        try { r = await within(api().setup_mic_test(), 15000, null); } catch (e) { r = null; }
        btn.disabled = false;
        if (!r) { setupNote(box, "The test didn't finish. Try again.", "bad"); return; }
        setupNote(box, r.message, r.heard ? "good" : "bad");
      };
      box.append(btn);
    },
    phone: (box) => {
      box.append(el("div", "t2 wrap", "Use JARVIS from your phone: switch it on, then press Pair a phone and scan the code with your phone's camera."));
      const pb = el("div", "phone-box"); box.append(pb);
      drawPhone(pb);
    },
    calendar: (box) => drawSchool(box),
    email: (box) => {
      box.append(el("div", "t2 wrap", "JARVIS reads and drafts email through the Gmail connection in your Claude app. First connect Gmail there (Claude app > Settings > Connectors), then press the button. JARVIS always asks before it sends anything."));
      const btn = el("button", "mini primary", "Use my Gmail");
      btn.onclick = async () => { const r = await api().setup_email(true); setupNote(box, r.message, r.on ? "good" : ""); };
      box.append(btn);
    },
  };

  // ------------------------------------------------------------------ Report a problem (jarvis/report.py)
  // You read the whole report first; it goes on your clipboard and GitHub's bug form opens. You paste
  // it and press Submit yourself: JARVIS sends nothing.
  async function copyText(text) {
    try { await navigator.clipboard.writeText(text); return true; } catch (e) { /* try the old way */ }
    const ta = el("textarea"); ta.value = text; ta.style.cssText = "position:fixed;left:-9999px;top:0";
    document.body.append(ta); ta.select();
    let ok = false; try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
    ta.remove(); return ok;
  }
  async function reportProblem() {
    let r = null;
    try { r = await within(api().report_preview(), 8000, null); } catch (e) { r = null; }
    if (!r) { toast("Couldn't put the report together."); return; }
    const wrap = el("div"); wrap.id = "reportModal";
    wrap.style.cssText = "position:fixed;inset:0;z-index:62;display:grid;place-items:center;background:rgba(1,4,7,.6);backdrop-filter:blur(6px)";
    const box = el("div", "dialog"); box.style.width = "min(720px, 92vw)";
    const note = el("p", null, "Read it first: GitHub issues are public. Links, emails, phone numbers and your user folder are hidden already; " +
      "delete anything else you don't want to share. Copy and open GitHub puts it on your clipboard and opens the bug form: " +
      "describe what happened, paste this into \"Error message\", and press Submit yourself.");
    const ta = el("textarea"); ta.value = r.text; ta.spellcheck = false;
    ta.style.cssText = "width:100%;height:46vh;resize:vertical;margin:0 0 16px;padding:10px;border-radius:10px;border:1px solid var(--line);" +
      "background:rgba(0,0,0,.35);color:var(--text);font:12px/1.45 var(--mono);user-select:text";
    const btns = el("div", "btns");
    const no = el("button", "btn", "Cancel"), go = el("button", "btn", "Copy and open GitHub");
    no.onclick = () => wrap.remove();
    go.onclick = async () => {
      const copied = await copyText(ta.value);
      try { await api().report_open(); } catch (e) { /* the page can still be opened by hand */ }
      wrap.remove();
      toast(copied ? "Copied. Paste it into the bug form on GitHub." : "Couldn't copy: select the text, copy it, and paste it on GitHub.");
    };
    btns.append(no, go);
    box.append(el("h3", null, "Report a problem"), note, ta, btns);
    wrap.append(box); document.body.append(wrap);
    ta.focus();
  }

  // ------------------------------------------------------------------ updates (jarvis/updates.py)
  // A card when a new JARVIS is out. Installing only ever happens on a click and a yes.
  let updateShown = null;
  async function loadUpdate() {
    let info = null;
    try { info = await within(api().update_info(), 5000, null); } catch (e) { info = null; }
    showUpdate(info && info.update ? info : null);
  }
  function showUpdate(info) {
    const v = info ? info.update.version : null;
    if (v === updateShown) return;
    const old = $("updateBar"); if (old) old.remove();
    updateShown = v;
    if (!info) return;
    const u = info.update;
    const bar = el("div", "update-bar"); bar.id = "updateBar";
    const tx = el("div", "txt");
    tx.append(el("div", "t1", "JARVIS " + u.version + " is out"), el("div", "t2", u.title || ""));
    if (u.notes) tx.title = u.notes;
    const go = el("button", "mini", info.kind === "zip" ? "Get it" : "Update now");
    const later = el("button", "mini", "Later");
    go.onclick = () => installUpdate(info);
    later.onclick = async () => { try { await api().update_dismiss(); } catch (e) { /* hide it anyway */ } showUpdate(null); };
    bar.append(tx, go, later);
    document.body.append(bar);
  }
  async function installUpdate(info) {
    const u = info.update, git = info.kind === "git", inst = info.kind === "installer";
    const notes = (u.notes || "").replace(/\s+/g, " ").slice(0, inst ? 600 : 280);
    const ok = await confirmBox("Install JARVIS " + u.version + "?",
      (notes ? "What's new: " + notes + " " : "") + (git
        ? "JARVIS downloads it from GitHub. Your settings stay as they are."
        : inst
        ? "JARVIS downloads the new installer from GitHub and checks it. This version is kept: if the new one doesn't start, JARVIS goes back to it by itself. Your settings stay as they are."
        : "This copy was downloaded as a ZIP, so the release page opens for you to download it."),
      git || inst ? "Install" : "Open page");
    if (!ok) return;
    if (git || inst) toast(inst ? "Downloading the update. This can take a few minutes..." : "Downloading the update...");
    let r;
    try { r = await api().update_now(); } catch (e) { r = { ok: false, message: "The update didn't run." }; }
    if (r.message) toast(r.message);
    if (r.opened) return;
    if (r.ok && r.restart) {
      showUpdate(null);
      if (await confirmBox("Restart JARVIS now?", r.installer
        ? "JARVIS closes, installs the update, and opens again. It takes a minute or two. If the new version doesn't start, the one you have now comes back."
        : "The update is installed. JARVIS closes and opens again with it.", "Restart")) {
        const done = await api().update_restart();
        if (done && !done.ok && done.message) toast(done.message);
      }
    }
  }
  async function checkUpdateNow() {
    toast("Checking GitHub...");
    let info = null;
    try { info = await within(api().update_check_now(), 15000, null); } catch (e) { info = null; }
    if (!info) { toast("Couldn't reach GitHub. Try again later."); return; }
    updateShown = null;
    if (info.update) showUpdate(info);
    else { showUpdate(null); toast("You have the newest JARVIS (" + info.current + ")."); }
  }

  // No link to JARVIS at all: say so on the launch screen instead of waiting silently.
  function noLink() {
    if (started) return;
    const box = document.createElement("div");
    box.id = "noLink";
    box.style.cssText = "position:fixed;left:50%;bottom:8%;transform:translateX(-50%);max-width:640px;" +
      "padding:14px 18px;border:1px solid #f0a020;border-radius:10px;background:#120c02;color:#ffd590;" +
      "font:14px/1.5 system-ui,sans-serif;text-align:center;z-index:99";
    box.textContent = "This window can't reach JARVIS. Close JARVIS and start it again. If it keeps " +
      "happening, send the file jarvis.log from the .jarvis/logs folder in your home folder.";
    document.body.appendChild(box);
  }

  if (window.pywebview && window.pywebview.api) start();
  else {
    window.addEventListener("pywebviewready", start, { once: true });
    setTimeout(noLink, 20000);
  }
})();
