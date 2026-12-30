"""Multi-store Hot Wheels adapters for nationwide Indian collector stores."""
import html
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from urllib.parse import urljoin

import requests

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    "Accept": "application/json, text/plain, */*",
}

COLLECTOR_STORES = [
    {
        "id": "bigbasket-bbnow",
        "name": "BigBasket (bbnow)",
        "category": "quick_commerce",
        "kind": "bbnow_nextdata",
        "base_url": "https://bbnow.bigbasket.com",
    },
    {
        "id": "mini-bees",
        "name": "Mini Bees & Wheels",
        "category": "collector",
        "kind": "minibees_api",
        "base_url": "https://minibeesandwheels.com",
    },
    {
        "id": "toy-collectors-india",
        "name": "Toy Collectors India",
        "category": "collector",
        "kind": "shopify_suggest",
        "base_url": "https://toycollectorsindia.com",
    },
    {
        "id": "funcorp",
        "name": "FunCorp",
        "category": "collector",
        "kind": "shopify_suggest",
        "base_url": "https://funcorp.in",
    },
    {
        "id": "the-peppy-store",
        "name": "The Peppy Store",
        "category": "collector",
        "kind": "shopify_suggest",
        "base_url": "https://thepeppystore.in",
    },
    {
        "id": "snooplay",
        "name": "Snooplay",
        "category": "collector",
        "kind": "shopify_suggest",
        "base_url": "https://snooplay.in",
    },
    {
        "id": "karzanddolls",
        "name": "KarzandDolls",
        "category": "collector",
        "kind": "karzanddolls_nextdata",
        "base_url": "https://www.karzanddolls.com",
    },
    {
        "id": "top-toys-india",
        "name": "Top Toys India",
        "category": "collector",
        "kind": "toptoys_html",
        "base_url": "https://www.toptoysindia.com",
    },
    {
        "id": "firstcry",
        "name": "FirstCry",
        "category": "retail",
        "kind": "firstcry_html",
        "base_url": "https://www.firstcry.com",
    },
    {
        "id": "hamleys",
        "name": "Hamleys",
        "category": "retail",
        "kind": "hamleys_ldjson",
        "base_url": "https://hamleys.in",
    },
]

HOT_WHEELS_TERMS = ("hot wheels", "hotwheel", "rlc", "hw ")
SHOPIFY_QUERIES = ("hot wheels", "hot wheels mainline", "hot wheels premium")


def _clean_price(raw):
    text = str(raw or "").strip()
    if not text:
        return "—"
    m = re.search(r"(\d+(?:\.\d+)?)", text.replace(",", ""))
    if not m:
        return "—"
    val = int(round(float(m.group(1))))
    return f"₹{val}" if val > 0 else "—"


def _is_hot_wheels(name, brand=""):
    hay = f"{name} {brand}".lower()
    return any(t in hay for t in HOT_WHEELS_TERMS)


def normalize_shopify_item(store, item):
    name = str(item.get("title") or "").strip()
    if not name or not _is_hot_wheels(name, str(item.get("vendor") or "")):
        return None
    raw_url = str(item.get("url") or "").split("?", 1)[0]
    url = urljoin(store["base_url"], raw_url) if raw_url else store["base_url"]
    avail = item.get("available")
    status = "IN STOCK" if avail is True else ("OUT OF STOCK" if avail is False else "UNKNOWN")
    raw_img = item.get("image") or (item.get("featured_image") or {}).get("url") or ""
    image = f"https:{raw_img}" if str(raw_img).startswith("//") else str(raw_img)
    return {
        "platform": store["id"],
        "platform_name": store["name"],
        "category": store["category"],
        "id": str(item.get("id") or ""),
        "name": name,
        "price": _clean_price(item.get("price") or item.get("price_min")),
        "status": status,
        "url": url,
        "image": image,
        "location": "Pan-India",
    }


def normalize_minibees_item(store, item):
    name = str(item.get("name") or "").strip()
    brand = str(item.get("brand_name") or "")
    if not name or not _is_hot_wheels(name, brand):
        return None
    slug = str(item.get("slug") or "").strip()
    url = f"{store['base_url']}/product.php?slug={slug}" if slug else store["base_url"]
    stock = item.get("stock")
    status = "IN STOCK" if (isinstance(stock, (int, float)) and stock > 0) else "OUT OF STOCK"
    raw_img = str(item.get("primary_image") or item.get("hero_image") or "").strip()
    image = urljoin(store["base_url"], raw_img) if raw_img else ""
    return {
        "platform": store["id"],
        "platform_name": store["name"],
        "category": store["category"],
        "id": str(item.get("id") or ""),
        "name": name,
        "price": _clean_price(item.get("price")),
        "status": status,
        "url": url,
        "image": image,
        "location": "Pan-India",
    }


