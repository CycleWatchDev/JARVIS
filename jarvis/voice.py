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
import sys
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
# JARVIS is British: in every voice, online and offline
# ---------------------------------------------------------------------------
BRITISH_DEFAULT = "en-GB-RyanNeural"
OFFLINE_NOTICE = "I've lost my connection to the voice service, sir. My replies will be on screen until it's back."
OFFLINE_PHRASES = [
    OFFLINE_NOTICE,
    "Sorry, was that a yes?",
    "Very well, I'll leave it.",
    "Do I have your permission?",
    "Very good, sir. I'll be here.",
    "I've hit a problem and need restarting. The details are on screen.",
    "Good morning, sir. All systems online.",
    "Good afternoon, sir. All systems online.",
    "Good evening, sir. All systems online.",
]


def british_voice(name: str | None) -> str:
    """Only British (en-GB) neural voices; anything else falls back to Ryan, unless the user opts
    out with JARVIS_ALLOW_NON_BRITISH=1."""
    name = (name or "").strip()
    if name.lower().startswith("en-gb-") or os.environ.get("JARVIS_ALLOW_NON_BRITISH") == "1":
        return name or BRITISH_DEFAULT
    if name:
        log.warning("JARVIS_VOICE=%s isn't a British voice; using %s", name, BRITISH_DEFAULT)
    return BRITISH_DEFAULT


_UK = re.compile(r"united kingdom|en[-_]gb|\buk\b|\bgeorge\b|\bhazel\b|\bsusan\b|\bryan\b|\bsonia\b|\blibby\b", re.I)
_NOT_UK = re.compile(r"united states|en[-_]us|\bdavid\b|\bzira\b|\bmark\b|australia|india|canada|ireland", re.I)


def pick_british_windows_voice(voices, hint: str | None = None):
    """The installed Windows voice to use offline: British only. ('English' alone matched
    'Microsoft David Desktop - English (United States)' before.)"""
    def label(v):
        return f"{getattr(v, 'name', '') or ''} {getattr(v, 'id', '') or ''} {' '.join(map(str, getattr(v, 'languages', []) or []))}"
    uk = [v for v in voices if _UK.search(label(v)) and not _NOT_UK.search(label(v))]
    if hint:
        uk = [v for v in uk if hint.lower() in label(v).lower()] or uk
    return uk[0] if uk else None


# "Hey Jarvis" scores 0.98-1.0; "Hey Travis" scored 0.47 in testing, so 0.5 was too close.
WAKE_THRESHOLD = float(os.environ.get("JARVIS_WAKE_THRESHOLD") or 0.6)


def _float_env(name: str, default: float, lo: float, hi: float) -> float:
    try:
        return min(hi, max(lo, float(os.environ.get(name, default))))
    except ValueError:
        return default


END_SILENCE = _float_env("JARVIS_END_SILENCE", 0.7, 0.4, 2.0)


# ---------------------------------------------------------------------------
# Audio devices
# ---------------------------------------------------------------------------

def audio_devices() -> list[dict]:
    import sounddevice as sd
    apis = [h["name"] for h in sd.query_hostapis()]
    return [{"index": i, "name": d["name"], "api": apis[d["hostapi"]],
             "inputs": d["max_input_channels"], "outputs": d["max_output_channels"]}
            for i, d in enumerate(sd.query_devices())]


def pick_device(want: str | None, kind: str, devices: list[dict] | None = None) -> int | None:
    """JARVIS_MIC / JARVIS_SPEAKER: a device number, or part of its name ('Headset', 'Cirrus').
    None = Windows' default. Prefers the MME version of a device (it resamples to any rate)."""
    want = (want or "").strip()
    if not want:
        return None
    devices = devices if devices is not None else audio_devices()
    key = "inputs" if kind == "input" else "outputs"
    usable = [d for d in devices if d[key] > 0]
    if want.isdigit():
        return int(want) if any(d["index"] == int(want) for d in usable) else None
    hits = [d for d in usable if want.lower() in d["name"].lower()]
    hits.sort(key=lambda d: (d["api"] != "MME", d["index"]))
    return hits[0]["index"] if hits else None


def explain_audio_error(exc: Exception) -> str:
    msg = str(exc)
    if "Invalid device" in msg or "No Default" in msg or "-9996" in msg:
        return "No microphone found. Plug one in, or set JARVIS_MIC (see: python -m jarvis audio)."
    if "-9985" in msg or "unavailable" in msg.lower() or "-9999" in msg:
        return ("The microphone is busy or unavailable (another app, or a Bluetooth headset in "
                "call mode). Close other voice apps, or set JARVIS_MIC to the laptop's mic.")
    return f"The microphone couldn't start: {msg[:120]}"


MIC_BLOCKED_HINT = ("Windows is giving JARVIS silence from the microphone. Check Settings > Privacy & "
                    "security > Microphone > 'Let desktop apps access your microphone'.")
MIC_BLOCKED_HINT_MAC = ("macOS is giving JARVIS silence from the microphone. Open System Settings > Privacy & "
                        "Security > Microphone and switch on Terminal (or Python, if JARVIS started at login), "
                        "then restart JARVIS.")


def mic_blocked_hint() -> str:
    return MIC_BLOCKED_HINT_MAC if sys.platform == "darwin" else MIC_BLOCKED_HINT


def listed_devices(devs: list[dict]) -> list[dict]:
    """The devices `audio` lists. Windows lists each device once per audio system: show the MME one.
    A Mac has one audio system (Core Audio), so every device is shown."""
    if sys.platform == "win32":
        return [d for d in devs if d["api"] == "MME" and "Mapper" not in d["name"]]
    return list(devs)


