"""JARVIS's voice and ears.

Voice:  Microsoft neural voice via edge-tts (default en-GB-RyanNeural, a British male voice),
        spoken sentence-by-sentence while Claude is still writing, so replies start quickly.
        Falls back to the built-in Windows voices if offline.
Ears:   one always-open microphone stream feeding
          - the "Hey Jarvis" wake word (openWakeWord), which also interrupts JARVIS mid-sentence
          - the recorder (energy-based end-of-speech) -> faster-whisper transcription
        plus a Ctrl+Alt+J hotkey to talk without the wake word.
"""
from __future__ import annotations

import asyncio
import logging
import os
import queue
import re
import threading
import time
from typing import AsyncIterator, Callable

log = logging.getLogger(__name__)

RATE = 16000
FRAME = 1280  # 80 ms frames (what openWakeWord expects)
VOICE = os.environ.get("JARVIS_VOICE", "en-GB-RyanNeural")
VOICE_RATE = os.environ.get("JARVIS_VOICE_RATE", "+4%")
VOICE_PITCH = os.environ.get("JARVIS_VOICE_PITCH", "-3Hz")
YES = re.compile(r"\b(yes|yeah|yep|sure|go ahead|do it|proceed|confirm|affirmative|please do|ok(ay)?)\b", re.I)
NO = re.compile(r"\b(no|nope|don't|do not|stop|cancel|wait|hold on|negative)\b", re.I)


# ---------------------------------------------------------------------------
# Text shaping for speech (pure, tested)
# ---------------------------------------------------------------------------

def speakable(text: str) -> str:
    text = re.sub(r"```.*?```", " I've put the code on screen. ", text, flags=re.S)
    text = re.sub(r"https?://\S+", "the link", text)
    text = re.sub(r"\(id: [^)]+\)", "", text)
    text = re.sub(r"[*_#`>|]+", "", text)
    text = re.sub(r"^\s*[-•]\s*", "", text, flags=re.M)
    return re.sub(r"\s+", " ", text).strip()


class SentenceSplitter:
    """Feed streaming text; get back whole sentences as soon as they're complete."""

    END = re.compile(r"(.+?[.!?](?:[\"')\]]*)(?=\s|$)|.+?\n)", re.S)

    def __init__(self, min_len: int = 12):
        self.buf = ""
        self.min_len = min_len

    def feed(self, chunk: str) -> list[str]:
        self.buf += chunk
        out = []
        while True:
            m = self.END.match(self.buf)
            if not m:
                break
            s = m.group(1)
            # don't split "Mr." / "3.5" / very short fragments
            if len(s.strip()) < self.min_len and "\n" not in s and len(self.buf) < 400:
                nxt = self.END.match(self.buf, m.end())
                if not nxt:
                    break
                s = self.buf[:nxt.end()]
                self.buf = self.buf[nxt.end():]
            else:
                self.buf = self.buf[m.end():]
            s = speakable(s)
            if s:
                out.append(s)
        return out

    def flush(self) -> list[str]:
        s, self.buf = speakable(self.buf), ""
        return [s] if s else []


# ---------------------------------------------------------------------------
# Speaking
# ---------------------------------------------------------------------------

