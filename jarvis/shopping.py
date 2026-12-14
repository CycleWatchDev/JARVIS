"""Shopping (2.2): finding the best deal on something, and watching a price for you.

JARVIS finds the offers with the web search it already has (WebSearch, WebFetch). This module does the
sums and the checks in plain code, so the answer never rests on the AI's arithmetic:

- the total you'd pay (price + shipping, and tax when the store shows it), the condition, the seller's
  rating, the return window, coupons and price-match notes;
- whether a "deal" is real: a "was" price is checked against prices JARVIS has actually seen (its own
  price history) and any price-history page the brain found; a price far below every other store is
  flagged, never picked;
- the best pick and a cheaper option, with clean links (tracking and affiliate bits taken off).

Price watch: "tell me if it drops below $150". Every few hours the laptop reads the store page itself
(only the price the page publishes for machines: schema.org data or the product price tags; no AI, so
it costs none of the user's Claude usage) and notifies the laptop and the phone when it drops.

JARVIS never buys. Nothing here adds to a cart, checks out, signs in or types card or address details;
the user opens the link and finishes a purchase themselves. policy.py makes JARVIS ask before it opens a
cart, checkout or buy-now page, and refuses that outright after reading outside content.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import re
import socket
import threading
from datetime import datetime, timedelta
from html import unescape
from statistics import median
from typing import Callable
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from .store import Store, iso, parse_iso, utcnow

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE IF NOT EXISTS shop_watches (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, url TEXT DEFAULT '', target REAL, every_hours INTEGER DEFAULT 6,
    enabled INTEGER DEFAULT 1, created TEXT, start_price REAL, last_price REAL, last_checked TEXT DEFAULT '',
    status TEXT DEFAULT 'new', note TEXT DEFAULT '', low_price REAL, low_seen TEXT DEFAULT '',
    alerted_price REAL, alerted_at TEXT DEFAULT '', misses INTEGER DEFAULT 0, store TEXT DEFAULT '', currency TEXT DEFAULT 'USD',
    pending REAL
);
CREATE TABLE IF NOT EXISTS shop_prices (
    id INTEGER PRIMARY KEY AUTOINCREMENT, product TEXT, store TEXT, url TEXT, price REAL, total REAL,
    condition TEXT, source TEXT, seen TEXT
);
CREATE INDEX IF NOT EXISTS shop_prices_product ON shop_prices(product, seen);
CREATE TABLE IF NOT EXISTS shop_finds (
    id INTEGER PRIMARY KEY AUTOINCREMENT, query TEXT, created TEXT, result TEXT
);
"""

MAX_WATCHES = 25
MAX_OFFERS = 20
KEEP_FINDS = 20
EVERY_HOURS = (3, 6, 12, 24)
MAX_PAGE_BYTES = 3_000_000
UNREADABLE_AFTER = 2          # misses in a row before a watch says it can't read the page


# ---------------------------------------------------------------------------- money and words
def money(v, free_is_zero: bool = False) -> float | None:
    """'$1,299.99' -> 1299.99; '1.299,99 €' -> 1299.99; 'Free' -> 0.0 (shipping); junk -> None."""
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return round(float(v), 2) if 0 <= v < 10_000_000 else None
    s = str(v).strip().lower()
    if not s:
        return None
    if free_is_zero and re.search(r"\bfree\b", s):
        return 0.0
    m = re.search(r"\d[\d.,\s]*", s)
    if not m or "-" in s[:m.start()]:
        return None
    num = re.sub(r"\s", "", m.group(0)).rstrip(".,")
    if "," in num and "." in num:
        dec = "." if num.rfind(".") > num.rfind(",") else ","
        num = num.replace("," if dec == "." else ".", "").replace(",", ".")
    elif "," in num:
        head, _, tail = num.rpartition(",")
        num = num.replace(",", "") if len(tail) == 3 else head.replace(",", "") + "." + tail
    elif num.count(".") > 1:
        head, _, tail = num.rpartition(".")
        num = head.replace(".", "") + ("." + tail if len(tail) != 3 else tail)
    try:
        f = float(num)
    except ValueError:
        return None
    return round(f, 2) if 0 <= f < 10_000_000 else None


def show_money(v: float | None, currency: str = "USD") -> str:
    if v is None:
        return "?"
    sym = {"USD": "$", "CAD": "CA$", "AUD": "A$", "GBP": "£", "EUR": "€"}.get((currency or "USD").upper())
    text = f"{v:,.2f}".replace(".00", "") if v == int(v) else f"{v:,.2f}"
    return f"{sym}{text}" if sym else f"{text} {currency}"


def say_money(v: float | None) -> str:
    """For speech: 149.0 -> '149 dollars', 149.99 -> '149 dollars 99'."""
    if v is None:
        return "an unknown price"
    whole, cents = int(v), int(round((v - int(v)) * 100))
    return f"{whole} dollars" + (f" {cents}" if cents else "")


def _clean(text, most: int) -> str:
    return " ".join(str(text or "").split())[:most]


_STOP = {"the", "a", "an", "and", "or", "for", "with", "of", "in", "on", "new", "brand", "best", "deal",
         "cheap", "cheapest", "price", "buy", "me", "my", "under", "find", "edition"}


def product_key(name: str) -> str:
    """'Apple AirPods Pro (2nd generation)' -> '2nd airpods apple generation pro': one key per product,
    whichever words come first, so the history of one search finds the next one's."""
    words = re.findall(r"[a-z0-9]+", str(name or "").lower())
    keep = sorted({w for w in words if w not in _STOP and (len(w) > 1 or w.isdigit())})
    return " ".join(keep)[:200]


CONDITIONS = ("new", "open box", "refurbished", "used")


def condition(text) -> str:
    t = str(text or "new").lower()
    if re.search(r"refurb|renewed|reconditioned|remanufactured|certified pre", t):
        return "refurbished"
    if re.search(r"open[\s-]?box|like new open", t):
        return "open box"
    if re.search(r"used|pre[\s-]?owned|second[\s-]?hand|like new|very good|acceptable|good condition", t):
        return "used"
    return "new"


def allowed_conditions(wanted) -> set[str]:
    """What the user said is OK: 'new' (the default), 'refurbished ok', 'used ok' / 'any'."""
    w = str(wanted or "new").lower()
    if re.search(r"\bany\b|used", w):
        return set(CONDITIONS)
    if re.search(r"refurb|renewed|open", w):
        return {"new", "open box", "refurbished"}
    return {"new"}


