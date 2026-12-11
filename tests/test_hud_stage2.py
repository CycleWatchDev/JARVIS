"""Stage 2: HUD mode. Fakes only: no network, no PowerShell, no real window."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import types
from pathlib import Path

import pytest

from jarvis import hudmode, voice
from jarvis.prefs import HUD_TILES, Prefs

WEB = Path(__file__).resolve().parents[1] / "jarvis" / "app" / "web"

GEO = {"results": [
    {"name": "Lancaster", "admin1": "England", "country": "United Kingdom", "country_code": "GB", "latitude": 52.5, "longitude": -1.9},
    {"name": "Lancaster", "admin1": "Pennsylvania", "country": "United States", "country_code": "US", "latitude": 40.0, "longitude": -76.3},
]}
FORECAST = {"current": {"temperature_2m": 71.6, "apparent_temperature": 73.2, "weather_code": 2, "wind_speed_10m": 8.4, "is_day": 1},
            "daily": {"temperature_2m_max": [78.1], "temperature_2m_min": [60.4], "precipitation_probability_max": [20]}}


class FakeNet:
    def __init__(self, fail=False):
        self.urls, self.fail = [], fail

    def __call__(self, url, timeout=8.0):
        self.urls.append(url)
        if self.fail:
            raise OSError("offline")
        return GEO if "geocoding" in url else FORECAST


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


# --- weather ----------------------------------------------------------------------------------------

def test_weather_finds_the_right_city_and_reads_the_forecast():
    net = FakeNet()
    w = hudmode.Weather(fetch=net, clock=Clock()).get("Lancaster, PA", "F")
    assert w["ok"] and w["place"] == "Lancaster" and w["temp"] == 72 and w["feels"] == 73
    assert (w["high"], w["low"], w["rain"], w["wind"]) == (78, 60, 20, 8)
    assert w["text"] == "Partly cloudy" and w["icon"] == "cloud-sun" and w["wind_units"] == "mph"
    assert "latitude=40.0" in net.urls[1] and "fahrenheit" in net.urls[1]         # Pennsylvania, not England


def test_celsius_and_night_time():
    net = FakeNet()
    FORECAST_NIGHT = json.loads(json.dumps(FORECAST))
    FORECAST_NIGHT["current"].update(weather_code=0, is_day=0)
    calls = iter([GEO, FORECAST_NIGHT])
    w = hudmode.Weather(fetch=lambda url, timeout=8.0: next(calls), clock=Clock()).get("Lancaster", "C")
    assert w["icon"] == "moon" and w["wind_units"] == "km/h"
    assert net.urls == []


def test_weather_is_cached_and_the_place_is_looked_up_once():
    net, clock = FakeNet(), Clock()
    wx = hudmode.Weather(fetch=net, clock=clock)
    wx.get("Lancaster, PA"); wx.get("lancaster, pa")
    assert len(net.urls) == 2                                   # one geocode + one forecast
    clock.t += hudmode.WEATHER_TTL + 1
    wx.get("Lancaster, PA")
    assert len(net.urls) == 3                                   # forecast again, the place is remembered


def test_the_city_never_reaches_the_logs(caplog):
    caplog.set_level(logging.DEBUG)
    clock = Clock()
    net = FakeNet()
    wx = hudmode.Weather(fetch=net, clock=clock)
    good = wx.get("Secretville, AL")
    net.fail, clock.t = True, clock.t + hudmode.WEATHER_TTL + 1
    assert wx.get("Secretville, AL") == good                    # the last good weather stays up
    assert hudmode.Weather(fetch=FakeNet(fail=True), clock=Clock()).get("Secretville")["ok"] is False
    assert "secretville" not in caplog.text.lower() and "OSError" in caplog.text


def test_no_city_and_unknown_city_explain_themselves():
    assert "Settings" in hudmode.Weather(fetch=FakeNet()).get("  ")["why"]
    w = hudmode.Weather(fetch=lambda url, timeout=8.0: {"results": []}).get("Nowhereland")
    assert w["ok"] is False and "spelling" in w["why"]


def test_pick_place_uses_the_state_or_country():
    r = GEO["results"]
    assert hudmode.pick_place(r, " PA")["admin1"] == "Pennsylvania"
    assert hudmode.pick_place(r, "united kingdom")["admin1"] == "England"
    assert hudmode.pick_place(r, "")["admin1"] == "England"
    assert hudmode.pick_place([], "x") is None


# --- what's playing ---------------------------------------------------------------------------------

def test_now_playing_is_parsed_from_windows_media_controls():
    out = 'noise\n{"title":"Back In Black","artist":"AC/DC","app":"Spotify.exe","status":"Playing"}'
    m = hudmode.parse_media(out)
    assert m == {"playing": True, "paused": False, "title": "Back In Black", "artist": "AC/DC", "app": "Spotify"}
    m = hudmode.parse_media('{"title":"Song","artist":"","app":"Microsoft.ZuneMusic_8wekyb3d8bbwe!Microsoft.ZuneMusic","status":"Paused"}')
    assert m["paused"] and not m["playing"] and m["app"] == "ZuneMusic"
    assert hudmode.parse_media("") == {"playing": False}


def test_now_playing_refreshes_in_the_background():
    import threading
    import time
    go, runs = threading.Event(), []

    def run():
        runs.append(1)
        go.wait(2)
        return '{"title":"X","status":"Playing"}'
    np_ = hudmode.NowPlaying(run=run)
    assert np_.get() == {"playing": False}                      # first call never waits for PowerShell
    go.set()
    for _ in range(100):
        if np_.value.get("title"):
            break
        time.sleep(0.01)
    assert np_.get()["title"] == "X" and len(runs) == 1         # cached for a few seconds


# --- the words that open and close it -----------------------------------------------------------------

@pytest.mark.parametrize("text", ["Jarvis, HUD", "hey jarvis show the HUD", "HUD.", "open heads up display",
                                   "bring up the hud please", "Jarvis H U D", "show me the HUD", "HUD mode"])
def test_opening_phrases(text):
    assert hudmode.hud_command(text) == "open"


@pytest.mark.parametrize("text", ["close HUD", "Jarvis, close the HUD", "hide the heads up display", "exit hud mode",
                                   "close the hood"])
def test_closing_phrases(text):
    assert hudmode.hud_command(text) == "close"


@pytest.mark.parametrize("text", ["what's the weather", "hood", "hut", "Jarvis", "",
                                   "tell me about the hud in iron man", "show the hood of the car"])
def test_other_words_are_not_hud_commands(text):
    assert hudmode.hud_command(text) is None


# --- the snapshot ------------------------------------------------------------------------------------

class Planner:
    def named_range(self, name):
        assert name == "today"
        return [{"title": "Math quiz", "course_title": "Algebra II", "due_local": "Mon Dec 7 9:30 AM", "kind": "assignment"},
                {"title": "Field trip", "all_day": True}]


def test_snapshot_only_has_the_tiles_that_are_on(tmp_path):
    prefs = Prefs(tmp_path)
    fakes = dict(planner=Planner(), weather=hudmode.Weather(fetch=FakeNet()),
                 music=types.SimpleNamespace(get=lambda: {"playing": True, "title": "T"}),
                 stats={"cpu": 12, "memory": 40, "battery": {"percent": 80, "plugged": False}})
    prefs.set("hud_city", "Lancaster, PA")
    full = hudmode.snapshot(prefs, **fakes)
    assert full["tiles"] == list(HUD_TILES) and full["weather"]["ok"] and full["music"]["title"] == "T"
    assert full["calendar"][0] == {"title": "Math quiz", "course": "Algebra II", "time": "9:30 AM", "kind": "assignment"}
    assert full["calendar"][1]["time"] == "All day" and full["system"]["battery"]["percent"] == 80
    prefs.set("hud_tiles", ["clock", "cpu"])
    few = hudmode.snapshot(prefs, **fakes)
    assert set(few) == {"tiles", "units", "anim", "timeout", "system"} and few["tiles"] == ["clock", "cpu"]


def test_hud_settings_are_checked(tmp_path):
    prefs = Prefs(tmp_path)
    with pytest.raises(ValueError):
        prefs.set("hud_tiles", ["clock", "camera"])
    with pytest.raises(ValueError):
        prefs.set("hud_city", "<script>")
    with pytest.raises(ValueError):
        prefs.set("hud_units", "K")
    assert prefs.set("hud_tiles", ["music", "clock"])["hud_tiles"] == ["clock", "music"]


# --- the HUD window ---------------------------------------------------------------------------------

from tests.test_app import ui  # noqa: E402,F401  (the fake-window AppUI fixture)


def test_the_hud_window_is_frameless_on_top_and_starts_hidden(ui):
    kw = ui.hudwin.kw
    assert kw["frameless"] and kw["on_top"] and kw["hidden"] and kw["url"].endswith(("hud.html", "hud.mac.html"))


def test_open_close_and_timeout(ui, monkeypatch):
    sent = []
    ui._ready["hud"].set()
    ui.hudwin.evaluate_js = lambda js: sent.append(js)
    monkeypatch.setattr("jarvis.app.system.cursor_monitor", lambda: (1920, 0, 3840, 1080), raising=False)
    ui.prefs.set("hud_timeout", 10)
    assert ui.hud_open("button") and ui.hud_open_now and "show" in ui.hudwin.calls
    assert '"type": "open"' in sent[-1]
    assert 9 <= ui.api.hud_data()["left"] <= 10
    ui.hud_until -= 11
    ui.hud_tick()
    assert not ui.hud_open_now and '"type": "close"' in sent[-1] and '"timeout"' in sent[-1]
    assert ui.hud_close("again") is False                        # already closed


def test_no_timeout_means_it_stays(ui):
    ui.prefs.set("hud_timeout", 0)
    ui.hud_open("button")
    ui.hud_tick()
    assert ui.hud_open_now and ui.hud_until == 0.0
    assert ui.api.hud_close() is True and not ui.hud_open_now


def test_spoken_hud_words_are_handled_without_jarvis(ui):
    assert ui.hud_voice("Jarvis, HUD") == "" and ui.hud_open_now
    assert ui.hud_voice("close the HUD") == "" and not ui.hud_open_now
    assert ui.hud_voice("what's the weather") is None


def test_converse_hands_hud_words_to_the_app_not_to_claude(monkeypatch):
    from tests.test_voice_stage1 import CutInEars, QuietSpeaker, SlowJarvis
    monkeypatch.setattr(voice, "chime", lambda *a, **k: None)
    ears = CutInEars()
    ears.lines = ["Jarvis, HUD", "close the HUD", "goodbye"]
    j, sp, heard = SlowJarvis(ears), QuietSpeaker(), []

    def on_command(text):
        if hudmode.hud_command(text):
            heard.append(text)
            ears.wake.set()                                      # say "Hey Jarvis" again for the next one
            return ""
        return None

    async def go():
        try:
            await asyncio.wait_for(voice.converse(j, sp, ears, on_command=on_command), 2)
        except asyncio.TimeoutError:
            pass
    asyncio.run(go())
    assert heard == ["Jarvis, HUD", "close the HUD"]
    assert not any("HUD" in p for p in j.prompts)                # Claude never saw them


# --- the pages ----------------------------------------------------------------------------------------

def test_hud_page_has_no_inline_or_remote_scripts_and_writes_outside_text_safely():
    html = (WEB / "hud.html").read_text(encoding="utf-8")
    csp = re.search(r'Content-Security-Policy" content="([^"]+)"', html).group(1)
    assert "script-src 'self';" in csp and not re.search(r"<script>(?!\s*</script>)", html)
    assert "http://" not in html and "https://" not in html
    js = (WEB / "hud.js").read_text(encoding="utf-8")
    for m in re.finditer(r"innerHTML\s*=\s*([^;]+);", js):
        assert re.match(r"\s*icon\(", m.group(1)), m.group(0)     # constant weather icons only
    assert "insertAdjacentHTML" not in js and "eval(" not in js and "http" not in js


def test_every_hud_element_the_script_uses_exists():
    html = (WEB / "hud.html").read_text(encoding="utf-8")
    js = (WEB / "hud.js").read_text(encoding="utf-8")
    ids = set(re.findall(r'\$\("(\w+)"\)', js)) | set(re.findall(r'(?:show|gauge)\("(\w+)"', js))
    missing = [i for i in ids if f'id="{i}"' not in html]
    assert not missing, missing


def test_the_hud_has_a_page_an_icon_and_an_orb_button():
    js = (WEB / "app.js").read_text(encoding="utf-8")
    assert '["hud", "HUD"' in js and re.search(r"^\s+hud: '", js, re.M) and "FEATURE_PAGES.hud" in js
    orb_html, orb_js = (WEB / "orb.html").read_text(encoding="utf-8"), (WEB / "orb.js").read_text(encoding="utf-8")
    assert 'id="hud"' in orb_html and "api.hud_open()" in orb_js