def _mac_hotkey(on_press):
    """Cmd+Option+J on a Mac (platform/mac_hotkey.py: a Quartz event tap, no root). The `keyboard`
    package needs root there, so it's never used on a Mac. Returns the MacHotkey, or None."""
    try:
        from .platform.mac_hotkey import MacHotkey
        hk = MacHotkey(on_press)
        return hk if hk.start() else None
    except Exception as exc:
        log.warning("hotkey unavailable: %s", type(exc).__name__)
        return None


def audio_check(listen_seconds: float = 0, speak: bool = False, whisper_model: str = "base.en") -> int:
    """`python -m jarvis audio`: devices, chosen mic/speaker, models; optionally a spoken + mic test."""
    import sounddevice as sd
    devs = audio_devices()
    mme = listed_devices(devs)
    din, dout = sd.default.device
    mic = pick_device(os.environ.get("JARVIS_MIC"), "input", devs)
    spk = pick_device(os.environ.get("JARVIS_SPEAKER"), "output", devs)
    print("Microphones:")
    for d in mme:
        if d["inputs"]:
            print(f"  {d['index']:>3}  {d['name']}{'   <- JARVIS uses this' if d['index'] == (mic if mic is not None else din) else ''}")
    print("Speakers:")
    for d in mme:
        if d["outputs"]:
            print(f"  {d['index']:>3}  {d['name']}{'   <- JARVIS uses this' if d['index'] == (spk if spk is not None else dout) else ''}")
    if os.environ.get("JARVIS_MIC") and mic is None:
        print(f"  (JARVIS_MIC={os.environ['JARVIS_MIC']!r} matches no microphone; using the default)")
    if os.environ.get("JARVIS_SPEAKER") and spk is None:
        print(f"  (JARVIS_SPEAKER={os.environ['JARVIS_SPEAKER']!r} matches no speaker; using the default)")
    print("To change: add JARVIS_MIC=<number or part of the name> / JARVIS_SPEAKER=... to settings.cfg")
    print(f"Wake word sensitivity: JARVIS_WAKE_THRESHOLD={WAKE_THRESHOLD} (higher = fewer false wakes)")
    print("Speech models:", "ready" if prefetch_models(whisper_model) else "NOT downloaded (check internet)")
    sp = Speaker(device=spk)
    print(f"Voice: {sp.voice} (British), rate {sp.rate}, pitch {sp.pitch}" + (", custom EQ" if sp.eq else ""))
    try:
        import pyttsx3
        backup = pick_british_windows_voice(pyttsx3.init().getProperty("voices"))
    except Exception:
        backup = None
    n = sp.prewarm()
    print(f"Offline: {'British Windows voice ' + backup.name if backup else 'no British Windows voice installed'}; "
          f"{n} stock phrases saved in the British voice; anything else is shown on screen, never in another accent.")
    ok = 0
    if speak:
        print("Speaking a test sentence...")
        sp.say("Testing, testing. If you can hear me, the speakers are working.")
        sp.wait(30)
    if listen_seconds:
        import numpy as np
        print(f"Listening for {listen_seconds:.0f} s: say something (nothing is saved)...")
        audio = sd.rec(int(RATE * listen_seconds), samplerate=RATE, channels=1, dtype="int16", device=mic)
        sd.wait()
        a = audio[:, 0].astype(np.float32) / 32768.0
        peak, rms = float(np.abs(a).max()) if a.size else 0.0, float(np.sqrt(np.mean(a ** 2))) if a.size else 0.0
        if peak == 0:
            print("Mic: complete silence. " + mic_blocked_hint())
            ok = 1
        else:
            print(f"Mic: working (loudest {peak:.0%}, average {rms:.1%})" +
                  ("; that's very quiet: speak up or move closer" if peak < 0.05 else ""))
            text = load_whisper(whisper_model).transcribe(a, language="en", vad_filter=True)[0]
            print("Heard:", " ".join(s.text for s in text).strip() or "(no words)")
    return ok


class EchoFilter:
    """Ignore JARVIS hearing itself through the speakers (idea from ethanplusai / isair).
    Drops a transcript only when it is a large piece of ONE sentence JARVIS said in the last `window`
    seconds: most of what was heard comes from that sentence AND it covers most of the sentence.
    Answering with words JARVIS offered ('play the top one' after 'Shall I play the top one, or would
    you like to pick?') gets through; short replies ('yes', 'stop', 'no thanks') always do."""

    WORD = re.compile(r"[a-z0-9']+")
    SENTENCE = re.compile(r"[^.!?]+[.!?]*")

    def __init__(self, window: float = 12.0, short: int = 3, overlap: float = 0.7, cover: float = 0.6,
                 clock=time.monotonic):
        self.window, self.short, self.overlap, self.cover, self.clock = window, short, overlap, cover, clock
        self.recent: list[tuple[float, set[str]]] = []

    def spoke(self, text: str) -> None:
        now = self.clock()
        for sentence in self.SENTENCE.findall(text or ""):
            words = set(self.WORD.findall(sentence.lower()))
            if words:
                self.recent.append((now, words))

    def is_echo(self, heard: str) -> bool:
        words = self.WORD.findall((heard or "").lower())
        if len(words) <= self.short:
            return False
        now = self.clock()
        self.recent = [(t, w) for t, w in self.recent if now - t <= self.window]
        distinct = set(words)
        for _, said in self.recent:
            from_it = sum(w in said for w in words) / len(words)
            covers = len(distinct & said) / len(said)
            if from_it >= self.overlap and covers >= self.cover:
                return True
        return False