# ---------------------------------------------------------------------------- links
TRACKING_KEYS = {
    "tag", "ref", "ref_", "ref_src", "refsrc", "referrer", "referer", "affid", "aff_id", "aff", "affiliate",
    "affiliate_id", "affiliateid", "afsrc", "clickid", "click_id", "irclickid", "irgwc", "gclid", "gclsrc",
    "gbraid", "wbraid", "dclid", "fbclid", "msclkid", "yclid", "twclid", "ttclid", "li_fat_id", "mkt_tok",
    "igshid", "si", "spm", "scm", "pd_rd_r", "pd_rd_w", "pd_rd_wg", "pd_rd_i", "pf_rd_p", "pf_rd_r", "pf_rd_s",
    "pf_rd_t", "pf_rd_i", "pf_rd_m", "linkcode", "linkid", "ascsubtag", "creative", "creativeasin", "camp",
    "campid", "customid", "mkcid", "mkrid", "mkevt", "toolid", "subid", "sub_id", "subid1", "subid2", "sid",
    "cjevent", "cjdata", "ranmid", "raneaa", "ransiteid", "raneaid", "sharedid", "wmlspartner", "veh", "u1",
    "clkid", "trk", "trkid", "trackingid", "tracking_id", "partner", "partnerid", "publisherid", "pubid",
    "content-id", "_branch_match_id", "smtt", "zanpid", "dgcid", "s_kwcid", "ef_id", "srsltid", "cmpid",
    "icid", "intcmp", "ito", "itm_source", "itm_medium", "itm_campaign", "crlt.pid", "epik", "_ga", "_gl",
}
TRACKING_PREFIXES = ("utm_", "pk_", "mc_", "hsa_", "_hs", "mtm_", "oly_", "vero_", "cm_mmc", "cm_ven", "matomo_")
# Link wrappers: an affiliate or search redirect whose real destination is a parameter. Unwrapped, so
# the user lands on the store directly, without passing through a tracker.
REDIRECT_HOSTS = re.compile(
    r"(^|\.)(google\.[a-z.]+|bing\.com|redirectingat\.com|skimresources\.com|linksynergy\.com|awin1\.com|"
    r"shareasale\.com|anrdoezrs\.net|dpbolvw\.net|jdoqocy\.com|tkqlhce\.com|kqzyfj\.com|"
    r"emjcd\.com|pntra\.com|pntrs\.com|pjtra\.com|pjatr\.com|gopjn\.com|sjv\.io|"
    r"go2cloud\.org|howl\.me|narrativ\.com|shopstyle\.it|viglink\.com|sovrn\.co|avantlink\.com|"
    r"impact\.com|evyy\.net|ojrq\.net|lvuv\.net|7eer\.net|ad\.doubleclick\.net|l\.facebook\.com|"
    r"slickdeals\.net|dealnews\.com|t\.co)$", re.I)
REDIRECT_KEYS = ("url", "u", "murl", "ued", "dest", "destination", "redirect", "redirect_url", "q", "r",
                 "target", "link", "out", "lnk", "dl")


def _public_name(host: str) -> bool:
    """A host name that is on the public internet as far as the name shows (not this laptop or the LAN)."""
    h = (host or "").strip("[]").lower().rstrip(".")
    if not h or h == "localhost" or h.endswith((".local", ".localhost", ".internal", ".lan", ".home", ".arpa",
                                                ".test", ".invalid", ".corp", ".intranet")):
        return False
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        return "." in h and bool(re.fullmatch(r"[a-z0-9.-]+", h))
    return ip.is_global


def clean_link(url) -> str:
    """A store link the user can open: http(s) only, tracking and affiliate parameters removed, link
    wrappers unwrapped. '' if it isn't a plain public web address."""
    u = _clean(url, 2000)
    for _ in range(3):                                      # a wrapper inside a wrapper
        if not u:
            return ""
        parts = urlsplit(u if "://" in u else "https://" + u)
        if parts.scheme.lower() not in ("http", "https") or parts.username or parts.password:
            return ""
        host = (parts.hostname or "").lower()
        if not _public_name(host):
            return ""
        inner = ""
        if REDIRECT_HOSTS.search(host) or re.search(r"/(url|redirect|out|click|go|deeplink)\b", parts.path, re.I):
            q = dict((k.lower(), v) for k, v in parse_qsl(parts.query, keep_blank_values=False))
            for k in REDIRECT_KEYS:
                v = unquote(q.get(k, ""))
                if v.lower().startswith(("http://", "https://")):
                    inner = v
                    break
        if inner:
            u = inner
            continue
        break
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
             if k.lower() not in TRACKING_KEYS and not k.lower().startswith(TRACKING_PREFIXES)]
    # amazon-style '/ref=sr_1_3' path pieces only say which ad or list the click came from
    path = re.sub(r"/ref=[^/?#]*", "", parts.path)
    netloc = host + (f":{parts.port}" if parts.port and parts.port not in (80, 443) else "")
    return urlunsplit(("https", netloc, path or "/", urlencode(query, doseq=True), ""))


def host_of(url: str) -> str:
    h = (urlsplit(url).hostname or "").lower()
    return h[4:] if h.startswith("www.") else h


# ---------------------------------------------------------------------------- one offer
def offer(raw: dict) -> dict:
    """One store's offer from what the brain read on the page, tidied. Prices it couldn't read stay None."""
    raw = raw if isinstance(raw, dict) else {}
    url = clean_link(raw.get("url"))
    store = _clean(raw.get("store"), 60) or (host_of(url) if url else "a store")
    price = money(raw.get("price"))
    ship_raw = raw.get("shipping")
    shipping = money(ship_raw, free_is_zero=True) if ship_raw not in (None, "") else None
    tax = money(raw.get("tax")) if raw.get("tax") not in (None, "") else None
    rating = raw.get("seller_rating")
    r = None
    if isinstance(rating, str) and "%" in rating:
        pct = money(rating)
        r = round(pct / 20, 2) if pct is not None and pct <= 100 else None
    elif rating not in (None, ""):
        r = money(rating)
        if r is not None and r > 5:
            r = round(r / 20, 2) if r <= 100 else None
    returns = raw.get("returns_days")
    if isinstance(returns, str):
        returns = 0 if re.search(r"\bno\b|final sale|non-?returnable", returns.lower()) else money(returns)
    returns = int(returns) if isinstance(returns, (int, float)) and returns >= 0 else None
    reviews = money(raw.get("seller_reviews"))
    coupon_off = money(raw.get("coupon_off"))
    verified = raw.get("coupon_verified") is True
    o = {
        "store": store, "title": _clean(raw.get("title"), 160), "url": url, "price": price,
        "shipping": shipping, "tax": tax, "condition": condition(raw.get("condition")),
        "seller": _clean(raw.get("seller"), 60), "seller_rating": r,
        "seller_reviews": int(reviews) if reviews is not None else None, "returns_days": returns,
        "was": money(raw.get("was_price")), "coupon": _clean(raw.get("coupon"), 80),
        "coupon_off": coupon_off if verified else None, "coupon_unverified": coupon_off if not verified else None,
        "price_match": _clean(raw.get("price_match"), 120), "in_stock": raw.get("in_stock") is not False,
        "marketplace": raw.get("marketplace") is True, "delivery": _clean(raw.get("delivery"), 60),
        "features": _clean(raw.get("features"), 300),
    }
    total = None
    if price is not None:
        total = price + (shipping or 0) + (tax or 0) - (o["coupon_off"] or 0)
        total = round(max(total, 0), 2)
    o["total"] = total
    return o


