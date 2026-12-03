"""Pull everything from every configured source into the local store."""
from __future__ import annotations

import logging
import re


from .config import Config
from .privacy import explain_fetch_error
from .sources import ical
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

    # 2) iCal feeds: Schoology's own feed + any extra calendars
    feeds: list[tuple[str, str, bool]] = []
    if cfg.schoology_ical_url:
        feeds.append(("Schoology", cfg.schoology_ical_url, True))
    feeds += [(n, u, False) for n, u in cfg.extra_ical.items()]
    for name, url, is_sgy in feeds:
        started = utcnow()
        try:
            raw = ical.fetch_ics(url, http_session)
            items = ical.parse_ics(raw, name, cfg.timezone, is_schoology=is_sgy)
            if is_sgy and api_keys:
                # API already has these; keep only feed items the API didn't return
                items = [i for i in items if (_norm(i["title"]), i["due_local"][:10]) not in api_keys]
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
            "No sources configured. Set SCHOOLOGY_KEY/SCHOOLOGY_SECRET or SCHOOLOGY_ICAL_URL in .env.")
    store.kv_set("last_full_sync", utcnow().isoformat())
    return report
