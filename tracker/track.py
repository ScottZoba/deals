"""Deal tracker: checks prices for the items in items.json and builds the site in _site/.

Runs in GitHub Actions (see .github/workflows/track.yml). Uses only the Python standard library.

Store terms (as of Dec 2026):
- Best Buy allows caching its content for no more than 72 hours.
- eBay allows only "limited intermediate copies" and gives no number.
So prices are kept for at most KEEP_HOURS (68), never committed to git, and only live
in the published site, which every run rebuilds from scratch.
"""

import base64
import json
import os
import shutil
import smtplib
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage
from pathlib import Path

KEEP_HOURS = 68
KEEP_SECONDS = KEEP_HOURS * 3600
ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "_site"

BESTBUY_API = os.environ.get("BESTBUY_API_BASE", "https://api.bestbuy.com/v1")
EBAY_API = os.environ.get("EBAY_API_BASE", "https://api.ebay.com/buy/browse/v1")
EBAY_AUTH = os.environ.get("EBAY_AUTH_URL", "https://api.ebay.com/identity/v1/oauth2/token")
PREVIOUS_DATA_URL = os.environ.get("PREVIOUS_DATA_URL", "https://deals.scottzoba.com/data.json")

BESTBUY_FIELDS = "sku,name,salePrice,regularPrice,onSale,url,image,upc,onlineAvailability"
EBAY_RESULTS = 3   # cheapest new, buy-it-now listings to show per item


def log(*args):
    print(*args, flush=True)


def http_json(url, headers=None, data=None, timeout=30):
    req = urllib.request.Request(url, headers=headers or {}, data=data)
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return json.load(res)


def money(value):
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- Best Buy

def bestbuy_offer(p):
    price = money(p.get("salePrice"))
    if price is None:
        return None
    return {
        "store": "Best Buy",
        "title": p.get("name"),
        "price": price,
        "shipping": None,   # not in the Products API; shown as "see store"
        "total": price,
        "regularPrice": money(p.get("regularPrice")),
        "available": p.get("onlineAvailability"),
        "condition": "New",
        "url": p.get("url"),        # Best Buy's terms: links must not be modified
        "image": p.get("image"),
    }


def bestbuy_by_sku(key, sku):
    q = urllib.parse.urlencode({"apiKey": key, "format": "json", "show": BESTBUY_FIELDS})
    return http_json(f"{BESTBUY_API}/products/{urllib.parse.quote(sku)}.json?{q}")


def bestbuy_by_upc(key, upc):
    q = urllib.parse.urlencode({"apiKey": key, "format": "json", "show": BESTBUY_FIELDS, "pageSize": 1})
    res = http_json(f"{BESTBUY_API}/products(upc={urllib.parse.quote(upc)})?{q}")
    products = res.get("products") or []
    return products[0] if products else None


# ---------------------------------------------------------------- eBay

_ebay_token = None   # the token, or the sign-in error, reused for every item in a run


def ebay_token(client_id, client_secret):
    global _ebay_token
    if isinstance(_ebay_token, Exception):
        raise _ebay_token
    if _ebay_token:
        return _ebay_token
    basic = base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()
    body = urllib.parse.urlencode({
        "grant_type": "client_credentials",
        "scope": "https://api.ebay.com/oauth/api_scope",
    }).encode()
    try:
        res = http_json(EBAY_AUTH, data=body, headers={
            "Authorization": f"Basic {basic}",
            "Content-Type": "application/x-www-form-urlencoded",
        })
        _ebay_token = res["access_token"]
    except Exception as e:  # noqa: BLE001
        _ebay_token = e
        raise
    return _ebay_token


def ebay_headers(token):
    return {"Authorization": f"Bearer {token}", "X-EBAY-C-MARKETPLACE-ID": "EBAY_US"}


