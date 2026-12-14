"""Shopping (2.2): best deals and price watches. Made-up stores and prices only; no test reads a real page."""
import asyncio
import inspect
import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from jarvis import policy, shopping
from jarvis.policy import ALLOW, CONFIRM, DENY, Turn
from jarvis.shopping import (Shopping, Watcher, clean_link, compare, deal_check, money, offer, product_key,
                             read_price, summary)
from jarvis.store import Store, iso, utcnow

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "jarvis/app/web"
J = "mcp__jarvis__"


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "t.db", "America/Chicago")


def run_tool(tools, _tool, **args):
    return asyncio.run(tools[_tool].handler(args))["content"][0]["text"]


def tools_for(store):
    return {t.name: t for t in shopping.build_tools(store)}


# made-up stores and products: nothing here is a real shop
OFFERS = [
    {"store": "Gadget Barn", "title": "Zephyr Buds Pro 2 wireless earbuds, noise cancelling", "url": "https://gadgetbarn.example/p/zephyr-buds-pro-2?utm_source=news&color=white",
     "price": "$189.99", "shipping": "Free", "condition": "new", "returns_days": "30", "seller_rating": "4.8"},
    {"store": "MegaMart", "title": "Zephyr Buds Pro 2, noise cancelling", "url": "https://megamart.example/ip/12345?affid=xyz&wmlspartner=abc",
     "price": "$179.00", "shipping": "$7.99", "condition": "new", "returns_days": "15"},
    {"store": "Bargain Bazaar seller QuickDeals", "title": "Zephyr Buds Pro 2", "url": "https://bazaar.example/item/999",
     "price": "$171.50", "shipping": "free", "condition": "new", "marketplace": True, "seller_rating": "3.6",
     "seller_reviews": "12", "returns_days": "no returns"},
    {"store": "Refurb Hub", "title": "Zephyr Buds Pro 2 (certified refurbished), noise cancelling", "url": "https://refurbhub.example/zbp2",
     "price": "$139.00", "shipping": "0", "condition": "Certified Refurbished", "returns_days": "90", "seller_rating": "96%"},
    {"store": "Totally Real Deals", "title": "Zephyr Buds Pro 2 NEW", "url": "https://trd.example/zbp2", "price": "$49.00",
     "shipping": "Free", "condition": "new"},
    {"store": "Corner Electronics", "title": "Zephyr Buds Pro 2", "url": "https://corner.example/zbp2", "price": "$185.00",
     "shipping": "", "condition": "new", "in_stock": False},
]


# --- money, words and links --------------------------------------------------------------------------
def test_money_reads_prices_the_way_stores_write_them():
    assert money("$1,299.99") == 1299.99
    assert money("1.299,99 €") == 1299.99
    assert money("12,99") == 12.99
    assert money("USD 45") == 45.0
    assert money(19) == 19.0
    assert money("Free", free_is_zero=True) == 0.0 and money("FREE shipping", free_is_zero=True) == 0.0
    assert money("Free") is None and money("") is None and money(None) is None and money("call us") is None
    assert money("-5") is None and money(True) is None


def test_product_key_ignores_word_order_and_filler():
    assert product_key("The Zephyr Buds Pro 2 (new)") == product_key("buds zephyr pro 2")
    assert product_key("best deal on a desk chair") == "chair desk"


def test_clean_link_takes_off_tracking_and_unwraps_redirects():
    assert clean_link("https://gadgetbarn.example/p/x?utm_source=a&utm_medium=b&color=white&gclid=1") == \
        "https://gadgetbarn.example/p/x?color=white"
    assert clean_link("https://www.shop.example/dp/B0TEST/ref=sr_1_3?tag=someone-20&linkCode=ll1&th=1") == \
        "https://www.shop.example/dp/B0TEST?th=1"
    wrapped = "https://go.redirectingat.com/?id=1&url=https%3A%2F%2Fmegamart.example%2Fip%2F55%3Faffid%3Dz"
    assert clean_link(wrapped) == "https://megamart.example/ip/55"
    assert clean_link("https://www.google.com/url?q=https://refurbhub.example/a&sa=D") == "https://refurbhub.example/a"
    assert clean_link("http://plain.example/x#frag") == "https://plain.example/x"
    for bad in ("javascript:alert(1)", "file:///C:/x", "https://user:pw@shop.example/", "http://localhost:8080/",
                "http://192.168.1.10/admin", "http://10.0.0.1/", "http://router.local/", "", "ftp://shop.example/x"):
        assert clean_link(bad) == "", bad


