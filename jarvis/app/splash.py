"""The splash that appears the moment the JARVIS icon is clicked, so there's never a blank wait
(and no reason to click twice). It closes itself as soon as the app's own page has loaded.

Tk, in its own thread: it's quick to load and has nothing to do with the app's window."""
from __future__ import annotations

import sys
import threading

BG, CYAN, DIM = "#020508", "#4fd1ff", "#5d7c8c"
MAX_SECONDS = 90                    # never outstays a start-up that went wrong

_done = threading.Event()
_thread: threading.Thread | None = None


def show() -> None:
    global _thread
    if sys.platform == "darwin":
        return          # Tk outside the main thread kills the app on a Mac; the app window comes up soon
    if _thread is not None:
        return
    _done.clear()
    _thread = threading.Thread(target=_run, name="jarvis-splash", daemon=True)
    _thread.start()


def close() -> None:
    _done.set()


def _run() -> None:
    try:
        import time
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.configure(bg=BG, highlightthickness=1, highlightbackground="#1b4a5c")
        # the same size whether or not the process is DPI-aware yet (pywebview sets that later)
        f = max(1.0, root.winfo_fpixels("1i") / 96)
        w, h = int(420 * f), int(290 * f)
        x = (root.winfo_screenwidth() - w) // 2
        y = (root.winfo_screenheight() - h) // 2
        root.geometry(f"{w}x{h}+{x}+{y}")
        try:
            from PIL import ImageTk
            from .icon import draw
            img = ImageTk.PhotoImage(draw(int(120 * f)))
            tk.Label(root, image=img, bg=BG, bd=0).pack(pady=(int(34 * f), int(12 * f)))
            root._img = img                                     # keep a reference
        except Exception:
            pass
        tk.Label(root, text="J . A . R . V . I . S .", fg=CYAN, bg=BG,
                 font=("Segoe UI Semibold", 15)).pack()
        status = tk.Label(root, text="Starting", fg=DIM, bg=BG, font=("Segoe UI", 10))
        status.pack(pady=(int(6 * f), 0))
        root.deiconify()
        start = time.monotonic()

        def tick(n=0):
            if _done.is_set() or time.monotonic() - start > MAX_SECONDS:
                root.destroy()
                return
            status.config(text="Starting" + "." * (n // 4 % 4))
            root.after(100, tick, n + 1)
        tick()
        root.mainloop()
    except Exception:
        pass                                                    # a splash is never worth a crash
    finally:
        # Tk must be cleaned up by the thread that made it, or Python crashes on exit
        # ("Tcl_AsyncDelete: async handler deleted by the wrong thread").
        import gc
        root = status = tick = None                             # noqa: F841
        gc.collect()
