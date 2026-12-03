"""Connect Schoology without copying anything by hand.

1. Automatic: open a browser window (Edge or Chrome), you sign in to Schoology
   the way you always do (Google/Microsoft SSO is fine), and JARVIS reads your
   personal API key from the /api page. If your school doesn't allow API keys,
   it gets your Schoology calendar link from Account Settings instead.
2. Clipboard: opens the page in your normal browser; you highlight each code and
   press Ctrl+C, and JARVIS picks them up and checks them.
3. Manual: paste them in.

JARVIS never sees or types your password; you sign in yourself. Anything that
changes your Schoology settings (creating a key, turning on calendar sharing)
is only clicked after you say yes.
"""
from __future__ import annotations

import itertools
import re
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

import requests

from .sources.schoology_api import SchoologyClient, SchoologyError

TOKEN = re.compile(r"\b[A-Za-z0-9]{16,64}\b")
ICAL = re.compile(r"""(?:webcals?|https?)://[^\s"'<>]+?(?:\.ics|ical|/calendar/feed|/feed/)[^\s"'<>]*""", re.I)
DENIED = re.compile(r"(do not have (the )?(access|permission)|not authorized|access denied|"
                    r"api access (is )?(not|disabled))", re.I)


@dataclass
class Found:
    domain: str | None = None
    key: str | None = None
    secret: str | None = None
    user_name: str | None = None
    ical_url: str | None = None
    method: str = ""


def default_verify(key: str, secret: str) -> dict | None:
    try:
        return SchoologyClient(key, secret, min_interval=0, max_retries=1).get("users/me")
    except (SchoologyError, requests.RequestException):
        return None


def verify_ical(url: str) -> bool:
    try:
        url = re.sub(r"^webcals?://", "https://", url)
        r = requests.get(url, timeout=30)
        return r.ok and b"BEGIN:VCALENDAR" in r.content[:2000]
    except requests.RequestException:
        return False


def is_schoology_host(host: str) -> bool:
    return host.endswith("schoology.com")


def normalize_domain(text: str) -> str:
    text = (text or "").strip().lower()
    if not text:
        return "app.schoology.com"
    if "://" in text:
        text = urlparse(text).hostname or text
    text = text.strip("/").split("/")[0]
    if "." not in text:
        text = f"{text}.schoology.com"
    return text


# ---------------------------------------------------------------------------
# Pure extraction helpers (unit-tested)
# ---------------------------------------------------------------------------

def labeled_keys(text: str, fields: dict[str, str]) -> tuple[str | None, str | None]:
    """Find key/secret by their labels in page text, or by input names/ids."""
    key = secret = None
    m = re.search(r"consumer\s*key\W{0,10}([A-Za-z0-9]{16,64})", text, re.I)
    if m:
        key = m.group(1)
    m = re.search(r"consumer\s*secret\W{0,10}([A-Za-z0-9]{16,64})", text, re.I)
    if m:
        secret = m.group(1)
    for name, value in fields.items():
        value = (value or "").strip()
        if not TOKEN.fullmatch(value):
            continue
        n = name.lower()
        if "secret" in n and not secret:
            secret = value
        elif "key" in n and not key:
            key = value
    return key, secret


def candidate_tokens(text: str, fields: dict[str, str]) -> list[str]:
    seen: list[str] = []
    for tok in list(fields.values()) + TOKEN.findall(text):
        tok = (tok or "").strip()
        # skip plain words like 'Administrator'; real keys mix letters and digits
        if TOKEN.fullmatch(tok) and re.search(r"\d", tok) and re.search(r"[A-Za-z]", tok) and tok not in seen:
            seen.append(tok)
    return seen[:8]


def find_pair(text: str, fields: dict[str, str], verify: Callable[[str, str], dict | None],
              tried: set) -> tuple[str, str, dict] | None:
    key, secret = labeled_keys(text, fields)
    attempts: list[tuple[str, str]] = []
    if key and secret:
        attempts.append((key, secret))
    attempts += list(itertools.permutations(candidate_tokens(text, fields), 2))
    for k, s in attempts[:20]:
        if (k, s) in tried:
            continue
        tried.add((k, s))
        me = verify(k, s)
        if me:
            return k, s, me
    return None