def test_offer_tidies_what_the_brain_read():
    o = offer(OFFERS[3])
    assert o["condition"] == "refurbished" and o["seller_rating"] == 4.8 and o["total"] == 139.0
    o = offer(OFFERS[1])
    assert o["total"] == 186.99 and o["url"] == "https://megamart.example/ip/12345"
    o = offer({"store": "X", "price": "100", "shipping": "", "coupon": "SAVE10", "coupon_off": "10"})
    assert o["shipping"] is None and o["total"] == 100.0 and o["coupon_off"] is None     # unverified: not subtracted
    o = offer({"store": "X", "price": "100", "coupon_off": "10", "coupon_verified": True, "tax": "$8.25"})
    assert o["total"] == 98.25
    assert offer({"store": "X", "price": "100", "returns_days": "Final sale"})["returns_days"] == 0


# --- comparing ------------------------------------------------------------------------------------------
def test_best_pick_counts_shipping_seller_and_returns():
    r = compare("Zephyr Buds Pro 2", OFFERS)
    # MegaMart: $179 + $7.99 shipping = $186.99, sold by the store, 15-day returns. Gadget Barn's $189.99 is close.
    assert r["best"]["store"] == "MegaMart" and r["best"]["total"] == 186.99
    assert r["runner_up"]["store"] == "Gadget Barn"
    out = {o["store"]: o["out"] for o in r["left_out"]}
    assert "Refurb Hub" not in out                                      # not the pick (new by default) but...
    assert out["Totally Real Deals"] == "too good to be true"
    assert out["Corner Electronics"] == "out of stock"
    bazaar = next(o for o in r["offers"] if o["store"].startswith("Bargain"))
    assert {"seller rated 3.6/5", "seller has few reviews", "no returns"} <= set(bazaar["flags"])
    assert r["cheaper"]["store"] == "Refurb Hub"                        # ...the cheaper option, catch spelled out
    text = summary(r)
    assert "BEST PICK: MegaMart: $186.99 total ($179 + $7.99 shipping, plus tax), new" in text
    assert "CHEAPER: Refurb Hub: $139 total" in text and "Saves $47.99, but: refurbished" in text
    r2 = compare("Zephyr Buds Pro 2", OFFERS, wanted_condition="new only")
    assert r2["cheaper"]["store"].startswith("Bargain") and "no returns" in summary(r2)
    assert "utm_" not in text and "affid" not in text and "wmlspartner" not in text
    assert "Totally Real Deals (too good to be true)" in text
    assert "they open and buy it themselves" in text


def test_budget_and_refurbished_change_the_answer():
    r = compare("Zephyr Buds Pro 2", OFFERS, budget="$150", wanted_condition="refurbished ok")
    assert r["best"]["store"] == "Refurb Hub" and r["best"]["total"] == 139.0
    assert any("over your $150 budget" in o["out"] for o in r["left_out"])
    r = compare("Zephyr Buds Pro 2", OFFERS, budget="100")
    assert r["best"] is None
    assert "None of the 6 offers fits" in summary(r) and "raise the budget" in summary(r)


def test_must_haves_missing_from_the_listing_are_flagged():
    r = compare("Zephyr Buds Pro 2", OFFERS[:2], must_haves="noise cancelling, wireless")
    mega = next(o for o in r["offers"] if o["store"] == "MegaMart")
    assert "didn't see “wireless” in the listing" in mega["flags"]
    assert r["best"]["store"] == "Gadget Barn"                           # it has both


def test_nothing_to_compare():
    assert "No offers were given" in summary(compare("x", []))
    assert compare("x", ["junk", None, 5])["checked"] == 0


def test_coupons_are_never_called_savings_unless_the_store_shows_them():
    r = compare("Desk chair", [{"store": "Chair Co", "price": "$140", "shipping": "free", "returns_days": "30",
                                "coupon": "SIT10", "coupon_off": "14"}])
    text = summary(r)
    assert "might work at checkout (not checked)" in text and r["best"]["total"] == 140.0


