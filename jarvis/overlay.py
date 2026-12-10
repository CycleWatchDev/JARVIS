"""'Show me' mode: JARVIS draws on top of your screen to point at things.

A see-through window covers the screen JARVIS last looked at (look_at_screen) and draws glowing
rings, numbered when there are several, each with a short label. It only shows: every click goes
straight through it to the app underneath, it never takes focus, and it's left out of screen
captures, so JARVIS's next look at the screen doesn't see its own marks. Marks fade after a few
seconds.

Tk runs in its own thread (like the splash), fed by a queue. On a Mac, Tk can't run outside the main
thread, so the marks are small native windows instead (jarvis/platform/mac_overlay.py).
"""
from __future__ import annotations

import queue
import sys
import threading
import time

KEY = "#010203"                 # the see-through colour
CYAN, AMBER, INK = "#4fd1ff", "#ffb85c", "#e8faff"
PANEL = "#06131c"
DEFAULT_SECONDS, MAX_SECONDS = 15, 60
MAX_MARKS = 6
MAX_LABEL = 60


def to_screen(mark: dict, picture: tuple[int, int], bbox: tuple[int, int, int, int]) -> dict:
    """A mark in the picture's pixels -> real screen pixels, relative to the monitor's corner."""
    pw, ph = picture
    left, top, right, bottom = bbox
    sx, sy = (right - left) / max(pw, 1), (bottom - top) / max(ph, 1)
    x = min(max(float(mark.get("x", 0)), 0), pw)
    y = min(max(float(mark.get("y", 0)), 0), ph)
    w = min(max(float(mark.get("w") or 0), 0), pw)
    h = min(max(float(mark.get("h") or 0), 0), ph)
    label = " ".join(str(mark.get("label") or "").split())[:MAX_LABEL]
    return {"x": round(x * sx), "y": round(y * sy), "w": round(w * sx), "h": round(h * sy), "label": label}


