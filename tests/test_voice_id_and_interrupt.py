"""Voice ID, talk meant for other people, stopping mid-task and the time limit (2026-12-05).

Fakes stand in for the microphone, speech, voice model and Claude, so these run anywhere and fast."""
import asyncio
import threading
import time

import numpy as np
import pytest

from jarvis import voice, voiceid
from jarvis.voiceid import VoiceID, VoiceIDError

RATE = voiceid.RATE


# --- voice ID ------------------------------------------------------------------------------

def clip(who: str, seconds: float = 1.5):
    """Fake audio: its level says whose voice it is (the fake embedder reads the loudest)."""
    return np.full(int(seconds * RATE), {"me": 0.1, "other": 0.2, "me2": 0.3}[who], dtype=np.float32)


ME, OTHER = np.array([1.0, 0.0, 0.0]), np.array([0.2, 0.98, 0.0])


def fake_embedder(audio):
    tag = round(float(np.max(np.abs(audio))), 1)    # the loudest voice in the clip
    return {0.1: ME, 0.2: OTHER, 0.3: np.array([0.95, 0.05, 0.3])}[tag]


@pytest.fixture
def vid(tmp_path, monkeypatch):
    monkeypatch.delenv("JARVIS_VOICE_MATCH", raising=False)
    return VoiceID(tmp_path, embedder=fake_embedder)


def test_without_a_voiceprint_everyone_is_heard(vid):
    assert not vid.enrolled
    assert vid.verdict(clip("other")) == "unknown"


def test_enrolled_voice_is_you_and_others_are_ignored(vid, tmp_path):
    r = vid.enroll([clip("me"), clip("me2"), clip("me"), clip("me2"), clip("me")])
    assert r["clips"] == 5 and 0.35 <= r["threshold"] <= 0.55
    assert (tmp_path / "voiceprint.npz").exists()
    assert vid.verdict(clip("me")) == "you"
    assert vid.verdict(clip("other")) == "someone else"
    assert vid.verdict(clip("other", 0.3)) == "unknown"            # too short to judge


def test_enrolling_needs_one_consistent_voice(vid):
    with pytest.raises(VoiceIDError, match="same voice"):
        vid.enroll([clip("me"), clip("other"), clip("other"), clip("me"), clip("other")])
    with pytest.raises(VoiceIDError, match="enough of your voice"):
        vid.enroll([clip("me"), clip("me", 0.2)])
    assert not vid.enrolled


def test_forget_and_reenroll_take_effect_while_running(vid, tmp_path):
    vid.enroll([clip("me")] * 5)
    other_instance = VoiceID(tmp_path, embedder=fake_embedder)   # e.g. the running JARVIS
    assert other_instance.verdict(clip("other")) == "someone else"
    assert vid.forget() is True
    assert other_instance.verdict(clip("other")) == "unknown"     # notices the file is gone


def test_voice_checks_are_logged_as_numbers_and_status_shows_the_fit(vid, caplog, capsys, monkeypatch):
    import logging
    from jarvis.voiceid import enroll_cli
    vid.enroll([clip("me"), clip("me2"), clip("me"), clip("me2"), clip("me")])
    with caplog.at_level(logging.INFO, logger="jarvis.voiceid"):
        vid.verdict(clip("other"))
    line = [r.getMessage() for r in caplog.records if "voice check" in r.getMessage()][0]
    assert line.startswith("voice check: score 0.") and line.endswith("someone else")
    d = vid.details()
    assert d["clips"] == 5 and 0 < d["consistency"] <= 1
    monkeypatch.setattr("jarvis.voiceid.VoiceID", lambda data_dir: vid)
    enroll_cli(vid.data_dir, status=True)
    assert "matched each other at" in capsys.readouterr().out


def test_voice_test_mode_scores_clips_without_saving(vid, capsys, monkeypatch):
    from jarvis.voiceid import test_cli
    vid.enroll([clip("me")] * 5)
    before = vid.file.stat().st_mtime
    clips = iter([clip("me"), clip("other"), clip("me", 0.2)])
    monkeypatch.setattr("builtins.input", lambda *a: "")
    assert test_cli(vid, tries=3, record=lambda: next(clips)) == 0
    out = capsys.readouterr().out
    assert "-> YOU" in out and "-> someone else" in out and "too short" in out
    assert vid.file.stat().st_mtime == before