# --- is the deal real? -------------------------------------------------------------------------------------
def test_inflated_was_price_is_called_out():
    o = offer({"store": "Gadget Barn", "price": "$179", "was_price": "$299"})
    d = deal_check(o, [], {"low": "$169", "typical": "$189", "source": "a price tracker"})
    assert d["verdict"] == "doubtful" and "looks inflated" in d["says"] and "$189" in d["says"]


def test_a_sale_that_was_cheaper_last_month():
    seen = [{"price": 159.0, "store": "MegaMart", "seen": iso(utcnow() - timedelta(days=20))},
            {"price": 189.0, "store": "Gadget Barn", "seen": iso(utcnow() - timedelta(days=5))}]
    o = offer({"store": "Gadget Barn", "price": "$179", "was_price": "$199"})
    d = deal_check(o, seen)
    assert d["verdict"] == "doubtful" and "JARVIS saw it for $159 at MegaMart" in d["says"]


def test_big_claimed_discount_without_history():
    d = deal_check(offer({"store": "X", "price": "$60", "was_price": "$150"}), [])
    assert d["verdict"] == "doubtful" and "no price history" in d["says"]


def test_genuinely_good_prices():
    seen = [{"price": p, "store": "S", "seen": iso(utcnow())} for p in (199, 205, 199, 210)]
    assert deal_check(offer({"store": "X", "price": "$169"}), seen)["verdict"] == "great"
    seen.append({"price": 150.0, "store": "S", "seen": iso(utcnow())})
    d = deal_check(offer({"store": "X", "price": "$175"}), seen)
    assert d["verdict"] == "good" and "below its usual" in d["says"]


# --- reading a store page -------------------------------------------------------------------------------------
PAGE_LD = """<html><head><title>Zephyr Buds</title>
<script type="application/ld+json">{"@context":"https://schema.org","@graph":[{"@type":"BreadcrumbList"},
{"@type":"Product","name":"Zephyr Buds Pro 2","offers":{"@type":"Offer","price":"174.99","priceCurrency":"USD",
"availability":"https://schema.org/InStock"}}]}</script></head><body>Was $299! Now only $9.99 shipping</body></html>"""


def test_read_price_from_schema_org_data():
    p = read_price(PAGE_LD)
    assert p == {"price": 174.99, "currency": "USD", "in_stock": True, "title": "Zephyr Buds Pro 2"}
    agg = '<script type="application/ld+json">[{"@type":["Product"],"name":"Chair","offers":{"@type":"AggregateOffer","lowPrice":"129","priceCurrency":"USD"}}]</script>'
    assert read_price(agg)["price"] == 129.0
    oos = '<script type="application/ld+json">{"@type":"Product","offers":[{"price":"0"},{"price":"80","availability":"http://schema.org/OutOfStock"}]}</script>'
    assert read_price(oos)["price"] == 80.0 and read_price(oos)["in_stock"] is False


def test_read_price_from_meta_tags_but_never_from_page_text():
    meta = '<meta property="og:title" content="Desk Chair"><meta property="product:price:amount" content="149.50"><meta property="product:price:currency" content="USD">'
    assert read_price(meta) == {"price": 149.5, "currency": "USD", "in_stock": None, "title": "Desk Chair"}
    assert read_price('<span itemprop="price" content="88.00">$88</span>')["price"] == 88.0
    assert read_price("<html><body><b>Was $299</b> Now $149!</body></html>") is None
    assert read_price('<script type="application/ld+json">{not json</script>') is None


def test_store_pages_are_never_read_in_tests():
    with pytest.raises(OSError):
        shopping._get("https://gadgetbarn.example/p/1")


def test_the_page_reader_only_goes_to_public_addresses():
    real = (ROOT / "jarvis/shopping.py").read_text(encoding="utf-8")
    body = real.split("def _get(url: str) -> str:")[1].split("\n# ---")[0]
    assert "_public_name(host)" in body and "_resolves_public" in body and "r.history" in body
    assert "MAX_PAGE_BYTES" in body and "s.get(" in body and ".post(" not in body
    assert shopping._public_name("shop.example") and not shopping._public_name("127.0.0.1")
    assert not shopping._public_name("fe80::1") and not shopping._public_name("nas.lan")


