"""HUD mode: the data behind the full-screen display ("Jarvis, HUD").

- Weather from Open-Meteo (free, no key). The city comes from Settings; it is sent only to
  Open-Meteo's own servers and never written to a log, an error message or a file.
- What's playing, from Windows' own media controls (the same info as the volume flyout).
- Today's calendar from JARVIS's planner, and battery / CPU / memory from app.system.
- hud_command(): the spoken or typed words that open and close it.
"""
from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request

log = logging.getLogger(__name__)

GEOCODE = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST = "https://api.open-meteo.com/v1/forecast"
WEATHER_TTL = 600            # seconds between weather fetches
MUSIC_TTL = 4

# WMO weather codes -> (words, icon name used by hud.js)
WMO = {
    0: ("Clear", "sun"), 1: ("Mostly clear", "sun"), 2: ("Partly cloudy", "cloud-sun"), 3: ("Overcast", "cloud"),
    45: ("Fog", "fog"), 48: ("Freezing fog", "fog"),
    51: ("Light drizzle", "rain"), 53: ("Drizzle", "rain"), 55: ("Heavy drizzle", "rain"),
    56: ("Freezing drizzle", "sleet"), 57: ("Freezing drizzle", "sleet"),
    61: ("Light rain", "rain"), 63: ("Rain", "rain"), 65: ("Heavy rain", "rain"),
    66: ("Freezing rain", "sleet"), 67: ("Freezing rain", "sleet"),
    71: ("Light snow", "snow"), 73: ("Snow", "snow"), 75: ("Heavy snow", "snow"), 77: ("Snow grains", "snow"),
    80: ("Showers", "rain"), 81: ("Showers", "rain"), 82: ("Violent showers", "rain"),
    85: ("Snow showers", "snow"), 86: ("Snow showers", "snow"),
    95: ("Thunderstorm", "storm"), 96: ("Thunderstorm, hail", "storm"), 99: ("Thunderstorm, hail", "storm"),
}

US_STATES = {
    "al": "alabama", "ak": "alaska", "az": "arizona", "ar": "arkansas", "ca": "california", "co": "colorado",
    "ct": "connecticut", "de": "delaware", "fl": "florida", "ga": "georgia", "hi": "hawaii", "id": "idaho",
    "il": "illinois", "in": "indiana", "ia": "iowa", "ks": "kansas", "ky": "kentucky", "la": "louisiana",
    "me": "maine", "md": "maryland", "ma": "massachusetts", "mi": "michigan", "mn": "minnesota",
    "ms": "mississippi", "mo": "missouri", "mt": "montana", "ne": "nebraska", "nv": "nevada",
    "nh": "new hampshire", "nj": "new jersey", "nm": "new mexico", "ny": "new york", "nc": "north carolina",
    "nd": "north dakota", "oh": "ohio", "ok": "oklahoma", "or": "oregon", "pa": "pennsylvania",
    "ri": "rhode island", "sc": "south carolina", "sd": "south dakota", "tn": "tennessee", "tx": "texas",
    "ut": "utah", "vt": "vermont", "va": "virginia", "wa": "washington", "wv": "west virginia",
    "wi": "wisconsin", "wy": "wyoming", "dc": "district of columbia",
}


def _get_json(url: str, timeout: float = 8.0) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "jarvis-hud"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read(500_000).decode("utf-8"))


def pick_place(results: list[dict], qualifier: str) -> dict | None:
    """The geocoder's best match for "Lancaster, PA" / "Paris, France" / "Springfield"."""
    if not results:
        return None
    q = qualifier.strip().lower()
    if q:
        want = {q, US_STATES.get(q, q)}
        for r in results:
            names = {str(r.get(k) or "").lower() for k in ("admin1", "admin2", "country", "country_code")}
            if want & names:
                return r
    return results[0]


