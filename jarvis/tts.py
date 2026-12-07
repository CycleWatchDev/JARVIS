"""JARVIS's laptop voices: natural neural speech that runs on this laptop, free and offline.

Two engines, both on onnxruntime (already used for the wake word):
  kokoro  (kokoro-onnx): the most natural. Its British men (George, Lewis, Daniel) are calm,
          refined RP voices; "JARVIS" mixes George's poise with Lewis's depth.
  piper   (piper-tts): lighter and faster; the semaine pack's RP men (Obadiah, Spike).
Ryan (Microsoft's online voice, through edge-tts) stays the default, the user's choice; it is also the fallback
while a laptop voice is downloading or if it ever fails.

Model files are fetched once into ~/.jarvis/voices and checked against the SHA-256 written here,
so a damaged or swapped file is never loaded.
"""
from __future__ import annotations

import hashlib
import logging
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Voice:
    engine: str            # kokoro | piper | edge
    name: str              # the engine's own name for it
    label: str
    note: str = ""


# The order here is the order on the Settings page.
VOICES: dict[str, Voice] = {
    "edge:en-GB-RyanNeural": Voice("edge", "en-GB-RyanNeural", "Ryan",
                                   "JARVIS's voice: Microsoft's British neural voice. Needs the internet."),
    "kokoro:jarvis": Voice("kokoro", "bm_george+bm_lewis", "JARVIS",
                           "George's poise with Lewis's depth: calm, refined British. Most natural."),
    "kokoro:bm_george": Voice("kokoro", "bm_george", "George", "Refined older British gentleman."),
    "kokoro:bm_lewis": Voice("kokoro", "bm_lewis", "Lewis", "Deeper, measured British."),
    "kokoro:bm_daniel": Voice("kokoro", "bm_daniel", "Daniel", "Lighter, crisp British."),
    "piper:obadiah": Voice("piper", "obadiah", "Obadiah (fast)", "Deep, unhurried RP. Quickest to answer."),
    "piper:spike": Voice("piper", "spike", "Spike (fast)", "Brisker RP. Quickest to answer."),
}
DEFAULT_VOICE = "edge:en-GB-RyanNeural"      # the user's choice (2026-12-06): the laptop voices are options
JARVIS_BLEND = (("bm_george", 0.6), ("bm_lewis", 0.4))


@dataclass(frozen=True)
class ModelFile:
    name: str
    url: str
    sha256: str
    size: int


_KOKORO = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
_PIPER = "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_GB/semaine/medium/"
FILES: dict[str, list[ModelFile]] = {
    "kokoro": [
        ModelFile("kokoro-v1.0.int8.onnx", _KOKORO + "kokoro-v1.0.int8.onnx",
                  "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb", 92361271),
        ModelFile("voices-v1.0.bin", _KOKORO + "voices-v1.0.bin",
                  "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d", 28214398),
    ],
    "piper": [
        ModelFile("en_GB-semaine-medium.onnx", _PIPER + "en_GB-semaine-medium.onnx",
                  "d6dab6f3b92db43ea3f78c7f20dc8eadb47a1f15d8a1c9d451cf3ccd201a2f66", 76737711),
        ModelFile("en_GB-semaine-medium.onnx.json", _PIPER + "en_GB-semaine-medium.onnx.json",
                  "6425dcb878684043b77d772b173ae006d86a583b110303edda48b8438ecee5ee", 5076),
    ],
}


class NotReady(RuntimeError):
    """The voice's model files aren't on the laptop yet (a download has been started)."""


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _fetch(url: str, dest: Path, progress: Callable[[int], None]) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "jarvis-voice"})
    with urllib.request.urlopen(req, timeout=30) as r, open(dest, "wb") as out:
        while True:
            block = r.read(1 << 16)
            if not block:
                break
            out.write(block)
            progress(len(block))