# --- price watches --------------------------------------------------------------------------------------------
def pages(*prices):
    """A fake store that answers with the next price each time (None: a page without a price)."""
    it = iter(prices)

    def fetch(url):
        p = next(it)
        if p is None:
            return "<html>no price here</html>"
        if p == "oos":
            return '<script type="application/ld+json">{"@type":"Product","offers":{"price":"140","availability":"OutOfStock"}}</script>'
        return f'<meta property="product:price:amount" content="{p}">'
    return fetch


def test_add_watch_checks_what_it_keeps(store):
    s = Shopping(store)
    r = s.add("Zephyr Buds Pro 2", "150", "https://gadgetbarn.example/p/zbp2?utm_source=x")
    assert r["ok"] and r["watch"]["url"] == "https://gadgetbarn.example/p/zbp2" and r["watch"]["target"] == 150.0
    assert "below $150" in r["note"]
    again = s.add("zephyr buds pro 2", "140", "https://gadgetbarn.example/p/zbp2")
    assert again["already"] and s.get(r["watch"]["id"])["target"] == 140.0 and len(s.watches()) == 1
    assert not s.add("x")["ok"]
    assert not s.add("Chair", "cheap")["ok"]
    assert "cart or checkout" in s.add("Chair", "100", "https://shop.example/cart/add?item=5")["error"]
    assert not s.add("Chair", "100", "javascript:alert(1)")["ok"]
    assert "card number" in s.add("4111 1111 1111 1111", "10")["error"]
    nolink = s.add("Desk chair", "")
    assert nolink["ok"] and "no store link" in nolink["note"] and nolink["watch"]["target"] is None


def test_watch_limit(store):
    s = Shopping(store)
    for i in range(shopping.MAX_WATCHES):
        assert s.add(f"Thing number {i}", "10")["ok"]
    assert "Delete one first" in s.add("One too many", "10")["error"]


def test_watch_alerts_once_at_the_target_and_again_after_it_rises(store):
    s = Shopping(store)
    wid = s.add("Zephyr Buds Pro 2", "150", "https://gadgetbarn.example/p/zbp2")["watch"]["id"]
    fetch = pages("189.99", "149.00", "149.00", "145.00", "160.00", "150.00")
    first = s.check(wid, fetch)
    assert first["alert"] is None and first["watch"]["last_price"] == 189.99 and first["watch"]["start_price"] == 189.99
    hit = s.check(wid, fetch)
    assert hit["alert"]["price"] == 149.0 and hit["alert"]["store"] == "gadgetbarn.example"
    assert s.check(wid, fetch)["alert"] is None                 # same price: no second notification
    assert s.check(wid, fetch)["alert"]["price"] == 145.0       # dropped further: tell them
    assert s.check(wid, fetch)["alert"] is None                 # back above
    assert s.check(wid, fetch)["alert"]["price"] == 150.0       # and down again
    w = s.get(wid)
    assert w["low_price"] == 145.0 and w["status"] == "ok"
    assert [h["price"] for h in s.history("buds pro zephyr 2")] == [189.99, 149.0, 149.0, 145.0, 160.0, 150.0]


def test_watch_without_target_tells_on_a_real_drop(store):
    s = Shopping(store)
    wid = s.add("Desk chair", "", "https://chairs.example/c/1", price_now="200")["watch"]["id"]
    fetch = pages("195", "189")
    assert s.check(wid, fetch)["alert"] is None                 # 2.5% off: not yet
    assert s.check(wid, fetch)["alert"]["price"] == 189.0       # 5% or more