class Overlay:
    def __init__(self):
        self._q: queue.Queue = queue.Queue()
        self._thread: threading.Thread | None = None
        self.shown_until = 0.0
        self._mac = None                  # the Mac's marks, made when first needed (mac())

    # --- called from any thread ---------------------------------------------------------------
    def mac(self):
        """The Mac's marks (jarvis.platform.mac_overlay): small native windows made on the main thread.
        Tk can't be used there: a Tk thread kills the app on a Mac."""
        if self._mac is None:
            from .platform.mac_overlay import MacOverlay
            self._mac = MacOverlay()
        return self._mac

    def available(self) -> bool:
        """Can marks be drawn now? On a Mac: once the JARVIS app is running, with PyObjC."""
        if sys.platform == "darwin":
            return self.mac().available()
        return True

    def show(self, bbox: tuple[int, int, int, int], marks: list[dict], seconds: float = DEFAULT_SECONDS) -> None:
        seconds = max(3.0, min(float(seconds or DEFAULT_SECONDS), MAX_SECONDS))
        if sys.platform == "darwin":
            if self.mac().available():
                self.shown_until = time.time() + seconds
                self.mac().show(bbox, marks[:MAX_MARKS], seconds)
            return
        self.shown_until = time.time() + seconds
        self._start()
        self._q.put(("show", bbox, marks[:MAX_MARKS], seconds))

    def hand(self, points, connections) -> None:
        """The gesture hand outline (HandOutline); None hides it."""
        if sys.platform == "darwin":
            self.mac().hand(points, connections)       # one small AppKit window (mac_overlay.py)
            return
        if points is not None:
            self._start()
        if self._thread is not None:
            self._q.put(("hand", points, connections))

    def clear(self) -> bool:
        """Removes the marks; True if some were showing."""
        was = time.time() < self.shown_until
        self.shown_until = 0.0
        if sys.platform == "darwin":
            return self.mac().clear() or was
        if self._thread is not None:
            self._q.put(("clear",))
        return was

    # --- the Tk thread ------------------------------------------------------------------------
    def _start(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, name="jarvis-overlay", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        import gc
        import tkinter as tk
        root = None
        try:
            root = tk.Tk()
            root.withdraw()
            root.overrideredirect(True)
            root.attributes("-topmost", True)
            root.configure(bg=KEY)
            try:
                root.attributes("-transparentcolor", KEY)
            except tk.TclError:
                pass
            canvas = tk.Canvas(root, bg=KEY, highlightthickness=0, bd=0)
            canvas.pack(fill="both", expand=True)
            state = {"marks": [], "until": 0.0, "t0": 0.0, "styled": False,
                     "s": max(1.0, root.winfo_fpixels("1i") / 96)}   # 2.0 at 200% display scaling

            def style() -> None:
                if state["styled"] or sys.platform != "win32":
                    return
                state["styled"] = True
                import ctypes
                user32 = ctypes.windll.user32
                hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
                GWL_EXSTYLE = -20
                WS_EX_LAYERED, WS_EX_TRANSPARENT = 0x80000, 0x20
                WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE, WS_EX_TOPMOST = 0x80, 0x8000000, 0x8
                ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_LAYERED | WS_EX_TRANSPARENT
                                      | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST)

            def draw() -> None:
                canvas.delete("all")
                pulse = (time.time() - state["t0"]) * 2.2
                many = len(state["marks"]) > 1
                s = state["s"]
                for i, m in enumerate(state["marks"], 1):
                    x, y, w, h = m["x"], m["y"], m["w"], m["h"]
                    grow = (4 + 5 * abs(((pulse + i * 0.3) % 2) - 1)) * s
                    if w > 8 and h > 8:              # a box around a region
                        x0, y0, x1, y1 = x - w / 2, y - h / 2, x + w / 2, y + h / 2
                        for k, c in ((grow + 5 * s, "#0b4f66"), (grow, CYAN)):
                            canvas.create_rectangle(x0 - k, y0 - k, x1 + k, y1 + k, outline=c, width=3 * s)
                        lx, ly = x1 + grow + 12 * s, y0
                    else:                            # a ring around a point
                        r = 24 * s + grow
                        o = 6 * s
                        canvas.create_oval(x - r - o, y - r - o, x + r + o, y + r + o, outline="#0b4f66", width=3 * s)
                        canvas.create_oval(x - r, y - r, x + r, y + r, outline=CYAN, width=3 * s)
                        canvas.create_oval(x - 4 * s, y - 4 * s, x + 4 * s, y + 4 * s, fill=CYAN, outline="")
                        lx, ly = x + r + 16 * s, y - 13 * s
                    text = (f"{i}  " if many else "") + m["label"]
                    if text.strip():
                        width = canvas.winfo_width() or 2000
                        t = canvas.create_text(lx + 12 * s, ly + 13 * s, text=text, fill=INK, anchor="w",
                                               font=("Segoe UI", 12, "bold"))
                        bx0, by0, bx1, by1 = canvas.bbox(t)
                        if bx1 + 12 * s > width:          # no room on the right: put it on the left
                            canvas.delete(t)
                            rx = x - (w / 2 if w > 8 else 24 * s + grow) - 28 * s
                            t = canvas.create_text(rx, ly + 13 * s, text=text, fill=INK, anchor="e",
                                                   font=("Segoe UI", 12, "bold"))
                            bx0, by0, bx1, by1 = canvas.bbox(t)
                        box = canvas.create_rectangle(bx0 - 10 * s, by0 - 5 * s, bx1 + 10 * s, by1 + 5 * s,
                                                      fill=PANEL, outline=AMBER if many else CYAN, width=2 * s)
                        canvas.tag_lower(box, t)

            hand = {"win": None, "canvas": None, "shown": False, "pts": None, "conn": ()}

            def hand_draw() -> None:
                pts = hand["pts"]
                box = outline_box(pts)
                if box is None:
                    if hand["shown"]:
                        hand["canvas"].delete("all")
                        hand["win"].withdraw()
                        hand["shown"] = False
                    return
                if hand["win"] is None:
                    win = tk.Toplevel(root)
                    win.withdraw()
                    win.overrideredirect(True)
                    win.configure(bg=KEY)
                    try:
                        win.attributes("-transparentcolor", KEY)
                    except tk.TclError:
                        pass
                    c = tk.Canvas(win, bg=KEY, highlightthickness=0, bd=0)
                    c.pack(fill="both", expand=True)
                    hand.update(win=win, canvas=c)
                win, c = hand["win"], hand["canvas"]
                left, top, w, h = box
                win.geometry(f"{w}x{h}+{left}+{top}")
                c.delete("all")
                loc = [(x - left, y - top) for x, y in pts]
                for a, b in hand["conn"]:
                    if a < len(loc) and b < len(loc):
                        c.create_line(*loc[a], *loc[b], fill="#2f8fb0", width=2)
                for i, (x, y) in enumerate(loc):
                    r = 4 if i in (4, 8) else 2
                    c.create_oval(x - r, y - r, x + r, y + r, fill=CYAN if i in (4, 8) else "#2f8fb0", outline="")
                if not hand["shown"]:
                    win.deiconify()
                    _click_through(win)
                    win.attributes("-topmost", True)
                    hand["shown"] = True

            def tick() -> None:
                try:
                    while True:
                        msg = self._q.get_nowait()
                        if msg[0] == "hand":
                            hand["pts"], hand["conn"] = msg[1], msg[2]
                            continue
                        if msg[0] == "show":
                            _, (left, top, right, bottom), marks, seconds = msg
                            root.geometry(f"{right - left}x{bottom - top}+{left}+{top}")
                            state.update(marks=marks, until=time.time() + seconds, t0=time.time())
                            root.deiconify()
                            style()
                            root.attributes("-topmost", True)
                            root.lift()
                        elif msg[0] == "clear":
                            state["until"] = 0.0
                except queue.Empty:
                    pass
                if state["marks"] and time.time() < state["until"]:
                    draw()
                elif state["marks"]:
                    state["marks"] = []
                    canvas.delete("all")
                    root.withdraw()
                try:
                    hand_draw()
                except tk.TclError:
                    pass
                root.after(50, tick)

            root.after(50, tick)
            root.mainloop()
        except Exception:
            pass
        finally:
            root = None
            gc.collect()                       # Tk objects must go away in this thread



