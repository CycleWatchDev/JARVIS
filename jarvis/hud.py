"""A small always-on-top heads-up display: an animated ring that shows what JARVIS is doing,
the last thing said, and a box to type to JARVIS instead of talking. Drag it anywhere.

Its x only hides it: JARVIS keeps listening and reminding, and the HUD comes back by itself the next
time JARVIS hears "Hey Jarvis" (or Ctrl+Alt+J, or the page's Talk button). Shutting JARVIS down is on
the right-click menu and asks first, so it can't happen by accident."""
from __future__ import annotations

import math
import queue
import time

COLORS = {
    "idle": "#1f6f8b", "listening": "#4fd1ff", "thinking": "#ffb347",
    "speaking": "#7df9ff", "confirm": "#ff6b6b", "offline": "#555555",
}
LABELS = {
    "idle": "Standing by - say \"Hey Jarvis\" or press Ctrl+Alt+J",
    "listening": "Listening...", "thinking": "Working on it...", "speaking": "",
    "confirm": "Waiting for your yes or no", "offline": "Offline",
}

WAKES = ("listening", "thinking", "speaking", "confirm")   # states that bring a hidden HUD back


class HUD:
    def __init__(self, on_submit=None, title: str = "J.A.R.V.I.S.", on_stop=None):
        import tkinter as tk

        self.tk = tk
        self.q: queue.Queue = queue.Queue()
        self.state, self.line, self.level = "idle", "", 0.0
        self.on_submit = on_submit
        self.on_stop = on_stop
        r = self.root = tk.Tk()
        r.title(title)
        r.overrideredirect(True)
        r.attributes("-topmost", True)
        try:
            r.attributes("-alpha", 0.93)
        except tk.TclError:
            pass
        w, h = 380, 150
        r.geometry(f"{w}x{h}+{r.winfo_screenwidth() - w - 24}+{r.winfo_screenheight() - h - 72}")
        r.configure(bg="#05080c")
        self.c = tk.Canvas(r, width=110, height=110, bg="#05080c", highlightthickness=0)
        self.c.place(x=8, y=8)
        tk.Label(r, text=title, fg="#4fd1ff", bg="#05080c", font=("Segoe UI Semibold", 11)).place(x=124, y=8)
        self.status = tk.Label(r, text=LABELS["idle"], fg="#9fdcf0", bg="#05080c", font=("Segoe UI", 9),
                               wraplength=245, justify="left", anchor="w")
        self.status.place(x=124, y=32, width=248, height=70)
        self.act = tk.Label(r, text="", fg="#ffb347", bg="#05080c", font=("Consolas", 8), anchor="w")
        self.act.place(x=124, y=94, width=248, height=14)
        self.levels = [0.0] * 48
        self.entry = tk.Entry(r, bg="#0b141c", fg="#d8f6ff", insertbackground="#4fd1ff", relief="flat",
                              font=("Segoe UI", 10))
        self.entry.place(x=124, y=110, width=200, height=26)
        self.entry.bind("<Escape>", lambda e: self.stop_task())
        self.entry.insert(0, "Type to JARVIS...")
        self.entry.bind("<FocusIn>", lambda e: self.entry.delete(0, "end") if self.entry.get().startswith("Type to") else None)
        self.entry.bind("<Return>", self._submit)
        self.stop_btn = tk.Button(r, text="Stop", command=self.stop_task, bg="#2a0f12", fg="#ff8a8a",
                                  relief="flat", activebackground="#3a1418", bd=0, font=("Segoe UI", 9))
        self.stop_btn.place(x=330, y=110, width=44, height=26)
        tk.Button(r, text="x", command=self.hide, bg="#05080c", fg="#557", relief="flat",
                  activebackground="#05080c", bd=0).place(x=352, y=4, width=22, height=20)
        self.menu = tk.Menu(r, tearoff=0)
        self.menu.add_command(label="Stop what JARVIS is doing", command=self.stop_task)
        self.menu.add_command(label="Hide (JARVIS keeps listening)", command=self.hide)
        self.menu.add_separator()
        self.menu.add_command(label="Shut down JARVIS...", command=self.ask_shutdown)
        for wdg in (r, self.c):
            wdg.bind("<ButtonPress-1>", self._start_drag)
            wdg.bind("<B1-Motion>", self._drag)
            wdg.bind("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root))
        self._t0 = time.time()
        self.closed = self.hidden = False
        self.stop_reason = ""
        self._tick()

    # thread-safe API -------------------------------------------------------------
    def set(self, state: str, line: str = "") -> None:
        self.q.put(("state", state, line))

    def set_level(self, level: float) -> None:
        self.level = max(0.0, min(1.0, level * 8))

    def activity(self, text: str) -> None:
        self.q.put(("activity", text, ""))

    def run(self) -> None:
        self.root.mainloop()

    def stop_task(self) -> None:
        """Stop: ends the request JARVIS is working on (it says "Stopped."). JARVIS keeps running."""
        if self.on_stop:
            self.on_stop()

    def hide(self) -> None:
        """The x: out of the way, still running. Comes back when JARVIS is woken."""
        self.hidden = True
        try:
            self.root.withdraw()
        except Exception:
            pass
        print('(HUD hidden. JARVIS is still running: say "Hey Jarvis" or press Ctrl+Alt+J to bring it back.)')

    def show(self) -> None:
        self.hidden = False
        try:
            self.root.deiconify()
            self.root.attributes("-topmost", True)
        except Exception:
            pass

    def ask_shutdown(self) -> None:
        from tkinter import messagebox
        if messagebox.askyesno("Shut down JARVIS?", "Shut JARVIS down? It won't listen or remind you until "
                               "you start it again with Start JARVIS.", parent=self.root, default="no"):
            self.stop_reason = "shut down from the HUD"
            self.close()

    def close(self) -> None:
        self.closed = True
        try:
            self.root.destroy()
        except Exception:
            pass

    # internals ---------------------------------------------------------------------
    def _submit(self, _e=None):
        text = self.entry.get().strip()
        if text and self.on_submit:
            self.entry.delete(0, "end")
            self.on_submit(text)

    def _start_drag(self, e):
        self._dx, self._dy = e.x, e.y

    def _drag(self, e):
        self.root.geometry(f"+{self.root.winfo_x() + e.x - self._dx}+{self.root.winfo_y() + e.y - self._dy}")

    def _tick(self):
        try:
            while True:
                kind, state, line = self.q.get_nowait()
                if kind == "activity":
                    self.act.config(text=("> " + state)[:46] if state else "")
                    continue
                if state == "speaking" and self.state == "speaking":
                    self.line = (self.line + line)[-220:]
                else:
                    self.line = line
                self.state = state
                if self.hidden and state in WAKES:
                    self.show()
                label = LABELS.get(state, "")
                self.status.config(text=(self.line.strip() or label) if state in ("speaking", "thinking", "confirm")
                                   else (label + (f"\n{line}" if line else "")))
        except queue.Empty:
            pass
        self._draw()
        if not self.closed:
            self.root.after(33, self._tick)

    def _draw(self):
        c, t = self.c, time.time() - self._t0
        col = COLORS.get(self.state, "#4fd1ff")
        c.delete("all")
        cx = cy = 55
        pulse = 0.5 + 0.5 * math.sin(t * (6 if self.state == "listening" else 2))
        lvl = self.level if self.state in ("speaking", "listening") else 0
        # outer ring
        c.create_oval(6, 6, 104, 104, outline=col, width=2)
        # rotating arc segments
        spin = t * (220 if self.state == "thinking" else 40)
        for i in range(3):
            start = (spin + i * 120) % 360
            c.create_arc(14, 14, 96, 96, start=start, extent=70, style="arc", outline=col, width=4)
        # voice-reactive visualizer bars around the ring
        self.levels = self.levels[1:] + [lvl]
        n = len(self.levels)
        for i, v in enumerate(self.levels):
            ang = 2 * math.pi * i / n - math.pi / 2
            r1, r2 = 41, 41 + 3 + 11 * v * (0.6 + 0.4 * math.sin(i * 1.7 + t * 9))
            c.create_line(cx + r1 * math.cos(ang), cy + r1 * math.sin(ang),
                          cx + r2 * math.cos(ang), cy + r2 * math.sin(ang), fill=col, width=2)
        # core: grows with voice level
        r = 16 + 10 * lvl + 3 * pulse
        c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=col, outline="")
        c.create_oval(cx - r * 0.5, cy - r * 0.5, cx + r * 0.5, cy + r * 0.5, fill="#e8fdff", outline="")