def _risks(o: dict, must: list[str], allowed: set[str], budget: float | None, others: list[float]) -> tuple[list[str], float, str]:
    """(flags in words, a penalty in dollars for ranking, why it's out of the running or '')."""
    flags, pct = [], 0.0
    out = ""
    p = o["total"]
    if p is None:
        return ["no price shown"], 0.0, "no price shown"
    if not o["in_stock"]:
        out = "out of stock"
    elif o["condition"] not in allowed:
        out = f"it's {o['condition']}"
    elif budget is not None and p > budget:
        out = f"{show_money(p)} is over your {show_money(budget)} budget"
    if o["shipping"] is None:
        flags.append("shipping not shown")
        pct += 0.03
    r = o["seller_rating"]
    if r is not None and r < 4.0:
        flags.append(f"seller rated {r:g}/5")
        pct += 0.12
    elif r is not None and r < 4.5 and o["marketplace"]:
        flags.append(f"seller rated {r:g}/5")
        pct += 0.04
    if o["marketplace"]:
        if o["seller_reviews"] is not None and o["seller_reviews"] < 50:
            flags.append("seller has few reviews")
            pct += 0.06
        elif r is None:
            flags.append("marketplace seller, rating not shown")
            pct += 0.04
    d = o["returns_days"]
    if d == 0:
        flags.append("no returns")
        pct += 0.08
    elif d is not None and d < 14:
        flags.append(f"only {d}-day returns")
        pct += 0.03
    elif d is None:
        flags.append("return policy not shown")
        pct += 0.02
    if o["condition"] != "new":
        flags.append(o["condition"])
    text = (o["title"] + " " + o["features"]).lower()
    for m in must:
        if m and m.lower() not in text:
            flags.append(f"didn't see “{m}” in the listing")
            pct += 0.06
    # far below every other store's price for the same thing: a scam, the wrong item, or used
    peers = [x for x in others if x and x > 0]
    if len(peers) >= 2 and p < 0.55 * median(peers):
        flags.append("far below every other store: could be a scam, a different item or a typo")
        out = out or "too good to be true"
    return flags, round(o["price"] * pct, 2), out


# ---------------------------------------------------------------------------- is the deal real?
def deal_check(o: dict, seen: list[dict], outside: dict | None = None) -> dict:
    """Checks one offer against JARVIS's own price history (`seen`: rows with price, store, seen) and
    a price-history page the brain read (`outside`: low, typical, high, source). Returns a verdict:
    great | good | normal | doubtful, and one sentence."""
    p = o.get("price")
    if p is None:
        return {"verdict": "normal", "says": ""}
    outside = outside if isinstance(outside, dict) else {}
    low_out, typical = money(outside.get("low")), money(outside.get("typical"))
    src = _clean(outside.get("source"), 60) or "a price-history page"
    recent = [s for s in seen if s.get("price") is not None]
    mine_low = min(recent, key=lambda s: s["price"]) if recent else None
    if typical is None and len(recent) >= 3:
        typical = round(median(s["price"] for s in recent), 2)
        src = "the prices JARVIS has seen"
    was = o.get("was")
    if was is not None and was > p:
        off = round(100 * (1 - p / was))
        if typical is not None and was > typical * 1.15:
            return {"verdict": "doubtful",
                    "says": f"The “was {show_money(was)}” looks inflated: it usually sells for about {show_money(typical)} ({src})."}
        if mine_low is not None and mine_low["price"] <= p * 0.97:
            when = (parse_iso(mine_low.get("seen")) or utcnow()).strftime("%b %d").replace(" 0", " ")
            return {"verdict": "doubtful",
                    "says": f"Says {off}% off, but JARVIS saw it for {show_money(mine_low['price'])} at {mine_low.get('store') or 'a store'} on {when}."}
        if low_out is not None and low_out <= p * 0.97:
            return {"verdict": "doubtful",
                    "says": f"Says {off}% off, but it has been as low as {show_money(low_out)} ({src})."}
        if typical is None and low_out is None and mine_low is None and off >= 30:
            return {"verdict": "doubtful", "says": f"Claims {off}% off; no price history to back that up yet."}
    lows = [x for x in (low_out, mine_low["price"] if mine_low else None) if x is not None]
    if lows and p <= min(lows):
        return {"verdict": "great", "says": f"The lowest price seen ({show_money(p)})."}
    if typical is not None and p <= typical * 0.9:
        return {"verdict": "good", "says": f"{round(100 * (1 - p / typical))}% below its usual {show_money(typical)} ({src})."}
    if typical is not None and p > typical * 1.05:
        return {"verdict": "normal", "says": f"Above its usual {show_money(typical)} ({src}): worth waiting or watching the price."}
    return {"verdict": "normal", "says": ""}


# ---------------------------------------------------------------------------- comparing
def compare(product: str, offers: list, budget=None, wanted_condition="new", must_haves=None,
            seen: list[dict] | None = None, outside: dict | None = None) -> dict:
    """Ranks the offers: the best pick (lowest total once a risky seller, short returns or a missing
    must-have is counted against it), a cheaper option if there is one, and what was left out and why."""
    budget = money(budget)
    allowed = allowed_conditions(wanted_condition)
    if isinstance(must_haves, str):
        must_haves = re.split(r"[,;]", must_haves)
    must = [_clean(m, 40) for m in (must_haves or []) if _clean(m, 40)][:8]
    rows = [offer(x) for x in (offers or [])[:MAX_OFFERS] if isinstance(x, dict)]
    for o in rows:
        others = [x["total"] for x in rows if x is not o and x["total"] is not None and x["condition"] == "new"]
        o["flags"], o["penalty"], o["out"] = _risks(o, must, allowed, budget, others)
        o["deal"] = deal_check(o, seen or [], outside)
        o["score"] = round(o["total"] + o["penalty"], 2) if o["total"] is not None else None
    ok = sorted([o for o in rows if not o["out"]], key=lambda o: (o["score"], o["total"]))
    best = ok[0] if ok else None
    cheaper = None
    if best:
        # the cheaper option may be refurbished or open box when the user only didn't say ("new only" rules it out)
        stretch = allowed | ({"refurbished", "open box"} if "only" not in str(wanted_condition or "").lower() else set())
        cand = [o for o in rows if o is not best and o["total"] is not None and o["total"] < best["total"]
                and o["in_stock"] and o["out"] != "too good to be true" and o["condition"] in stretch
                and (budget is None or o["total"] <= budget)]
        cheaper = min(cand, key=lambda o: o["total"]) if cand else None
    runner = ok[1] if len(ok) > 1 and ok[1] is not cheaper else None
    left = [o for o in rows if o["out"] and o is not cheaper]
    return {"product": _clean(product, 120), "budget": budget, "allowed": sorted(allowed), "must_haves": must,
            "best": best, "cheaper": cheaper, "runner_up": runner, "left_out": left, "offers": rows,
            "checked": len(rows)}