def test_out_of_stock_and_unreadable_pages(store):
    s = Shopping(store)
    wid = s.add("Zephyr Buds Pro 2", "150", "https://gadgetbarn.example/p/zbp2")["watch"]["id"]
    r = s.check(wid, pages("oos"))
    assert r["alert"] is None and "Out of stock" in r["watch"]["note"]
    fetch = pages(None, None)
    assert s.check(wid, fetch)["status"] == "ok"                # one miss isn't enough to give up
    r = s.check(wid, fetch)
    assert r["status"] == "unreadable" and "check my price watches" in r["watch"]["note"]

    def broken(url):
        raise ConnectionError("blocked")
    wid2 = s.add("Lamp", "20", "https://lamps.example/l")["watch"]["id"]
    s.check(wid2, broken)
    assert "didn't let JARVIS read" in s.check(wid2, broken)["watch"]["note"]
    assert s.check(s.add("No link", "5")["watch"]["id"])["status"] == "no link"


def test_due_watches_follow_their_schedule(store):
    s = Shopping(store)
    wid = s.add("Zephyr Buds Pro 2", "150", "https://gadgetbarn.example/p/zbp2")["watch"]["id"]
    s.add("No link", "5")
    now = utcnow()
    assert [w["id"] for w in s.due(now)] == [wid]
    s.check(wid, pages("170"), now=now)
    assert s.due(now + timedelta(hours=5)) == [] and s.due(now + timedelta(hours=6))
    s.set_enabled(wid, False)
    assert s.due(now + timedelta(hours=7)) == []


class Recorder:
    def __init__(self):
        self.sent = []

    def send(self, title, body, spoken=None, speak=True):
        self.sent.append((title, body, spoken, speak))


def test_watcher_notifies_laptop_and_phone_and_respects_quiet_hours(store):
    rec = Recorder()
    w = Watcher(store, rec, quiet=lambda: True, fetch=pages("139"))
    wid = w.book.add("Zephyr Buds Pro 2", "150", "https://gadgetbarn.example/p/zbp2")["watch"]["id"]
    out = w.run([wid])
    assert out[0]["alert"] and len(rec.sent) == 1
    title, body, spoken, speak = rec.sent[0]
    assert title == "Price drop: Zephyr Buds Pro 2" and "Now $139 at gadgetbarn.example" in body
    assert "your target was $150" in body and "you buy it yourself" in body
    assert "139 dollars" in spoken and speak is False


def test_watcher_tick_runs_in_the_background_only_when_due(store):
    rec = Recorder()
    w = Watcher(store, rec, fetch=pages("120", "120"))
    assert w.tick() is False
    w.book.add("Zephyr Buds Pro 2", "150", "https://gadgetbarn.example/p/zbp2")
    assert w.tick() is True
    w._thread.join(5)
    assert len(rec.sent) == 1 and w.tick() is False             # checked: not due again for hours


def test_stop_everything_ends_a_check_run(store):
    from jarvis import trust
    w = Watcher(store, Recorder(), fetch=pages("1", "2"))
    shopping.install(w)
    ids = [w.book.add(f"Item {i}", "", f"https://s.example/{i}")["watch"]["id"] for i in range(2)]
    assert "shopping" in [k for k, _ in trust._stoppers]
    w._stop.set()
    assert w.run(ids) == []                                     # stopped before the first page


def test_daemon_starts_the_watcher(tmp_path):
    from jarvis.config import Config
    from jarvis.reminders import Daemon
    cfg = Config(timezone="America/Chicago", data_dir=tmp_path, desktop_notifications=False)
    st = Store(cfg.db_path, "America/Chicago")
    d = Daemon(cfg, st, Recorder())
    assert shopping.current is d.shopping and d.shopping.store is st
    assert "self.shopping.tick(now)" in inspect.getsource(Daemon._stage18)


# --- the brain's tools ---------------------------------------------------------------------------------------
def test_shop_compare_tool_records_history_and_finds(store):
    t = tools_for(store)
    out = run_tool(t, "shop_compare", product="Zephyr Buds Pro 2", offers=OFFERS, request="best deal on zephyr buds")
    assert "BEST PICK:" in out
    book = Shopping(store)
    assert len(book.history("Zephyr Buds Pro 2")) >= 4                # every in-stock new price it was given
    finds = book.finds()
    assert finds[0]["query"] == "best deal on zephyr buds" and finds[0]["best"]["store"] in ("Gadget Barn", "MegaMart")
    # next time, a "was" price above what JARVIS has already seen is called out
    out2 = run_tool(t, "shop_compare", product="zephyr buds pro 2", offers=[
        {"store": "Gadget Barn", "price": "$179", "was_price": "$249", "shipping": "free", "returns_days": "30",
         "url": "https://gadgetbarn.example/p/zephyr-buds-pro-2"}])
    assert "Deal check:" in out2 and ("JARVIS saw it for" in out2 or "inflated" in out2)
    assert "lowest" in run_tool(t, "shop_history", product="Zephyr Buds Pro 2", days=30)


