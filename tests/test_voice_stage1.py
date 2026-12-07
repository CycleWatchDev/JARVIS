"""Stage 1: the laptop voice (tts.py), its settings (prefs.py) and barge-in (voice.BargeIn).
Offline: fake engines, fake downloads, a fake microphone and speaker. Nothing is played or fetched."""
import asyncio
import hashlib
import json
import queue
import sys
import threading
import types

import numpy as np
import pytest

from jarvis import tts, voice
from jarvis.prefs import DEFAULTS, SPEC, Prefs


# --- settings -----------------------------------------------------------------------------------

def test_every_setting_has_a_default_and_checks_its_values(tmp_path):
    p = Prefs(tmp_path)
    assert p.get("voice") == tts.DEFAULT_VOICE == "edge:en-GB-RyanNeural"      # the user kept Ryan
    assert p.set("voice_speed", 9)["voice_speed"] == 1.4 and p.set("voice_volume", -3)["voice_volume"] == 0.1
    for bad in ("../x", "edge:en-US-GuyNeural", ""):
        with pytest.raises(ValueError):
            p.set("voice", bad)
    with pytest.raises(ValueError):
        p.set("voice_speed", float("nan"))
    with pytest.raises(KeyError):
        p.set("JARVIS_VOICE", "x")
    assert set(DEFAULTS) == set(SPEC)


def test_a_bad_value_in_the_file_falls_back_to_the_default(tmp_path):
    (tmp_path / "app_prefs.json").write_text(json.dumps({"voice": "evil", "voice_speed": 1.2, "music": False}))
    p = Prefs(tmp_path)
    assert p.get("voice") == "edge:en-GB-RyanNeural" and p.get("voice_speed") == 1.2 and p.get("music") is False


def test_watchers_hear_changes(tmp_path):
    p, heard = Prefs(tmp_path), []
    p.watch(lambda k, v: heard.append((k, v)))
    p.set("barge_sensitivity", 0.9)
    assert heard == [("barge_sensitivity", 0.9)]


def test_text_and_switch_sets_take_only_plain_values(tmp_path):
    p = Prefs(tmp_path)
    assert p.set("hud_city", "  Lancaster,   PA ")["hud_city"] == "Lancaster, PA"
    with pytest.raises(ValueError):
        p.set("hud_city", "<script>")
    assert p.set("hud_tiles", ["music", "clock"])["hud_tiles"] == ["clock", "music"]
    with pytest.raises(ValueError):
        p.set("hud_tiles", ["clock", "passwords"])


# --- downloading a voice ------------------------------------------------------------------------

def fake_files(monkeypatch, blobs: dict[str, bytes]):
    files = [tts.ModelFile(n, "https://example.test/" + n, hashlib.sha256(b).hexdigest(), len(b))
             for n, b in blobs.items()]
    monkeypatch.setitem(tts.FILES, "piper", files)

    def fetch(url, dest, progress):
        data = blobs[url.rsplit("/", 1)[1]]
        dest.write_bytes(data)
        progress(len(data))
    return fetch


def test_a_voice_downloads_once_and_is_checked(tmp_path, monkeypatch):
    calls = []
    fetch = fake_files(monkeypatch, {"a.onnx": b"model" * 10, "a.onnx.json": b"{}"})
    lv = tts.LocalVoices(tmp_path, fetch=lambda *a: calls.append(a[0]) or fetch(*a))
    assert lv.status("piper")["ready"] is False
    assert lv.download("piper", wait=True) is True and len(calls) == 2
    assert lv.status("piper") == {"ready": True, "downloading": False}
    assert lv.download("piper") is True and len(calls) == 2           # already here: not fetched again
    assert not list(tmp_path.rglob("*.part"))


def test_a_damaged_download_is_thrown_away(tmp_path, monkeypatch):
    fake_files(monkeypatch, {"a.onnx": b"good model"})

    def tampered(url, dest, progress):
        dest.write_bytes(b"evil model")
        progress(10)
    lv = tts.LocalVoices(tmp_path, fetch=tampered)
    assert lv.download("piper", wait=True) is False
    st = lv.status("piper")
    assert not st["ready"] and "checksum" in st["error"]
    assert not (tmp_path / "piper" / "a.onnx").exists() and not list(tmp_path.rglob("*.part"))