def _why(o: dict, rows: list[dict]) -> str:
    bits = []
    totals = [x["total"] for x in rows if x["total"] is not None and not x["out"]]
    if totals and o["total"] == min(totals):
        bits.append("the lowest total")
    else:
        bits.append("the lowest price without a risky seller or a short return window")
    if o["seller_rating"] is not None and o["seller_rating"] >= 4.5:
        bits.append("a well-rated seller")
    elif not o["marketplace"]:
        bits.append(f"sold by {o['store']} itself")
    if o["returns_days"]:
        bits.append(f"{o['returns_days']}-day returns")
    return ", ".join(bits)


def _line(o: dict) -> str:
    ship = ("free shipping" if o["shipping"] == 0 else f"{show_money(o['shipping'])} shipping"
            if o["shipping"] is not None else "shipping not shown")
    tax = f"{show_money(o['tax'])} tax" if o["tax"] is not None else "plus tax"
    head = f"{o['store']}: {show_money(o['total'])} total ({show_money(o['price'])} + {ship}, {tax}), {o['condition']}"
    if o["coupon_off"]:
        head += f", after the store's {show_money(o['coupon_off'])} coupon"
    return head


def summary(r: dict) -> str:
    """What shop_compare hands back to the brain: short, so the spoken answer stays short."""
    best, cheaper = r["best"], r["cheaper"]
    if not r["checked"]:
        return "No offers were given. Search a few stores first, then call shop_compare with what the pages showed."
    if best is None:
        why = "; ".join(f"{o['store']} ({o['out']})" for o in r["left_out"][:6])
        return (f"None of the {r['checked']} offers fits: {why}. Tell the user, and offer to raise the budget, "
                "allow refurbished, or watch the price.")
    out = [f"BEST PICK: {_line(best)}. Why: {_why(best, r['offers'])}."]
    if best["flags"]:
        out.append(f"  Note: {', '.join(best['flags'])}.")
    if best["deal"]["says"]:
        out.append(f"  Deal check: {best['deal']['says']}")
    if best["url"]:
        out.append(f"  Link: {best['url']}")
    if cheaper:
        save = round(best["total"] - cheaper["total"], 2)
        catch = ", ".join(cheaper["flags"]) or "no catch found"
        out.append(f"CHEAPER: {_line(cheaper)}. Saves {show_money(save)}, but: {catch}.")
        if cheaper["deal"]["says"]:
            out.append(f"  Deal check: {cheaper['deal']['says']}")
        if cheaper["url"]:
            out.append(f"  Link: {cheaper['url']}")
    else:
        out.append("CHEAPER: none: the pick is already the lowest sensible price.")
    if r["runner_up"]:
        out.append(f"RUNNER-UP: {_line(r['runner_up'])}.")
    extras = []
    for o in r["offers"]:
        if o["coupon"] and not o["coupon_off"]:
            extras.append(f"{o['store']} code “{o['coupon']}” might work at checkout (not checked)")
        if o["price_match"]:
            extras.append(f"{o['store']}: {o['price_match']}")
    if extras:
        out.append("COUPONS / PRICE MATCH: " + "; ".join(extras[:4]) + ".")
    if r["left_out"]:
        out.append("LEFT OUT: " + "; ".join(f"{o['store']} ({o['out']})" for o in r["left_out"][:6]) + ".")
    out.append("Tell the user in 2-4 short sentences: the pick, the cheaper option and why. The links are on the "
               "Shopping page and in the chat; they open and buy it themselves. Never call a coupon a saving "
               "unless the store showed it applied.")
    return "\n".join(out)


# ---------------------------------------------------------------------------- reading a store page
_LD = re.compile(r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", re.I | re.S)
_META = re.compile(r"<meta\b[^>]*>", re.I)
_ATTR = re.compile(r"([a-zA-Z:_-]+)\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)")


def _types(d: dict) -> set[str]:
    t = d.get("@type")
    return {str(x).lower() for x in (t if isinstance(t, list) else [t]) if x}


def _walk(node):
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def _offer_price(offers) -> tuple[float | None, str, bool | None]:
    for o in offers if isinstance(offers, list) else [offers]:
        if not isinstance(o, dict):
            continue
        p = money(o.get("price"))
        if p is None:
            p = money(o.get("lowPrice"))
        spec = o.get("priceSpecification")
        if p is None and spec:
            for s in spec if isinstance(spec, list) else [spec]:
                if isinstance(s, dict) and money(s.get("price")) is not None:
                    p = money(s.get("price"))
                    break
        if p is not None and p > 0:
            avail = str(o.get("availability") or "").lower()
            stock = (False if re.search(r"outofstock|soldout|discontinued", avail)
                     else True if re.search(r"instock|limitedavailability|onlineonly|preorder", avail) else None)
            return p, str(o.get("priceCurrency") or "USD").upper()[:3], stock
    return None, "USD", None


def _store_data_price(html: str, url: str) -> dict | None:
    """Amazon publishes no schema.org price, but sends the item's price in its own page data (checked
    live 2026-12-13). Believed only when the buy box's price and that data agree, so a recommended item's
    or a crossed-out "List Price" isn't taken for it. (Walmart was checked too and left out: its pages carry
    several items' prices with nothing reliable to say which is the listing's.)"""
    host = host_of(url)
    if host == "amazon.com" or host.endswith(".amazon.com"):
        a = re.search(r'"priceAmount"\s*:\s*([\d.]+)', html)
        box = html.find('id="corePrice_feature_div"')
        b = re.search(r'class="a-offscreen">\s*\$([\d,]+\.\d{2})\s*<', html[box:box + 8000]) if box >= 0 else None
        if a and b and money(a.group(1)) is not None and money(a.group(1)) == money(b.group(1)):
            return {"price": money(a.group(1)), "currency": "USD", "in_stock": None, "title": ""}
    return None


def read_price(html: str, url: str = "") -> dict | None:
    """The price a product page publishes for machines: schema.org Product data first, then the
    product price meta tags, then (Amazon) the store's own page data. Never a guess from the
    page's text (that's where fake "was" prices live)."""
    html = str(html or "")[:MAX_PAGE_BYTES]
    title = ""
    for block in _LD.findall(html):
        text = block.strip().replace("<!--", "").replace("-->", "")
        text = re.sub(r"^\s*//<!\[CDATA\[|//\]\]>\s*$", "", text)
        try:
            data = json.loads(text)
        except ValueError:
            continue
        for d in _walk(data):
            if "product" in _types(d) or ("offers" in d and _types(d) & {"productgroup", "car", "book", "individualproduct"}):
                p, cur, stock = _offer_price(d.get("offers"))
                if p is not None:
                    return {"price": p, "currency": cur, "in_stock": stock, "title": _clean(unescape(str(d.get("name") or "")), 160)}
    metas = {}
    for tag in _META.findall(html):
        a = {k.lower(): unescape(v.strip("\"'")) for k, v in _ATTR.findall(tag)}
        key = (a.get("property") or a.get("name") or a.get("itemprop") or "").lower()
        if key and "content" in a:
            metas.setdefault(key, a["content"])
    title = _clean(metas.get("og:title"), 160)
    for key in ("product:price:amount", "og:price:amount", "price", "twitter:data1"):
        if key in metas:
            p = money(metas[key])
            if p is not None and p > 0 and (key != "twitter:data1" or "$" in metas[key]):
                cur = (metas.get("product:price:currency") or metas.get("og:price:currency")
                       or metas.get("pricecurrency") or "USD").upper()[:3]
                return {"price": p, "currency": cur, "in_stock": None, "title": title}
    m = re.search(r"<[^>]+itemprop=[\"']price[\"'][^>]*content=[\"']([^\"']+)[\"']", html, re.I) or \
        re.search(r"<[^>]+content=[\"']([^\"']+)[\"'][^>]*itemprop=[\"']price[\"']", html, re.I)
    if m and money(m.group(1)):
        return {"price": money(m.group(1)), "currency": "USD", "in_stock": None, "title": title}
    return _store_data_price(html, url) if url else None


def _resolves_public(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except OSError:
        return False
    return bool(infos) and all(ipaddress.ip_address(i[4][0].split("%")[0]).is_global for i in infos)


def _get(url: str) -> str:
    """One page, read by the laptop itself: GET only, a public web address only (never this laptop or the
    home network, also after a redirect), at most a few MB. No cookies, so nothing is signed in."""
    import requests
    host = urlsplit(url).hostname or ""
    if not _public_name(host) or not _resolves_public(host):
        raise ValueError("not a public web address")
    with requests.Session() as s:
        s.max_redirects = 5
        r = s.get(url, timeout=(6, 15), stream=True, allow_redirects=True, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) JARVIS-price-watch",
            "Accept": "text/html,application/xhtml+xml", "Accept-Language": "en-US,en;q=0.8"})
        for h in r.history + [r]:
            hh = urlsplit(h.url).hostname or ""
            if not _public_name(hh) or not _resolves_public(hh):
                raise ValueError("redirected off the public web")
        r.raise_for_status()
        out, size = [], 0
        for chunk in r.iter_content(65536, decode_unicode=False):
            out.append(chunk)
            size += len(chunk)
            if size >= MAX_PAGE_BYTES:
                break
        return b"".join(out).decode(r.encoding or "utf-8", errors="replace")