def _scan_shopify_store(store, timeout=8):
    seen = {}
    with requests.Session() as sess:
        for q in SHOPIFY_QUERIES:
            resp = sess.get(
                f"{store['base_url']}/search/suggest.json",
                params={
                    "q": q,
                    "resources[type]": "product",
                    "resources[limit]": 10,
                    "resources[options][unavailable_products]": "show",
                },
                headers=HEADERS,
                timeout=timeout,
            )
            resp.raise_for_status()
            if "json" not in (resp.headers.get("content-type") or "").lower():
                raise RuntimeError("store did not return JSON")
            products = ((resp.json().get("resources") or {}).get("results") or {}).get("products") or []
            for raw in products:
                norm = normalize_shopify_item(store, raw)
                if norm and (norm["id"] or norm["name"]) not in seen:
                    seen[norm["id"] or norm["name"]] = norm
    return list(seen.values())


def _scan_minibees(store, max_pages=3, timeout=8):
    seen = {}
    with requests.Session() as sess:
        for page in range(1, max_pages + 1):
            resp = sess.get(
                f"{store['base_url']}/api/products",
                params={"page": page, "limit": 24},
                headers=HEADERS,
                timeout=timeout,
            )
            resp.raise_for_status()
            data = resp.json().get("data") or {}
            products = data.get("products") or []
            for raw in products:
                norm = normalize_minibees_item(store, raw)
                if norm and (norm["id"] or norm["name"]) not in seen:
                    seen[norm["id"] or norm["name"]] = norm
            if page >= int(data.get("total_pages") or 1):
                break
    return list(seen.values())


def normalize_bbnow_item(store, item):
    desc = str(item.get("desc") or "").strip()
    brand = str((item.get("brand") or {}).get("name") or "").strip()
    if not desc or not _is_hot_wheels(desc, brand):
        return None
    name = desc if "hot wheel" in desc.lower() else f"Hot Wheels {desc}"
    avail = item.get("availability") or {}
    btn = str(avail.get("button") or "").lower()
    if avail.get("not_for_sale") is True or "out of stock" in btn or "notify" in btn:
        status = "OUT OF STOCK"
    elif avail.get("avail_status") == "001" or btn == "add":
        status = "IN STOCK"
    else:
        status = "UNKNOWN"
    disc = (item.get("pricing") or {}).get("discount") or {}
    prim = disc.get("prim_price") or {}
    price = _clean_price(prim.get("sp") or disc.get("mrp"))
    raw_url = str(item.get("absolute_url") or "")
    url = urljoin(store["base_url"], raw_url) if raw_url else store["base_url"]
    imgs = item.get("images") or []
    image = ""
    if imgs and isinstance(imgs[0], dict):
        image = str(imgs[0].get("l") or imgs[0].get("m") or imgs[0].get("s") or "")
    return {
        "platform": store["id"],
        "platform_name": store["name"],
        "category": store["category"],
        "id": str(item.get("id") or ""),
        "name": name,
        "price": price,
        "status": status,
        "url": url,
        "image": image,
        "location": "Default hub",
    }