class BargeIn:
    """Hears the user cutting in ("no, wait...") while JARVIS is talking, without JARVIS's own voice
    through the laptop speakers counting as the user.

    There is no true echo canceller here. Instead, while JARVIS talks it learns how loud its own voice
    comes back into the microphone compared with what it is playing (the echo ratio), and only counts
    a cut-in when the microphone is clearly louder than that predicted echo for a few frames in a
    row: the user's voice on top of the echo, not the echo alone.

    - Headphones: almost no echo, so the learned ratio is tiny and a normal voice cuts in.
    - Laptop speakers: works when you speak up over JARVIS (or the volume is moderate). A quiet
      "wait" under a loud JARVIS can be missed; "Hey Jarvis" and the Stop button always work.
    Sensitivity (0..1): higher = cuts in on less (quieter and shorter) speech."""

    def __init__(self, sensitivity: float = 0.5, warmup: int = 12):
        self.gain: float | None = None     # mic level / playback level while only JARVIS is heard
        self.noise = 0.005                 # the room's own level, learned while JARVIS is quiet
        self.warmup = warmup               # frames of JARVIS talking to learn from before acting
        self.seen = 0
        self.hits = 0
        self.set_sensitivity(sensitivity)

    def set_sensitivity(self, s: float) -> None:
        s = min(1.0, max(0.0, float(s)))
        self.margin = 4.0 - 2.0 * s        # how many times louder than the echo the mic must be
        self.need = max(2, round(6 - 4 * s))   # frames in a row (80 ms each): 480 ms .. 160 ms
        self.floor = 0.03 - 0.02 * s       # never below this loudness

    def update(self, mic: float, playing: float) -> bool:
        """One 80 ms microphone frame. `playing` = how loud JARVIS has recently been (0 = silent).
        True once the user has clearly been talking over JARVIS for long enough."""
        if playing <= 0.002:               # JARVIS is quiet: learn the room, nothing to barge into
            self.noise = 0.95 * self.noise + 0.05 * mic if mic < 0.1 else self.noise
            self.hits = 0
            return False
        ratio = mic / playing
        if self.gain is None:
            self.gain = ratio
        threshold = max(self.floor, self.noise * 3, self.margin * self.gain * playing)
        if self.seen >= self.warmup and mic > threshold:
            self.hits += 1
        else:
            self.hits = 0
            # learn the loud end of the echo: rise quickly to louder echoes (but never to something
            # far louder: that's the user), sink slowly when it's quieter
            if ratio > self.gain and ratio < self.gain * self.margin:
                self.gain = 0.85 * self.gain + 0.15 * ratio
            elif ratio <= self.gain:
                self.gain = 0.97 * self.gain + 0.03 * ratio
        self.seen += 1
        if self.hits >= self.need:
            self.hits = 0
            return True
        return False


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
    """Queue of sentences -> synthesis thread -> playback thread. stop() cuts it off instantly.

    Which voice, how fast and how loud come from the Settings page (prefs) and are read for every
    sentence, so a change applies from the next sentence on. Without prefs (the command line tools)
    it is the old online voice, exactly as before."""

    def __init__(self, voice_hint: str | None = None, on_level: Callable[[float], None] | None = None,
                 device: int | None = None, cache_dir=None, prefs=None, local=None):
        self.voice = british_voice(voice_hint if (voice_hint and "Neural" in voice_hint)
                                   else os.environ.get("JARVIS_VOICE", VOICE))
        self.rate = os.environ.get("JARVIS_VOICE_RATE", VOICE_RATE)
        self.pitch = os.environ.get("JARVIS_VOICE_PITCH", VOICE_PITCH)
        self.eq = os.environ.get("JARVIS_VOICE_EQ") or ""
        # finishing touch from voicematch.STYLES (natural / crisp / suit); empty = the raw voice
        self.style = (os.environ.get("JARVIS_VOICE_STYLE") or "").strip().lower()
        self.local_hint = voice_hint if (voice_hint and "Neural" not in voice_hint) else None
        from pathlib import Path
        self.cache = Path(cache_dir or Path(os.environ.get("JARVIS_DATA_DIR") or Path.home() / ".jarvis")) / "voice_cache"
        self._neural_retry_at = 0.0
        self._offline_noted = False
        self.on_level = on_level
        self.device = device if device is not None else pick_device(os.environ.get("JARVIS_SPEAKER"), "output")
        self.echo = EchoFilter()
        self.text_q: queue.Queue = queue.Queue()
        self.pcm_q: queue.Queue = queue.Queue(maxsize=4)
        self._gen = 0                    # bumps on stop(), so stale audio is dropped
        self._pending = 0
        self._lock = threading.Lock()
        self.idle = threading.Event()
        self.idle.set()
        self._local = None
        self.prefs = prefs
        if local is None and prefs is not None:
            from .tts import LocalVoices
            local = LocalVoices(self.cache.parent / "voices")
        self.laptop = local                   # the laptop voices (tts.LocalVoices), None = online only
        self._levels: list[tuple[float, float]] = []   # (time, loudness) of what is playing: barge-in
        self.fell_back = ""                   # why the last sentence used the old voice, if it did
        threading.Thread(target=self._synth_loop, name="jarvis-tts", daemon=True).start()
        threading.Thread(target=self._play_loop, name="jarvis-audio", daemon=True).start()

    # settings ----------------------------------------------------------------
    def _pref(self, key: str, default):
        if self.prefs is None:
            return default
        try:
            return self.prefs.get(key)
        except Exception:
            return default

    def choice(self) -> str:
        """The voice key from Settings (tts.VOICES); the old online voice when there's no Settings."""
        from .tts import VOICES
        key = self._pref("voice", None)
        return key if key in VOICES else f"edge:{self.voice}"

    @property
    def voice_label(self) -> str:
        from .tts import VOICES
        v = VOICES.get(self.choice())
        return v.label if v else self.voice.replace("Neural", "").split("-")[-1]

    def finish(self) -> str:
        """The finishing style (voicematch.STYLES) from Settings; 'auto' = JARVIS_VOICE_STYLE."""
        f = self._pref("voice_finish", "auto")
        return self.style if f in (None, "auto") else ("" if f == "none" else f)

    def edge_rate(self) -> str:
        """The old voice's rate: JARVIS_VOICE_RATE, or the Settings speed when it was changed."""
        speed = float(self._pref("voice_speed", 1.0))
        return self.rate if abs(speed - 1.0) < 0.01 else f"{round((speed - 1) * 100):+d}%"

    def recent_level(self, window: float = 0.4) -> float:
        """How loud JARVIS's own voice has been over the last `window` seconds (0 when quiet). The
        microphone hears it a little late, so barge-in compares against the loudest recent moment."""
        now = time.monotonic()
        levels = [lv for t, lv in self._levels if now - t <= window]
        return max(levels, default=0.0)

    # public ------------------------------------------------------------------
    def say(self, text: str) -> None:
        for s in (SentenceSplitter(min_len=1).feed(speakable(text) + " ") or [speakable(text)]):
            self._enqueue(s)

    def say_as(self, key: str, text: str) -> None:
        """Speaks in another voice just this once (the voice cards' play buttons)."""
        for s in (SentenceSplitter(min_len=1).feed(speakable(text) + " ") or [speakable(text)]):
            self._enqueue(s, key)

    def _enqueue(self, sentence: str, key: str | None = None) -> None:
        if not sentence:
            return
        with self._lock:
            self._pending += 1
            self.idle.clear()
        self.text_q.put((self._gen, sentence, key))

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
                if interrupted():                    # cut off mid-chunk: say nothing more
                    break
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

    def _cache_path(self, text: str):
        import hashlib
        key = "|".join([self.voice, self.edge_rate(), self.pitch, self.eq, self.finish(), text.strip()])
        return self.cache / (hashlib.sha1(key.encode("utf-8")).hexdigest()[:20] + ".npy")

    def _from_cache(self, text: str):
        import numpy as np
        p = self._cache_path(text)
        try:
            return (np.load(p), 24000) if p.exists() else None
        except Exception:
            return None

    def _synth_neural(self, text: str):
        """British neural voice. Every sentence of up to 160 characters is kept on disk, so phrases
        JARVIS has said before (and the prewarmed ones) still sound British with no internet."""
        cached = self._from_cache(text)
        if cached is not None:
            return cached
        import edge_tts
        import miniaudio
        import numpy as np

        async def go():
            buf = bytearray()
            async for chunk in edge_tts.Communicate(text, self.voice, rate=self.edge_rate(), pitch=self.pitch).stream():
                if chunk.get("type") == "audio":
                    buf.extend(chunk["data"])
            return bytes(buf)

        mp3 = asyncio.run(go())
        dec = miniaudio.decode(mp3, output_format=miniaudio.SampleFormat.SIGNED16, nchannels=1, sample_rate=24000)
        pcm = np.frombuffer(dec.samples, dtype=np.int16)
        pcm = self._polish(pcm, 24000)
        if len(text) <= 160:
            try:
                self.cache.mkdir(parents=True, exist_ok=True)
                np.save(self._cache_path(text), pcm)
            except Exception:
                pass
        return pcm, 24000

    def _polish(self, pcm, sr: int):
        """The same finishing touches for every voice: the tone colour from voice-match and the
        chosen finish (natural / crisp / suit), so JARVIS keeps his character whichever voice speaks."""
        if self.eq:                                      # tone colour from `python -m jarvis voice-match`
            from .voicematch import apply_eq
            pcm = apply_eq(pcm, sr, self.eq)
        style = self.finish()
        if style:
            from .voicematch import STYLES, natural_finish
            if style in STYLES:
                pcm = natural_finish(pcm, sr, style)
        return pcm

    def _synth_laptop(self, key: str, text: str):
        """A laptop voice (Kokoro / Piper), polished. None when it can't speak right now."""
        from .tts import NotReady
        if self.laptop is None:
            return None
        try:
            pcm, sr = self.laptop.synth(key, text, float(self._pref("voice_speed", 1.0)))
        except NotReady:
            self.fell_back = "the laptop voice is still downloading"
            return None
        except Exception as exc:
            self.fell_back = "the laptop voice failed"
            log.warning("laptop voice failed: %s", type(exc).__name__)
            return None
        self.fell_back = ""
        return (self._polish(pcm, sr), sr) if len(pcm) else None

    def synthesize(self, text: str, key: str | None = None):
        """One sentence -> (int16 samples, rate) in the chosen voice, falling back to the old online
        voice (if Settings allow) and then to its saved phrases. None = nothing could speak it."""
        key = key or self.choice()
        pcm = None
        if not key.startswith("edge:"):
            pcm = self._synth_laptop(key, text)
            if pcm is not None or not self._pref("voice_fallback", True):
                return pcm
        pcm = self._from_cache(text)
        if pcm is None and time.monotonic() >= self._neural_retry_at:
            try:
                pcm = self._synth_neural(text)
            except Exception as exc:
                # offline: use the Windows voice / cache for a minute, then try the neural voice again
                log.warning("neural voice unavailable (%s)", exc)
                self._neural_retry_at = time.monotonic() + 60
        return pcm

    def prewarm(self, phrases=None) -> int:
        """Save JARVIS's stock phrases in the British voice ahead of time (runs in the background at
        startup); returns how many are ready for offline use."""
        ready = 0
        for phrase in phrases or OFFLINE_PHRASES:
            # cut exactly as say() will, so the saved pieces match what gets spoken
            for s in SentenceSplitter(min_len=1).feed(self._addr(phrase) + " ") or [self._addr(phrase)]:
                try:
                    self._synth_neural(s)
                    ready += 1
                except Exception:
                    return ready                         # offline right now: try again next start
        return ready

    def _addr(self, text: str) -> str:
        return text.replace("sir", os.environ.get("JARVIS_ADDRESS", "sir"))

    def _speak_local(self, text: str) -> bool:
        """Offline: a British Windows voice if one is installed. Never an American one: returns False
        (the text is still printed / shown on the HUD) rather than switching accent."""
        try:
            if self._local is None:
                import pyttsx3
                eng = pyttsx3.init()
                v = pick_british_windows_voice(eng.getProperty("voices"), self.local_hint)
                if v is None:
                    self._local = False
                    return False
                eng.setProperty("voice", v.id)
                eng.setProperty("rate", 185)
                self._local = eng
            if self._local is False:
                return False
            self._local.say(text)
            self._local.runAndWait()
            return True
        except Exception as exc:
            log.warning("no offline voice: %s", exc)
            self._local = False
            return False

    def _synth_loop(self):
        while True:
            gen, text, key = self.text_q.get()
            if gen != self._gen:
                continue
            try:
                pcm = self.synthesize(text, key)
            except Exception as exc:
                log.warning("speech synthesis failed: %s", type(exc).__name__)
                pcm = None
            if gen != self._gen:
                continue
            self.pcm_q.put((gen, text, pcm))

    def _play_loop(self):
        while True:
            gen, text, pcm = self.pcm_q.get()
            if gen != self._gen:
                continue
            try:
                self.echo.spoke(text)
                if pcm is None:
                    if not self._speak_local(text):
                        notice = None
                        if not self._offline_noted:
                            parts = [self._from_cache(s) for s in
                                     SentenceSplitter(min_len=1).feed(self._addr(OFFLINE_NOTICE) + " ")]
                            if parts and all(p is not None for p in parts):
                                import numpy as np
                                notice = (np.concatenate([p[0] for p in parts]), 24000)
                        self._offline_noted = True
                        print(f"JARVIS (offline, on screen only): {text}")
                        if notice is None:
                            continue
                        pcm = notice
                    else:
                        continue
                if pcm is not None:
                    import numpy as np
                    import sounddevice as sd
                    data, sr = pcm
                    vol = float(self._pref("voice_volume", 1.0))
                    data = data.astype(np.float32) * (vol / 32768.0)
                    sd.play(data, sr, device=self.device)
                    step = int(sr * 0.05)
                    for i in range(0, len(data), step):
                        if gen != self._gen:
                            sd.stop()
                            break
                        seg = data[i:i + step]
                        lv = float(np.sqrt(np.mean(seg ** 2))) if seg.size else 0.0
                        now = time.monotonic()
                        self._levels = [x for x in self._levels if now - x[0] < 2.0] + [(now, lv)]
                        if self.on_level:
                            self.on_level(lv)
                        time.sleep(0.05)
                    else:
                        sd.wait()
            except Exception as exc:
                log.warning("playback failed: %s", exc)
            finally:
                if self.on_level:
                    self.on_level(0.0)
                self._done_one(gen)