# ---------------------------------------------------------------------------- the saved part
class Shopping:
    """Price watches, the prices JARVIS has seen, and recent finds, in JARVIS's own database."""

    def __init__(self, store: Store):
        self.store = store
        with store._lock:
            store.db.executescript(SCHEMA)
            cols = {r[1] for r in store.db.execute("PRAGMA table_info(shop_watches)").fetchall()}
            if "pending" not in cols:                       # a watch table from before the double-check
                store.db.execute("ALTER TABLE shop_watches ADD COLUMN pending REAL")
            store.db.commit()

    # --- price history
    def record(self, product: str, offers: list[dict], source: str = "search", now: datetime | None = None) -> int:
        key = product_key(product)
        if not key:
            return 0
        when = iso(now or utcnow())
        n = 0
        with self.store._lock:
            for o in offers:
                if o.get("price") is None:
                    continue
                self.store.db.execute(
                    "INSERT INTO shop_prices(product, store, url, price, total, condition, source, seen) VALUES (?,?,?,?,?,?,?,?)",
                    (key, _clean(o.get("store"), 60), o.get("url") or "", o["price"], o.get("total"),
                     o.get("condition") or "new", source, when))
                n += 1
            # keep a year of history, at most 400 prices a product
            self.store.db.execute("DELETE FROM shop_prices WHERE seen < ?", (iso(utcnow() - timedelta(days=365)),))
            self.store.db.execute(
                "DELETE FROM shop_prices WHERE product=? AND id NOT IN (SELECT id FROM shop_prices WHERE product=? "
                "ORDER BY seen DESC, id DESC LIMIT 400)", (key, key))
            self.store.db.commit()
        return n

    def history(self, product: str, days: int = 90, condition_: str | None = "new") -> list[dict]:
        key = product_key(product)
        if not key:
            return []
        since = iso(utcnow() - timedelta(days=max(1, min(int(days or 90), 365))))
        sql = "SELECT store, url, price, total, condition, source, seen FROM shop_prices WHERE product=? AND seen>=?"
        args: list = [key, since]
        if condition_:
            sql += " AND condition=?"
            args.append(condition_)
        rows = self.store.db.execute(sql + " ORDER BY seen", args).fetchall()
        return [dict(r) for r in rows]

    def history_text(self, product: str, days: int = 90) -> str:
        rows = self.history(product, days)
        if not rows:
            return f"JARVIS hasn't seen a price for “{_clean(product, 80)}” in the last {days} days."
        low = min(rows, key=lambda r: r["price"])
        high = max(rows, key=lambda r: r["price"])
        last = rows[-1]
        def day(r):
            return (parse_iso(r["seen"]) or utcnow()).astimezone(self.store.tz).strftime("%b %d").replace(" 0", " ")
        return (f"{len(rows)} prices seen for “{_clean(product, 80)}” in {days} days: lowest {show_money(low['price'])} "
                f"at {low['store']} ({day(low)}), highest {show_money(high['price'])}, typical "
                f"{show_money(round(median(r['price'] for r in rows), 2))}, latest {show_money(last['price'])} at "
                f"{last['store']} ({day(last)}).")

    # --- recent finds (the Shopping page)
    def save_find(self, query: str, r: dict) -> int:
        keep = lambda o: o and {k: o.get(k) for k in ("store", "title", "url", "price", "shipping", "tax", "total",
                                                      "condition", "flags", "returns_days", "deal")}
        result = {"product": r["product"], "budget": r["budget"], "best": keep(r["best"]), "cheaper": keep(r["cheaper"]),
                  "checked": r["checked"], "left_out": [{"store": o["store"], "out": o["out"]} for o in r["left_out"][:8]]}
        with self.store._lock:
            cur = self.store.db.execute("INSERT INTO shop_finds(query, created, result) VALUES (?,?,?)",
                                        (_clean(query or r["product"], 200), iso(utcnow()), json.dumps(result)))
            self.store.db.execute("DELETE FROM shop_finds WHERE id NOT IN (SELECT id FROM shop_finds ORDER BY id DESC LIMIT ?)",
                                  (KEEP_FINDS,))
            self.store.db.commit()
        return cur.lastrowid

    def finds(self, limit: int = 10) -> list[dict]:
        rows = self.store.db.execute("SELECT * FROM shop_finds ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
        out = []
        for row in rows:
            try:
                res = json.loads(row["result"] or "{}")
            except ValueError:
                continue
            out.append({"id": row["id"], "query": row["query"], "created": row["created"], **res})
        return out

    def forget_find(self, fid) -> dict:
        with self.store._lock:
            n = self.store.db.execute("DELETE FROM shop_finds WHERE id=?", (_int(fid),)).rowcount
            self.store.db.commit()
        return {"ok": bool(n)} if n else {"ok": False, "error": "That find is already gone."}

    # --- price watches
    def _row(self, r) -> dict:
        d = dict(r)
        d["enabled"] = bool(d["enabled"])
        d["host"] = host_of(d["url"]) if d["url"] else ""
        return d

    def watches(self) -> list[dict]:
        return [self._row(r) for r in self.store.db.execute("SELECT * FROM shop_watches ORDER BY id").fetchall()]

    def get(self, wid) -> dict | None:
        r = self.store.db.execute("SELECT * FROM shop_watches WHERE id=?", (_int(wid),)).fetchone()
        return self._row(r) if r else None

    def add(self, name, target=None, url="", every_hours=6, price_now=None) -> dict:
        """A new watch (or a new target for the same product and page). The user's own words or click;
        never a password, code or account number (policy.py checks the brain's call for card numbers)."""
        name = _clean(name, 80)
        if len(name) < 2:
            return {"ok": False, "error": "Say what to watch, like “AirPods Pro 2”."}
        from .privacy import secret_values
        from .policy import luhn_card
        if luhn_card(name + " " + str(url or "")) or any(v and v in f"{name} {url}" for v in secret_values()):
            return {"ok": False, "error": "That looks like a card number or a private key; JARVIS never keeps those."}
        link = ""
        if _clean(url, 10):
            link = clean_link(url)
            if not link:
                return {"ok": False, "error": "That link isn't a normal public store page (https://…)."}
            from .policy import shop_action_url
            if shop_action_url(link):
                return {"ok": False, "error": "That's a cart or checkout link. Use the product's own page."}
        tgt = money(target) if target not in (None, "") else None
        if target not in (None, "") and (tgt is None or tgt <= 0):
            return {"ok": False, "error": "The target price should be a number, like 150."}
        hours = _int(every_hours) or 6
        hours = min(EVERY_HOURS, key=lambda h: abs(h - hours))
        now_p = money(price_now)
        same = self.store.db.execute("SELECT id FROM shop_watches WHERE lower(name)=lower(?) AND url=?", (name, link)).fetchone()
        with self.store._lock:
            if same:
                self.store.db.execute("UPDATE shop_watches SET target=?, every_hours=?, enabled=1, alerted_price=NULL, "
                                      "alerted_at='' WHERE id=?", (tgt, hours, same["id"]))
                self.store.db.commit()
                return {"ok": True, "already": True, "watch": self.get(same["id"]), "note": self._added_note(name, tgt, link, True)}
            if len(self.watches()) >= MAX_WATCHES:
                return {"ok": False, "error": f"That's {MAX_WATCHES} price watches already. Delete one first."}
            cur = self.store.db.execute(
                "INSERT INTO shop_watches(name, url, target, every_hours, created, start_price, last_price, low_price, "
                "low_seen, store) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (name, link, tgt, hours, iso(utcnow()), now_p, now_p, now_p, iso(utcnow()) if now_p else "",
                 host_of(link) if link else ""))
            self.store.db.commit()
        return {"ok": True, "watch": self.get(cur.lastrowid), "note": self._added_note(name, tgt, link, False)}

    @staticmethod
    def _added_note(name, tgt, link, again) -> str:
        what = f"below {show_money(tgt)}" if tgt else "if the price drops"
        where = f" on {host_of(link)}" if link else ""
        how = "" if link else " There's no store link, so JARVIS checks it when you ask (“check my price watches”)."
        return f"{'Updated' if again else 'Watching'} “{name}”{where}: you'll get a notification {what}.{how}"

    def set_enabled(self, wid, on) -> dict:
        w = self.get(wid)
        if not w:
            return {"ok": False, "error": "That price watch is gone."}
        with self.store._lock:
            self.store.db.execute("UPDATE shop_watches SET enabled=? WHERE id=?", (1 if on is True else 0, w["id"]))
            self.store.db.commit()
        return {"ok": True, "watch": self.get(w["id"])}

    def set_target(self, wid, target) -> dict:
        w = self.get(wid)
        if not w:
            return {"ok": False, "error": "That price watch is gone."}
        tgt = money(target) if target not in (None, "") else None
        if target not in (None, "") and not tgt:
            return {"ok": False, "error": "The target price should be a number, like 150."}
        with self.store._lock:
            self.store.db.execute("UPDATE shop_watches SET target=?, alerted_price=NULL, alerted_at='' WHERE id=?", (tgt, w["id"]))
            self.store.db.commit()
        return {"ok": True, "watch": self.get(w["id"])}

    def remove(self, wid, sure=False) -> dict:
        """Deleting asks first: the page (or the brain's yes) says so here."""
        if sure is not True:
            return {"ok": False, "error": "Deleting a price watch needs an “are you sure?” first."}
        w = self.get(wid)
        if not w:
            return {"ok": False, "error": "That price watch is already gone."}
        with self.store._lock:
            self.store.db.execute("DELETE FROM shop_watches WHERE id=?", (w["id"],))
            self.store.db.commit()
        return {"ok": True, "name": w["name"]}

    def find(self, words: str) -> dict | None:
        """A watch by its id or (part of) its name."""
        if str(words or "").strip().isdigit():
            return self.get(words)
        key = product_key(words)
        ws = self.watches()
        for w in ws:
            if w["name"].lower() == str(words or "").strip().lower():
                return w
        for w in ws:
            if key and set(key.split()) <= set(product_key(w["name"]).split()):
                return w
        return None

    def due(self, now: datetime | None = None) -> list[dict]:
        now = now or utcnow()
        out = []
        for w in self.watches():
            if not w["enabled"] or not w["url"]:
                continue
            last = parse_iso(w["last_checked"]) if w["last_checked"] else None
            if last is None or now - last >= timedelta(hours=w["every_hours"]):
                out.append(w)
        return out

    def check(self, wid, fetch: Callable[[str], str] | None = None, now: datetime | None = None) -> dict:
        """Reads the watch's store page once. Returns what changed, and an alert when it should notify:
        at or below the target (or, without one, 5% below the first price), once per drop."""
        w = self.get(wid)
        if not w:
            return {"ok": False, "error": "That price watch is gone."}
        if not w["url"]:
            return {"ok": True, "watch": w, "status": "no link",
                    "note": f"“{w['name']}” has no store link, so the laptop can't read it by itself."}
        now = now or utcnow()
        fetch = fetch or _get
        try:
            found = read_price(fetch(w["url"]), w["url"])
        except Exception as exc:
            log.info("price watch %s: %s", w["id"], type(exc).__name__)
            found, err = None, True
        else:
            err = False
        upd: dict = {"last_checked": iso(now)}
        alert = None
        if not found:
            misses = (w["misses"] or 0) + 1
            upd["misses"] = misses
            if misses >= UNREADABLE_AFTER:
                upd["status"] = "unreadable"
                upd["note"] = ("The store didn't let JARVIS read the page." if err else
                               "This store's page doesn't publish its price for JARVIS to read.") + \
                              " Ask JARVIS “check my price watches” and it'll look it up."
        elif (w["last_price"] and found["price"] < 0.4 * w["last_price"]
              and (w["pending"] is None or abs(w["pending"] - found["price"]) > 0.009)):
            # far below last time: maybe a misread (an accessory's price, a page change). Read it once more
            # before telling anyone; the same price twice is believed.
            upd.update(misses=0, status="ok", pending=found["price"],
                       note=f"Read {show_money(found['price'])}, far below last time's {show_money(w['last_price'])}; "
                            "checking again before telling you.")
        else:
            p = found["price"]
            upd.update(misses=0, status="ok", note="", last_price=p, currency=found["currency"], pending=None)
            if found.get("in_stock") is False:
                upd["note"] = "Out of stock right now."
            if w["start_price"] is None:
                upd["start_price"] = p
            if w["low_price"] is None or p < w["low_price"]:
                upd.update(low_price=p, low_seen=iso(now))
            goal = w["target"] if w["target"] else round((w["start_price"] or p) * 0.95, 2)
            hit = p <= goal and found.get("in_stock") is not False
            again = w["alerted_price"] is None or p < w["alerted_price"] - 0.009
            if hit and again:
                upd.update(alerted_price=p, alerted_at=iso(now))
                alert = {"name": w["name"], "price": p, "target": w["target"], "store": w["store"] or host_of(w["url"]),
                         "url": w["url"], "currency": found["currency"]}
            elif not hit and w["alerted_price"] is not None:
                upd.update(alerted_price=None)          # back above: the next drop notifies again
            self.record(w["name"], [{"store": w["store"] or host_of(w["url"]), "url": w["url"], "price": p, "total": None,
                                     "condition": "new"}], source="watch", now=now)
        cols = ", ".join(f"{k}=?" for k in upd)
        with self.store._lock:
            self.store.db.execute(f"UPDATE shop_watches SET {cols} WHERE id=?", (*upd.values(), w["id"]))
            self.store.db.commit()
        w2 = self.get(w["id"])
        return {"ok": True, "watch": w2, "status": w2["status"], "alert": alert, "note": watch_line(w2)}