def _scan_bbnow(store, timeout=10):
    resp = requests.get(f"{store['base_url']}/pb/hot-wheels/", headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    m = re.search(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', resp.text, re.S)
    if not m:
        raise RuntimeError("missing __NEXT_DATA__ payload")
    data = json.loads(m.group(1))
    seen = {}

    def walk(obj):
        if isinstance(obj, dict):
            if obj.get("desc") and obj.get("id") and isinstance(obj.get("availability"), dict):
                norm = normalize_bbnow_item(store, obj)
                if norm and norm["id"] not in seen:
                    seen[norm["id"]] = norm
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for v in obj:
                walk(v)

    walk(data)
    return list(seen.values())


def normalize_karzanddolls_item(store, item):
    name = str(item.get("pro_name") or item.get("product_sname") or "").strip()
    if not name or not _is_hot_wheels(name):
        return None
    slug = str(item.get("slug") or "").strip()
    pid = str(item.get("pid") or "").strip()
    url = f"{store['base_url']}/details/{slug}" + (f"?pid={pid}" if pid else "") if slug else store["base_url"]
    in_stock = item.get("in_stock")
    status = "IN STOCK" if in_stock == 1 or in_stock is True else "OUT OF STOCK"
    return {
        "platform": store["id"],
        "platform_name": store["name"],
        "category": store["category"],
        "id": str(item.get("id") or pid),
        "name": name,
        "price": _clean_price(item.get("dis_price") or item.get("act_price")),
        "status": status,
        "url": url,
        "location": "Pan-India",
    }


def _scan_karzanddolls(store, timeout=8):
    seen = {}
    with requests.Session() as sess:
        for path in ("/hot-wheels/mainlines", "/hot-wheels/premium", "/hot-wheels/5-pack"):
            resp = sess.get(f"{store['base_url']}{path}", headers=HEADERS, timeout=timeout)
            if resp.status_code != 200:
                continue
            m = re.search(r'<script[^>]*id="__NEXT_DATA__"[^>]*>(.*?)</script>', resp.text, re.S)
            if not m:
                continue
            data = json.loads(m.group(1))
            products = ((data.get("props") or {}).get("pageProps") or {}).get("products") or []
            for raw in products:
                if not isinstance(raw, dict):
                    continue
                norm = normalize_karzanddolls_item(store, raw)
                if norm and (norm["id"] or norm["name"]) not in seen:
                    seen[norm["id"] or norm["name"]] = norm
    return list(seen.values())


def parse_hamleys_ldjson(store, html_text):
    m = re.search(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', html_text, re.S)
    if not m:
        raise RuntimeError("missing ld+json catalog")
    raw_ld = json.loads(m.group(1), strict=False)
    blocks = raw_ld if isinstance(raw_ld, list) else [raw_ld]
    seen = {}
    for block in blocks:
        items = block.get("itemListElement") or (block.get("mainEntity") or {}).get("itemListElement") or []
        for entry in items:
            item = entry.get("item") if isinstance(entry, dict) else None
            if not isinstance(item, dict) or item.get("@type") != "Product":
                continue
            name = html.unescape(str(item.get("name") or "")).strip()
            if not name or not _is_hot_wheels(name):
                continue
            offers = item.get("offers") or {}
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            avail = str(offers.get("availability") or "")
            status = "OUT OF STOCK" if "OutOfStock" in avail else ("IN STOCK" if "InStock" in avail else "UNKNOWN")
            prod_url = str(item.get("url") or offers.get("url") or store["base_url"])
            img = item.get("image")
            if isinstance(img, list):
                img = img[0] if img else ""
            key = prod_url or name
            seen[key] = {
                "platform": store["id"],
                "platform_name": store["name"],
                "category": store["category"],
                "id": str(item.get("sku") or ""),
                "name": name,
                "price": _clean_price(offers.get("price")),
                "status": status,
                "url": prod_url,
                "image": str(img or ""),
                "location": "Pan-India",
            }
    return list(seen.values())


def _scan_hamleys(store, timeout=10):
    url = f"{store['base_url']}/collection/vehicles?brand=majorette&brand=matchbox&brand=hot-wheels"
    resp = requests.get(url, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    return parse_hamleys_ldjson(store, resp.text)


def parse_toptoys_html(store, html_text):
    seen = {}
    for chunk in html_text.split("listing-single-product")[1:]:
        mh = re.search(r'href="([^"]*pid-[^"]+)"', chunk)
        mn = re.search(r'mobile-product-name"[^>]*>([^<]+)<', chunk)
        if not mn:
            continue
        name = html.unescape(mn.group(1)).strip()
        if not name or not _is_hot_wheels(name):
            continue
        mp = re.search(r'class="amount"[^>]*>([\d,]+(?:\.\d+)?)<', chunk)
        low = chunk.lower()
        if "out of stock" in low or "sold out" in low or "notify me" in low:
            status = "OUT OF STOCK"
        elif "add-to-cart" in low or ">add<" in low:
            status = "IN STOCK"
        else:
            status = "UNKNOWN"
        url = urljoin(store["base_url"], mh.group(1)) if mh else store["base_url"]
        seen[url or name] = {
            "platform": store["id"],
            "platform_name": store["name"],
            "category": store["category"],
            "id": mh.group(1).split("pid-")[-1] if mh else "",
            "name": name,
            "price": _clean_price(mp.group(1) if mp else ""),
            "status": status,
            "url": url,
            "location": "Pan-India",
        }
    return list(seen.values())


def _scan_toptoys(store, timeout=10):
    resp = requests.get(f"{store['base_url']}/hot-wheels-die-cast-cars/cid-104601309-104601309", headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    return parse_toptoys_html(store, resp.text)


def parse_firstcry_html(store, html_text):
    seen = {}
    for chunk in html_text.split('class="list_block lft ')[1:]:
        mo = re.match(r'[^"]*"\s*data-outstock="(true|false)"', chunk)
        mn = re.search(r'class="li_inner_block[^"]*"[^>]*aria-label="([^"]+)"', chunk)
        if not mn:
            continue
        name = html.unescape(mn.group(1)).strip()
        if not name or not _is_hot_wheels(name):
            continue
        mh = re.search(r"href=['\"]((?:https?:)?//www\.firstcry\.com/[^'\"]*product-detail[^'\"]*)['\"]", chunk)
        mp = re.search(r'Sale price RS\s*([\d,]+(?:\.\d+)?)', chunk, re.I) or re.search(r'Regular price RS\s*([\d,]+(?:\.\d+)?)', chunk, re.I)
        raw_url = mh.group(1) if mh else ""
        url = f"https:{raw_url}" if raw_url.startswith("//") else (raw_url or store["base_url"])
        out_flag = mo.group(1) if mo else ""
        status = "OUT OF STOCK" if out_flag == "true" else ("IN STOCK" if out_flag == "false" else "UNKNOWN")
        pid_m = re.search(r'/(\d+)/product-detail', url)
        mi = re.search(r"""<img[^>]*src=['"]((?:https?:)?//cdn\.fcglcdn\.com/[^'"]+)['"]""", chunk)
        raw_img = mi.group(1) if mi else ""
        image = f"https:{raw_img}" if raw_img.startswith("//") else raw_img
        seen[url or name] = {
            "platform": store["id"],
            "platform_name": store["name"],
            "category": store["category"],
            "id": pid_m.group(1) if pid_m else "",
            "name": name,
            "price": _clean_price(mp.group(1) if mp else ""),
            "status": status,
            "url": url,
            "image": image,
            "location": "Pan-India",
        }
    return list(seen.values())


def _scan_firstcry(store, timeout=10):
    url = f"{store['base_url']}/hotwheels/5/0/113?sort=bestseller&q=as_hot&asid=53241"
    resp = requests.get(url, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    return parse_firstcry_html(store, resp.text)


def scan_single_store(store):
    now_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        if store["kind"] == "shopify_suggest":
            cars = _scan_shopify_store(store)
        elif store["kind"] == "minibees_api":
            cars = _scan_minibees(store)
        elif store["kind"] == "bbnow_nextdata":
            cars = _scan_bbnow(store)
        elif store["kind"] == "karzanddolls_nextdata":
            cars = _scan_karzanddolls(store)
        elif store["kind"] == "hamleys_ldjson":
            cars = _scan_hamleys(store)
        elif store["kind"] == "toptoys_html":
            cars = _scan_toptoys(store)
        elif store["kind"] == "firstcry_html":
            cars = _scan_firstcry(store)
        else:
            raise RuntimeError(f"unsupported store kind: {store['kind']}")
        in_stock = sum(1 for c in cars if c["status"] == "IN STOCK")
        return {
            "id": store["id"],
            "name": store["name"],
            "category": store["category"],
            "ok": True,
            "error": "",
            "updated_at": now_iso,
            "listed": len(cars),
            "in_stock": in_stock,
            "cars": cars,
        }
    except Exception as e:
        return {
            "id": store["id"],
            "name": store["name"],
            "category": store["category"],
            "ok": False,
            "error": str(e),
            "updated_at": now_iso,
            "listed": 0,
            "in_stock": 0,
            "cars": [],
        }


def scan_collector_stores(store_ids=None):
    wanted = set(store_ids) if store_ids else None
    targets = [s for s in COLLECTOR_STORES if not wanted or s["id"] in wanted]
    if not targets:
        return []
    results = {}
    with ThreadPoolExecutor(max_workers=min(5, len(targets))) as ex:
        futs = {ex.submit(scan_single_store, s): s["id"] for s in targets}
        for fut in as_completed(futs):
            res = fut.result()
            results[res["id"]] = res
    return [results[s["id"]] for s in targets]