class Speaker:
    """Queue of sentences -> synthesis thread -> playback thread. stop() cuts it off instantly."""

    def __init__(self, voice_hint: str | None = None, on_level: Callable[[float], None] | None = None):
        self.voice = voice_hint if (voice_hint and "Neural" in voice_hint) else VOICE
        self.local_hint = voice_hint if (voice_hint and "Neural" not in voice_hint) else None
        self.on_level = on_level
        self.text_q: queue.Queue = queue.Queue()
        self.pcm_q: queue.Queue = queue.Queue(maxsize=4)
        self._gen = 0                    # bumps on stop(), so stale audio is dropped
        self._pending = 0
        self._lock = threading.Lock()
        self.idle = threading.Event()
        self.idle.set()
        self._local = None
        threading.Thread(target=self._synth_loop, name="jarvis-tts", daemon=True).start()
        threading.Thread(target=self._play_loop, name="jarvis-audio", daemon=True).start()

    # public ------------------------------------------------------------------
    def say(self, text: str) -> None:
        for s in (SentenceSplitter(min_len=1).feed(speakable(text) + " ") or [speakable(text)]):
            self._enqueue(s)

    def _enqueue(self, sentence: str) -> None:
        if not sentence:
            return
        with self._lock:
            self._pending += 1
            self.idle.clear()
        self.text_q.put((self._gen, sentence))

    async def speak_stream(self, chunks: AsyncIterator[str], interrupted: Callable[[], bool] = lambda: False,
                           on_text: Callable[[str], None] | None = None) -> str:
        sp, full = SentenceSplitter(), []
        async for chunk in chunks:
            if interrupted():
                break
            full.append(chunk)
            if on_text:
                on_text(chunk)
            for s in sp.feed(chunk):
                self._enqueue(s)
        if not interrupted():
            for s in sp.flush():
                self._enqueue(s)
        return "".join(full)

    def stop(self) -> None:
        with self._lock:
            self._gen += 1
            self._pending = 0
        for q in (self.text_q, self.pcm_q):
            try:
                while True:
                    q.get_nowait()
            except queue.Empty:
                pass
        try:
            import sounddevice as sd
            sd.stop()
        except Exception:
            pass
        self.idle.set()

    def wait(self, timeout: float = 120) -> None:
        self.idle.wait(timeout)

    @property
    def speaking(self) -> bool:
        return not self.idle.is_set()

    # internals ---------------------------------------------------------------
    def _done_one(self, gen: int) -> None:
        with self._lock:
            if gen == self._gen:
                self._pending = max(0, self._pending - 1)
                if self._pending == 0:
                    self.idle.set()

    def _synth_neural(self, text: str):
        import edge_tts
        import miniaudio
        import numpy as np

        async def go():
            buf = bytearray()
            async for chunk in edge_tts.Communicate(text, self.voice, rate=VOICE_RATE, pitch=VOICE_PITCH).stream():
                if chunk.get("type") == "audio":
                    buf.extend(chunk["data"])
            return bytes(buf)

        mp3 = asyncio.run(go())
        dec = miniaudio.decode(mp3, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1, sample_rate=24000)
        return np.frombuffer(dec.samples, dtype=np.int16), 24000

    def _speak_local(self, text: str) -> None:
        try:
            if self._local is None:
                import pyttsx3
                self._local = pyttsx3.init()
                self._local.setProperty("rate", 185)
                hint = (self.local_hint or "George Hazel Ryan UK English").lower().split()
                for v in self._local.getProperty("voices"):
                    if any(h in (v.name or "").lower() for h in hint):
                        self._local.setProperty("voice", v.id)
                        break
            self._local.say(text)
            self._local.runAndWait()
        except Exception as exc:
            log.warning("no voice available: %s", exc)

    def _synth_loop(self):
        neural_ok = True
        while True:
            gen, text = self.text_q.get()
            if gen != self._gen:
                continue
            pcm = None
            if neural_ok:
                try:
                    pcm = self._synth_neural(text)
                except Exception as exc:
                    log.warning("neural voice unavailable (%s); using the Windows voice", exc)
                    neural_ok = False
            if gen != self._gen:
                continue
            self.pcm_q.put((gen, text, pcm))

    def _play_loop(self):
        while True:
            gen, text, pcm = self.pcm_q.get()
            if gen != self._gen:
                continue
            try:
                if pcm is None:
                    self._speak_local(text)
                else:
                    import numpy as np
                    import sounddevice as sd
                    data, sr = pcm
                    sd.play(data, sr)
                    step = int(sr * 0.05)
                    for i in range(0, len(data), step):
                        if gen != self._gen:
                            sd.stop()
                            break
                        if self.on_level:
                            seg = data[i:i + step].astype(np.float32) / 32768.0
                            self.on_level(float(np.sqrt(np.mean(seg ** 2))) if seg.size else 0.0)
                        time.sleep(0.05)
                    else:
                        sd.wait()
            except Exception as exc:
                log.warning("playback failed: %s", exc)
            finally:
                if self.on_level:
                    self.on_level(0.0)
                self._done_one(gen)