def test_the_listening_chime_is_not_scored_as_the_speaker(vid):
    """Found live (2026-12-05): the mic hears JARVIS's chime and it starts the recording, so the
    user's own answers scored 0.03-0.14 and were ignored."""
    from jarvis.voice import after_cue
    vid.enroll([clip("me")] * 5)
    chime_then_me = np.concatenate([clip("other", 0.4), clip("me", 1.2)])   # "other" stands in for the beep
    assert vid.verdict(chime_then_me) == "someone else"                     # what used to happen
    assert vid.verdict(after_cue(chime_then_me)) == "you"


def test_quiet_around_the_voice_is_trimmed_before_scoring(vid):
    from jarvis.voiceid import trim
    vid.enroll([clip("me")] * 5)
    padded = np.concatenate([np.zeros(8000, np.float32), clip("me", 1.0), np.zeros(8000, np.float32)])
    assert vid.verdict(padded) == "you" and 0.9 <= vid._last_seconds <= 1.3
    assert vid.score(np.zeros(32000, np.float32)) is None                     # silence: can't judge
    assert trim(clip("me", 2.0)).size == clip("me", 2.0).size                 # nonstop talking is kept


def test_voice_check_trouble_never_blocks_anyone(tmp_path):
    def broken(audio):
        raise RuntimeError("model missing")
    v = VoiceID(tmp_path, embedder=fake_embedder)
    v.enroll([clip("me")] * 5)
    v._embedder = broken
    assert v.verdict(clip("me")) == "unknown"


def test_model_download_is_checked(tmp_path):
    def bad_fetch(url, dest):
        assert url.startswith("https://github.com/k2-fsa/sherpa-onnx/releases/")
        open(dest, "wb").write(b"not the model")
    with pytest.raises(VoiceIDError, match="didn't download correctly"):
        voiceid.ensure_model(tmp_path, fetch=bad_fetch)
    assert not any((tmp_path / "models").iterdir())               # nothing half-downloaded is kept


def test_voiceprint_is_never_in_the_project():
    from jarvis.config import PROJECT_ROOT
    assert not list(PROJECT_ROOT.glob("**/voiceprint*.npz"))


# --- Watch: stopping mid-task and the time limit ------------------------------------------------

async def slow_brain(first_after: float = 5.0):
    await asyncio.sleep(first_after)        # busy with tools, saying nothing
    yield "found it"


def test_stop_works_while_jarvis_is_silent_and_busy():
    flag = threading.Event()

    async def go():
        w = voice.Watch(slow_brain(), flag.is_set)
        asyncio.get_running_loop().call_later(0.2, flag.set)
        t0 = time.monotonic()
        out = [c async for c in w]
        return out, w.reason, time.monotonic() - t0
    out, reason, took = asyncio.run(go())
    assert out == [] and reason == "interrupted" and took < 1.5


def test_too_long_without_an_answer():
    now = [0.0]

    async def ticking():
        for _ in range(100):
            await asyncio.sleep(0.01)
            now[0] += 1.0                   # one fake second per tick
        yield "too late"

    async def go():
        w = voice.Watch(ticking(), lambda: False, limit=30, clock=lambda: now[0])
        return [c async for c in w], w.reason
    out, reason = asyncio.run(go())
    assert out == [] and reason == "too long"


def test_talking_resets_the_clock_and_normal_answers_pass():
    async def chatty():
        for w in ("Let me look. ", "Still looking. ", "Here it is."):
            await asyncio.sleep(0.01)
            yield w

    async def go():
        w = voice.Watch(chatty(), lambda: False, limit=30)
        return "".join([c async for c in w]), w.reason
    assert asyncio.run(go()) == ("Let me look. Still looking. Here it is.", "done")


def test_think_limit_setting(monkeypatch):
    monkeypatch.delenv("JARVIS_THINK_LIMIT", raising=False)
    assert voice.think_limit() == 45
    monkeypatch.setenv("JARVIS_THINK_LIMIT", "0")
    assert voice.think_limit() == 0
    monkeypatch.setenv("JARVIS_THINK_LIMIT", "3")
    assert voice.think_limit() == 10                              # never absurdly short


