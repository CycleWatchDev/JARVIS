"""Knowing the user's voice: JARVIS only acts on what the user says, not on other people in the room.

`python -m jarvis voice-enroll` records six short sentences and saves a voiceprint, a list of 192
numbers, in the data folder (voiceprint.npz). It never leaves the laptop: not to Claude, not to git,
not to the logs. `--forget` deletes it; without one JARVIS listens to anyone, as before.

With a voiceprint, every utterance is checked before it is even transcribed:
  "you"           -> handled as usual
  "someone else"  -> ignored (and never sent to Claude), including a "yes" to a question
  "unknown"       -> too short to tell (under 0.6 s) or no voiceprint: handled as before

Model: 3D-Speaker CAM++ (VoxCeleb, English), run on the laptop through sherpa-onnx. It is fetched once
from the sherpa-onnx project's GitHub releases and checked against a fixed SHA-256.
"""
from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
import urllib.request
from pathlib import Path

log = logging.getLogger(__name__)

RATE = 16000
MODEL_NAME = "3dspeaker_speech_campplus_sv_en_voxceleb_16k.onnx"
MODEL_URL = ("https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/"
             + MODEL_NAME)
MODEL_SHA256 = "98daf9bcf1c8abf3db374fec4c27a5eda7c58705bb3f180d057b085a72a88bb5"
MIN_SECONDS = 0.6          # shorter than this can't be judged fairly
DEFAULT_THRESHOLD = 0.45   # same voice ~0.6-0.95, another voice ~0.2-0.3 (measured, 2026-12-05)
PRINT_FILE = "voiceprint.npz"

ENROLL_PHRASES = (
    "What do I have due this week, and which one is the hardest?",
    "Remind me tomorrow afternoon to start revising for my English test.",
    "Play some quiet music while I work through my geometry homework.",
    "Open my notes from history class and read me the summary.",
    "Yes, go ahead.",
    "No thanks, leave it for now.",
)


class VoiceIDError(Exception):
    """str() is a plain sentence for the user."""


def model_path(data_dir: Path) -> Path:
    return Path(data_dir) / "models" / MODEL_NAME


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def ensure_model(data_dir: Path, fetch=None) -> Path:
    """The model file, downloaded once and checked. Raises VoiceIDError in plain words."""
    p = model_path(data_dir)
    if p.exists() and _sha256(p) == MODEL_SHA256:
        return p
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".part")
    try:
        (fetch or (lambda url, dest: urllib.request.urlretrieve(url, dest)))(MODEL_URL, str(tmp))
    except Exception as exc:
        raise VoiceIDError("I couldn't download the voice-recognition model. Check the internet and "
                           "try again.") from exc
    if _sha256(tmp) != MODEL_SHA256:
        tmp.unlink(missing_ok=True)
        raise VoiceIDError("The voice-recognition model didn't download correctly, so I deleted it. "
                           "Try again.")
    os.replace(tmp, p)
    return p


def _unit(v):
    import numpy as np
    v = np.asarray(v, dtype=np.float32)
    n = float(np.linalg.norm(v))
    return v / n if n else v


