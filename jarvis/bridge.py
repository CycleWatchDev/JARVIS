"""The link between the Claude app and the JARVIS running on this laptop.

The JARVIS page in the Claude app (its Computer button and Phone panel) calls the small `jarvis` MCP
server (laptop_mcp.py). That server has no powers of its own: it passes the request down a private
Windows pipe to the running JARVIS, which does it with its own agent, its own safety policy and its
own yes/no on the laptop, exactly as if the user had typed it into the HUD.

  BridgeHost   runs inside `python -m jarvis voice`; answers "status", "run_task" and "listen".
  call()       used by laptop_mcp.py; returns None when JARVIS isn't running.

The pipe needs a key that only the running JARVIS and this user's account can read (bridge.json in
the user's own folder; a new key every start). Nothing here reads settings.cfg.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import secrets
import sys
import tempfile
import threading
from multiprocessing.connection import AuthenticationError, Client, Listener
from pathlib import Path

log = logging.getLogger(__name__)

MAX_TASK = 500                      # characters; the page's contract
MAX_MESSAGE = 16 * 1024             # bytes on the pipe, either way
CLAUDE_APP_NOTE = ("\n(Typed in the Claude app on this laptop, not spoken. Reply in plain text, one or "
                   "two short sentences: what you did, or why it wasn't done.)")
FROM_APP = " (asked from the Claude app)"


def bridge_file() -> Path:
    """Where the running JARVIS leaves the pipe's address and key. Fixed (not in settings.cfg), so the
    Claude app's server finds it without reading any settings."""
    return Path(os.environ.get("JARVIS_BRIDGE_FILE") or Path.home() / ".jarvis" / "bridge.json")


def clean_task(task: object) -> tuple[str, str | None]:
    """(task, problem). The task as one tidy line; problem is a plain sentence when it can't be used."""
    if not isinstance(task, str):
        return "", "The task has to be plain text."
    t = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", task)
    t = re.sub(r"\s+", " ", t).strip()
    if not t:
        return "", "Tell JARVIS what to do first."
    if len(t) > MAX_TASK:
        return "", f"That task is too long for JARVIS: keep it under {MAX_TASK} characters."
    return t, None


def plain(text: str, limit: int = 800) -> str:
    """The reply as plain text for the page: no markdown, no links or secrets, not too long."""
    from .privacy import redact
    s = re.sub(r"```.*?```", " ", text or "", flags=re.S)
    s = re.sub(r"(?m)^\s*(?:[#>]+|[-*] )\s*", "", s)       # headings, quotes, bullets
    s = re.sub(r"[*`]+|(?<!\w)_+|_+(?!\w)", "", s)         # bold, italics, code (not snake_case)
    s = re.sub(r"\s+", " ", redact(s)).strip()
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "\u2026"


# ---------------------------------------------------------------------------
# Claude app side
# ---------------------------------------------------------------------------