def ebay_offer(item):
    price = money((item.get("price") or {}).get("value"))
    if price is None:
        return None
    shipping = None
    options = item.get("shippingOptions") or []
    if options:
        shipping = money((options[0].get("shippingCost") or {}).get("value"))
    # Seller names are eBay users' personal information, so they are never stored.
    return {
        "store": "eBay",
        "title": item.get("title"),
        "price": price,
        "shipping": shipping,
        "total": round(price + (shipping or 0), 2),
        "regularPrice": None,
        "available": True,
        "condition": item.get("condition"),
        "url": item.get("itemWebUrl"),
        "image": (item.get("image") or {}).get("imageUrl"),
    }


def ebay_item(token, legacy_id):
    q = urllib.parse.urlencode({"legacy_item_id": legacy_id})
    return http_json(f"{EBAY_API}/item/get_item_by_legacy_id?{q}", headers=ebay_headers(token))


def ebay_search_gtin(token, gtin):
    q = urllib.parse.urlencode({
        "gtin": gtin,
        "filter": "buyingOptions:{FIXED_PRICE},conditions:{NEW}",
        "sort": "price",
        "limit": EBAY_RESULTS,
    })
    res = http_json(f"{EBAY_API}/item_summary/search?{q}", headers=ebay_headers(token))
    return res.get("itemSummaries") or []


# ---------------------------------------------------------------- one item

def check_item(item, keys):
    """Return (record, errors) with the current offers for one watch-list item."""
    kind, value = item["type"], str(item["value"]).strip()
    offers, errors = [], []
    name = image = upc = None

    bb_key = keys.get("bestbuy")
    eb_id, eb_secret = keys.get("ebay_id"), keys.get("ebay_secret")
    token = None
    if not bb_key:
        errors.append("Best Buy key not set")
    if not (eb_id and eb_secret):
        errors.append("eBay keys not set")
    else:
        try:
            token = ebay_token(eb_id, eb_secret)
        except Exception as e:  # noqa: BLE001
            errors.append(f"eBay sign-in failed: {describe(e)}")

    # 1) The item itself, which also tells us its UPC for the other store
    if kind == "bestbuy":
        if bb_key:
            try:
                p = bestbuy_by_sku(bb_key, value)
                name, image, upc = p.get("name"), p.get("image"), p.get("upc")
                o = bestbuy_offer(p)
                if o:
                    offers.append(o)
            except Exception as e:  # noqa: BLE001
                errors.append(f"Best Buy: {describe(e)}")
    elif kind == "ebay":
        if token:
            try:
                it = ebay_item(token, value)
                name = it.get("title")
                image = (it.get("image") or {}).get("imageUrl")
                upc = it.get("gtin")
                o = ebay_offer(it)
                if o:
                    o["tracked"] = True   # the exact listing you added
                    offers.append(o)
            except Exception as e:  # noqa: BLE001
                errors.append(f"eBay listing: {describe(e)}")
    elif kind == "upc":
        upc = value
    else:
        errors.append(f"Unknown item type {kind!r}")

    # 2) The same product elsewhere, matched by UPC
    if upc:
        if kind != "bestbuy" and bb_key:
            try:
                p = bestbuy_by_upc(bb_key, upc)
                if p:
                    name, image = name or p.get("name"), image or p.get("image")
                    o = bestbuy_offer(p)
                    if o:
                        offers.append(o)
            except Exception as e:  # noqa: BLE001
                errors.append(f"Best Buy: {describe(e)}")
        if token:
            try:
                seen = {o["url"] for o in offers}
                for s in ebay_search_gtin(token, upc):
                    o = ebay_offer(s)
                    if o and o["url"] not in seen:
                        offers.append(o)
                        name, image = name or o["title"], image or o["image"]
            except Exception as e:  # noqa: BLE001
                errors.append(f"eBay search: {describe(e)}")

    offers.sort(key=lambda o: o["total"])
    return {"name": name, "image": image, "upc": upc, "offers": offers}, errors


def describe(e):
    if isinstance(e, urllib.error.HTTPError):
        return f"HTTP {e.code}"
    if isinstance(e, urllib.error.URLError):
        return f"network error ({e.reason})"
    return type(e).__name__


# ---------------------------------------------------------------- alerts