def _int(v) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def watch_line(w: dict) -> str:
    cur = w.get("currency") or "USD"
    tgt = f"target {show_money(w['target'], cur)}" if w.get("target") else "any drop"
    now = f"now {show_money(w['last_price'], cur)}" if w.get("last_price") is not None else "no price yet"
    low = f", lowest {show_money(w['low_price'], cur)}" if w.get("low_price") is not None and w.get("low_price") != w.get("last_price") else ""
    where = f" at {w['host']}" if w.get("host") else ""
    off = "" if w.get("enabled", True) else " (paused)"
    note = f" {w['note']}" if w.get("note") else ""
    return f"{w['name']}{where}: {now}{low}, {tgt}{off}.{note}"


def alert_words(a: dict) -> tuple[str, str, str]:
    """(title, body, spoken) for a price drop."""
    cur = a.get("currency") or "USD"
    title = f"Price drop: {a['name']}"[:64]
    why = f" (your target was {show_money(a['target'], cur)})" if a.get("target") else ""
    body = (f"Now {show_money(a['price'], cur)} at {a['store']}{why}. The link is on the Shopping page; "
            "you buy it yourself.")
    spoken = f"Good news: the {a['name']} dropped to {say_money(a['price'])} at {a['store']}."
    return title, body, spoken