class Weather:
    """Cached Open-Meteo weather for the Settings city. get() never raises."""

    def __init__(self, fetch=_get_json, clock=time.monotonic):
        self.fetch, self.clock = fetch, clock
        self._cache: dict = {}          # (city, units) -> (time, result)
        self._places: dict = {}         # city -> place (kept in memory only)
        self._lock = threading.Lock()

    def get(self, city: str, units: str = "F") -> dict:
        city = " ".join((city or "").split())
        if not city:
            return {"ok": False, "why": "Set your city in Settings > HUD."}
        key = (city.lower(), units)
        with self._lock:
            hit = self._cache.get(key)
            if hit and self.clock() - hit[0] < WEATHER_TTL:
                return hit[1]
        try:
            out = self._fetch(city, units)
        except Exception as exc:
            # never log the city: only what kind of failure it was
            log.warning("HUD weather unavailable: %s", type(exc).__name__)
            out = {"ok": False, "why": "Weather is unavailable right now (no internet?)."}
            if hit:                                   # keep showing the last good one
                return hit[1]
            return out
        with self._lock:
            self._cache[key] = (self.clock(), out)
        return out

    def _fetch(self, city: str, units: str) -> dict:
        place = self._places.get(city.lower())
        if place is None:
            name, _, qualifier = city.partition(",")
            q = urllib.parse.urlencode({"name": name.strip(), "count": 10, "language": "en", "format": "json"})
            place = pick_place(self.fetch(f"{GEOCODE}?{q}").get("results") or [], qualifier)
            if place is None:
                return {"ok": False, "why": "Couldn't find that city. Check the spelling in Settings > HUD."}
            self._places[city.lower()] = place
        q = urllib.parse.urlencode({
            "latitude": place["latitude"], "longitude": place["longitude"],
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m,is_day",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "temperature_unit": "fahrenheit" if units == "F" else "celsius",
            "wind_speed_unit": "mph" if units == "F" else "kmh", "timezone": "auto", "forecast_days": 1})
        data = self.fetch(f"{FORECAST}?{q}")
        cur, day = data.get("current") or {}, data.get("daily") or {}
        words, icon = WMO.get(int(cur.get("weather_code", -1)), ("", "cloud"))
        if icon == "sun" and not cur.get("is_day", 1):
            icon = "moon"
        first = lambda k: (day.get(k) or [None])[0]                 # noqa: E731
        rnd = lambda v: None if v is None else round(float(v))      # noqa: E731
        return {"ok": True, "place": place.get("name", ""), "units": units,
                "temp": rnd(cur.get("temperature_2m")), "feels": rnd(cur.get("apparent_temperature")),
                "high": rnd(first("temperature_2m_max")), "low": rnd(first("temperature_2m_min")),
                "rain": rnd(first("precipitation_probability_max")), "wind": rnd(cur.get("wind_speed_10m")),
                "wind_units": "mph" if units == "F" else "km/h", "text": words, "icon": icon}


# --------------------------------------------------------------------------------- what's playing

_MEDIA_PS = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, $t) { $task = $asTask.MakeGenericMethod($t).Invoke($null, @($op)); $task.Wait(4000) | Out-Null; $task.Result }
[Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager,Windows.Media.Control,ContentType=WindowsRuntime] | Out-Null
$mgr = Await ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
$s = $mgr.GetCurrentSession()
if ($s) {
  $p = Await ($s.TryGetMediaPropertiesAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties])
  [pscustomobject]@{ title = $p.Title; artist = $p.Artist; app = $s.SourceAppUserModelId; status = "$($s.GetPlaybackInfo().PlaybackStatus)" } | ConvertTo-Json -Compress
}
"""


def parse_media(out: str) -> dict:
    try:
        d = json.loads((out or "").strip().splitlines()[-1])
    except Exception:
        return {"playing": False}
    app = str(d.get("app") or "")
    app = re.sub(r"(\.exe|![\w.]+)$", "", app.split("\\")[-1]).split("_")[0].split(".")[-1]
    status = str(d.get("status") or "")
    return {"playing": status == "Playing", "paused": status == "Paused",
            "title": str(d.get("title") or "")[:120], "artist": str(d.get("artist") or "")[:80],
            "app": app[:40]}


class NowPlaying:
    """What's playing, refreshed in the background (PowerShell takes ~1 s) and cached."""

    def __init__(self, run=None, clock=time.monotonic):
        self.run, self.clock = run or self._powershell, clock
        self.value = {"playing": False}
        self._at = -1e9
        self._busy = threading.Lock()

    @staticmethod
    def _powershell() -> str:
        if sys.platform == "darwin":                 # Music and Spotify, if running (platform/mac_media.py)
            from .platform.mac_media import now_playing_json
            return now_playing_json()
        if sys.platform != "win32":
            return ""
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _MEDIA_PS],
                           capture_output=True, text=True, timeout=10, creationflags=0x08000000)
        return r.stdout

    def get(self) -> dict:
        if self.clock() - self._at > MUSIC_TTL and self._busy.acquire(blocking=False):
            self._at = self.clock()
            threading.Thread(target=self._refresh, name="jarvis-hud-music", daemon=True).start()
        return self.value

    def _refresh(self) -> None:
        try:
            self.value = parse_media(self.run())
        except Exception as exc:
            log.debug("now playing unavailable: %s", type(exc).__name__)
        finally:
            self._busy.release()