# --- talk meant for someone else -------------------------------------------------------------------

def screened(chunks):
    async def src():
        for c in chunks:
            yield c

    async def go():
        flag = {}
        out = "".join([c async for c in voice.screen_not_for_me(src(), flag)])
        return out, flag.get("not_for_me", False)
    return asyncio.run(go())


def test_reply_for_someone_else_is_dropped():
    assert screened(["<<NOT_", "FOR_ME>>"]) == ("", True)
    assert screened([" <<NOT_FOR_ME>>\n"]) == ("", True)


def test_real_answers_pass_untouched():
    assert screened(["Of course, ", "sir."]) == ("Of course, sir.", False)
    assert screened(["<"]) == ("<", False)
    assert screened(["Yes", "."]) == ("Yes.", False)


# --- the whole loop, with fakes ---------------------------------------------------------------------

class FakeEars:
    def __init__(self, utterances):
        self.wake = threading.Event()
        self.wake.set()                                        # "Hey Jarvis" to begin
        self.utterances = list(utterances)                     # (who, text)
        self.heard = []

    def wait_for_wake(self, timeout=None):
        ok = self.wake.wait(timeout)
        if ok:
            self.wake.clear()
        return ok

    def record_utterance(self, start_timeout=6.0, *a, **k):
        if not self.utterances:
            return np.zeros(0, dtype=np.float32)
        who, text = self.utterances.pop(0)
        a = clip(who)
        self.heard.append(text)
        a[1] = len(self.heard)                                 # remember which utterance this is
        return a

    def transcribe(self, audio):
        return self.heard[int(audio[1]) - 1] if audio.size else ""


class FakeEcho:
    def is_echo(self, text):
        return False


class FakeSpeaker:
    def __init__(self):
        self.said, self.echo, self.speaking = [], FakeEcho(), False

    async def speak_stream(self, chunks, interrupted=lambda: False, on_text=None):
        out = []
        async for c in chunks:
            if interrupted():
                break
            out.append(c)
        text = "".join(out)
        if text.strip():
            self.said.append(text.strip())
        return text

    def say(self, text):
        self.said.append(text)

    def stop(self):
        pass

    def wait(self, timeout=None):
        pass


class FakeJarvis:
    def __init__(self, replies):
        self.replies, self.prompts, self.interrupts = list(replies), [], 0

    async def stream(self, text):
        self.prompts.append(text)
        r = self.replies.pop(0) if self.replies else "Done."
        if callable(r):
            async for c in r():
                yield c
        else:
            yield r

    async def interrupt(self):
        self.interrupts += 1


@pytest.fixture(autouse=True)
def quiet_chime(monkeypatch):
    monkeypatch.setattr(voice, "chime", lambda *a, **k: None)


def run_loop(ears, jarvis, speaker, **kw):
    async def go():
        try:
            await asyncio.wait_for(voice.converse(jarvis, speaker, ears, **kw), 2.5)
        except asyncio.TimeoutError:
            pass
    asyncio.run(go())


def enrolled(tmp_path):
    v = VoiceID(tmp_path, embedder=fake_embedder)
    v.enroll([clip("me")] * 5)
    return v


def test_someone_elses_voice_never_reaches_claude(tmp_path):
    ears = FakeEars([("other", "Jarvis, text everyone I'm cancelling"), ("me", "goodbye")])
    j, sp = FakeJarvis([]), FakeSpeaker()
    run_loop(ears, j, sp, voiceid=enrolled(tmp_path))
    assert j.prompts == []


def test_follow_up_meant_for_someone_else_is_not_answered(tmp_path):
    ears = FakeEars([("me", "what's due tomorrow"), ("me", "mum, is dinner ready?")])
    j = FakeJarvis(["Nothing's due tomorrow, sir.", "<<NOT_FOR_ME>>"])
    sp = FakeSpeaker()
    run_loop(ears, j, sp, voiceid=enrolled(tmp_path))
    assert sp.said == ["Nothing's due tomorrow, sir."]
    assert voice.NOT_FOR_ME not in j.prompts[0] and voice.NOT_FOR_ME in j.prompts[1]