CUE_SKIP = 0.45   # the chime reaches the mic about 0.3 s late and lasts 0.14 s


def after_cue(audio):
    """The part of a recording after the listening chime. The microphone hears the chime and it can
    start the recording, so the voice check must not score JARVIS's own beep as the speaker."""
    return audio[int(CUE_SKIP * RATE):]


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
        sd.play(np.concatenate(parts).astype(np.float32), sr,
                device=pick_device(os.environ.get("JARVIS_SPEAKER"), "output"))
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Listening
# ---------------------------------------------------------------------------

_PREFETCH = """
import sys
from faster_whisper import download_model
download_model(sys.argv[1])
import openwakeword
openwakeword.utils.download_models(["hey_jarvis"])
"""


def prefetch_models(whisper_model: str = "base.en", timeout: float = 300, log_=print) -> bool:
    """Download the speech models in a separate process with a time limit and one retry, so a stuck
    download can't freeze JARVIS's startup (idea from isair/jarvis). True when they're on disk."""
    import subprocess
    import sys
    env = {**os.environ, "HF_HUB_DISABLE_SYMLINKS_WARNING": "1", "HF_HUB_DISABLE_PROGRESS_BARS": "1"}
    for attempt in (1, 2):
        try:
            r = subprocess.run([sys.executable, "-c", _PREFETCH, whisper_model], env=env, timeout=timeout,
                               capture_output=True, text=True, encoding="utf-8", errors="replace")
            if r.returncode == 0:
                return True
            why = (r.stderr.strip().splitlines() or ["unknown error"])[-1][:160]
        except subprocess.TimeoutExpired:
            why = f"took over {int(timeout)} s"
        log_(f"Speech model download attempt {attempt} failed: {why}")
    return False