# ------------------------------------------------------------------------------- open / close words

_LEAD = re.compile(r"^(hey |ok |okay )?jarvis\b[ ,]*")
_HUD = r"(the |my )?(hud|h u d|heads up display|heads up|hood|hut)( mode| display)?"
_OPEN = re.compile(rf"^((show|open|bring up|pull up|activate|start|display|give me|launch|turn on) )?(me )?{_HUD}( please)?$")
_CLOSE = re.compile(rf"^(close|hide|exit|dismiss|turn off|kill|stop|leave|put away|lose) {_HUD}( please)?$")


def hud_command(text: str) -> str | None:
    """'open', 'close' or None. "Jarvis, HUD" / "show the HUD" / "close HUD"."""
    t = re.sub(r"[^a-z ]+", " ", (text or "").lower())
    t = " ".join(t.split())
    t = _LEAD.sub("", t).strip()
    if not t:
        return None
    if _CLOSE.match(t):
        return "close"
    if _OPEN.match(t) and not t.startswith(("hood", "hut")):    # "hood"/"hut" alone is too risky
        return "open"
    if t in ("hud", "h u d"):
        return "open"
    return None


# ------------------------------------------------------------------------------------- the snapshot

def calendar_today(planner) -> list[dict]:
    if planner is None:
        return []
    try:
        rows = planner.named_range("today")
    except Exception:
        return []
    out = []
    for r in rows[:8]:
        due = str(r.get("due_local") or "")
        m = re.search(r"(\d{1,2}:\d{2}\s*[AaPp][Mm]|\d{1,2}:\d{2})", due)
        out.append({"title": str(r.get("title") or "")[:90], "course": str(r.get("course_title") or "")[:50],
                    "time": "All day" if r.get("all_day") else (m.group(1) if m else ""),
                    "kind": str(r.get("kind") or "")})
    return out


def snapshot(prefs, planner=None, weather: Weather | None = None, music: NowPlaying | None = None,
             stats=None) -> dict:
    """Everything the HUD shows, filtered to the tiles turned on in Settings."""
    tiles = list(prefs.get("hud_tiles") or [])
    out: dict = {"tiles": tiles, "units": prefs.get("hud_units"), "anim": prefs.get("hud_animation"),
                 "timeout": prefs.get("hud_timeout")}
    if "weather" in tiles and weather is not None:
        out["weather"] = weather.get(prefs.get("hud_city"), prefs.get("hud_units"))
    if "calendar" in tiles:
        out["calendar"] = calendar_today(planner)
    if {"battery", "cpu", "memory"} & set(tiles):
        try:
            if stats is None:
                from .app.system import stats as stats_fn
                stats = stats_fn()
            out["system"] = {"cpu": stats.get("cpu"), "memory": stats.get("memory"), "battery": stats.get("battery")}
        except Exception:
            out["system"] = {}
    if "music" in tiles and music is not None:
        out["music"] = music.get()
    return out