def call(request: dict, timeout: float = 10.0, path: Path | None = None) -> dict | None:
    """Send one request to the running JARVIS and wait for its answer. None = JARVIS isn't running
    (no bridge file, or nobody at the other end of the pipe). TimeoutError = no answer in time;
    EOFError = JARVIS went away mid-request."""
    try:
        info = json.loads((path or bridge_file()).read_text(encoding="utf-8"))
        address, key = info["address"], bytes.fromhex(info["key"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    try:
        conn = Client(address, authkey=key)
    except (OSError, EOFError, AuthenticationError):
        return None                      # a file left behind by a JARVIS that crashed
    with conn:
        conn.send_bytes(json.dumps(request).encode("utf-8"))
        if not conn.poll(timeout):
            raise TimeoutError("JARVIS didn't answer in time")
        return json.loads(conn.recv_bytes(MAX_MESSAGE).decode("utf-8"))


# ---------------------------------------------------------------------------
# JARVIS side
# ---------------------------------------------------------------------------

class Source:
    """Where a task came from, if not the Claude app: how it's labelled on the laptop, the note added
    for JARVIS, and (for the phone) who answers its "Shall I?" questions instead of the laptop."""

    def __init__(self, label: str, note: str, ask=None):
        self.label, self.note, self.ask = label, note, ask


class _Watch:
    """While one Claude app (or phone) task runs: tag every laptop question with where it came from,
    or send it to `asker` instead, and note any 'no' and any refusal by the safety policy, so the
    page hears ok=false."""

    def __init__(self, jarvis, asker=None):
        self.jarvis, self.declined, self.refused = jarvis, [], []
        self.asker = asker
        self._undo = []

    def _patch(self, obj, name, fn):
        had = name in vars(obj)
        old = vars(obj).get(name)
        setattr(obj, name, fn)
        self._undo.append(lambda: setattr(obj, name, old) if had else delattr(obj, name))

    def __enter__(self):
        from .policy import DENY
        confirmer, turn = self.jarvis.confirmer, self.jarvis.turn
        ask, decide = confirmer.ask, turn.decide

        async def tagged_ask(description: str) -> bool:
            ok = await (self.asker(description) if self.asker else ask(description + FROM_APP))
            if not ok:
                self.declined.append(description)
            return ok

        def watched_decide(tool, args):
            d = decide(tool, args)
            if d.action == DENY:
                self.refused.append(d.reason or "not permitted")
            return d

        self._patch(confirmer, "ask", tagged_ask)
        self._patch(turn, "decide", watched_decide)
        return self

    def __exit__(self, *exc):
        for undo in reversed(self._undo):
            undo()
        self._undo = []


class BridgeHost:
    """Inside the running JARVIS: listens on a private pipe for the Claude app's requests and runs
    them on JARVIS's own event loop, one at a time with voice and the HUD."""

    def __init__(self, jarvis, loop: asyncio.AbstractEventLoop, hud=None, path: Path | None = None,
                 ears=None):
        self.jarvis, self.loop, self.hud, self.ears = jarvis, loop, hud, ears
        self.path = path or bridge_file()
        self.address = getattr(jarvis, "address", "sir")
        self._key = secrets.token_bytes(32)
        self._listener: Listener | None = None
        self._stopping = threading.Event()
        self._running_task = False

    # --- lifecycle ---------------------------------------------------------
    def start(self) -> "BridgeHost":
        if sys.platform == "win32":
            address = rf"\\.\pipe\JARVIS-bridge-{secrets.token_hex(8)}"
        else:
            address = os.path.join(tempfile.mkdtemp(prefix="jarvis-bridge-"), "pipe")
        self._listener = Listener(address, authkey=self._key)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"address": self._listener.address, "key": self._key.hex(),
                                   "pid": os.getpid()}), encoding="utf-8")
        os.replace(tmp, self.path)
        threading.Thread(target=self._accept_loop, name="jarvis-bridge", daemon=True).start()
        return self

    def stop(self) -> None:
        if self._listener is None or self._stopping.is_set():
            return
        self._stopping.set()
        try:                             # only remove the file if it is still ours
            if json.loads(self.path.read_text(encoding="utf-8")).get("key") == self._key.hex():
                self.path.unlink()
        except (OSError, ValueError):
            pass
        # Wake the accept() so its thread can end. No authkey here: with one, Client waits for the
        # server's challenge, and if the accept thread has already left its loop nobody sends it,
        # so stop() (and JARVIS's shutdown) hung forever. A plain connect never waits for a reply.
        try:
            Client(self._listener.address).close()
        except Exception:
            pass
        try:
            self._listener.close()
        except Exception:
            pass

    def _accept_loop(self) -> None:
        while not self._stopping.is_set():
            try:
                conn = self._listener.accept()
            except AuthenticationError:
                if self._stopping.is_set():
                    return                # stop()'s own wake-up call
                log.warning("bridge: refused a connection with the wrong key")
                continue
            except (OSError, EOFError):
                if self._stopping.is_set():
                    return
                continue
            if self._stopping.is_set():
                conn.close()
                return
            threading.Thread(target=self._serve, args=(conn,), name="jarvis-bridge-request",
                             daemon=True).start()

    def _serve(self, conn) -> None:
        with conn:
            try:
                req = json.loads(conn.recv_bytes(MAX_MESSAGE).decode("utf-8"))
                reply = self.handle(req if isinstance(req, dict) else {})
                conn.send_bytes(json.dumps(reply).encode("utf-8"))
            except (OSError, EOFError, ValueError):
                pass                      # the Claude app hung up; a task already started carries on
            except Exception:
                log.exception("bridge request failed")

    # --- requests ----------------------------------------------------------
    @property
    def busy(self) -> bool:
        return self._running_task or bool(getattr(self.jarvis, "busy", False))

    def handle(self, req: dict) -> dict:
        op = req.get("op")
        if op == "status":
            return self.status()
        if op == "listen":
            return self.listen()
        if op == "run_task":
            fut = asyncio.run_coroutine_threadsafe(self.run_task(req.get("task")), self.loop)
            return fut.result()
        return {"ok": False, "summary": "JARVIS didn't understand that request."}

    def status(self) -> dict:
        busy = self.busy
        summary = ("JARVIS is running on the laptop and is busy with another request." if busy
                   else "JARVIS is running on the laptop.")
        return {"online": True, "busy": busy, "voice": self.can_hear, "summary": summary}

    @property
    def can_hear(self) -> bool:
        return self.ears is not None and not getattr(self.ears, "mic_blocked", False)

    def listen(self) -> dict:
        """The page's Talk button: start listening exactly as "Hey Jarvis" or Ctrl+Alt+J would. The
        words and the answer stay on the laptop (its own mic and voice); nothing else is done here."""
        if self.ears is None:
            return {"ok": False, "summary": "JARVIS can't hear on the laptop right now: its microphone "
                                            "isn't working."}
        if getattr(self.ears, "mic_blocked", False):
            if sys.platform == "darwin":
                return {"ok": False, "summary": "macOS is blocking the microphone. Turn it on in System "
                                                "Settings > Privacy & Security > Microphone."}
            return {"ok": False, "summary": "Windows is blocking the microphone. Turn it on in Settings > "
                                            "Privacy & security > Microphone."}
        if self.busy:
            return {"ok": False, "summary": "JARVIS is busy with another request on the laptop. "
                                            "Try again in a moment."}
        self.ears.wake.set()
        return {"ok": True, "summary": "JARVIS is listening on the laptop. Speak now."}

    async def run_task(self, task: object, quiet: bool = False, source: Source | None = None) -> dict:
        """quiet: asked by the JARVIS app itself (the Gmail summary). Same checks and confirmations;
        the reply keeps the task's own format and the request isn't shown as a conversation line.
        source: the phone (jarvis/companion.py): its label and note, and its own yes/no."""
        label = source.label if source else "Claude app"
        note = source.note if source else CLAUDE_APP_NOTE
        task, problem = clean_task(task)
        if problem:
            return {"ok": False, "summary": problem}
        if self.busy:
            return {"ok": False, "summary": "JARVIS is busy with another request on the laptop. "
                                            "Try again in a moment."}
        self._running_task = True
        j = self.jarvis
        try:
            from .resilience import online
            if not await asyncio.to_thread(online):
                return {"ok": False, "summary": "The laptop can't reach Claude right now (no internet), "
                                                "so nothing was done."}
            if getattr(j, "client", None) is None and not await j.reconnect():
                return {"ok": False, "summary": "JARVIS can't reach Claude at the moment, so nothing was "
                                                "done. Try again in a minute."}
            # a voice request may have started during the awaits above; checked again here, with no
            # await until ask() holds the lock, so its yes/no questions are never tagged as ours
            if getattr(j, "busy", False):
                return {"ok": False, "summary": "JARVIS is busy with another request on the laptop. "
                                                "Try again in a moment."}
            before = j.client
            if quiet:
                self._hud("thinking", "")
            else:
                print(f"\n{label}: {task}")
                self._hud("thinking", f"{label}: {task}")
            # the shared conversation (conversation.py): a phone line, a laptop line, or none (quiet)
            had_place = vars(j).get("place", None) if hasattr(j, "__dict__") else None
            try:
                j.place = "" if quiet else ("phone" if source is not None and source.label == "Phone" else "laptop")
            except Exception:
                pass
            try:
                with _Watch(j, asker=source.ask if source else None) as watch:
                    reply = await j.ask(task if quiet else task + note)
            finally:
                try:
                    j.place = had_place if had_place is not None else "laptop"
                except Exception:
                    pass
            if not quiet:
                print(f"JARVIS: {reply}")
            summary = reply.strip() if quiet else plain(reply)
            if j.client is not before:   # the brain failed mid-request and was restarted
                return {"ok": False, "summary": summary or "JARVIS lost its connection to Claude "
                                                           "part-way, so it may not be finished."}
            if watch.declined:
                where = "on your phone" if source else "on the laptop"
                return {"ok": False, "summary": summary or f"You said no {where}, {self.address}, "
                                                           "so it wasn't done."}
            if watch.refused:
                return {"ok": False, "summary": summary or plain(watch.refused[0])}
            return {"ok": bool(summary), "summary": summary or "JARVIS finished without saying anything."}
        except Exception as exc:
            from .privacy import redact
            log.warning("%s task failed: %s", label, redact(exc))
            return {"ok": False, "summary": "JARVIS hit a problem doing that, so it may not be done. "
                                            "The details are on the laptop."}
        finally:
            self._running_task = False
            self._hud("idle")

    def _hud(self, state: str, line: str = "") -> None:
        if self.hud is not None:
            try:
                self.hud.set(state, line)
            except Exception:
                pass


def start_bridge(jarvis, hud=None, ears=None) -> BridgeHost | None:
    """Called from inside JARVIS's event loop. Never stops JARVIS from starting."""
    try:
        return BridgeHost(jarvis, asyncio.get_running_loop(), hud=hud, ears=ears).start()
    except Exception as exc:
        log.warning("Claude app link unavailable: %s", exc)
        return None