def load_whisper(name: str):
    """Load from disk without touching the network; download (in a separate process) only if missing."""
    from faster_whisper import WhisperModel
    try:
        return WhisperModel(name, device="auto", compute_type="int8", local_files_only=True)
    except Exception:
        if not prefetch_models(name):
            raise RuntimeError("the speech recognition model couldn't be downloaded (check the internet)")
        return WhisperModel(name, device="auto", compute_type="int8", local_files_only=True)


class Ears:
    recent = barge = speaker = prefs = None           # set in __init__ / attach_speaker
    confirming = False

    def __init__(self, whisper_model: str = "base.en", wake_threshold: float | None = None,
                 hotkey: str = "ctrl+alt+j", on_level: Callable[[float], None] | None = None,
                 device: int | None = None):
        import numpy as np
        import sounddevice as sd

        self.np = np
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        self.stt = load_whisper(whisper_model)
        self.threshold = wake_threshold if wake_threshold is not None else WAKE_THRESHOLD
        self.on_level = on_level
        self.wake = threading.Event()
        self.rec_q: queue.Queue | None = None
        self.wake_q: queue.Queue = queue.Queue(maxsize=50)
        self.frames_seen, self.loudest = 0, 0
        # barge-in: the user talking over JARVIS (see BargeIn); attach_speaker() switches it on
        from collections import deque
        self.recent: deque = deque(maxlen=14)          # the last ~1.1 s of microphone, for the lead-in
        self.barged = threading.Event()
        self.barge: BargeIn | None = None
        self.speaker = None
        self.prefs = None
        self.confirming = False                        # VoiceConfirmer is asking: it handles cut-ins
        self.oww = None
        try:
            from openwakeword.model import Model
            try:
                self.oww = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
            except Exception:
                prefetch_models(whisper_model)
                self.oww = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
        except Exception as exc:
            log.warning("wake word unavailable (%s); use %s or type in the HUD", exc, hotkey)
        self.mac_hotkey = None
        if sys.platform == "darwin":
            self.mac_hotkey = _mac_hotkey(self.wake.set)
        else:
            try:
                import keyboard
                keyboard.add_hotkey(hotkey, self.wake.set)
            except Exception as exc:
                log.warning("hotkey unavailable: %s", exc)
        self.device = device if device is not None else pick_device(os.environ.get("JARVIS_MIC"), "input")
        try:
            self.stream = sd.InputStream(samplerate=RATE, channels=1, dtype="int16", blocksize=FRAME,
                                         callback=self._on_audio, device=self.device)
            self.stream.start()
        except Exception as exc:
            raise RuntimeError(explain_audio_error(exc)) from exc
        threading.Thread(target=self._wake_loop, name="jarvis-wake", daemon=True).start()

    def attach_speaker(self, speaker, prefs=None) -> None:
        """Lets the user cut JARVIS off mid-sentence (Settings: barge-in on/off and sensitivity)."""
        self.speaker, self.prefs = speaker, prefs
        self.barge = BargeIn(prefs.get("barge_sensitivity") if prefs is not None else 0.5)
        if prefs is not None:
            prefs.watch(lambda k, v: k == "barge_sensitivity" and self.barge.set_sensitivity(v))

    def barge_on(self) -> bool:
        if self.barge is None or self.speaker is None:
            return False
        return bool(self.prefs.get("barge_in")) if self.prefs is not None else True

    def _check_barge(self, frame) -> None:
        np = self.np
        f = frame.astype(np.float32) / 32768.0
        level = float(np.sqrt(np.mean(f ** 2))) if f.size else 0.0
        playing = self.speaker.recent_level() if self.speaker.speaking else 0.0
        if self.barge.update(level, playing) and not self.barged.is_set():
            self.barged.set()
            self.speaker.stop()                        # stop talking at once; converse listens

    def lead_in(self) -> list:
        """The few frames just before a cut-in, so the start of "no, wait..." isn't lost."""
        n = (self.barge.need + 3) if self.barge is not None else 6
        return list(self.recent)[-n:]

    @property
    def mic_blocked(self) -> bool:
        """True after ~2 s of perfect digital silence: Windows' microphone privacy switch, not a quiet room."""
        return self.frames_seen >= 25 and self.loudest == 0

    def _on_audio(self, indata, frames, t, status):
        frame = indata[:, 0].copy()
        if self.frames_seen < 1000:
            self.frames_seen += 1
            self.loudest = max(self.loudest, int(self.np.abs(frame.astype(self.np.int32)).max()) if frame.size else 0)
        if self.recent is not None:
            self.recent.append(frame)
        if self.rec_q is not None:
            self.rec_q.put(frame)
        try:
            self.wake_q.put_nowait(frame)
        except queue.Full:
            pass

    def _wake_loop(self):
        while True:
            frame = self.wake_q.get()
            if self.rec_q is None and self.barge_on():
                try:
                    self._check_barge(frame)
                except Exception:
                    log.exception("barge-in check failed")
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

    def record_utterance(self, start_timeout: float = 6.0, max_sec: float = 20,
                         silence_sec: float | None = None, lead: list | None = None):
        """Returns float32 audio, or an empty array if nobody started talking. The utterance ends after
        `silence_sec` of quiet (JARVIS_END_SILENCE, default 0.7 s: snappier than 0.9 s and still long
        enough for a breath mid-sentence)."""
        np = self.np
        if silence_sec is None:
            silence_sec = END_SILENCE
        self.rec_q = queue.Queue()
        chunks, quiet, started, noise, n = [], 0.0, False, 0.0, 0
        if lead:                                     # a cut-in: the user is already talking
            chunks = [x.astype(np.float32) / 32768.0 for x in lead]
            started, n = True, 3
            noise = 0.005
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

    def __init__(self, speaker: Speaker, ears: Ears, hud=None, voiceid=None):
        self.speaker, self.ears, self.hud, self.voiceid = speaker, ears, hud, voiceid

    async def ask(self, description: str) -> bool:
        if self.hud:
            self.hud.set("confirm", f"Allow: {description}?")
        print(f"\n  JARVIS wants to {description}")
        # The question itself avoids yes-words, so an echo of it can never approve anything.
        question = f"I'd like to {speakable(description)}. Do I have your permission?"
        barged = getattr(self.ears, "barged", None)
        self.ears.confirming = True              # a cut-in here is an early answer, not a new request
        try:
            if barged is not None:
                barged.clear()
            self.speaker.say(question)
            await asyncio.to_thread(self.speaker.wait)       # returns early if the user cuts in
            lead = None
            if barged is not None and barged.is_set():
                barged.clear()
                self.speaker.stop()
                lead = self.ears.lead_in()
            return await self._answer(question, lead)
        finally:
            self.ears.confirming = False
            if barged is not None:
                barged.clear()

    async def _answer(self, question: str, lead) -> bool:
        """Listens for the yes or no (twice if unclear). Only words count: never a gesture or a sound."""
        for _ in range(2):
            if lead is None:
                chime("listen")
            audio = await asyncio.to_thread(self.ears.record_utterance, 7.0, lead=lead)
            lead = None
            if self.voiceid is not None and await asyncio.to_thread(
                    self.voiceid.verdict, after_cue(audio)) == "someone else":
                print("  (ignored an answer in someone else's voice)")
                self.speaker.say("I need that from you, I'm afraid. Was that a yes?")
                await asyncio.to_thread(self.speaker.wait)
                continue
            heard = await asyncio.to_thread(self.ears.transcribe, audio)
            print(f"  You: {heard}")
            answer = spoken_answer(heard, question, self.speaker.echo)
            if answer is not None:
                if answer:
                    return True
                break
            self.speaker.say("Sorry, was that a yes?")
            await asyncio.to_thread(self.speaker.wait)
        self.speaker.say("Very well, I'll leave it.")
        return False


