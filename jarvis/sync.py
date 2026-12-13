"""Pull everything from every configured source into the local store.

Schoology, Canvas and Google Classroom all end up in the same items table (see sources/school.py),
so the brief, "what's due", reminders, nudges, the School card and Routines don't care which one
a piece of homework came from."""
from __future__ import annotations

import logging
import re


from .config import Config
from .privacy import explain_fetch_error
from .sources import canvas_api, ical, school
from .sources.schoology_api import SchoologyClient, SchoologyCrawler, SchoologyError
from .store import Store, utcnow

log = logging.getLogger(__name__)


def _norm(title: str) -> str:
    title = re.sub(r"\([^()]*\)\s*$", "", title or "")
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def make_client(cfg: Config) -> SchoologyClient:
    return SchoologyClient(cfg.schoology_key, cfg.schoology_secret, cfg.schoology_api_base)


def sync_all(cfg: Config, store: Store, client: SchoologyClient | None = None,
             http_session=None) -> dict:
    report: dict = {"sources": {}, "warnings": []}
    api_keys: set[tuple[str, str]] = set()

    # 1) Schoology API: the complete picture (courses, materials, grades, submissions)
    if cfg.has_api or client is not None:
        started = utcnow()
        try:
            client = client or make_client(cfg)
            crawler = SchoologyCrawler(client, cfg.schoology_domain, cfg.submission_check_window_days,
                                       tz=cfg.timezone)
            res = crawler.crawl()
            store.upsert_courses(res.courses)
            # only retire missing items when the crawl was clean, so a transient
            # failure in one course never wipes its assignments
            stats = store.upsert_items(res.items, source_prefix=None if res.warnings else "schoology")
            for it in res.items:
                if it.get("due_local"):
                    api_keys.add((_norm(it["title"]), it["due_local"][:10]))
            report["sources"]["schoology_api"] = {
                "ok": True, "courses": len(res.courses), "items": len(res.items), **stats}
            report["warnings"].extend(res.warnings)
            name = res.user.get("name_display") or res.user.get("name_first")
            if name:
                store.kv_set("student_name", str(name))
            store.log_sync("schoology_api", True, f"{len(res.courses)} courses, {len(res.items)} items", started)
        except Exception as exc:  # keep going with the other sources
            why = explain_fetch_error(exc)
            log.warning("Schoology API sync failed: %s", why)   # no traceback: it would contain links
            report["sources"]["schoology_api"] = {"ok": False, "error": why}
            store.log_sync("schoology_api", False, why, started)

    # 1b) Canvas access token (optional): adds turned-in / graded status the feed doesn't have
    canvas_keys: set[tuple[str, str]] = set()
    if getattr(cfg, "canvas_token", None):
        started = utcnow()
        try:
            items = canvas_api.fetch(cfg, http_session)
            stats = store.upsert_items(items, source_prefix="canvas")
            canvas_keys = {(_norm(i["title"]), i["due_local"][:10]) for i in items if i.get("due_local")}
            report["sources"]["canvas_api"] = {"ok": True, "items": len(items), **stats}
            store.log_sync("canvas_api", True, f"{len(items)} items", started)
        except Exception as exc:
            why = explain_fetch_error(exc) if not isinstance(exc, canvas_api.CanvasError) else str(exc)
            log.warning("Canvas sync failed: %s", why)   # no traceback: it could hold the token
            report["sources"]["canvas_api"] = {"ok": False, "error": why}
            store.log_sync("canvas_api", False, why, started)

    # 2) Calendar feeds: Schoology, Canvas, Google Classroom, and any other calendars
    for feed in school.feeds(cfg):
        name, url = feed.name, feed.url
        started = utcnow()
        try:
            raw = ical.fetch_ics(url, http_session)
            items = ical.parse_ics(raw, name, cfg.timezone, platform=feed.platform)
            # an API already has these; keep only feed items it didn't return
            have = api_keys if feed.platform == "schoology" else canvas_keys if feed.platform == "canvas" else set()
            if have:
                items = [i for i in items if (_norm(i["title"]), i["due_local"][:10]) not in have]
            stats = store.upsert_items(items, source_prefix=f"ical:{name}")
            report["sources"][f"ical:{name}"] = {"ok": True, "items": len(items), **stats}
            store.log_sync(f"ical:{name}", True, f"{len(items)} items", started)
        except Exception as exc:
            why = explain_fetch_error(exc)
            log.warning("Calendar sync failed for %s: %s", name, why)   # no traceback: it has the link
            report["sources"][f"ical:{name}"] = {"ok": False, "error": why}
            store.log_sync(f"ical:{name}", False, why, started)

    if not report["sources"]:
        report["warnings"].append(
            "No school connected yet. Open Setup steps > Connect your calendar and paste your Schoology, "
            "Canvas or Google Classroom calendar link.")
    store.kv_set("last_full_sync", utcnow().isoformat())
    return report