def chime(kind: str = "listen") -> None:
    """Short two-note cue: rising = listening, falling = done/cancelled."""
    try:
        import numpy as np
        import sounddevice as sd
        sr = 24000
        notes = (880, 1320) if kind == "listen" else (1320, 880)
        parts = []
        for f in notes:
            t = np.arange(int(sr * 0.07)) / sr
            env = np.minimum(1, np.minimum(t / 0.01, (t[-1] - t) / 0.03))
            parts.append(0.18 * np.sin(2 * np.pi * f * t) * env)
        sd.play(np.concatenate(parts).astype(np.float32), sr)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Listening
# ---------------------------------------------------------------------------

class Ears:
    def __init__(self, whisper_model: str = "base.en", wake_threshold: float = 0.5,
                 hotkey: str = "ctrl+alt+j", on_level: Callable[[float], None] | None = None):
        import numpy as np
        import sounddevice as sd
        from faster_whisper import WhisperModel

        self.np = np
        self.stt = WhisperModel(whisper_model, device="auto", compute_type="int8")
        self.threshold = wake_threshold
        self.on_level = on_level
        self.wake = threading.Event()
        self.rec_q: queue.Queue | None = None
        self.wake_q: queue.Queue = queue.Queue(maxsize=50)
        self.oww = None
        try:
            import openwakeword
            from openwakeword.model import Model
            try:
                openwakeword.utils.download_models(["hey_jarvis"])
            except Exception:
                pass
            self.oww = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
        except Exception as exc:
            log.warning("wake word unavailable (%s); use %s or type in the HUD", exc, hotkey)
        try:
            import keyboard
            keyboard.add_hotkey(hotkey, self.wake.set)
        except Exception as exc:
            log.warning("hotkey unavailable: %s", exc)
        self.stream = sd.InputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=FRAME,
                                     callback=self._on_audio)
        self.stream.start()
        threading.Thread(target=self._wake_loop, name="jarvis-wake", daemon=True).start()

    def _on_audio(self, indata, frames, t, status):
        frame = indata[:, 0].copy()
        if self.rec_q is not None:
            self.rec_q.put(frame)
        try:
            self.wake_q.put_nowait(frame)
        except queue.Full:
            pass

    def _wake_loop(self):
        while True:
            frame = self.wake_q.get()
            if self.oww is None or self.rec_q is not None:
                continue
            scores = self.oww.predict(frame)
            if max(scores.values(), default=0) >= self.threshold:
                self.oww.reset()
                self.wake.set()

    def wait_for_wake(self, timeout: float | None = None) -> bool:
        ok = self.wake.wait(timeout)
        if ok:
            self.wake.clear()
        return ok

    def record_utterance(self, start_timeout: float = 6.0, max_sec: float = 20, silence_sec: float = 0.9):
        """Returns float32 audio, or an empty array if nobody started talking."""
        np = self.np
        self.rec_q = queue.Queue()
        chunks, quiet, started, noise, n = [], 0.0, False, 0.0, 0
        t0 = time.time()
        try:
            while time.time() - t0 < max_sec:
                try:
                    frame = self.rec_q.get(timeout=1)
                except queue.Empty:
                    continue
                f = frame.astype(np.float32) / 32768.0
                level = float(np.sqrt(np.mean(f ** 2)))
                if self.on_level:
                    self.on_level(level)
                if not started:                      # track background noise until speech starts
                    n += 1
                    noise = level if n == 1 else 0.9 * noise + 0.1 * level
                if level > max(0.015, noise * 3) and n > 2:
                    started, quiet = True, 0.0
                elif started:
                    quiet += FRAME / RATE
                if started:
                    chunks.append(f)
                    if quiet >= silence_sec:
                        break
                elif time.time() - t0 > start_timeout:
                    break
                else:
                    chunks = (chunks + [f])[-4:]   # keep a little lead-in
        finally:
            self.rec_q = None
            if self.on_level:
                self.on_level(0.0)
        return np.concatenate(chunks) if (started and chunks) else np.zeros(0, dtype=np.float32)

    def transcribe(self, audio) -> str:
        if audio.size < RATE * 0.3:
            return ""
        segs, _ = self.stt.transcribe(audio, language="en", vad_filter=True,
                                      initial_prompt="Jarvis, Schoology, assignment, homework.")
        return " ".join(s.text for s in segs).strip()