def spoken_answer(heard: str, question: str = "", echo: EchoFilter | None = None) -> bool | None:
    """True = yes, False = no, None = unclear. 'No' always wins. A yes only counts if it isn't just an
    echo of JARVIS's own words: yes-words that were part of the question itself are ignored."""
    heard = heard or ""
    if echo is not None and echo.is_echo(heard):
        return None
    if NO.search(heard):
        return False
    asked = set(EchoFilter.WORD.findall(question.lower()))
    yes_words = [m.group(0).lower() for m in YES.finditer(heard)]
    fresh = [w for w in yes_words if not set(EchoFilter.WORD.findall(w)) <= asked]
    return True if fresh else None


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


NOT_FOR_ME = "<<NOT_FOR_ME>>"
FOLLOW_UP_NOTE = (f"(Heard in the few seconds after your last reply, without 'Hey Jarvis'. If it was "
                  f"clearly said to someone else in the room, or is background chatter, reply with exactly "
                  f"{NOT_FOR_ME} and nothing else. Otherwise answer normally.)")
STOP_WORDS = {"stop", "stop it", "stop that", "cancel", "cancel that", "never mind", "nevermind",
              "forget it", "that's enough", "thats enough", "enough"}


def think_limit() -> float:
    """Seconds JARVIS may work on a request without saying anything before it stops and asks a
    question instead (JARVIS_THINK_LIMIT, default 45; 0 = no limit)."""
    try:
        v = float(os.environ.get("JARVIS_THINK_LIMIT") or 45)
    except ValueError:
        v = 45.0
    return 0.0 if v <= 0 else max(10.0, v)


