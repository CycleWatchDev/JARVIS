"""Talking to JARVIS from the phone (used by companion.py).

The phone records while you hold 🎙 and sends the clip to the laptop as one signed request. The laptop
turns it into text with the same speech model voice mode uses (on the laptop: nothing goes to the
internet), and the phone sends that text as an ordinary message: the same path, the same safety rules as
typing it. The clip itself is never saved.

JARVIS's answer can be read out on the phone in his own voice (the Ryan voice, made the same way as on
the laptop).

Hands-free: with 👂 on, the phone listens for loud sounds itself and sends each burst of speech here. Only
words that start with "Jarvis" (or "Hey Jarvis") go any further; everything else is dropped unread."""
from __future__ import annotations

import asyncio
import io
import logging
import re
import threading

log = logging.getLogger("jarvis.phone_voice")

MAX_CLIP = 2 * 1024 * 1024           # about four minutes of phone audio; the page stops at one minute
MAX_SPEAK = 1500                     # characters read out at once
_lock = threading.Lock()             # one phone clip at a time
# "Jarvis", "Hey Jarvis", "OK Jarvis, ..." at the start (the speech model sometimes hears Jervis or Jarvas)
WAKE = re.compile(r"^\W*(?:(?:hey|hi|hello|ok|okay|yo)\W+)?j[ae]rv[ai]s\b\W*(.*)$", re.I | re.S)


def wake(text: str) -> tuple[bool, str]:
    """(said "Jarvis" first, the rest of what was said)."""
    m = WAKE.match(str(text or ""))
    if not m:
        return False, ""
    rest = m.group(1).strip()
    return True, rest[:1].upper() + rest[1:]


def decode(data: bytes, rate: int = 16000):
    """A phone recording (mp4/AAC from an iPhone, webm/Opus from Android) as mono float32 samples.

    Done with PyAV directly: faster-whisper's own decode_audio passes an option PyAV 19 removed, so it
    fails on every clip with a TypeError."""
    import av
    import numpy as np
    chunks = []
    resampler = av.AudioResampler(format="s16", layout="mono", rate=rate)
    with av.open(io.BytesIO(data), mode="r") as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            return np.zeros(0, dtype=np.float32)
        frames = container.decode(stream)
        while True:
            try:
                frame = next(frames)
            except StopIteration:
                break
            except av.error.InvalidDataError:      # a damaged packet: skip it, keep the rest
                continue
            for f in resampler.resample(frame):
                chunks.append(f.to_ndarray().reshape(-1))
        for f in resampler.resample(None):
            chunks.append(f.to_ndarray().reshape(-1))
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks).astype(np.float32) / 32768.0


def transcribe(data: bytes, model) -> str:
    """The words in a phone recording (mp4/AAC from an iPhone, webm/Opus from Android)."""
    audio = decode(data)
    if audio.size < 16000 * 0.3:
        return ""
    with _lock:
        segs, _ = model.transcribe(audio, language="en", vad_filter=True,
                                   initial_prompt="Jarvis, Schoology, assignment, homework.")
        return " ".join(s.text.strip() for s in segs).strip()


def speech(text: str, voice: str | None = None) -> bytes:
    """JARVIS's voice saying text, as MP3 (b'' when it can't be made, such as with no internet)."""
    from .voice import VOICE, speakable
    words = speakable(str(text or ""))[:MAX_SPEAK].strip()
    if not words:
        return b""
    import edge_tts

    async def go() -> bytes:
        buf = bytearray()
        async for chunk in edge_tts.Communicate(words, voice or VOICE).stream():
            if chunk.get("type") == "audio":
                buf.extend(chunk["data"])
        return bytes(buf)
    try:
        return asyncio.run(go())
    except Exception as exc:
        log.warning("phone voice unavailable: %s", type(exc).__name__)
        return b""