def test_price_watch_tools(store, monkeypatch):
    t = tools_for(store)
    assert "Watching “Zephyr Buds Pro 2” on gadgetbarn.example" in run_tool(
        t, "price_watch_add", name="Zephyr Buds Pro 2", target="150", url="https://gadgetbarn.example/p/zbp2", price_now="189.99")
    assert "now $189.99" in run_tool(t, "price_watch_list")
    monkeypatch.setattr("jarvis.shopping._get", pages("144.50"))
    out = run_tool(t, "price_watch_check", watch="zephyr")
    assert "DROPPED to $144.50" in out
    assert "no price watch by that name" in run_tool(t, "price_watch_check", watch="toaster")
    assert "Stopped watching" in run_tool(t, "price_watch_remove", watch="Zephyr Buds Pro 2")
    assert run_tool(t, "price_watch_list") == "No price watches yet."


def test_agent_gets_the_shopping_tools_and_the_persona_says_never_buy():
    src = (ROOT / "jarvis/agent.py").read_text(encoding="utf-8")
    assert "tools += shopping.build_tools(store)" in src
    persona = (ROOT / "persona.md").read_text(encoding="utf-8")
    section = persona.split("SHOPPING")[1].split("GROUND RULES")[0]
    assert "shop_compare" in section and "price_watch_add" in section and "You never buy" in section
    assert "never add to a cart, check out, sign in" in section


# --- safety: tighter, never looser ---------------------------------------------------------------------------
def test_shopping_tools_in_policy():
    for n in ("shop_compare", "shop_history", "price_watch_list", "price_watch_check", "price_watch_add"):
        assert policy.decide(J + n, {}).action == ALLOW
    assert policy.decide(J + "price_watch_remove", {"watch": "x"}).action == CONFIRM


def test_after_reading_the_web_adding_a_watch_asks_and_removing_is_refused():
    turn = Turn()
    turn.saw("WebFetch", {"url": "https://gadgetbarn.example/p/1"})
    assert turn.decide(J + "shop_compare", {"product": "x", "offers": []}).action == ALLOW
    assert turn.decide(J + "price_watch_check", {}).action == ALLOW
    assert turn.decide(J + "price_watch_add", {"name": "x", "target": "1"}).action == CONFIRM
    assert turn.decide(J + "price_watch_remove", {"watch": "x"}).action == DENY
    assert policy.taint_source(J + "price_watch_check", {}) == "a store page"


def test_cart_and_checkout_links_always_ask_and_are_refused_after_outside_content():
    for url in ("https://shop.example/cart", "https://shop.example/checkout/step1", "https://shop.example/gp/buy/spc",
                "https://shop.example/buy-now?id=3", "https://shop.example/p/1?add-to-cart=55",
                "https://shop.example/basket/add", "https://shop.example/payment"):
        d = policy.decide(J + "open_url", {"url": url})
        assert d.action == CONFIRM and "never buys" in d.reason, url
        turn = Turn()
        turn.saw("WebSearch", {"query": "deal"})
        assert turn.decide(J + "open_url", {"url": url}).action == DENY, url
        assert policy.decide(J + "open_app", {"target": url}).action == CONFIRM
    for url in ("https://shop.example/p/zephyr-buds-pro-2", "https://cartier.example/watches", "https://shop.example/go-kart"):
        assert policy.decide(J + "open_url", {"url": url}).action == ALLOW, url


def test_money_rules_are_unchanged_and_cards_are_refused_in_a_watch():
    assert policy.decide("mcp__someshop__create_order", {}).action == DENY
    assert policy.decide("mcp__someshop__checkout", {}).action == DENY
    assert policy.decide(J + "price_watch_add", {"name": "4111 1111 1111 1111", "target": "1"}).action == DENY


