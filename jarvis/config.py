"""Configuration, loaded from environment variables / a .env file.

Nothing secret is ever hard-coded. Copy .env.example to .env and fill it in.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # optional
    load_dotenv = None


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def default_env_path() -> Path:
    """The settings file next to the project (settings.cfg, or a .env), so it works no matter which
    folder launches JARVIS (double-click, Windows startup, or the Claude desktop app).
    Installed with the Windows installer or the Mac app (install.json next to the jarvis folder): in
    ~/.jarvis instead, so updating or uninstalling the app never touches it."""
    if (PROJECT_ROOT / "install.json").exists():
        home = Path(os.environ.get("JARVIS_DATA_DIR") or Path.home() / ".jarvis").expanduser()
        return home / "settings.cfg"
    for name in ("settings.cfg", ".env"):
        if (PROJECT_ROOT / name).exists():
            return PROJECT_ROOT / name
    if (Path.cwd() / ".env").exists():
        return Path.cwd() / ".env"
    return PROJECT_ROOT / "settings.cfg"


def _split(value: str | None) -> list[str]:
    if not value:
        return []
    return [v.strip() for v in value.split(",") if v.strip()]


def _effort(value: str | None) -> str | None:
    v = (value or "").strip().lower()
    return v if v in ("low", "medium", "high", "xhigh", "max") else None


def _ints(value: str | None, default: list[int]) -> list[int]:
    parts = _split(value)
    if not parts:
        return default
    return sorted({int(p) for p in parts}, reverse=True)


@dataclass
class Config:
    # --- Schoology ---------------------------------------------------------
    schoology_domain: str = "app.schoology.com"      # e.g. yourdistrict.schoology.com
    schoology_key: str | None = None                  # from https://<domain>/api
    schoology_secret: str | None = None
    schoology_api_base: str = "https://api.schoology.com/v1"
    schoology_ical_url: str | None = None             # Account Settings > Share Your Schoology Calendar
    # --- Canvas (see jarvis/sources/school.py) -------------------------------
    canvas_ical_url: str | None = None                # Canvas > Calendar > Calendar Feed
    canvas_token: str | None = None                   # optional: Account > Settings > New Access Token
    canvas_domain: str | None = None                  # e.g. yourschool.instructure.com (from the feed if unset)
    # --- Google Classroom: each class has its own Google Calendar ---------------
    classroom_ical: list[str] = field(default_factory=list)   # each class calendar's secret iCal address
    # Any other calendars (Google "secret address in iCal format", Outlook, Apple, school site)
    extra_ical: dict[str, str] = field(default_factory=dict)

    # --- Behaviour -----------------------------------------------------------
    timezone: str = "America/Chicago"
    data_dir: Path = Path.home() / ".jarvis"
    sync_interval_min: int = 30
    reminder_leads_min: list[int] = field(default_factory=lambda: [1440, 180, 60])
    event_reminder_leads_min: list[int] = field(default_factory=lambda: [60])
    briefing_time: str = "06:45"                      # local HH:MM, "" disables
    quiet_hours: str = "22:00-07:00"                  # reminders shown, not spoken; "" = always speak
    school_hours: str = "Mon-Fri 07:45-15:15"         # the same at school; see quiet.py
    submission_check_window_days: int = 14

    # --- Notifications ------------------------------------------------------
    desktop_notifications: bool = True
    speak_reminders: bool = True
    ntfy_topic: str | None = None                     # optional phone push via ntfy.sh

    # --- Agent ----------------------------------------------------------------
    model: str | None = None                          # None = SDK default
    effort: str | None = None                         # low/medium/high/xhigh/max; None = model default
    persona_file: Path | None = None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "jarvis.db"

    @property
    def materials_dir(self) -> Path:
        return self.data_dir / "materials"

    @property
    def has_api(self) -> bool:
        return bool(self.schoology_key and self.schoology_secret)

    @property
    def has_school(self) -> bool:
        """Any school source at all: Schoology, Canvas or Google Classroom."""
        return bool(self.has_api or self.schoology_ical_url or self.canvas_ical_url or self.canvas_token
                    or self.classroom_ical)

    @classmethod
    def load(cls, env_file: str | os.PathLike | None = None) -> "Config":
        path = Path(env_file or os.environ.get("JARVIS_ENV_FILE") or default_env_path())
        if load_dotenv is not None and path.exists():
            load_dotenv(path, override=False)
        # an empty API key line means "use my Claude account login" - don't pass a blank key on
        if os.environ.get("ANTHROPIC_API_KEY", None) == "":
            os.environ.pop("ANTHROPIC_API_KEY")
        e = os.environ.get
        extra: dict[str, str] = {}
        # EXTRA_ICAL="Google=https://...ics, Family=https://...ics"
        for pair in _split(e("EXTRA_ICAL")):
            if "=" in pair:
                name, url = pair.split("=", 1)
                extra[name.strip()] = url.strip()
        cfg = cls(
            schoology_domain=(e("SCHOOLOGY_DOMAIN") or "app.schoology.com")
            .replace("https://", "").replace("http://", "").strip("/"),
            schoology_key=e("SCHOOLOGY_KEY") or None,
            schoology_secret=e("SCHOOLOGY_SECRET") or None,
            schoology_api_base=e("SCHOOLOGY_API_BASE") or "https://api.schoology.com/v1",
            schoology_ical_url=e("SCHOOLOGY_ICAL_URL") or None,
            canvas_ical_url=e("CANVAS_ICAL_URL") or None,
            canvas_token=e("CANVAS_TOKEN") or None,
            canvas_domain=(e("CANVAS_DOMAIN") or "").replace("https://", "").replace("http://", "").strip("/")
            or None,
            classroom_ical=_split(e("CLASSROOM_ICAL")),
            extra_ical=extra,
            timezone=e("JARVIS_TZ") or "America/Chicago",
            data_dir=Path(e("JARVIS_DATA_DIR") or Path.home() / ".jarvis").expanduser(),
            sync_interval_min=int(e("SYNC_INTERVAL_MIN") or 30),
            reminder_leads_min=_ints(e("REMINDER_LEADS_MIN"), [1440, 180, 60]),
            event_reminder_leads_min=_ints(e("EVENT_REMINDER_LEADS_MIN"), [60]),
            briefing_time=e("BRIEFING_TIME", "06:45"),
            quiet_hours=e("JARVIS_QUIET_HOURS", "22:00-07:00"),
            school_hours=e("JARVIS_SCHOOL_HOURS", "Mon-Fri 07:45-15:15"),
            submission_check_window_days=int(e("SUBMISSION_CHECK_WINDOW_DAYS") or 14),
            desktop_notifications=(e("DESKTOP_NOTIFICATIONS", "1") != "0"),
            speak_reminders=(e("SPEAK_REMINDERS", "1") != "0"),
            ntfy_topic=e("NTFY_TOPIC") or None,
            model=e("JARVIS_MODEL") or None,
            effort=_effort(e("JARVIS_EFFORT")),
            persona_file=Path(e("JARVIS_PERSONA")).expanduser() if e("JARVIS_PERSONA") else None,
        )
        cfg.data_dir.mkdir(parents=True, exist_ok=True)
        cfg.materials_dir.mkdir(parents=True, exist_ok=True)
        return cfg