# ---------------------------------------------------------------------------- the schedule
class Watcher:
    """Checks due price watches on reminders.Daemon's tick, one at a time on a background thread, and
    notifies the laptop and the phone. The emergency stop ends a check run."""

    def __init__(self, store: Store, notifier=None, quiet: Callable[[], bool] | None = None,
                 fetch: Callable[[str], str] | None = None):
        self.store, self.notifier = store, notifier
        self.quiet = quiet or (lambda: False)
        self.fetch = fetch
        self.book = Shopping(store)
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def tick(self, now: datetime | None = None) -> bool:
        """Starts a check run if any watch is due and none is running. True if one started."""
        if self._thread is not None and self._thread.is_alive():
            return False
        due = self.book.due(now)
        if not due:
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self.run, args=([w["id"] for w in due],), daemon=True,
                                        name="jarvis-price-watch")
        self._thread.start()
        return True

    def run(self, ids: list[int]) -> list[dict]:
        out = []
        for wid in ids[:MAX_WATCHES]:
            if self._stop.is_set():
                break
            try:
                r = self.book.check(wid, self.fetch)
            except Exception:
                log.exception("price watch check failed")
                continue
            out.append(r)
            if r.get("alert"):
                self.notify(r["alert"])
        return out

    def check_now(self, wid=None) -> dict:
        """The Check now button, or the brain's price_watch_check: one watch, or every one with a link."""
        ids = [w["id"] for w in self.book.watches() if w["url"]] if wid in (None, "", 0) else [_int(wid)]
        rs = self.run(ids)
        return {"ok": True, "results": rs, "watches": self.book.watches()}

    def notify(self, alert: dict) -> None:
        title, body, spoken = alert_words(alert)
        if self.notifier is None:
            return
        try:
            self.notifier.send(title, body, spoken=spoken, speak=not self.quiet())
        except Exception:
            log.exception("price drop notification failed")

    def stop(self) -> bool:
        running = self._thread is not None and self._thread.is_alive()
        self._stop.set()
        return running


current: Watcher | None = None


def install(w: Watcher | None) -> None:
    global current
    current = w
    if w is not None:
        try:
            from .trust import on_stop_all
            on_stop_all("shopping", stop_all)
        except Exception:
            pass


def stop_all() -> bool:
    return current.stop() if current is not None else False


def book_for(store: Store | None) -> Shopping | None:
    if current is not None and (store is None or store is current.store):
        return current.book
    return Shopping(store) if store is not None else None


def _watcher_for(store: Store | None) -> Watcher | None:
    if current is not None and (store is None or store is current.store):
        return current
    return Watcher(store) if store is not None else None


# ---------------------------------------------------------------------------- the pages (user's own clicks)
def listing(store: Store | None) -> dict:
    book = book_for(store)
    if book is None:
        return {"ok": False, "error": "Shopping needs JARVIS's database on the laptop.", "watches": [], "finds": []}
    ws = book.watches()
    for w in ws:
        w["line"] = watch_line(w)
    return {"ok": True, "watches": ws, "finds": book.finds(), "every": list(EVERY_HOURS), "max": MAX_WATCHES}


def route(store: Store | None, action: str, req: dict, where: str = "laptop") -> dict:
    """The Shopping page on the laptop (Api) and the phone (signed route). Never a JARVIS tool."""
    book = book_for(store)
    if book is None:
        return {"ok": False, "error": "Shopping needs JARVIS's database on the laptop."}
    req = req if isinstance(req, dict) else {}
    if action == "list":
        return listing(store)
    if action == "add":
        return book.add(req.get("name"), req.get("target"), req.get("url") or "", req.get("every_hours") or 6)
    if action == "target":
        return book.set_target(req.get("id"), req.get("target"))
    if action == "enable":
        return book.set_enabled(req.get("id"), req.get("on"))
    if action == "delete":
        return book.remove(req.get("id"), req.get("sure"))
    if action == "forget_find":
        return book.forget_find(req.get("id"))
    if action == "check":
        w = _watcher_for(store)
        r = w.check_now(req.get("id"))
        res = r["results"]
        if req.get("id") and res:
            return {"ok": True, "note": res[0].get("note", ""), "alert": res[0].get("alert")}
        drops = [x["alert"]["name"] for x in res if x.get("alert")]
        return {"ok": True, "note": (f"Checked {len(res)} price watch{'es' if len(res) != 1 else ''}."
                                     + (f" Dropped: {', '.join(drops)}." if drops else " No drops."))}
    return {"ok": False, "error": "Unknown request."}