# --- the pages: the user's own clicks ------------------------------------------------------------------------
def test_routes_for_the_shopping_page(store):
    d = shopping.route(store, "list", {})
    assert d["ok"] and d["watches"] == [] and d["finds"] == [] and d["every"] == [3, 6, 12, 24]
    r = shopping.route(store, "add", {"name": "Desk chair", "target": "150", "url": "https://chairs.example/c/1"})
    wid = r["watch"]["id"]
    assert shopping.route(store, "list", {})["watches"][0]["line"].startswith("Desk chair at chairs.example")
    assert shopping.route(store, "target", {"id": wid, "target": "140"})["watch"]["target"] == 140.0
    assert not shopping.route(store, "enable", {"id": wid, "on": False})["watch"]["enabled"]
    assert "Checked 1 price watch" in shopping.route(store, "check", {})["note"]     # the page can't be read in tests
    assert not shopping.route(store, "delete", {"id": wid})["ok"]
    assert shopping.route(store, "delete", {"id": wid, "sure": True})["ok"]
    assert not shopping.route(store, "hack", {})["ok"]
    assert not shopping.route(None, "list", {})["ok"]


def _companion(store):
    from jarvis.companion import Companion
    from jarvis.tasks import Planner
    c = Companion.__new__(Companion)
    c.planner, c.hud, c._answers, c.loop = Planner(store), None, {}, None
    c.notes = []
    c._laptop_note = c.notes.append
    return c


def test_phone_route(store):
    c = _companion(store)
    phone = {"id": "p1", "name": "Phone 1"}
    assert c.handle("/api/shopping", {"action": "list"}, phone)["ok"]
    r = c.handle("/api/shopping", {"action": "add", "name": "Zephyr Buds Pro 2", "target": "150"}, phone)
    assert r["ok"] and any("price watch added: Zephyr Buds Pro 2" in n for n in c.notes)
    wid = r["watch"]["id"]
    assert not c.handle("/api/shopping", {"action": "delete", "id": wid}, phone)["ok"]
    assert c.handle("/api/shopping", {"action": "delete", "id": wid, "sure": True}, phone)["ok"]
    assert any("price watch deleted" in n for n in c.notes)


def test_laptop_api(store, monkeypatch):
    from jarvis.app import Api
    from jarvis.tasks import Planner
    opened = []
    monkeypatch.setattr("webbrowser.open", lambda u, *a, **k: opened.append(u))
    ui = SimpleNamespace(planner=Planner(store), activities=[], activity=lambda t: ui.activities.append(t))
    api = Api(ui)
    r = api.shopping_add("Desk chair", "150", "https://chairs.example/c/1?utm_campaign=x")
    assert r["ok"] and ui.activities == ["Price watch: Desk chair"]
    assert api.shopping_list()["watches"][0]["url"] == "https://chairs.example/c/1"
    assert not api.shopping_delete(r["watch"]["id"])["ok"] and api.shopping_delete(r["watch"]["id"], True)["ok"]
    assert api.shopping_open("https://chairs.example/c/1?tag=aff-20") and opened == ["https://chairs.example/c/1"]
    assert not api.shopping_open("javascript:alert(1)") and not api.shopping_open("http://127.0.0.1/")
    ui.planner = None
    assert not api.shopping_list()["ok"]


def test_laptop_page_opens_from_the_plus_menu_and_keeps_the_sidebar():
    js = (WEB / "app.js").read_text(encoding="utf-8")
    assert '["shopping", "Shopping", ' in js.split("const PANELS = [")[1].split("];")[0]
    assert '"shopping"' in js.split("const OFF_RAIL = [")[1].split("];")[0]
    assert '"shopping"' not in js.split("const GROUPS = [")[1].split("\n  ];")[0]
    plus = js.split("function drawPlus()")[1].split("function togglePlus()")[0]
    assert '["shopping", "Shopping"]' in plus
    assert '{ k: "shop", name: "Find a deal"' in js and 'if (askMode === "shop") return shopWords(v);' in js
    page = js.split("FEATURE_PAGES.shopping = {")[1].split("\n  };")[0]
    for call in ("shopping_list()", "shopping_add(", "shopping_check(", "shopping_delete(w.id, true)",
                 "shopping_target(", "shopping_enable(", "shopping_forget_find("):
        assert call in page, call
    assert "confirmBox(" in page                                   # deleting asks first
    assert "api().shopping_open(url)" in js.split("function shopOpen(")[1].split("\n  }")[0]


