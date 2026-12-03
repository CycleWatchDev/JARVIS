"""Read-only Schoology REST API client + full-course crawler.

Auth: two-legged OAuth 1.0a with PLAINTEXT signature, per
https://developer.schoology.com/api-documentation/authentication/

This client only implements GET. JARVIS can read everything in your courses
but cannot submit, post, or change anything in Schoology.
"""
from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator
from urllib.parse import quote, urljoin

import requests

log = logging.getLogger(__name__)


class SchoologyError(RuntimeError):
    pass


class SchoologyClient:
    def __init__(
        self,
        key: str,
        secret: str,
        api_base: str = "https://api.schoology.com/v1",
        session: requests.Session | None = None,
        min_interval: float = 0.2,
        max_retries: int = 4,
    ):
        self.key = key
        self.secret = secret
        self.api_base = api_base.rstrip("/") + "/"
        self.session = session or requests.Session()
        self.min_interval = min_interval
        self.max_retries = max_retries
        self._last_call = 0.0

    # -- auth --------------------------------------------------------------
    def auth_header(self) -> str:
        # realm first, signature last, the rest alphabetical (per Schoology docs).
        # A fresh nonce+timestamp on every request; reuse is rejected as replay.
        parts = [
            ('realm', 'Schoology API'),
            ('oauth_consumer_key', self.key),
            ('oauth_nonce', uuid.uuid4().hex),
            ('oauth_signature_method', 'PLAINTEXT'),
            ('oauth_timestamp', str(int(time.time()))),
            ('oauth_token', ''),
            ('oauth_version', '1.0'),
            ('oauth_signature', quote(self.secret, safe='') + '%26'),
        ]
        return 'OAuth ' + ', '.join(f'{k}="{v}"' for k, v in parts)

    # -- transport -------------------------------------------------------------
    def _url(self, path: str) -> str:
        if path.startswith("http"):
            return path
        return urljoin(self.api_base, path.lstrip("/"))

    def _throttle(self) -> None:
        wait = self.min_interval - (time.monotonic() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.monotonic()

    def request(self, url: str, params: dict | None = None, stream: bool = False,
                authed: bool = True) -> requests.Response:
        """GET with manual redirect handling.

        Schoology answers some endpoints (e.g. users/me) with a 303. Following it
        with the same Authorization header would reuse the nonce and be refused,
        so each hop gets a fresh header. Redirects off Schoology (file storage)
        are followed without credentials.
        """
        url = self._url(url)
        for hop in range(6):
            for attempt in range(self.max_retries + 1):
                self._throttle()
                headers = {"Accept": "application/json"}
                if authed:
                    headers["Authorization"] = self.auth_header()
                resp = self.session.get(url, params=params, headers=headers,
                                        allow_redirects=False, stream=stream, timeout=60)
                if resp.status_code == 429 or resp.status_code >= 500:
                    if attempt < self.max_retries:
                        time.sleep(min(30, 2 ** attempt))
                        continue
                break
            if resp.status_code in (301, 302, 303, 307, 308) and "Location" in resp.headers:
                nxt = urljoin(url, resp.headers["Location"])
                authed = "schoology.com" in nxt
                url, params = nxt, None
                continue
            if resp.status_code == 401:
                raise SchoologyError(
                    "401 Unauthorized - check SCHOOLOGY_KEY/SCHOOLOGY_SECRET "
                    "(and that your school allows API access)."
                )
            if resp.status_code == 403:
                raise SchoologyError(f"403 Forbidden for {url}")
            if resp.status_code == 404:
                raise SchoologyError(f"404 Not Found for {url}")
            if resp.status_code >= 400:
                raise SchoologyError(f"HTTP {resp.status_code} for {url}: {resp.text[:300]}")
            return resp
        raise SchoologyError(f"Too many redirects for {url}")

    def get(self, path: str, params: dict | None = None) -> dict:
        resp = self.request(path, params=params)
        if not resp.content:
            return {}
        try:
            return resp.json()
        except ValueError as exc:
            raise SchoologyError(f"Non-JSON response from {path}") from exc

    def paged(self, path: str, key: str, params: dict | None = None,
              limit: int = 200, max_items: int = 5000) -> list[dict]:
        out: list[dict] = []
        start = 0
        while True:
            q = dict(params or {})
            q.update({"start": start, "limit": limit})
            data = self.get(path, q)
            batch = data.get(key) or []
            if isinstance(batch, dict):  # single object collapsed by API
                batch = [batch]
            out.extend(batch)
            total = int(data.get("total") or 0)
            has_next = bool((data.get("links") or {}).get("next"))
            start += limit
            if not batch or len(out) >= max_items:
                break
            if total and len(out) >= total:
                break
            if not total and not has_next:
                break
        return out

    def download(self, url: str, dest: Path) -> Path:
        dest.parent.mkdir(parents=True, exist_ok=True)
        resp = self.request(url, stream=True)
        with open(dest, "wb") as fh:
            for chunk in resp.iter_content(1 << 16):
                fh.write(chunk)
        return dest


# ---------------------------------------------------------------------------
# Crawl: turn a Schoology account into plain records for the store
# ---------------------------------------------------------------------------

MATERIAL_TYPES = {
    "document", "page", "discussion", "assessment", "quiz", "media-album",
    "assignment", "external-tool", "scorm", "link", "file",
}


@dataclass
class CrawlResult:
    user: dict = field(default_factory=dict)
    courses: list[dict] = field(default_factory=list)
    items: list[dict] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _as_list(value: Any) -> list:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


class SchoologyCrawler:
    """Walks every enrolled section: assignments, events, folder tree of
    materials, documents/pages (fallback), announcements, grades, and
    (for nearby due dates) your own submission status."""

    def __init__(self, client: SchoologyClient, domain: str, submission_window_days: int = 14,
                 max_folder_depth: int = 8, tz: str = "America/Chicago"):
        self.tz = tz
        self.c = client
        self.domain = domain
        self.window = submission_window_days
        self.max_depth = max_folder_depth

    def web(self, path: str) -> str:
        return f"https://{self.domain}/{path.lstrip('/')}"

    def crawl(self, now: "datetime | None" = None) -> CrawlResult:
        from datetime import datetime
        from zoneinfo import ZoneInfo
        now_local = (now or datetime.now(ZoneInfo(self.tz))).astimezone(ZoneInfo(self.tz)).replace(tzinfo=None)
        res = CrawlResult()
        me = self.c.get("users/me")
        res.user = me
        uid = me.get("id") or me.get("uid")
        if not uid:
            raise SchoologyError("Could not determine your Schoology user id from users/me")

        sections = self.c.paged(f"users/{uid}/sections", "section")
        for s in sections:
            sid = str(s.get("id"))
            title = s.get("course_title") or s.get("title") or f"Section {sid}"
            if s.get("section_title") and s.get("section_title") not in title:
                title = f"{title}: {s['section_title']}"
            res.courses.append({
                "id": sid,
                "title": title,
                "section_title": s.get("section_title") or "",
                "url": self.web(f"course/{sid}/materials"),
            })
            self._crawl_section(sid, title, uid, res, now_local)

        # personal / school-wide events on your own calendar
        try:
            for ev in self.c.paged(f"users/{uid}/events", "event"):
                res.items.append(self._event(ev, None, "Personal"))
        except SchoologyError as exc:
            res.warnings.append(f"user events: {exc}")

        self._apply_grades(uid, res)
        return res

    # -- per section -----------------------------------------------------------
    def _crawl_section(self, sid: str, ctitle: str, uid: Any, res: CrawlResult, now_local) -> None:
        # Assignments (the core of "what do I have to do")
        try:
            for a in self.c.paged(f"sections/{sid}/assignments", "assignment"):
                res.items.append(self._assignment(a, sid, ctitle))
        except SchoologyError as exc:
            res.warnings.append(f"{ctitle} assignments: {exc}")

        # Course events (tests, quizzes, field trips...)
        try:
            for ev in self.c.paged(f"sections/{sid}/events", "event"):
                res.items.append(self._event(ev, sid, ctitle))
        except SchoologyError as exc:
            res.warnings.append(f"{ctitle} events: {exc}")

        # Materials via the folder tree (keeps the course's own structure)
        got_tree = False
        for base in (f"courses/{sid}/folder", f"sections/{sid}/folder"):
            try:
                self._walk_folder(base, "0", sid, ctitle, [], res, 0)
                got_tree = True
                break
            except SchoologyError:
                continue
        if not got_tree:
            res.warnings.append(f"{ctitle}: folder tree unavailable, using flat material lists")
            for kind, key in (("documents", "document"), ("pages", "page")):
                try:
                    for m in self.c.paged(f"sections/{sid}/{kind}", key):
                        res.items.append(self._material(m, key, sid, ctitle, ""))
                except SchoologyError as exc:
                    res.warnings.append(f"{ctitle} {kind}: {exc}")

        # Announcements (most recent page only)
        try:
            data = self.c.get(f"sections/{sid}/updates", {"start": 0, "limit": 20})
            for u in _as_list(data.get("update")):
                res.items.append(self._update(u, sid, ctitle))
        except SchoologyError as exc:
            res.warnings.append(f"{ctitle} updates: {exc}")

        # Your submission status for assignments due near now
        self._check_submissions(sid, uid, res, now_local)

    def _walk_folder(self, base: str, folder_id: str, sid: str, ctitle: str,
                     path: list[str], res: CrawlResult, depth: int) -> None:
        if depth > self.max_depth:
            return
        data = self.c.get(f"{base}/{folder_id}")
        for it in _as_list(data.get("folder-item")):
            typ = (it.get("type") or "").lower()
            if typ == "folder":
                self._walk_folder(base, str(it.get("id")), sid, ctitle,
                                  path + [it.get("title") or ""], res, depth + 1)
            elif typ == "assignment":
                continue  # covered by the assignments endpoint
            else:
                res.items.append(self._material(it, typ or "material", sid, ctitle,
                                                " / ".join(p for p in path if p)))

    # -- record builders ----------------------------------------------------------
    def _assignment(self, a: dict, sid: str, ctitle: str) -> dict:
        aid = str(a.get("id"))
        status = "open"
        if str(a.get("completed") or a.get("completion_status") or "").lower() in ("1", "true", "completed"):
            status = "done"
        return {
            "uid": f"sgy:assignment:{aid}",
            "source": "schoology",
            "kind": "assignment",
            "course_id": sid,
            "course_title": ctitle,
            "title": a.get("title") or "(untitled assignment)",
            "description": a.get("description") or "",
            "due_local": a.get("due") or None,        # naive local time string
            "all_day": 0,
            "url": a.get("web_url") or self.web(f"assignment/{aid}"),
            "status": status,
            "max_points": a.get("max_points"),
            "meta": {
                "api_path": f"sections/{sid}/assignments/{aid}",
                "grade_item_id": a.get("grade_item_id") or aid,
                "allow_dropbox": a.get("allow_dropbox"),
                "type": a.get("type") or "assignment",
                "assignment_id": aid,
            },
        }

    def _event(self, ev: dict, sid: str | None, ctitle: str) -> dict:
        eid = str(ev.get("id"))
        all_day = str(ev.get("all_day") or "0") == "1"
        start = ev.get("start") or None
        kind = "assignment" if (ev.get("type") or "").lower() == "assignment" else "event"
        return {
            "uid": f"sgy:event:{eid}",
            "source": "schoology",
            "kind": kind,
            "course_id": sid,
            "course_title": ctitle,
            "title": ev.get("title") or "(event)",
            "description": ev.get("description") or "",
            "due_local": (start[:10] if (all_day and start) else start),
            "all_day": int(all_day),
            "url": ev.get("web_url") or (self.web(f"course/{sid}/materials") if sid else self.web("calendar")),
            "status": "open",
            "meta": {"api_path": f"sections/{sid}/events/{eid}" if sid else None,
                     "assignment_id": str(ev.get("assignment_id") or "")},
        }

    def _material(self, m: dict, typ: str, sid: str, ctitle: str, folder_path: str) -> dict:
        mid = str(m.get("id"))
        api_map = {
            "document": f"sections/{sid}/documents/{mid}",
            "page": f"sections/{sid}/pages/{mid}",
            "discussion": f"sections/{sid}/discussions/{mid}",
        }
        return {
            "uid": f"sgy:{typ}:{mid}",
            "source": "schoology",
            "kind": "material",
            "course_id": sid,
            "course_title": ctitle,
            "title": m.get("title") or f"({typ})",
            "description": m.get("body") or "",
            "due_local": None,
            "all_day": 0,
            "url": self.web(f"course/{sid}/materials"),
            "status": "info",
            "meta": {"material_type": typ, "folder_path": folder_path,
                     "api_path": api_map.get(typ)},
        }

    def _update(self, u: dict, sid: str, ctitle: str) -> dict:
        uid_ = str(u.get("id"))
        body = u.get("body") or ""
        created = u.get("created")
        posted = None
        if created:
            try:
                posted = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(int(created)))
            except (TypeError, ValueError):
                posted = None
        return {
            "uid": f"sgy:update:{uid_}",
            "source": "schoology",
            "kind": "announcement",
            "course_id": sid,
            "course_title": ctitle,
            "title": (body[:80] + "...") if len(body) > 80 else (body or "(announcement)"),
            "description": body,
            "due_local": None,
            "all_day": 0,
            "url": self.web(f"course/{sid}/updates"),
            "status": "info",
            "meta": {"posted_local": posted},
        }

    # -- status enrichment -------------------------------------------------------
    def _check_submissions(self, sid: str, uid: Any, res: CrawlResult, now_local) -> None:
        from datetime import datetime, timedelta
        lo = now_local - timedelta(days=self.window)
        hi = now_local + timedelta(days=self.window)
        for it in res.items:
            if it["course_id"] != sid or it["kind"] != "assignment" or not it["uid"].startswith("sgy:assignment:"):
                continue
            if it["status"] != "open" or not it.get("due_local"):
                continue
            if str(it["meta"].get("allow_dropbox") or "0") != "1":
                continue
            try:
                due = datetime.strptime(it["due_local"][:19], "%Y-%m-%d %H:%M:%S")
            except ValueError:
                continue
            if not (lo <= due <= hi):
                continue
            gid = it["meta"]["grade_item_id"]
            try:
                data = self.c.get(f"sections/{sid}/submissions/{gid}/{uid}")
                revs = _as_list(data.get("revision"))
                if revs:
                    it["status"] = "submitted"
                    it["status_source"] = "schoology"
            except SchoologyError:
                pass  # no dropbox / no permission -> leave as open

    def _apply_grades(self, uid: Any, res: CrawlResult) -> None:
        try:
            data = self.c.get(f"users/{uid}/grades")
        except SchoologyError as exc:
            res.warnings.append(f"grades: {exc}")
            return
        graded: dict[str, dict] = {}
        for sec in _as_list(data.get("section")):
            for period in _as_list(sec.get("period")):
                for g in _as_list(period.get("assignment")):
                    aid = str(g.get("assignment_id") or "")
                    if aid and g.get("grade") not in (None, ""):
                        graded[aid] = g
        for it in res.items:
            aid = it.get("meta", {}).get("assignment_id")
            if aid and aid in graded:
                g = graded[aid]
                it["status"] = "graded"
                it["status_source"] = "schoology"
                it["grade"] = f"{g.get('grade')}/{g.get('max_points')}" if g.get("max_points") else str(g.get("grade"))


def extract_attachments(obj: dict) -> list[dict]:
    """Pull files and links from a Schoology document/assignment/page object."""
    out: list[dict] = []
    att = obj.get("attachments") or {}
    files = (att.get("files") or {}).get("file")
    for f in _as_list(files):
        out.append({
            "type": "file",
            "title": f.get("title") or f.get("filename") or "file",
            "filename": f.get("filename") or f.get("title") or "file",
            "url": f.get("download_path") or f.get("converted_download_path"),
            "size": f.get("filesize"),
        })
    links = (att.get("links") or {}).get("link")
    for l in _as_list(links):
        out.append({"type": "link", "title": l.get("title") or l.get("url"), "url": l.get("url")})
    vids = (att.get("videos") or {}).get("video")
    for v in _as_list(vids):
        out.append({"type": "video", "title": v.get("title") or v.get("url"), "url": v.get("url")})
    return out