def test_speaking_before_the_download_starts_it(tmp_path, monkeypatch):
    fake_files(monkeypatch, {"a.onnx": b"x"})
    started = threading.Event()
    lv = tts.LocalVoices(tmp_path, fetch=lambda url, dest, progress: started.wait(2) or dest.write_bytes(b"x"))
    with pytest.raises(tts.NotReady):
        lv.synth("piper:obadiah", "Hello.")
    assert lv.status("piper")["downloading"]
    started.set()


def test_every_voice_is_british_and_files_are_pinned():
    for key, v in tts.VOICES.items():
        assert v.engine in ("kokoro", "piper", "edge")
        if v.engine == "kokoro":
            assert all(n.startswith("bm_") for n in v.name.split("+"))     # British men only
        if v.engine == "edge":
            assert v.name.startswith("en-GB-")
    for files in tts.FILES.values():
        for f in files:
            assert len(f.sha256) == 64 and f.url.startswith("https://") and f.size > 0


# --- the engines (fakes with the real libraries' shapes) ----------------------------------------

class FakeKokoro:
    def __init__(self):
        self.calls = []

    def get_voice_style(self, name):
        return np.full(4, {"bm_george": 1.0, "bm_lewis": 2.0}[name], dtype=np.float32)

    def create(self, text, voice, speed=1.0, lang="en-us"):
        self.calls.append((text, voice, speed, lang))
        return np.full(2400, 0.5, dtype=np.float32), 24000


class FakePiper:
    config = types.SimpleNamespace(speaker_id_map={"prudence": 0, "spike": 1, "obadiah": 2})

    def __init__(self):
        self.cfgs = []

    def synthesize(self, text, syn_config=None):
        self.cfgs.append(syn_config)
        yield types.SimpleNamespace(audio_int16_array=np.ones(100, np.int16), sample_rate=22050)
        yield types.SimpleNamespace(audio_int16_array=np.ones(50, np.int16), sample_rate=22050)


def test_jarvis_blend_is_george_and_lewis_in_a_british_accent(tmp_path):
    k = FakeKokoro()
    lv = tts.LocalVoices(tmp_path, engines={"kokoro": k})
    pcm, sr = lv.synth("kokoro:jarvis", "Good evening, sir.", 1.1)
    text, style, speed, lang = k.calls[0]
    assert np.allclose(style, 0.6 * 1.0 + 0.4 * 2.0) and lang == "en-gb" and speed == 1.1
    assert sr == 24000 and pcm.dtype == np.int16 and pcm.max() == 16383


def test_piper_picks_the_speaker_and_speed(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "piper_tts", types.SimpleNamespace(
        SynthesisConfig=lambda **k: types.SimpleNamespace(**k)))
    pp = FakePiper()
    lv = tts.LocalVoices(tmp_path, engines={"piper": pp})
    pcm, sr = lv.synth("piper:obadiah", "Very good.", 1.25)
    assert pp.cfgs[0].speaker_id == 2 and pp.cfgs[0].length_scale == pytest.approx(0.8)
    assert len(pcm) == 150 and sr == 22050


# --- the Speaker: chosen voice, fallback to the old voice ---------------------------------------

def speaker(tmp_path, prefs, laptop):
    sp = voice.Speaker(cache_dir=tmp_path, prefs=prefs, local=laptop)
    sp._synth_neural = lambda text: (np.full(10, 7, np.int16), 24000)     # "the old voice"
    return sp


class NotYet:
    def synth(self, *a):
        raise tts.NotReady("kokoro")


def test_the_laptop_voice_speaks_with_the_chosen_speed(tmp_path):
    p = Prefs(tmp_path)
    p.set("voice", "kokoro:jarvis")
    p.set("voice_speed", 0.9)
    p.set("voice_finish", "none")
    k = FakeKokoro()
    sp = speaker(tmp_path, p, tts.LocalVoices(tmp_path, engines={"kokoro": k}))
    pcm, sr = sp.synthesize("Hello there.")
    assert sr == 24000 and len(pcm) == 2400 and k.calls[0][2] == 0.9
    assert sp.voice_label == "JARVIS"


def test_while_downloading_the_old_voice_speaks_unless_switched_off(tmp_path):
    p = Prefs(tmp_path)
    p.set("voice", "piper:obadiah")
    sp = speaker(tmp_path, p, NotYet())
    pcm, _ = sp.synthesize("Hello there.")
    assert pcm[0] == 7 and "downloading" in sp.fell_back
    p.set("voice_fallback", False)
    assert sp.synthesize("Hello there.") is None