def test_phone_menu_has_a_shopping_section():
    html = (WEB / "companion.html").read_text(encoding="utf-8")
    pjs = (WEB / "companion.js").read_text(encoding="utf-8")
    for i in ("shopCard", "shopAsk", "shopWatches", "shopName", "shopTarget", "shopUrl", "shopAdd", "shopFinds", "shopHint"):
        assert f'id="{i}"' in html, i
    assert '"Shopping"' in pjs.split("const MENU_SECTIONS = [")[1].split("];")[0]
    assert 'menuAdd("Shopping", b, "shopCard")' in pjs and "shoppingStart();" in pjs.split("  function start() {")[1]
    block = pjs.split("function shoppingStart()")[0].split("// ---------------------------------------------------------------- 🛒 Shopping")[1]
    assert 'api("/api/shopping"' in block and 'sure: true' in block and 'rel = "noopener noreferrer"' in block
    assert "/^https:\\/\\//i.test(url" in block                     # only https links are made clickable


# --- found in the live check (2026-12-13) ----------------------------------------------------------------------
AMAZON_LIKE = ('<div id="similar">"priceAmount":12.99 is not first</div>'
               '<script>{"desktop_buybox_group_1":[{"displayPrice":"$149.00","priceAmount":149.00}]}</script>'
               '<div id="corePrice_feature_div"><span class="a-price"><span class="a-offscreen">$149.00</span></span></div>'
               '<span>List Price: <span class="a-offscreen">$249.00</span></span>')


def test_amazon_price_comes_from_the_buy_box_when_its_data_agrees():
    page = AMAZON_LIKE.replace('"priceAmount":12.99 is not first', "")
    assert read_price(page, "https://www.amazon.com/dp/B0EXAMPLE1") == {"price": 149.0, "currency": "USD", "in_stock": None, "title": ""}
    assert read_price(AMAZON_LIKE, "https://www.amazon.com/dp/B0EXAMPLE1") is None     # the two disagree: not believed
    assert read_price(page, "https://shop.example/dp/B0EXAMPLE1") is None             # only Amazon's own pages
    assert read_price(page) is None
    assert read_price(page.replace('id="corePrice_feature_div"', 'id="other"'), "https://www.amazon.com/dp/X") is None


def test_a_price_far_below_last_time_is_read_twice_before_anyone_is_told(store):
    s = Shopping(store)
    wid = s.add("Zephyr Buds Pro 2", "150", "https://gadgetbarn.example/p/zbp2")["watch"]["id"]
    fetch = pages("189.99", "49.00", "185.00", "49.00", "49.00")
    s.check(wid, fetch)
    odd = s.check(wid, fetch)
    assert odd["alert"] is None and "checking again before telling you" in odd["watch"]["note"]
    assert odd["watch"]["last_price"] == 189.99 and odd["watch"]["low_price"] == 189.99
    assert s.check(wid, fetch)["watch"]["pending"] is None                  # back to normal: forgotten
    assert s.check(wid, fetch)["alert"] is None                             # odd again: asks once more
    assert s.check(wid, fetch)["alert"]["price"] == 49.0                    # the same price twice is believed


def test_an_older_watch_table_gets_the_new_column(tmp_path):
    st = Store(tmp_path / "old.db", "America/Chicago")
    st.db.execute("CREATE TABLE shop_watches (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, url TEXT DEFAULT '', "
                  "target REAL, every_hours INTEGER DEFAULT 6, enabled INTEGER DEFAULT 1, created TEXT, start_price REAL, "
                  "last_price REAL, last_checked TEXT DEFAULT '', status TEXT DEFAULT 'new', note TEXT DEFAULT '', "
                  "low_price REAL, low_seen TEXT DEFAULT '', alerted_price REAL, alerted_at TEXT DEFAULT '', "
                  "misses INTEGER DEFAULT 0, store TEXT DEFAULT '', currency TEXT DEFAULT 'USD')")
    assert Shopping(st).add("Lamp", "20", "https://lamps.example/l")["ok"]