class VoiceID:
    """Scores audio (16 kHz mono float32) against the saved voiceprint. Thread-safe. The voiceprint
    is re-read when the file changes, so enrolling while JARVIS runs takes effect at once."""

    def __init__(self, data_dir: Path, embedder=None, threshold: float | None = None):
        self.data_dir = Path(data_dir)
        self.file = self.data_dir / PRINT_FILE
        self._embedder = embedder              # tests pass a fake; otherwise loaded on first use
        self._override = threshold if threshold is not None else _env_threshold()
        self._lock = threading.Lock()
        self._print = None
        self._mtime = None
        self._last_seconds = 0.0

    # --- the voiceprint -------------------------------------------------------------------
    def _load(self):
        try:
            m = self.file.stat().st_mtime
        except OSError:
            self._print, self._mtime = None, None
            return None
        if m != self._mtime:
            import numpy as np
            try:
                with np.load(self.file) as z:
                    self._print = (_unit(z["vector"]), float(z["threshold"]))
            except Exception:
                log.warning("voiceprint unreadable; listening to everyone until you enroll again")
                self._print = None
            self._mtime = m
        return self._print

    @property
    def enrolled(self) -> bool:
        with self._lock:
            return self._load() is not None

    def details(self) -> dict:
        """What the saved voiceprint says about itself (numbers only)."""
        import numpy as np
        try:
            with np.load(self.file) as z:
                return {"clips": int(z["clips"]), "threshold": float(z["threshold"]),
                        "consistency": float(z["consistency"]) if "consistency" in z else None}
        except Exception:
            return {}

    @property
    def threshold(self) -> float:
        with self._lock:
            p = self._load()
        if self._override is not None:
            return self._override
        return p[1] if p else DEFAULT_THRESHOLD

    def forget(self) -> bool:
        with self._lock:
            had = self.file.exists()
            self.file.unlink(missing_ok=True)
            self._print = self._mtime = None
            return had

    # --- scoring --------------------------------------------------------------------------
    def embed(self, audio):
        if self._embedder is None:
            self._embedder = _SherpaEmbedder(ensure_model(self.data_dir))
        return _unit(self._embedder(audio))

    def score(self, audio) -> float | None:
        """Similarity to the voiceprint, or None (no voiceprint, or too short to judge)."""
        with self._lock:
            p = self._load()
        if p is None or audio is None:
            return None
        audio = trim(audio)                      # score the voice, not the quiet around it
        if len(audio) < MIN_SECONDS * RATE:
            return None
        self._last_seconds = len(audio) / RATE
        return float(p[0] @ self.embed(audio))

    def verdict(self, audio) -> str:
        """'you', 'someone else' or 'unknown'. Never raises: trouble means 'unknown'."""
        try:
            s = self.score(audio)
        except Exception as exc:
            log.warning("voice check unavailable: %s", type(exc).__name__)
            return "unknown"
        if s is None:
            return "unknown"
        t = self.threshold
        v = "you" if s >= t else "someone else"
        log.info("voice check: score %.2f, needs %.2f, %.1f s of speech -> %s",   # numbers only
                 s, t, self._last_seconds, v)
        return v

    # --- enrolling ------------------------------------------------------------------------
    def enroll(self, clips) -> dict:
        """Saves the voiceprint from several clips of the user. Raises VoiceIDError if they don't
        sound like one voice (noise, someone else talking, a clip that's only silence)."""
        import numpy as np
        clips = [c for c in clips if c is not None and len(c) >= MIN_SECONDS * RATE]
        if len(clips) < 4:
            raise VoiceIDError("I didn't catch enough of your voice. Let's try again, a little closer to "
                               "the microphone.")
        vecs = [self.embed(c) for c in clips]
        loo = []
        for i, v in enumerate(vecs):
            others = _unit(np.mean([w for j, w in enumerate(vecs) if j != i], axis=0))
            loo.append(float(v @ others))
        pairs = [float(vecs[i] @ vecs[k]) for i in range(len(vecs)) for k in range(i + 1, len(vecs))]
        if min(pairs) < 0.35:                    # any two clips that don't sound alike
            raise VoiceIDError("Those recordings didn't all sound like the same voice. Try again somewhere "
                               "quieter, with nobody else talking.")
        vector = _unit(np.mean(vecs, axis=0))
        threshold = max(0.35, min(0.55, min(loo) - 0.25))
        self.file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_name(self.file.stem + ".tmp.npz")
        np.savez(tmp, vector=vector, threshold=np.float32(threshold), clips=np.int32(len(vecs)),
                 consistency=np.float32(min(loo)), created=np.float64(time.time()))
        os.replace(tmp, self.file)
        with self._lock:
            self._mtime = None
        return {"clips": len(vecs), "threshold": round(threshold, 2), "consistency": round(min(loo), 2)}


def _env_threshold() -> float | None:
    try:
        v = os.environ.get("JARVIS_VOICE_MATCH")
        return min(0.9, max(0.1, float(v))) if v else None
    except ValueError:
        return None


class _SherpaEmbedder:
    def __init__(self, model: Path):
        import sherpa_onnx
        cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(model=str(model), num_threads=1)
        if not cfg.validate():
            raise VoiceIDError("The voice-recognition model wouldn't load.")
        self.ex = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
        self.lock = threading.Lock()

    def __call__(self, audio):
        import numpy as np
        with self.lock:
            s = self.ex.create_stream()
            s.accept_waveform(RATE, np.ascontiguousarray(audio, dtype=np.float32))
            s.input_finished()
            return self.ex.compute(s)