# ---------------------------------------------------------------------------
# Conversation loop
# ---------------------------------------------------------------------------

class VoiceConfirmer:
    """Asks out loud before sensitive actions; listens for yes/no."""

    def __init__(self, speaker: Speaker, ears: Ears, hud=None):
        self.speaker, self.ears, self.hud = speaker, ears, hud

    async def ask(self, description: str) -> bool:
        if self.hud:
            self.hud.set("confirm", f"Allow: {description}?")
        print(f"\n  JARVIS wants to {description}")
        self.speaker.say(f"Before I go ahead: I'm about to {speakable(description)}. Shall I proceed?")
        await asyncio.to_thread(self.speaker.wait)
        for _ in range(2):
            chime("listen")
            audio = await asyncio.to_thread(self.ears.record_utterance, 7.0)
            heard = await asyncio.to_thread(self.ears.transcribe, audio)
            print(f"  You: {heard}")
            if YES.search(heard or "") and not NO.search(heard or ""):
                return True
            if NO.search(heard or ""):
                break
            self.speaker.say("Sorry, was that a yes?")
            await asyncio.to_thread(self.speaker.wait)
        self.speaker.say("Very well, I'll leave it.")
        return False


def greeting(planner, address: str = "sir") -> str:
    from .store import utcnow
    now = utcnow().astimezone(planner.s.tz)
    part = "morning" if now.hour < 12 else "afternoon" if now.hour < 17 else "evening"
    late = len(planner.overdue())
    a, b = planner._local_day_bounds(0, 1)
    today = len(planner.window(a, b))
    if late or today:
        bits = []
        if today:
            bits.append(f"{today} thing{'s' if today != 1 else ''} due today")
        if late:
            bits.append(f"{late} overdue")
        status = "You have " + " and ".join(bits) + "."
    else:
        status = "Nothing pressing on the school front."
    return f"Good {part}, {address}. All systems online. {status}"


async def converse(jarvis, speaker: Speaker, ears: Ears, hud=None, typed: "queue.Queue[str] | None" = None,
                   address: str = "sir") -> None:
    def set_hud(state, line=""):
        if hud:
            hud.set(state, line)

    async def turn(text: str) -> None:
        print(f"\nYou: {text}")
        set_hud("thinking", text)
        ears.wake.clear()
        reply = await speaker.speak_stream(
            jarvis.stream(text + "\n(Spoken reply: brief, natural, no markdown.)"),
            interrupted=ears.wake.is_set,
            on_text=lambda t: set_hud("speaking", t))
        if ears.wake.is_set():                       # barge-in: "Hey Jarvis" while it was talking
            speaker.stop()
            await jarvis.interrupt()
            ears.wake.clear()
            chime("listen")
            return
        print(f"JARVIS: {reply.strip()}")
        while speaker.speaking and not ears.wake.is_set():
            await asyncio.sleep(0.05)
        if ears.wake.is_set():
            speaker.stop()
            ears.wake.clear()
            chime("listen")

    async def listen_and_answer(start_timeout: float, cue: bool) -> bool:
        if cue:
            chime("listen")
        set_hud("listening")
        audio = await asyncio.to_thread(ears.record_utterance, start_timeout)
        text = await asyncio.to_thread(ears.transcribe, audio)
        if not text:
            set_hud("idle")
            return False
        if text.lower().strip(" .!") in ("goodbye", "shut down", "stop listening", "go to sleep"):
            speaker.say(f"Very good, {address}. I'll be here.")
            raise SystemExit
        await turn(text)
        return True

    while True:
        set_hud("idle")
        # wake word, hotkey, or something typed into the HUD
        got = None
        while got is None:
            if typed is not None:
                try:
                    got = ("typed", typed.get_nowait())
                    break
                except queue.Empty:
                    pass
            if await asyncio.to_thread(ears.wait_for_wake, 0.25):
                got = ("voice", None)
        speaker.stop()
        if got[0] == "typed":
            await turn(got[1])
            continue
        try:
            if not await listen_and_answer(6.0, cue=True):
                continue
            # follow-up window: keep talking without saying "Hey Jarvis" again
            while await listen_and_answer(5.0, cue=False):
                pass
        except SystemExit:
            await asyncio.to_thread(speaker.wait, 10)
            return