# ---------------------------------------------------------------------------- the brain's tools
OFFER_SCHEMA = {
    "type": "object",
    "properties": {
        "store": {"type": "string"}, "title": {"type": "string", "description": "the listing's title"},
        "url": {"type": "string", "description": "the product page you read"},
        "price": {"type": "string", "description": "item price as shown, e.g. '$189.99'"},
        "shipping": {"type": "string", "description": "'Free', '$5.99', or empty if the page didn't say"},
        "tax": {"type": "string", "description": "only if the page showed it; else empty"},
        "condition": {"type": "string", "description": "new | open box | refurbished | used"},
        "seller": {"type": "string"}, "seller_rating": {"type": "string", "description": "'4.8' (of 5) or '97%'"},
        "seller_reviews": {"type": "string"}, "marketplace": {"type": "boolean", "description": "a third-party seller on a marketplace"},
        "returns_days": {"type": "string", "description": "'30', 'no returns', or empty if not shown"},
        "was_price": {"type": "string", "description": "the 'was' / 'list' / crossed-out price, if shown"},
        "coupon": {"type": "string", "description": "a code or coupon you saw"},
        "coupon_off": {"type": "string", "description": "its value in dollars"},
        "coupon_verified": {"type": "boolean", "description": "true only if the store's own page shows it applied (a clip coupon)"},
        "price_match": {"type": "string", "description": "the store's price-match note, if any"},
        "in_stock": {"type": "boolean"}, "delivery": {"type": "string"},
        "features": {"type": "string", "description": "key specs from the listing (to check must-haves)"},
    },
    "required": ["store", "price"],
}


def build_tools(store: Store) -> list:
    from typing import Annotated
    from claude_agent_sdk import tool

    def _text(s: str) -> dict:
        return {"content": [{"type": "text", "text": s}]}

    @tool("shop_compare", "Compare offers you found for one product (search several stores first and read their "
          "product pages). Adds shipping and tax where shown, flags risky sellers, short returns and too-good-to-be-"
          "true prices, checks 'was' prices against price history, and picks the best and a cheaper option. Only "
          "prices a page actually showed; never invent one.", {
              "type": "object",
              "properties": {
                  "product": {"type": "string", "description": "the exact product, e.g. 'AirPods Pro 2 (USB-C)'"},
                  "budget": {"type": "string", "description": "the most the user wants to pay, or empty"},
                  "condition": {"type": "string", "description": "new (default) | refurbished ok | used ok"},
                  "must_haves": {"type": "array", "items": {"type": "string"}, "maxItems": 8},
                  "offers": {"type": "array", "items": OFFER_SCHEMA, "maxItems": MAX_OFFERS},
                  "price_history": {"type": "object", "description": "from a price-history page, if you found one",
                                    "properties": {"low": {"type": "string"}, "typical": {"type": "string"},
                                                   "high": {"type": "string"}, "source": {"type": "string"}}},
                  "request": {"type": "string", "description": "the user's request in their words"},
              },
              "required": ["product", "offers"]})
    async def shop_compare(args):
        book = book_for(store)
        product = args.get("product") or ""
        seen = book.history(product, 90)
        r = compare(product, args.get("offers") or [], args.get("budget"), args.get("condition") or "new",
                    args.get("must_haves"), seen, args.get("price_history"))
        book.record(product, [o for o in r["offers"] if o["in_stock"]], "search")
        if r["checked"]:
            book.save_find(args.get("request") or product, r)
        return _text(summary(r))

    @tool("shop_history", "Prices JARVIS has seen for a product (its own price history from searches and price "
          "watches): lowest, highest, typical, latest.", {
              "product": str, "days": Annotated[int, "how far back, 1-365 (default 90)"]})
    async def shop_history(args):
        return _text(book_for(store).history_text(args.get("product") or "", int(args.get("days") or 90)))

    @tool("price_watch_add", "Watch a product's price and notify the user (laptop and phone) when it drops: below "
          "their target, or any drop if they gave none. Give the product page's link so the laptop can check it "
          "every few hours by itself. Only when the user asked.", {
              "name": Annotated[str, "the product, e.g. 'AirPods Pro 2'"],
              "target": Annotated[str, "the price to notify at or below, e.g. '150'; empty = any drop"],
              "url": Annotated[str, "the product page (not a cart or checkout link); empty if none"],
              "price_now": Annotated[str, "the price you just saw, if any"],
          })
    async def price_watch_add(args):
        r = book_for(store).add(args.get("name"), args.get("target"), args.get("url") or "", 6, args.get("price_now"))
        return _text(r["note"] if r.get("ok") else r["error"])

    @tool("price_watch_list", "The user's price watches: each one's latest price, lowest seen and target.", {})
    async def price_watch_list(args):
        ws = book_for(store).watches()
        if not ws:
            return _text("No price watches yet.")
        return _text("\n".join("- " + watch_line(w) for w in ws))

    @tool("price_watch_check", "Check price watches now (the laptop reads each store page itself). Empty = all.", {
        "watch": Annotated[str, "a watch's name, or empty for all"]})
    async def price_watch_check(args):
        import asyncio
        book = book_for(store)
        words = args.get("watch") or ""
        w = book.find(words) if words else None
        if words and w is None:
            return _text("There's no price watch by that name. price_watch_list shows them.")
        watcher = _watcher_for(store)
        r = await asyncio.to_thread(watcher.check_now, w["id"] if w else None)
        if not r["results"]:
            return _text("No price watches with a store link to check.")
        told = "the user was notified" if watcher.notifier is not None else "tell the user"
        lines = []
        for x in r["results"]:
            lines.append("- " + x.get("note", ""))
            if x.get("alert"):
                lines.append(f"  DROPPED to {show_money(x['alert']['price'])}: {told}.")
        return _text("\n".join(lines))

    @tool("price_watch_remove", "Stop watching a product's price (deletes the watch). The system asks the user first.",
          {"watch": Annotated[str, "the watch's name"]})
    async def price_watch_remove(args):
        book = book_for(store)
        w = book.find(args.get("watch") or "")
        if w is None:
            return _text("There's no price watch by that name.")
        r = book.remove(w["id"], sure=True)          # the permission handler already asked the user
        return _text(f"Stopped watching “{r['name']}”." if r.get("ok") else r["error"])

    return [shop_compare, shop_history, price_watch_add, price_watch_list, price_watch_check, price_watch_remove]