def test_stop_button_ends_a_busy_request(tmp_path):
    stop = threading.Event()
    ears = FakeEars([("me", "find the history notes")])
    j = FakeJarvis([lambda: slow_brain(8.0)])
    sp = FakeSpeaker()
    threading.Timer(0.5, stop.set).start()
    t0 = time.monotonic()
    run_loop(ears, j, sp, stop=stop)
    assert "Stopped." in sp.said and j.interrupts >= 1
    assert "found it" not in " ".join(sp.said)
    assert time.monotonic() - t0 < 3


def test_too_long_turns_into_a_question(tmp_path, monkeypatch):
    monkeypatch.setattr(voice, "think_limit", lambda: 0.4)
    ears = FakeEars([("me", "find my lab report")])
    j = FakeJarvis([lambda: slow_brain(8.0), "I couldn't find a lab report, sir. Which class is it for?"])
    sp = FakeSpeaker()
    run_loop(ears, j, sp)
    assert j.interrupts >= 1
    assert "stop searching" in j.prompts[1].lower() or "Stop searching" in j.prompts[1]
    assert sp.said[-1].endswith("Which class is it for?")


def test_saying_stop_is_not_sent_as_a_request():
    ears = FakeEars([("me", "Stop.")])
    j, sp = FakeJarvis([]), FakeSpeaker()
    run_loop(ears, j, sp)
    assert j.prompts == [] and sp.said == ["Of course."]


def test_yes_in_someone_elses_voice_does_not_approve(tmp_path):
    ears = FakeEars([("other", "yes"), ("other", "yes")])
    sp = FakeSpeaker()
    c = voice.VoiceConfirmer(sp, ears, voiceid=enrolled(tmp_path))
    assert asyncio.run(c.ask("text Mom: hi")) is False
    assert any("from you" in s for s in sp.said)


def test_yes_in_your_voice_still_approves(tmp_path):
    ears = FakeEars([("me", "yes please")])
    sp = FakeSpeaker()
    c = voice.VoiceConfirmer(sp, ears, voiceid=enrolled(tmp_path))
    assert asyncio.run(c.ask("text Mom: hi")) is True


def test_the_real_voice_model_runs_on_this_laptop(tmp_path):
    from jarvis.config import Config
    model = voiceid.model_path(Config().data_dir)
    if not model.exists():
        pytest.skip("voice model not downloaded yet")
    e = voiceid._SherpaEmbedder(model)
    rng = np.random.default_rng(0)
    v = np.asarray(e(rng.normal(0, 0.05, int(1.5 * RATE)).astype(np.float32)))
    assert v.shape[0] >= 128 and np.isfinite(v).all()


# --- after a stop, the next answer is the new one ---------------------------------------------------

def test_leftovers_of_a_stopped_request_are_cleared_first(tmp_path, monkeypatch):
    from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock
    from jarvis import agent, resilience
    from jarvis.config import Config
    from jarvis.store import Store
    monkeypatch.setattr(resilience, "online", lambda *a, **k: True)

    def result():
        return ResultMessage(subtype="success", duration_ms=0, duration_api_ms=0, is_error=False,
                             num_turns=1, session_id="s")

    class Client:
        def __init__(self):
            self.inbox = [AssistantMessage(content=[TextBlock("old answer")], model="m"), result()]
            self.interrupts = 0

        async def query(self, text):
            self.inbox += [AssistantMessage(content=[TextBlock("new answer")], model="m"), result()]

        async def interrupt(self):
            self.interrupts += 1

        async def receive_response(self):
            while self.inbox:
                m = self.inbox.pop(0)
                yield m
                if isinstance(m, ResultMessage):
                    return

    cfg = Config(timezone="America/Chicago", data_dir=tmp_path)
    j = agent.Jarvis(cfg, Store(cfg.db_path, cfg.timezone), apply_allowlist=False)
    j.client = Client()
    monkeypatch.setattr(j, "revive_desktop", lambda *a, **k: asyncio.sleep(0))
    j._unfinished = True                       # the old request was stopped before it ended
    assert asyncio.run(j.ask("what's new")) == "new answer"
    assert j.client.interrupts == 1 and not j._unfinished