def _click_through(root) -> None:
    """Layered, click-through, never focused, kept on top: the same styles as the marks."""
    if sys.platform != "win32":
        return
    import ctypes
    user32 = ctypes.windll.user32
    hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
    ex = user32.GetWindowLongW(hwnd, -20)
    user32.SetWindowLongW(hwnd, -20, ex | 0x80000 | 0x20 | 0x80 | 0x8000000 | 0x8)


def outline_box(points, pad: int = 24) -> tuple[int, int, int, int] | None:
    """(left, top, width, height) of a window just big enough for the hand, or None."""
    if not points:
        return None
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    left, top = int(min(xs)) - pad, int(min(ys)) - pad
    w, h = int(max(xs)) - left + pad, int(max(ys)) - top + pad
    if w <= 0 or h <= 0 or w > 4000 or h > 4000:
        return None
    return left, top, w, h


class HandOutline:
    """Gestures: a faint outline of the tracked hand, drawn where the pointer is going.

    A small extra window of the overlay's own Tk thread (one Tk for all drawing, never torn down: a
    second Tk in its own thread crashed Tcl when it shut down). Sized and moved to fit just the hand,
    never full-screen; see-through, click-through, never focused. update(points) from any thread;
    None hides it."""

    def __init__(self, connections=(), overlay=None):
        self.connections = tuple(connections)
        self.overlay = overlay
        self._last = None

    def update(self, points) -> None:
        pts = [(int(x), int(y)) for x, y in points] if points else None
        if pts is None and self._last is None:
            return                                     # nothing showing, nothing to hide
        self._last = pts
        (self.overlay or OVERLAY).hand(pts, self.connections)


OVERLAY = Overlay()