def test_choosing_the_old_voice_uses_it_and_its_speed(tmp_path):
    p = Prefs(tmp_path)
    p.set("voice", "edge:en-GB-RyanNeural")
    sp = speaker(tmp_path, p, NotYet())
    assert sp.synthesize("Hi.")[0][0] == 7 and sp.edge_rate() == sp.rate
    p.set("voice_speed", 1.2)
    assert sp.edge_rate() == "+20%"


def test_without_settings_it_is_the_old_voice_as_before(tmp_path):
    sp = voice.Speaker(cache_dir=tmp_path)
    assert sp.choice() == "edge:en-GB-RyanNeural" and sp.laptop is None


def test_the_finish_setting_overrides_voice_match(tmp_path, monkeypatch):
    monkeypatch.setenv("JARVIS_VOICE_STYLE", "crisp")
    p = Prefs(tmp_path)
    sp = voice.Speaker(cache_dir=tmp_path, prefs=p, local=NotYet())
    assert sp.finish() == "crisp"
    p.set("voice_finish", "suit")
    assert sp.finish() == "suit"
    p.set("voice_finish", "none")
    assert sp.finish() == ""


def test_volume_is_applied_when_playing(tmp_path, monkeypatch):
    played = []
    monkeypatch.setitem(sys.modules, "sounddevice", types.SimpleNamespace(
        play=lambda data, sr, device=None: played.append(data.copy()), stop=lambda: None, wait=lambda: None))
    p = Prefs(tmp_path)
    p.set("voice", "kokoro:bm_george")
    p.set("voice_volume", 0.5)
    p.set("voice_finish", "none")
    sp = voice.Speaker(cache_dir=tmp_path, prefs=p, local=tts.LocalVoices(tmp_path, engines={"kokoro": FakeKokoro()}))
    sp.say("Testing the volume.")
    sp.wait(5)
    assert played and abs(float(played[0].max()) - 0.25) < 0.01      # 0.5 loud x half volume
    assert sp.recent_level(5) > 0                                    # barge-in knows he was talking


# --- barge-in --------------------------------------------------------------------------------------

def run(b, frames):
    return [b.update(m, p) for m, p in frames]


@pytest.mark.parametrize("s", [0.0, 0.5, 1.0])
def test_jarvis_hearing_himself_on_laptop_speakers_never_cuts_in(s):
    rng = np.random.default_rng(1)
    b = voice.BargeIn(s)
    playing = 0.1 + 0.08 * rng.random(300)                   # his voice rising and falling
    echo = playing * 0.35 * (1 + 0.4 * rng.standard_normal(300).clip(-1, 1))
    assert not any(run(b, zip(np.abs(echo), playing)))


def test_talking_over_him_cuts_in_quickly():
    b = voice.BargeIn(0.5)
    run(b, [(0.035, 0.1)] * 30)                               # learns: echo is ~0.35 of playback
    hits = run(b, [(0.035 + 0.25, 0.1)] * 10)                  # "no, wait..." clearly louder
    assert True in hits and hits.index(True) <= 4               # within ~0.3-0.4 s


def test_a_quiet_word_under_a_loud_jarvis_is_missed_on_speakers_but_heard_on_headphones():
    speakers = voice.BargeIn(0.5)
    run(speakers, [(0.06, 0.15)] * 30)
    assert not any(run(speakers, [(0.06 + 0.04, 0.15)] * 10))  # quiet "wait" vs a loud echo
    headphones = voice.BargeIn(0.5)
    run(headphones, [(0.004, 0.15)] * 30)                      # nothing comes back into the mic
    assert any(run(headphones, [(0.05, 0.15)] * 10))           # the same quiet "wait" counts


def test_higher_sensitivity_reacts_sooner():
    def frames_to_cut(s):
        b = voice.BargeIn(s)
        run(b, [(0.02, 0.1)] * 30)
        return run(b, [(0.12, 0.1)] * 10).index(True)
    assert frames_to_cut(1.0) < frames_to_cut(0.0)


def test_nothing_happens_before_it_has_heard_him_or_when_he_is_quiet():
    b = voice.BargeIn(1.0)
    assert not any(run(b, [(0.5, 0.1)] * 5))                   # still learning his echo
    assert not any(run(voice.BargeIn(1.0), [(0.5, 0.0)] * 40))  # JARVIS silent: nothing to cut