def find_ical(text: str) -> str | None:
    m = ICAL.search(text)
    return m.group(0).rstrip(").,;") if m else None


# ---------------------------------------------------------------------------
# 1. Automatic browser flow
# ---------------------------------------------------------------------------

def _launch(p, profile_dir: Path, headless: bool):
    last = None
    for channel in ("msedge", "chrome", None):
        try:
            kw = dict(headless=headless, no_viewport=True,
                      args=["--disable-blink-features=AutomationControlled"],
                      ignore_default_args=["--enable-automation"])
            if channel:
                kw["channel"] = channel
            return p.chromium.launch_persistent_context(str(profile_dir), **kw)
        except Exception as exc:  # browser not installed -> try the next one
            last = exc
    raise RuntimeError(f"Couldn't open Edge or Chrome: {last}")


def _snapshot(page) -> tuple[str, dict[str, str]]:
    try:
        text = page.inner_text("body", timeout=5000)
    except Exception:
        text = ""
    try:
        fields = page.evaluate("""() => {
            const out = {};
            document.querySelectorAll('input, textarea').forEach((e, i) => {
                out[(e.name || e.id || ('field' + i)) + '|' + (e.getAttribute('aria-label') || '')] = e.value;
            });
            return out;}""")
    except Exception:
        fields = {}
    try:
        html = page.content()
    except Exception:
        html = ""
    return text + "\n" + html, fields


def _click_text(page, pattern: str) -> bool:
    loc = page.get_by_role("button", name=re.compile(pattern, re.I))
    if loc.count() == 0:
        loc = page.locator("a, span[role=button]").filter(has_text=re.compile(pattern, re.I))
    for i in range(min(loc.count(), 3)):
        el = loc.nth(i)
        try:
            if el.is_visible():
                el.click()
                page.wait_for_load_state("domcontentloaded", timeout=15000)
                return True
        except Exception:
            continue
    # input buttons expose their label via value=
    for el in page.locator("input[type=submit], input[type=button]").all():
        try:
            if re.search(pattern, el.get_attribute("value") or "", re.I) and el.is_visible():
                el.click()
                page.wait_for_load_state("domcontentloaded", timeout=15000)
                return True
        except Exception:
            continue
    return False


def wait_for_login(page, timeout: float, say: Callable[[str], None], host_ok=is_schoology_host) -> str | None:
    say("Sign in to Schoology in the browser window (take your time).")
    end = time.time() + timeout
    while time.time() < end:
        try:
            u = urlparse(page.url)
        except Exception:
            return None
        host, path = (u.hostname or ""), (u.path or "/").lower()
        if host_ok(host) and not any(s in path for s in ("login", "saml", "oauth", "register", "sso")):
            try:
                page.wait_for_load_state("domcontentloaded", timeout=10000)
            except Exception:
                pass
            return host if not u.port else f"{host}:{u.port}"
        page.wait_for_timeout(1000)  # lets Playwright process navigation events
    return None


