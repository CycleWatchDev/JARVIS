"""The phone page's share of 1.10 "JARVIS remembers" (mixed into companion.Companion).

  * One conversation everywhere: the phone chat shows the laptop's lines too (voice, the app's chat bar),
    marked "on the laptop", and the last conversation is back after a restart (conversation.py).
    "New conversation" (the phone's button, or saying it) starts a fresh one on both.
  * What I remember: the phone lists JARVIS's memories, with Edit and Forget (Forget needs the phone's
    own "are you sure?" and the request must say so). Every request is signed like the other phone
    routes (companion.verify), and each change shows on the laptop.

Nothing here reaches Claude: these are the user's own taps on their own paired phone.
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)

SHOW_LINES = 200          # a whole chat, mostly (the phone keeps as many: companion.MAX_MESSAGES)
MEMORY_ROUTES = ("/api/memory_list", "/api/memory_add", "/api/memory_edit", "/api/memory_forget",
                 "/api/conversation_new", "/api/chats_list", "/api/chat_open")


class RemembersMixin:
    """Needs from Companion: planner (its .s is JARVIS's store), lock, messages, _next_msg, _say,
    _laptop_note, _now."""

    _held_line: dict | None = None
    _following = False

    def _store(self):
        return getattr(getattr(self, "planner", None), "s", None)

    # --- one conversation everywhere -------------------------------------------------------------
    def follow_conversation(self) -> bool:
        """Show the current conversation (from the laptop's database) and follow new lines."""
        store = self._store()
        if store is None or self._following:
            return False
        from .conversation import Conversation, subscribe
        try:
            lines = Conversation(store).lines(SHOW_LINES)
        except Exception:
            log.exception("couldn't read the conversation")
            return False
        with self.lock:
            if not self.messages:
                for ln in lines:
                    self._next_msg += 1
                    self.messages.append({"id": self._next_msg, "who": ln["who"], "text": ln["text"],
                                          "t": ln["t"], "where": ln["place"]})
        subscribe(self._conversation_event)
        self._following = True
        return True

    def stop_following(self) -> None:
        from .conversation import unsubscribe
        unsubscribe(self._conversation_event)
        self._following = False

    def _conversation_event(self, ev: dict) -> None:
        if ev.get("type") == "new":
            with self.lock:
                self.messages.clear()
                self._held_line = None
            self._say("jarvis", "New conversation. What can I do for you?", fresh=True)
            return
        if ev.get("type") == "open":                   # a saved chat was opened: show its lines here too
            from .conversation import Conversation
            try:
                lines = Conversation(self._store()).lines(SHOW_LINES)
            except Exception:
                lines = []
            with self.lock:
                self.messages.clear()
                self._held_line = None
                for ln in lines:
                    self._next_msg += 1
                    self.messages.append({"id": self._next_msg, "who": ln["who"], "text": ln["text"],
                                          "t": ln["t"], "where": ln["place"]})
                if self.messages:
                    self.messages[0]["fresh"] = True      # the phone page empties its chat first
            return
        if ev.get("type") != "line" or ev.get("place") != "laptop":
            return                     # the phone's own lines are already in the chat (Companion.send)
        if ev.get("who") == "you":
            self._held_line = ev       # shown with its answer: words not meant for JARVIS never get one
            return
        held, self._held_line = self._held_line, None
        if held is not None:
            self._say("you", held["text"], where="laptop")
        self._say("jarvis", ev.get("text") or "", where="laptop")

    def new_conversation(self) -> dict:
        store = self._store()
        if store is None:
            return {"ok": False, "error": "JARVIS isn't ready on the laptop yet."}
        from .conversation import Conversation
        Conversation(store).new("phone")
        if not self._following:                    # nobody is listening for it: clear the chat here
            self._conversation_event({"type": "new"})
        self._laptop_note("Your phone started a new conversation")
        return {"ok": True}

    def said_new_conversation(self, text) -> bool:
        """'New conversation' typed or said on the phone: done here, not sent to Claude."""
        from .conversation import wants_new
        if not wants_new(text):
            return False
        return bool(self.new_conversation().get("ok"))

    # --- saved chats (2.2): the phone menu lists them and opens one; renaming and deleting stay on the laptop
    def chats_route(self, path: str, req: dict) -> dict:
        store = self._store()
        if store is None:
            return {"ok": False, "items": [], "error": "JARVIS isn't ready on the laptop yet."}
        from .conversation import Conversation
        c = Conversation(store)
        if path == "/api/chats_list":
            items = c.chats(str(req.get("q") or "")[:80], limit=30)
            return {"ok": True, "items": [{k: i[k] for k in ("conv", "title", "t", "current")} for i in items]}
        bridge = getattr(self, "bridge", None)
        if getattr(self, "working", False) or (bridge is not None and getattr(bridge, "busy", False)):
            return {"ok": False, "error": "JARVIS is busy. Try again when he's finished."}
        try:
            conv = int(req.get("conv"))
        except (TypeError, ValueError):
            return {"ok": False, "error": "That chat is gone."}
        if not c.open(conv, "phone"):
            return {"ok": False, "error": "That chat is gone."}
        if not self._following:                        # nobody is listening for it: show it here
            self._conversation_event({"type": "open", "conv": conv})
        self._laptop_note("Your phone opened a saved chat")
        return {"ok": True}

    # --- what I remember -------------------------------------------------------------------------
    def memory_route(self, path: str, req: dict) -> dict:
        if path == "/api/conversation_new":
            return self.new_conversation()
        if path in ("/api/chats_list", "/api/chat_open"):
            return self.chats_route(path, req)
        store = self._store()
        if store is None:
            return {"ok": False, "error": "JARVIS's memory isn't available right now."}
        from .memory import Memory
        mem = Memory(store)
        if path == "/api/memory_list":
            out = {"ok": True, "items": mem.items()}
            try:
                from .projects import Projects
                out["projects"] = [{"name": p["name"], "count": p["count"]} for p in Projects(store).list()]
            except Exception:
                out["projects"] = []
            return out
        if path == "/api/memory_add":
            r = mem.add(req.get("text"), source="you")
            if r.get("ok") and not r.get("already"):
                self._laptop_note("Your phone added a memory")
            return r
        try:
            mem_id = int(req.get("id"))
        except (TypeError, ValueError):
            return {"ok": False, "error": "Which memory?"}
        if path == "/api/memory_edit":
            r = mem.update(mem_id, req.get("text"))
            if r.get("ok"):
                self._laptop_note("Your phone changed a memory")
            return r
        if path == "/api/memory_forget":
            if req.get("sure") is not True:            # the phone's own "Forget this?" must come first
                return {"ok": False, "error": "Tap Forget again to confirm."}
            r = mem.delete(mem_id, by_you=True)
            if r.get("ok"):
                self._laptop_note("Your phone made JARVIS forget something")
            return r
        return {"ok": False, "error": "Unknown request."}