class FakeSpeakerLevel:
    def __init__(self, level=0.1):
        self.level, self.speaking, self.stopped = level, True, 0

    def recent_level(self, window=0.4):
        return self.level

    def stop(self):
        self.stopped += 1
        self.speaking = False


def bare_ears(prefs=None):
    from collections import deque
    ears = voice.Ears.__new__(voice.Ears)
    ears.np, ears.rec_q, ears.on_level, ears.frames_seen, ears.loudest = np, None, None, 0, 0
    ears.wake_q = queue.Queue(maxsize=50)
    ears.recent, ears.barged = deque(maxlen=14), threading.Event()
    ears.attach_speaker(FakeSpeakerLevel(), prefs)
    return ears


def frame(level):
    return (np.ones(voice.FRAME, np.float32) * level * 32767).astype(np.int16)


def test_a_cut_in_stops_him_and_keeps_the_start_of_what_was_said(tmp_path):
    ears = bare_ears()
    for _ in range(20):
        ears._on_audio(frame(0.03)[:, None], voice.FRAME, None, None)
        ears._check_barge(frame(0.03))
    for _ in range(6):
        f = frame(0.3)
        ears._on_audio(f[:, None], voice.FRAME, None, None)
        ears._check_barge(f)
    assert ears.barged.is_set() and ears.speaker.stopped == 1
    lead = ears.lead_in()
    assert 4 <= len(lead) <= 9 and lead[-1].max() > 9000


def test_barge_in_can_be_switched_off(tmp_path):
    p = Prefs(tmp_path)
    ears = bare_ears(p)
    assert ears.barge_on()
    p.set("barge_in", False)
    assert not ears.barge_on()
    p.set("barge_sensitivity", 1.0)
    assert ears.barge.need == 2                                  # the slider reaches the detector


def test_recording_after_a_cut_in_starts_already_talking():
    ears = bare_ears()
    lead = [frame(0.3) for _ in range(5)]

    def feed():
        while ears.rec_q is None:
            pass
        q = ears.rec_q
        for _ in range(12):
            q.put(frame(0.0))
    threading.Thread(target=feed, daemon=True).start()
    audio = ears.record_utterance(2.0, silence_sec=0.5, lead=lead)
    assert audio.size >= 5 * voice.FRAME and audio[:voice.FRAME].max() > 0.29


# --- the conversation: cut in mid-reply ---------------------------------------------------------

class CutInEars:
    """'Hey Jarvis', a question, then the user talks over the answer."""

    def __init__(self, cut_after_chunks=1):
        self.wake, self.barged = threading.Event(), threading.Event()
        self.wake.set()
        self.confirming = False
        self.recorded = []
        self.lines = ["read me my emails", "no, wait, just the first one", "goodbye"]

    def wait_for_wake(self, timeout=None):
        ok = self.wake.wait(timeout)
        if ok:
            self.wake.clear()
        return ok

    def lead_in(self):
        return ["lead"]

    def record_utterance(self, start_timeout=6.0, *a, lead=None, **k):
        self.recorded.append(lead)
        if not self.lines:
            return np.zeros(0, np.float32)
        self.text = self.lines.pop(0)
        return np.ones(8000, np.float32)

    def transcribe(self, audio):
        return self.text if audio.size else ""


class SlowJarvis:
    def __init__(self, ears):
        self.ears, self.prompts, self.interrupts = ears, [], 0

    async def stream(self, text):
        self.prompts.append(text)
        yield "You have twelve emails. "
        if "emails" in text:
            self.ears.barged.set()                      # the user talks over him here
            await asyncio.sleep(0.3)
            yield "The first is from your teacher. The second is a newsletter."

    async def interrupt(self):
        self.interrupts += 1


class QuietSpeaker:
    def __init__(self):
        self.said, self.echo, self.speaking = [], types.SimpleNamespace(is_echo=lambda t: False), False

    async def speak_stream(self, chunks, interrupted=lambda: False, on_text=None):
        out = []
        async for c in chunks:
            if interrupted():
                break
            out.append(c)
        self.said.append("".join(out).strip())
        return "".join(out)

    def say(self, text):
        self.said.append(text)

    def stop(self):
        pass

    def wait(self, timeout=None):
        pass