def auto_connect(data_dir: Path, ask: Callable[[str], bool], say: Callable[[str], None],
                 start_url: str = "https://app.schoology.com/login", headless: bool = False,
                 verify=default_verify, ical_ok=verify_ical, host_ok=is_schoology_host,
                 scheme: str = "https", login_timeout: float = 600, step_timeout: float = 180) -> Found:
    from playwright.sync_api import sync_playwright

    found = Found(method="browser")
    with sync_playwright() as p:
        ctx = _launch(p, data_dir / "browser-profile", headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(start_url)
            domain = wait_for_login(page, login_timeout, say, host_ok)
            if not domain:
                say("Didn't see a finished sign-in.")
                return found
            found.domain = domain
            base = f"{scheme}://{domain}"
            say(f"Signed in. Your school's Schoology address is {domain}.")

            # --- API key ---------------------------------------------------------
            page.goto(f"{base}/api")
            tried: set = set()
            asked_create = revealed = False
            end = time.time() + step_timeout
            hinted = False
            while time.time() < end:
                text, fields = _snapshot(page)
                hit = find_pair(text, fields, verify, tried)
                if hit:
                    found.key, found.secret, me = hit
                    found.user_name = me.get("name_display") or str(me.get("id"))
                    break
                if DENIED.search(text):
                    say("Your school doesn't allow personal API keys. Using the calendar link instead.")
                    break
                if not revealed and _click_text(page, r"reveal"):
                    revealed = True
                    continue
                if not asked_create and re.search(r"(request|generate|create)\s+(new\s+)?api", text, re.I):
                    asked_create = True
                    if ask("Schoology can create a personal API key for your account. Create it?"):
                        _click_text(page, r"(request|generate|create)")
                        continue
                if not hinted:
                    say("If the key or secret is hidden, click 'Reveal' in the browser; I'll pick it up.")
                    hinted = True
                page.wait_for_timeout(1500)

            # --- Calendar link (always useful; essential if no API) ------------------
            if not found.key or ask("Also add your Schoology calendar link as a backup source?"):
                found.ical_url = _grab_ical(page, base, ask, say, ical_ok, step_timeout)
        finally:
            ctx.close()
    return found


def _grab_ical(page, base: str, ask, say, ical_ok, timeout: float) -> str | None:
    for path in ("/settings", "/settings/account", "/user-settings"):
        try:
            page.goto(base + path)
        except Exception:
            continue
        text, _ = _snapshot(page)
        if re.search(r"share your schoology calendar|ical", text, re.I):
            break
    asked = hinted = False
    end = time.time() + timeout
    while time.time() < end:
        text, fields = _snapshot(page)
        link = find_ical(text + "\n" + "\n".join(fields.values()))
        if link and ical_ok(link):
            say("Got your Schoology calendar link.")
            return link
        if not asked and re.search(r"share your schoology calendar", text, re.I):
            asked = True
            if ask("Turn on 'Share Your Schoology Calendar' (needed for the calendar link)?"):
                if _click_text(page, r"^\s*enable\s*$|enable"):
                    continue
        if not hinted:
            say("If you see 'Share Your Schoology Calendar', click Enable in the browser; I'll pick up the link.")
            hinted = True
        page.wait_for_timeout(1500)
    return None


# ---------------------------------------------------------------------------
# 2. Clipboard flow (your normal browser, Ctrl+C)
# ---------------------------------------------------------------------------

def read_clipboard() -> str:
    try:
        import tkinter
        r = tkinter.Tk()
        r.withdraw()
        try:
            return r.clipboard_get()
        finally:
            r.destroy()
    except Exception:
        try:
            import pyperclip
            return pyperclip.paste() or ""
        except Exception:
            return ""


def clipboard_connect(domain: str, say, verify=default_verify, ical_ok=verify_ical,
                      timeout: float = 300, reader=read_clipboard, opener=webbrowser.open) -> Found:
    found = Found(domain=domain, method="clipboard")
    opener(f"https://{domain}/api")
    say("In the page that just opened: highlight the Consumer Key and press Ctrl+C, then the "
        "Consumer Secret and press Ctrl+C. (Click 'Reveal' first if the secret is hidden.)\n"
        "No API page? Go to your name > Settings > Share Your Schoology Calendar > Enable, "
        "and copy that iCal link instead.")
    seen: list[str] = []
    last = reader()
    tried: set = set()
    end = time.time() + timeout
    while time.time() < end:
        clip = (reader() or "").strip()
        if clip and clip != last:
            last = clip
            link = find_ical(clip)
            if link and ical_ok(link):
                found.ical_url = link
                say("Got the calendar link.")
                return found
            for tok in TOKEN.findall(clip):
                if tok not in seen:
                    seen.append(tok)
                    say(f"Got it ({len(seen)}).")
            if len(seen) >= 2:
                hit = find_pair("", {f"t{i}": t for i, t in enumerate(seen)}, verify, tried)
                if hit:
                    found.key, found.secret, me = hit
                    found.user_name = me.get("name_display") or str(me.get("id"))
                    return found
        time.sleep(0.7)
    return found