def too_long_note(seconds: float) -> str:
    return (f"(You've spent {int(seconds)} seconds on that without finding an answer. Stop searching and "
            "don't use any more tools. In one or two short sentences, say what you couldn't find and ask "
            "the user one short question that would help.)")


class Watch:
    """Passes a reply stream through, but ends it at once when `interrupted()` turns true ("Hey Jarvis",
    Ctrl+Alt+J, the HUD's Stop) even while JARVIS is busy with tools and silent, or when it has been
    silent for `limit` seconds. Afterwards .reason is "done", "interrupted" or "too long"."""

    def __init__(self, chunks, interrupted, limit: float = 0.0, poll: float = 0.1, clock=None):
        self.chunks, self.interrupted, self.limit, self.poll = chunks, interrupted, limit, poll
        self.clock = clock or time.monotonic
        self.reason = ""

    async def __aiter__(self):
        it = self.chunks.__aiter__()
        last = self.clock()
        try:
            while True:
                nxt = asyncio.ensure_future(it.__anext__())
                while not nxt.done():
                    if self.interrupted():
                        self.reason = "interrupted"
                    elif self.limit and self.clock() - last > self.limit:
                        from .bigtask import thinking_deeply
                        from .guide import waiting
                        if waiting() or thinking_deeply():   # the user is doing a step / "think hard"
                            last = self.clock()
                        else:
                            self.reason = "too long"
                    if self.reason:
                        nxt.cancel()
                        try:
                            await nxt
                        except BaseException:
                            pass
                        return
                    await asyncio.wait({nxt}, timeout=self.poll)
                try:
                    chunk = nxt.result()
                except StopAsyncIteration:
                    self.reason = "done"
                    return
                if chunk.strip():
                    last = self.clock()
                yield chunk
        finally:
            if not self.reason:
                self.reason = "done"


async def screen_not_for_me(chunks, flag: dict):
    """Drops a reply that is only the NOT_FOR_ME marker (it sets flag['not_for_me']); anything else
    passes through unchanged."""
    buf = ""
    it = chunks.__aiter__()
    async for chunk in it:
        buf += chunk
        s = buf.lstrip()
        if s.startswith(NOT_FOR_ME):
            flag["not_for_me"] = True
            async for _ in it:
                pass
            return
        if len(s) >= len(NOT_FOR_ME) or not NOT_FOR_ME.startswith(s):
            yield buf
            break
    else:
        if buf.strip() and not buf.lstrip().startswith(NOT_FOR_ME):
            yield buf
        return
    async for chunk in it:
        yield chunk