def test_cutting_in_stops_the_reply_and_hears_the_new_words_without_a_chime(monkeypatch):
    chimes = []
    monkeypatch.setattr(voice, "chime", lambda *a, **k: chimes.append(a))
    ears = CutInEars()
    j, sp = SlowJarvis(ears), QuietSpeaker()

    async def go():
        try:
            await asyncio.wait_for(voice.converse(j, sp, ears), 3)
        except asyncio.TimeoutError:
            pass
    asyncio.run(go())
    assert sp.said[0] == "You have twelve emails."              # the rest was never spoken
    assert j.interrupts >= 1 and j.prompts[1].startswith("no, wait, just the first one")
    assert ears.recorded[1] == ["lead"]                          # started with what was just heard
    assert len(chimes) == 1                                      # only the first "Hey Jarvis"


def test_cutting_in_on_a_question_is_an_early_answer_not_a_new_request(monkeypatch):
    monkeypatch.setattr(voice, "chime", lambda *a, **k: None)
    ears = CutInEars()
    ears.lines = ["yes go ahead"]

    class Sp(QuietSpeaker):
        def say(self, text):
            super().say(text)
            if "permission" in text:
                ears.barged.set()                                # "yes" over the question
    sp = Sp()
    ok = asyncio.run(voice.VoiceConfirmer(sp, ears).ask("delete the file notes.txt"))
    assert ok is True and ears.recorded == [["lead"]] and not ears.barged.is_set()
    assert ears.confirming is False


def test_an_echo_of_the_question_cutting_in_never_approves(monkeypatch):
    monkeypatch.setattr(voice, "chime", lambda *a, **k: None)
    ears = CutInEars()
    q = "I'd like to delete the file notes.txt. Do I have your permission?"
    ears.lines = [q, q]

    class Sp(QuietSpeaker):
        def say(self, text):
            super().say(text)
            if "permission" in text:
                ears.barged.set()
    assert asyncio.run(voice.VoiceConfirmer(Sp(), ears).ask("delete the file notes.txt")) is False


# --- the Settings page's voice controls -----------------------------------------------------------

def test_settings_list_voices_and_test_voice_speaks(tmp_path):
    from jarvis.app import Api
    said = []
    sp = types.SimpleNamespace(laptop=tts.LocalVoices(tmp_path), fell_back="", say=said.append, stop=lambda: None)
    ui = types.SimpleNamespace(prefs=Prefs(tmp_path), speaker=sp)
    api = Api(ui)
    opts = api.voice_options()
    assert opts["current"] == "edge:en-GB-RyanNeural" and [v["key"] for v in opts["voices"]] == list(tts.VOICES)
    assert next(v for v in opts["voices"] if v["engine"] == "edge")["ready"] is True
    assert api.test_voice() is True and "how I'll sound" in said[0]
    assert api.voice_download("../../etc") == {"ok": False}


def test_a_voice_cards_play_button_uses_that_voice_once(tmp_path):
    from jarvis.app import Api
    p = Prefs(tmp_path)
    p.set("voice_finish", "none")
    k = FakeKokoro()
    sp = speaker(tmp_path, p, tts.LocalVoices(tmp_path, engines={"kokoro": k}))
    sp.synthesize("Hello there.", "kokoro:bm_lewis")
    assert k.calls[0][1] == "bm_lewis"
    assert p.get("voice") == "edge:en-GB-RyanNeural"                  # previewing doesn't choose it
    said = []
    fake = types.SimpleNamespace(say_as=lambda key, text: said.append(key), stop=lambda: None)
    api = Api(types.SimpleNamespace(prefs=p, speaker=fake))
    assert api.preview_voice("piper:spike") is True and said == ["piper:spike"]
    assert api.preview_voice("C:/evil.onnx") is False


def test_every_feature_page_has_a_sidebar_icon_and_its_own_design():
    import re
    from jarvis.app import WEB
    js = (WEB / "app.js").read_text(encoding="utf-8")
    pages = re.findall(r"FEATURE_PAGES\.(\w+) = \{", js)
    icons = set(re.findall(r"^\s{4}(\w+): '", js[js.index("const ICONS"):js.index("const icon =")], re.M))
    assert "voice" in pages and set(pages) <= icons
    for k in pages:
        assert f'["{k}", ' in js                                      # it's on the sidebar too