class LocalVoices:
    """Downloads, checks and runs the laptop voices. Engines load once and are reused."""

    def __init__(self, folder: Path, fetch=None, engines: dict | None = None):
        self.folder = Path(folder)
        self._fetch = fetch or _fetch
        self._engines: dict = dict(engines or {})      # engine -> loaded model (tests pass fakes)
        self._lock = threading.Lock()
        self._jobs: dict[str, dict] = {}               # engine -> {"done": bytes, "total": bytes, "error"}
        self._verified: set[str] = set()

    # --- files ----------------------------------------------------------------------------------
    def path(self, engine: str, name: str) -> Path:
        return self.folder / engine / name

    def ready(self, engine: str) -> bool:
        if engine in self._engines or engine in self._verified:
            return True
        files = FILES.get(engine)
        if not files:
            return False
        if all(self.path(engine, f.name).exists() and self.path(engine, f.name).stat().st_size == f.size
               for f in files):
            self._verified.add(engine)
            return True
        return False

    def status(self, engine: str) -> dict:
        if engine == "edge":
            return {"ready": True, "downloading": False}
        job = self._jobs.get(engine)
        if self.ready(engine):
            return {"ready": True, "downloading": False}
        if job and not job.get("error") and not job.get("finished"):
            return {"ready": False, "downloading": True,
                    "progress": round(job["done"] / max(job["total"], 1), 3)}
        size = sum(f.size for f in FILES.get(engine, []))
        return {"ready": False, "downloading": False, "error": (job or {}).get("error", ""),
                "size_mb": round(size / 1e6)}

    def download(self, engine: str, wait: bool = False) -> bool:
        """Starts fetching an engine's files (once). True when they're already here."""
        if engine not in FILES:
            return engine == "edge"
        if self.ready(engine):
            return True
        with self._lock:
            job = self._jobs.get(engine)
            if job and not job.get("finished"):
                t = job["thread"]
            else:
                job = {"done": 0, "total": sum(f.size for f in FILES[engine]), "error": "", "finished": False}
                t = threading.Thread(target=self._download, args=(engine, job), name=f"jarvis-voice-{engine}",
                                     daemon=True)
                job["thread"] = t
                self._jobs[engine] = job
                t.start()
        if wait:
            t.join()
            return self.ready(engine)
        return False

    def _download(self, engine: str, job: dict) -> None:
        try:
            for f in FILES[engine]:
                dest = self.path(engine, f.name)
                if dest.exists() and dest.stat().st_size == f.size and sha256(dest) == f.sha256:
                    job["done"] += f.size
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                part = dest.with_name(dest.name + ".part")

                def progress(n, job=job):
                    job["done"] += n
                self._fetch(f.url, part, progress)
                if sha256(part) != f.sha256:
                    part.unlink(missing_ok=True)
                    raise RuntimeError(f"{f.name} didn't match its checksum")
                part.replace(dest)
            self._verified.add(engine)
        except Exception as exc:
            job["error"] = str(exc)[:160] if isinstance(exc, RuntimeError) else "the download failed (check the internet)"
            log.warning("voice download (%s) failed: %s", engine, type(exc).__name__)
        finally:
            job["finished"] = True

    # --- speaking -------------------------------------------------------------------------------
    def _engine(self, engine: str):
        with self._lock:
            if engine in self._engines:
                return self._engines[engine]
        if not self.ready(engine):
            self.download(engine)
            raise NotReady(engine)
        if engine == "kokoro":
            from kokoro_onnx import Kokoro
            model = Kokoro(str(self.path("kokoro", "kokoro-v1.0.int8.onnx")),
                           str(self.path("kokoro", "voices-v1.0.bin")))
        elif engine == "piper":
            from piper_tts import PiperVoice
            model = PiperVoice.load(str(self.path("piper", "en_GB-semaine-medium.onnx")))
        else:
            raise ValueError(engine)
        with self._lock:
            self._engines[engine] = model
        return model

    def synth(self, key: str, text: str, speed: float = 1.0):
        """-> (int16 samples, sample rate). Raises NotReady while the files are downloading."""
        import numpy as np
        v = VOICES[key]
        model = self._engine(v.engine)
        if v.engine == "kokoro":
            style = v.name
            if "+" in v.name:                         # a blend: mix the voices' style vectors
                style = sum(w * model.get_voice_style(n) for n, w in JARVIS_BLEND)
            samples, sr = model.create(text, voice=style, speed=float(speed), lang="en-gb")
            pcm = np.clip(np.asarray(samples, dtype=np.float32), -1, 1)
            return (pcm * 32767).astype(np.int16), int(sr)
        from piper_tts import SynthesisConfig
        sid = model.config.speaker_id_map.get(v.name, 0)
        cfg = SynthesisConfig(speaker_id=sid, length_scale=1.0 / max(float(speed), 0.1))
        parts, sr = [], 22050
        for chunk in model.synthesize(text, syn_config=cfg):
            parts.append(chunk.audio_int16_array)
            sr = chunk.sample_rate
        return (np.concatenate(parts) if parts else np.zeros(0, dtype=np.int16)), int(sr)