# ---------------------------------------------------------------------------- enrolling from the CLI

def record_clip(seconds: float = 4.5, device=None):
    """One clip from the microphone, trimmed to where the voice is."""
    import numpy as np
    import sounddevice as sd
    audio = sd.rec(int(seconds * RATE), samplerate=RATE, channels=1, dtype="float32", device=device)
    sd.wait()
    return trim(audio[:, 0])


def trim(audio, frame: int = 320):
    import numpy as np
    if audio.size < frame:
        return audio
    n = audio.size // frame
    rms = np.sqrt(np.mean(audio[: n * frame].reshape(n, frame) ** 2, axis=1))
    floor, peak = float(np.percentile(rms, 10)), float(rms.max())
    loud = np.where(rms >= max(0.01, min(floor * 3, peak * 0.5)))[0]   # also keeps nonstop talking
    if loud.size == 0:
        return audio[:0]
    a, b = max(0, loud[0] - 5), min(n, loud[-1] + 6)
    return audio[a * frame: b * frame]


def test_cli(vid: "VoiceID", tries: int = 6, record=None) -> int:
    """Records a few clips and prints how each one scores, so the user can check it on themselves and
    on someone else. Nothing is saved."""
    if not vid.enrolled:
        print("No voiceprint yet. Run: python -m jarvis voice-enroll")
        return 1
    if record is None:
        from .voice import pick_device
        device = pick_device(os.environ.get("JARVIS_MIC"), "input")
        record = lambda: record_clip(device=device)
    print("\nVoice check: say anything when it says GO (then let someone else try).\n"
          f"A score of {vid.threshold:.2f} or more counts as you. Nothing is saved.\n")
    for i in range(1, tries + 1):
        input(f"  {i}/{tries}  press Enter, then talk... ")
        print("        GO", flush=True)
        clip = record()
        s = vid.score(clip)
        if s is None:
            print("        too short or too quiet to judge")
        else:
            print(f"        score {s:.2f} -> {'YOU' if s >= vid.threshold else 'someone else'}")
    return 0


def enroll_cli(data_dir: Path, forget: bool = False, status: bool = False, test: bool = False) -> int:
    vid = VoiceID(data_dir)
    if forget:
        print("Voiceprint deleted. JARVIS will listen to anyone again." if vid.forget()
              else "There was no voiceprint to delete.")
        return 0
    if status:
        if not vid.enrolled:
            print("Voiceprint: none. JARVIS listens to anyone.")
            return 0
        d = vid.details()
        c = d.get("consistency")
        print(f"Voiceprint: saved, {d.get('clips', '?')} clips, match level {vid.threshold:.2f}"
              + (f", recordings matched each other at {c:.2f}" if c is not None else "") + ".")
        return 0
    if test:
        return test_cli(vid)
    try:
        ensure_model(data_dir)
    except VoiceIDError as exc:
        print(exc)
        return 1
    from .voice import pick_device
    device = pick_device(os.environ.get("JARVIS_MIC"), "input")
    print("\nJARVIS is going to learn your voice. Somewhere quiet, read each sentence out loud when it "
          "says GO.\nIt takes about a minute. The voiceprint stays on this laptop.\n")
    clips = []
    for i, phrase in enumerate(ENROLL_PHRASES, 1):
        print(f"  {i}/{len(ENROLL_PHRASES)}  \"{phrase}\"")
        time.sleep(1.2)
        print("        GO", flush=True)
        clip = record_clip(device=device)
        secs = clip.size / RATE
        print(f"        got {secs:.1f} s" + ("" if secs >= MIN_SECONDS else "  (too quiet, skipped)"))
        clips.append(clip)
    try:
        r = vid.enroll(clips)
    except VoiceIDError as exc:
        print(f"\n{exc}")
        return 1
    print(f"\nDone. JARVIS knows your voice ({r['clips']} clips). It now ignores other voices, even a "
          "'yes'.\nTo undo: python -m jarvis voice-enroll --forget")
    return 0