async def converse(jarvis, speaker: Speaker, ears: Ears, hud=None, typed: "queue.Queue[str] | None" = None,
                   address: str = "sir", voiceid=None, stop: "threading.Event | None" = None,
                   on_command: "Callable[[str], str | None] | None" = None) -> None:
    """`on_command(text)`: words JARVIS handles on the laptop without Claude (e.g. "Jarvis, HUD").
    It returns what to say ("" = nothing), or None when the words aren't one of its commands."""
    def set_hud(state, line=""):
        if hud:
            hud.set(state, line)

    barged = getattr(ears, "barged", None)        # the user talking over JARVIS (barge-in)

    def cut_in() -> bool:
        return barged is not None and barged.is_set() and not getattr(ears, "confirming", False)

    def stopping() -> bool:
        return ears.wake.is_set() or (stop is not None and stop.is_set()) or cut_in()

    async def turn(text: str, follow_up: bool = False) -> str:
        """'answered', 'not for me', 'stopped' (the HUD's Stop) or 'barge-in' ("Hey Jarvis")."""
        print(f"\nYou: {text}")
        set_hud("thinking", text)
        ears.wake.clear()
        if stop is not None:
            stop.clear()
        if barged is not None:
            barged.clear()
        note = "\n(Spoken reply: brief, natural, no markdown.)" + (f"\n{FOLLOW_UP_NOTE}" if follow_up else "")
        limit = think_limit()
        watch = Watch(jarvis.stream(text + note), stopping, limit)
        flag: dict = {}
        source = screen_not_for_me(watch, flag) if follow_up else watch
        reply = await speaker.speak_stream(source, interrupted=stopping,
                                           on_text=lambda t: set_hud("speaking", t))
        if watch.reason == "too long" and not stopping():
            await jarvis.interrupt()
            print(f"(stopped after {int(limit)} s without an answer; asking instead)")
            ask = Watch(jarvis.stream(too_long_note(limit) + note.split("\n(Heard")[0]), stopping, 25)
            reply = await speaker.speak_stream(ask, interrupted=stopping,
                                               on_text=lambda t: set_hud("speaking", t))
            if ask.reason == "too long" or not reply.strip():
                await jarvis.interrupt()
                reply = (f"I couldn't find that quickly, {address}. Could you tell me a bit more about "
                         "what you're after?")
                speaker.say(reply)
        if stopping():                               # "Hey Jarvis", Ctrl+Alt+J, Stop, or a cut-in
            speaker.stop()
            await jarvis.interrupt()
            if cut_in() and not ears.wake.is_set() and not (stop is not None and stop.is_set()):
                print("(cut off: listening)")
                return "cut-in"                      # the user is already talking: no chime
            if stop is not None and stop.is_set():
                stop.clear()
                ears.wake.clear()
                print("(stopped)")
                speaker.say("Stopped.")
                return "stopped"
            ears.wake.clear()
            chime("listen")
            return "barge-in"
        if flag.get("not_for_me"):
            print("(ignored: sounded like you were talking to someone else)")
            set_hud("idle")
            return "not for me"
        print(f"JARVIS: {reply.strip()}")
        while speaker.speaking and not ears.wake.is_set() and not cut_in():
            await asyncio.sleep(0.05)
        if cut_in():
            speaker.stop()
            print("(cut off: listening)")
            return "cut-in"
        if ears.wake.is_set():
            speaker.stop()
            ears.wake.clear()
            chime("listen")
            return "barge-in"
        return "answered"

    async def listen_and_answer(start_timeout: float, cue: bool, screen: bool = False, lead: bool = False) -> str:
        """'' when nothing (or nothing for JARVIS) was said; else turn()'s outcome. `lead`: the user
        cut JARVIS off and is already talking, so the recording starts with what was just heard."""
        if cue:
            chime("listen")
        set_hud("listening")
        frames = None
        if lead and barged is not None:
            frames = ears.lead_in()
            barged.clear()
        audio = await asyncio.to_thread(ears.record_utterance, start_timeout, lead=frames)
        if voiceid is not None and audio.size and await asyncio.to_thread(
                voiceid.verdict, after_cue(audio) if cue else audio) == "someone else":
            print("(ignored: not your voice)")       # never transcribed, never sent to Claude
            set_hud("idle")
            return ""
        text = await asyncio.to_thread(ears.transcribe, audio)
        if text and speaker.echo.is_echo(text):
            print(f"(ignored: heard my own voice: {text[:60]})")
            text = ""
        if not text:
            set_hud("idle")
            return ""
        said = text.lower().strip(" .!,")
        if said in ("goodbye", "shut down", "stop listening", "go to sleep"):
            speaker.say(f"Very good, {address}. I'll be here.")
            raise SystemExit
        if said.removeprefix("jarvis").strip(" ,") in STOP_WORDS:
            print(f"\nYou: {text}")
            speaker.say("Of course.")
            set_hud("idle")
            return ""
        if local(text):
            return ""
        return await turn(text, follow_up=screen)

    def local(text: str) -> bool:
        """A laptop command (the HUD): done here, never sent to Claude."""
        from .trust import stop_all, wants_stop_all
        if wants_stop_all(text):                      # "Jarvis, stop everything" (1.12): the emergency stop
            print(f"\nYou: {text}")
            reply = stop_all("voice")["say"]
            if stop is not None:
                stop.clear()                          # nothing is running here: don't cut the next request
            speaker.say(reply)
            set_hud("idle")
            return True
        from . import routines
        said = routines.heard(text)                   # "Jarvis, homework time": a routine's phrase (1.13)
        if said is not None:
            print(f"\nYou: {text}")
            speaker.say(said)
            set_hud("idle")
            return True
        if on_command is None:
            return False
        try:
            reply = on_command(text)
        except Exception:
            log.exception("local command failed")
            return False
        if reply is None:
            return False
        print(f"\nYou: {text}")
        if reply:
            speaker.say(reply)
        set_hud("idle")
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
            if cut_in():                             # talked over a reminder or the greeting
                got = ("cut-in", None)
            elif await asyncio.to_thread(ears.wait_for_wake, 0.25):
                got = ("voice", None)
        speaker.stop()
        if got[0] == "typed":
            if not local(got[1]):
                await turn(got[1])
            continue
        try:
            if got[0] == "cut-in":
                r = await listen_and_answer(5.0, cue=False, lead=True)
            else:
                r = await listen_and_answer(6.0, cue=True)
            # follow-up window: keep talking without saying "Hey Jarvis" again. What's heard there is
            # checked for being meant for JARVIS, unless "Hey Jarvis" or a cut-in started it (then it is).
            while r in ("answered", "barge-in", "cut-in"):
                r = await listen_and_answer(5.0, cue=False, screen=(r == "answered"), lead=(r == "cut-in"))
        except SystemExit:
            await asyncio.to_thread(speaker.wait, 10)
            return