def send_alerts(alerts):
    if not alerts:
        return
    host = os.environ.get("SMTP_HOST") or "smtp.gmail.com"
    port = int(os.environ.get("SMTP_PORT") or 465)
    user, password = os.environ.get("SMTP_USER"), os.environ.get("SMTP_PASSWORD")
    to = os.environ.get("ALERT_TO") or user
    if not (user and password and to):
        log(f"{len(alerts)} price alert(s), but email isn't set up (SMTP_USER / SMTP_PASSWORD).")
        return
    msg = EmailMessage()
    msg["Subject"] = (f"Price drop: {alerts[0]['name']}" if len(alerts) == 1
                      else f"Price drops on {len(alerts)} items")
    msg["From"], msg["To"] = user, to
    lines = []
    for a in alerts:
        o = a["offer"]
        lines += [a["name"], f"  ${o['total']:.2f} at {o['store']} (your target: ${a['target']:.2f})",
                  f"  {o['url']}", ""]
    lines.append("Deal tracker: https://deals.scottzoba.com")
    msg.set_content("\n".join(lines))
    with smtplib.SMTP_SSL(host, port, context=ssl.create_default_context(), timeout=30) as s:
        s.login(user, password)
        s.send_message(msg)
    log(f"Emailed {len(alerts)} price alert(s).")


# ---------------------------------------------------------------- main

def load_previous():
    try:
        data = http_json(f"{PREVIOUS_DATA_URL}?t={int(time.time())}", timeout=20)
        return data if isinstance(data, dict) else {}
    except Exception as e:  # noqa: BLE001 - first run, or the site is down
        log(f"No previous data ({describe(e)}); starting fresh.")
        return {}


def main():
    now = int(time.time())
    items = json.loads((ROOT / "items.json").read_text())
    keys = {
        "bestbuy": os.environ.get("BESTBUY_API_KEY"),
        "ebay_id": os.environ.get("EBAY_CLIENT_ID"),
        "ebay_secret": os.environ.get("EBAY_CLIENT_SECRET"),
    }
    prev = load_previous()
    prev_items = prev.get("items") or {}
    prev_alerts = prev.get("alerted") or {}

    out_items, alerted, alerts = {}, {}, []
    for item in items:
        iid = item["id"]
        old = prev_items.get(iid) or {}
        record, errors = check_item(item, keys)

        # If this check found nothing, keep the last good offers while they're still young enough
        if not record["offers"] and old.get("offers") and now - old.get("checked", 0) < KEEP_SECONDS:
            record = {k: old.get(k) for k in ("name", "image", "upc", "offers")}
            record["checked"] = old["checked"]
        else:
            record["checked"] = now

        best = record["offers"][0]["total"] if record["offers"] else None
        history = [h for h in (old.get("history") or []) if now - h[0] < KEEP_SECONDS]
        if best is not None and record["checked"] == now:
            history.append([now, best])
        record["history"] = history
        record["errors"] = errors
        out_items[iid] = record

        # Alert once when the best price reaches the target; re-arm when it goes back above
        target = money(item.get("target"))
        was_below = prev_alerts.get(iid, False)
        is_below = target is not None and best is not None and best <= target
        if is_below and not was_below and record["checked"] == now:
            alerts.append({"name": item.get("label") or record["name"] or iid,
                           "target": target, "offer": record["offers"][0]})
        alerted[iid] = is_below

        log(f"{iid}: {len(record['offers'])} offer(s), best {best}, errors {errors or 'none'}")

    try:
        send_alerts(alerts)
    except Exception as e:  # noqa: BLE001 - a failed email shouldn't stop the site updating
        log(f"Could not send alert email: {describe(e)}")
        alerted = {k: (v and prev_alerts.get(k, False)) for k, v in alerted.items()}  # retry next run

    if SITE.exists():
        shutil.rmtree(SITE)
    SITE.mkdir()
    for name in ("index.html", "items.json"):
        shutil.copy(ROOT / name, SITE / name)
    (SITE / "data.json").write_text(json.dumps(
        {"updated": now, "keepHours": KEEP_HOURS, "items": out_items, "alerted": alerted},
        separators=(",", ":")))
    log(f"Built {SITE} with {len(out_items)} item(s).")


if __name__ == "__main__":
    sys.exit(main())
