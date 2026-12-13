"""Optional Canvas access token: lets JARVIS see what you've already turned in or had graded.

The calendar feed (CANVAS_ICAL_URL) is enough for due dates. With a token the student makes in
Canvas > Account > Settings > New Access Token (CANVAS_TOKEN), JARVIS also reads the Canvas planner,
which says whether each assignment is submitted or graded, so finished work stops showing as due.

Read-only: only GET requests, only to the student's own Canvas site (CANVAS_DOMAIN, or the feed's
site). The token is a secret like the calendar links: it's in privacy.SECRET_ENV, never logged or
shown, and never sent to any other site (a "next page" link pointing elsewhere is refused).
Some schools don't let students make tokens; then the calendar feed alone still works.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import requests


class CanvasError(Exception):
    pass


# Canvas planner types -> JARVIS kinds. Pages and planner notes aren't homework JARVIS tracks.
KINDS = {"assignment": "assignment", "quiz": "assignment", "discussion_topic": "assignment",
         "sub_assignment": "assignment", "calendar_event": "event", "announcement": "announcement"}


def domain_from(cfg) -> str | None:
    """The Canvas site: CANVAS_DOMAIN, or the host of the Canvas calendar feed."""
    if getattr(cfg, "canvas_domain", None):
        return cfg.canvas_domain.lower()
    url = re.sub(r"^webcals?://", "https://", str(getattr(cfg, "canvas_ical_url", None) or ""), flags=re.I)
    return (urlparse(url).hostname or "").lower() or None


class CanvasClient:
    def __init__(self, domain: str, token: str, session: requests.Session | None = None):
        if not domain or not token:
            raise CanvasError("Canvas site or access token missing")
        self.domain = domain.lower()
        self.token = token
        self.s = session or requests.Session()

    def _get(self, url: str, params: dict | None = None) -> requests.Response:
        if (urlparse(url).hostname or "").lower() != self.domain or not url.startswith("https://"):
            raise CanvasError("Canvas pointed somewhere else; stopped so the token stays private")
        resp = self.s.get(url, params=params, timeout=60,
                          headers={"Authorization": f"Bearer {self.token}", "User-Agent": "jarvis-school/1.0"})
        if resp.status_code in (401, 403):
            raise CanvasError(f"Canvas refused the access token (HTTP {resp.status_code}); make a new one "
                              "in Canvas > Account > Settings")
        resp.raise_for_status()
        return resp

    def planner_items(self, start: datetime, end: datetime, max_pages: int = 20) -> list[dict]:
        url = f"https://{self.domain}/api/v1/planner/items"
        params: dict | None = {"start_date": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                               "end_date": end.strftime("%Y-%m-%dT%H:%M:%SZ"), "per_page": 100}
        out: list[dict] = []
        for _ in range(max_pages):
            resp = self._get(url, params)
            data = resp.json()
            if not isinstance(data, list):
                raise CanvasError("Canvas sent something unexpected")
            out += [d for d in data if isinstance(d, dict)]
            nxt = resp.links.get("next", {}).get("url") if hasattr(resp, "links") else None
            if not nxt:
                break
            url, params = nxt, None
        return out

    def me(self) -> dict:
        return self._get(f"https://{self.domain}/api/v1/users/self").json()


def _local(iso_utc: str | None, tz: ZoneInfo) -> str | None:
    if not iso_utc:
        return None
    try:
        dt = datetime.fromisoformat(str(iso_utc).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S")


def to_items(planner: list[dict], domain: str, tz_name: str) -> list[dict]:
    """Canvas planner items -> JARVIS store items (source 'canvas')."""
    tz = ZoneInfo(tz_name)
    out = []
    for p in planner:
        ptype = str(p.get("plannable_type") or "")
        kind = KINDS.get(ptype)
        if not kind:
            continue
        thing = p.get("plannable") if isinstance(p.get("plannable"), dict) else {}
        due_local = _local(thing.get("due_at") or p.get("plannable_date"), tz)
        if due_local is None and kind != "announcement":
            continue
        subs = p.get("submissions") if isinstance(p.get("submissions"), dict) else {}
        status = "graded" if subs.get("graded") else "submitted" if subs.get("submitted") else "open"
        if kind == "announcement":
            status = "info"
        link = str(p.get("html_url") or "")
        if link.startswith("/"):
            link = f"https://{domain}{link}"
        out.append({
            "uid": f"canvas:{ptype}:{p.get('plannable_id') or thing.get('id')}",
            "source": "canvas",
            "kind": kind,
            "course_id": f"canvas:{p['course_id']}" if p.get("course_id") else None,
            "course_title": str(p.get("context_name") or "Canvas"),
            "title": str(thing.get("title") or thing.get("name") or "(untitled)"),
            "description": "",
            "due_local": due_local,
            "all_day": 0,
            "url": link or None,
            "status": status,
            "status_source": "canvas" if status in ("graded", "submitted") else "auto",
            "max_points": thing.get("points_possible"),
            "meta": {"platform": "canvas", "canvas_type": ptype,
                     **({"missing": True} if subs.get("missing") else {}),
                     **({"late": True} if subs.get("late") else {})},
        })
    return out


def fetch(cfg, session: requests.Session | None = None, now: datetime | None = None) -> list[dict]:
    domain = domain_from(cfg)
    client = CanvasClient(domain or "", cfg.canvas_token or "", session)
    now = now or datetime.now(timezone.utc)
    return to_items(client.planner_items(now - timedelta(days=45), now + timedelta(days=180)),
                    client.domain, cfg.timezone)
