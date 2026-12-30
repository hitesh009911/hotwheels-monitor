#!/usr/bin/env python3
"""
Blinkit Hot Wheels Monitor.

Checks Blinkit for Hot Wheels at your delivery addresses and sends you an alert
(Telegram / WhatsApp / phone call) when a car newly arrives or comes back in stock.
All your personal settings live in config.yaml - see README.md.

Usage:
  python monitor.py                 # run forever
  python monitor.py --once          # one check of every address, print results, exit
  python monitor.py --once --dump   # same, and save raw Blinkit responses to ./dumps
  python monitor.py --test-alert    # send a test alert on every enabled channel
  python monitor.py --show          # run with a visible browser window (debugging)
"""
import argparse
import asyncio
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import requests
import yaml
from playwright.async_api import async_playwright

HERE = Path(__file__).resolve().parent
STATE_FILE = HERE / "state.json"
LINKS_FILE = HERE / "links.json"
SNAPSHOT_FILE = HERE / "stock_snapshot.txt"
ALERTS_CFG_FILE = HERE / "alerts_config.json"
DUMP_DIR = HERE / "dumps"
BLINKIT = "https://blinkit.com"

log = logging.getLogger("hotwheels")


def _atomic_write_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


# --------------------------------------------------------------------------
# Config / state
# --------------------------------------------------------------------------

def _save_blinkit_links(prods) -> None:
    """Save {product_name: blinkit_url} from prods dict into links.json."""
    try:
        existing = json.loads(LINKS_FILE.read_text(encoding="utf-8")) if LINKS_FILE.exists() else {}
    except Exception:
        existing = {}

    changed = False
    for prod in (prods or {}).values():
        name = (prod.get("name") or "").strip()
        if not name:
            continue
        url = prod.get("url") or ""
        if not url:
            pid = str(prod.get("id") or prod.get("product_id") or "").strip()
            if pid and not pid.startswith("dom:") and pid.isdigit():
                url = f"https://blinkit.com/prn/x/prid/{pid}"
        if url and existing.get(name) != url:
            existing[name] = url
            changed = True

    if changed:
        _atomic_write_json(LINKS_FILE, existing)


def _clean_price(price):
    digits = re.sub(r"[^\d]", "", str(price or ""))
    return digits if digits else "0"


def format_snapshot_section(name, prods):
    lines = [f"== {name} =="]
    for p in sorted(prods.values(), key=lambda x: x["name"]):
        s = {True: "IN STOCK", False: "out of stock", None: "stock unknown"}[p["in_stock"]]
        price = _clean_price(p.get("price"))
        lines.append(f"   {p['name']}  {price}  [{s}]")
    return "\n".join(lines)


def save_snapshot(name, prods):
    """Update one location's section in stock_snapshot.txt while preserving others."""
    sections = {}
    if SNAPSHOT_FILE.exists():
        cur = None
        for line in SNAPSHOT_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if s.startswith("==") and s.endswith("=="):
                cur = s.strip("= ").strip()
                sections[cur] = [f"== {cur} =="]
            elif cur is not None and s:
                sections[cur].append(line)
    sections[name] = format_snapshot_section(name, prods).splitlines()
    tmp = SNAPSHOT_FILE.with_suffix(".tmp")
    tmp.write_text("\n".join("\n".join(v) for v in sections.values()) + "\n", encoding="utf-8")
    tmp.replace(SNAPSHOT_FILE)


def push_snapshot(name, prods):
    """Best-effort push to a hosted web_dashboard.py API when INGEST_URL is set."""
    ingest_url = (os.environ.get("INGEST_URL") or "").strip().rstrip("/")
    if not ingest_url:
        return False
    headers = {"Content-Type": "application/json"}
    api_key = os.environ.get("API_KEY") or ""
    if api_key:
        headers["X-API-Key"] = api_key
    cars = []
    links = {}
    for p in sorted(prods.values(), key=lambda x: x["name"]):
        st = {True: "IN STOCK", False: "OUT OF STOCK", None: "UNKNOWN"}[p["in_stock"]]
        digits = _clean_price(p.get("price"))
        cars.append({
            "location": name,
            "name": p["name"],
            "price": f"₹{digits}" if digits != "0" else "—",
            "status": st,
        })
        if p.get("url"):
            links[p["name"]] = p["url"]
    try:
        r = requests.post(
            f"{ingest_url}/api/snapshot",
            json={"location": name, "cars": cars, "links": links},
            headers=headers,
            timeout=15,
        )
        r.raise_for_status()
        return True
    except Exception as e:
        log.warning("[%s] failed to push snapshot to %s: %s", name, ingest_url, e)
        return False


def alerts_allowed(cfg_path=None, now=None):
    """Return True if alerts_config.json allows sending alerts right now."""
    path = Path(cfg_path) if cfg_path else ALERTS_CFG_FILE
    if not path.exists():
        return True
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return True
    if not data.get("enabled", True):
        return False
    if not data.get("schedule_enabled", False):
        return True
    sleep_from = str(data.get("sleep_from") or "23:00")[:5]
    sleep_to = str(data.get("sleep_to") or "07:00")[:5]
    cur = (now or datetime.now()).strftime("%H:%M")
    if sleep_from == sleep_to:
        return True
    if sleep_from < sleep_to:
        return not (sleep_from <= cur < sleep_to)
    return not (cur >= sleep_from or cur < sleep_to)


def load_config(require_addresses=True):
    env_yaml = os.environ.get("CONFIG_YAML")
    if env_yaml:
        cfg = yaml.safe_load(env_yaml) or {}
    else:
        path = HERE / "config.yaml"
        if not path.exists():
            sys.exit("config.yaml not found. Copy config.example.yaml to config.yaml or set CONFIG_YAML.")
        cfg = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    problems = []
    addrs = cfg.get("addresses") or []
    if require_addresses and not addrs:
        problems.append("add at least one address under 'addresses:'")
    for a in addrs:
        try:
            lat, lon = float(a.get("lat")), float(a.get("lon") or a.get("lng"))
        except (TypeError, ValueError):
            problems.append(f"address '{a.get('name')}' needs numeric lat and lon")
            continue
        if lat == 0 or lon == 0:
            problems.append(f"address '{a.get('name')}' still has placeholder coordinates (0, 0)")
    al = cfg.get("alerts") or {}
    if not any((al.get(c) or {}).get("enabled") for c in ("telegram", "twilio", "callmebot")):
        log.warning("No alert channel enabled under 'alerts:' - running without notifications")
    tg = al.get("telegram") or {}
    if tg.get("enabled") and (not tg.get("bot_token") or "PASTE" in str(tg.get("bot_token"))
                              or not tg.get("chat_id") or "PASTE" in str(tg.get("chat_id"))):
        problems.append("Telegram is enabled but bot_token / chat_id are not filled in")
    if problems:
        sys.exit("config.yaml needs fixing:\n  - " + "\n  - ".join(problems))
    return cfg


def load_state():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text())
        except Exception:
            pass
    return {}


def save_state(state):
    _atomic_write_json(STATE_FILE, state)


# --------------------------------------------------------------------------
# Product extraction (tolerant of Blinkit changing its JSON shape)
# --------------------------------------------------------------------------
NAME_KEYS = ("name", "display_name", "product_name", "title")
ID_KEYS = ("product_id", "prid", "identity", "id", "pid")


def _text(v):
    """Blinkit often wraps strings as {"text": "..."}."""
    if isinstance(v, str):
        return v
    if isinstance(v, dict):
        for k in ("text", "title", "value", "name"):
            if isinstance(v.get(k), str):
                return v[k]
    return None


def _ident(d):
    for k in ID_KEYS:
        v = d.get(k)
        if isinstance(v, (int, str)) and str(v).strip():
            return str(v)
        if isinstance(v, dict):
            inner = v.get("id") or v.get("product_id")
            if inner:
                return str(inner)
    return None


def _in_stock(d):
    """Return True/False if the dict says so, None if it doesn't say."""
    for k in ("inventory", "available_quantity", "quantity_available", "max_allowed_quantity"):
        v = d.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return v > 0
    for k in ("is_sold_out", "sold_out", "out_of_stock", "is_out_of_stock", "oos", "coming_soon", "is_coming_soon"):
        v = d.get(k)
        if isinstance(v, bool):
            return not v
    for k in ("in_stock", "is_in_stock", "available", "is_available"):
        v = d.get(k)
        if isinstance(v, bool):
            return v
    v = d.get("product_state") or d.get("state") or d.get("stock_status")
    if isinstance(v, str):
        v = v.lower()
        if "out" in v or "sold" in v or "unavailable" in v or "coming" in v:
            return False
        if "avail" in v or "in_stock" in v:
            return True
    return None


def _price(d):
    for k in ("price", "normal_price", "offer_price", "selling_price", "mrp"):
        t = _text(d.get(k)) if not isinstance(d.get(k), (int, float)) else str(d.get(k))
        if t:
            return t
    return ""


def extract_products(obj, terms, out):
    """Walk any JSON and collect Hot Wheels-looking product dicts."""
    if isinstance(obj, dict):
        name = None
        for k in NAME_KEYS:
            name = _text(obj.get(k))
            if name:
                break
        pid = _ident(obj)
        # need a product id too, so headings like "Results for hot wheels" don't count
        if name and pid and any(t in name.lower() for t in terms):
            stock = _in_stock(obj)
            # also look one level down (e.g. obj["atc_action"]["add_to_cart"]["cart_item"])
            if stock is None:
                for v in obj.values():
                    if isinstance(v, dict):
                        stock = _in_stock(v)
                        if stock is not None:
                            break
            prev = out.get(pid)
            # keep the most informative record for each product
            url = f"https://blinkit.com/prn/x/prid/{pid}" if str(pid).isdigit() else ""
            raw_img = obj.get("image_url") or obj.get("image") or ""
            image = raw_img if isinstance(raw_img, str) and raw_img.startswith("http") else ""
            if prev is None or (prev["in_stock"] is None and stock is not None):
                out[pid] = {"id": pid, "name": name.strip(), "in_stock": stock, "price": _price(obj), "url": url, "image": image}
            else:
                if not prev.get("url") and url:
                    prev["url"] = url
                if not prev.get("image") and image:
                    prev["image"] = image
        for v in obj.values():
            extract_products(v, terms, out)
    elif isinstance(obj, list):
        for v in obj:
            extract_products(v, terms, out)


DOM_SCRAPE_JS = r"""
(terms) => {
  const res = [];
  const seen = new Set();
  const nodes = Array.from(document.querySelectorAll('div, a'));
  for (const n of nodes) {
    // only the element that directly holds the product name text
    const own = Array.from(n.childNodes).filter(c => c.nodeType === 3).map(c => c.textContent).join(' ').trim();
    if (!own) continue;
    const t = own;
    if (t.length > 300) continue;
    const low = t.toLowerCase();
    if (!terms.some(x => low.includes(x))) continue;
    // climb to the product card: smallest ancestor containing ADD / Out of Stock
    let card = n, hops = 0;
    while (card && hops < 8) {
      const ct = (card.innerText || '');
      if (/\bADD\b/.test(ct) || /out of stock|coming soon/i.test(ct) || /notify/i.test(ct)) break;
      card = card.parentElement; hops++;
    }
    if (!card) continue;
    const ct = card.innerText || '';
    const nameLine = t.split('\n').find(l => terms.some(x => l.toLowerCase().includes(x))) || t;
    if (seen.has(nameLine)) continue;
    seen.add(nameLine);
    const oos = /out of stock|notify me|sold out|coming soon/i.test(ct);
    const add = /\bADD\b/.test(ct);
    const price = (ct.match(/₹\s?\d[\d,]*/) || [''])[0];
    const linkEl = (n.closest && n.closest('a[href*="/prn/"]')) || card.querySelector('a[href*="/prn/"]') || (n.closest && n.closest('a[href]'));
    const rawHref = linkEl ? (linkEl.getAttribute('href') || '') : '';
    const url = rawHref ? (rawHref.startsWith('http') ? rawHref : `https://blinkit.com${rawHref.startsWith('/') ? '' : '/'}${rawHref}`) : '';
    const imgEl = card.querySelector('img[src^="http"]');
    const image = imgEl ? (imgEl.getAttribute('src') || '') : '';
    res.push({ name: nameLine, in_stock: oos ? false : (add ? true : null), price, url, image });
  }
  return res;
}
"""


PRODUCT_PAGE_JS = r"""
() => {
  // read the product's own info panel: from its title down to "Why shop from blinkit",
  // so ADD buttons on "similar products" lower down don't count
  const h = document.querySelector('h1');
  const name = h ? h.innerText.trim() : '';
  const body = document.body.innerText || '';
  let start = name ? body.indexOf(name) : 0;
  if (start < 0) start = 0;
  let end = body.toLowerCase().indexOf('why shop from blinkit', start);
  if (end < 0) end = start + 600;
  const seg = body.slice(start, end);
  const oos = /coming soon|out of stock|notify me|sold out|currently unavailable/i.test(seg);
  const add = /add to cart/i.test(seg) || /\bADD\b/.test(seg);
  const price = (seg.match(/₹\s?\d[\d,]*/) || [''])[0];
  return { name, in_stock: oos ? false : (add ? true : null), price };
}
"""


# --------------------------------------------------------------------------
# Blinkit checker
# --------------------------------------------------------------------------
class Checker:
    def __init__(self, cfg, headless=True, dump=False):
        self.cfg = cfg
        self.headless = headless
        self.dump = dump
        self.terms = [t.lower() for t in cfg.get("must_contain", ["hot wheels", "hotwheels"])]
        self.pw = self.browser = None

    async def start(self):
        self.pw = await async_playwright().start()
        self.browser = await self.pw.chromium.launch(
            headless=self.headless,
            args=["--disable-blink-features=AutomationControlled"],
        )

    async def stop(self):
        if self.browser:
            await self.browser.close()
        if self.pw:
            await self.pw.stop()

    async def check_address(self, addr):
        """Return {product_id: {...}} for Hot Wheels at this address."""
        lat, lon = str(addr["lat"]), str(addr.get("lon") or addr.get("lng"))
        ctx = await self.browser.new_context(
            user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"),
            locale="en-IN",
            timezone_id="Asia/Kolkata",
            geolocation={"latitude": float(lat), "longitude": float(lon)},
            permissions=["geolocation"],
            viewport={"width": 1366, "height": 900},
        )
        # Blinkit keeps the delivery location in these cookies + lat/lon request headers.
        await ctx.add_cookies([
            {"name": "gr_1_lat", "value": lat, "domain": "blinkit.com", "path": "/"},
            {"name": "gr_1_lon", "value": lon, "domain": "blinkit.com", "path": "/"},
            {"name": "gr_1_locality", "value": "1", "domain": "blinkit.com", "path": "/"},
        ])
        await ctx.add_init_script(
            "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"
            f"try{{localStorage.setItem('location', JSON.stringify({{coords:{{lat:{lat},lon:{lon},isDefault:false}}}}));}}catch(e){{}}"
        )

        async def add_loc_headers(route):
            h = dict(route.request.headers)
            h["lat"], h["lon"] = lat, lon
            await route.continue_(headers=h)

        await ctx.route(re.compile(r"blinkit\.com/v\d+/"), add_loc_headers)

        products = {}
        raw = []
        page = await ctx.new_page()

        async def on_response(resp):
            url = resp.url
            if "blinkit.com" not in url or "/v" not in url:
                return
            if "json" not in (resp.headers.get("content-type") or ""):
                return
            try:
                data = await resp.json()
            except Exception:
                return
            raw.append({"url": url, "data": data})
            extract_products(data, self.terms, products)

        page.on("response", lambda r: asyncio.ensure_future(on_response(r)))

        try:
            for q in self.cfg.get("search_queries", ["hot wheels"]):
                await page.goto(f"{BLINKIT}/s/?q={quote(q)}", wait_until="domcontentloaded", timeout=45000)
                await page.wait_for_timeout(3500)
                # scroll to load more results (infinite scroll)
                last_h, same = 0, 0
                for _ in range(15):
                    await page.mouse.wheel(0, 3000)
                    await page.wait_for_timeout(1200)
                    h = await page.evaluate("document.body.scrollHeight")
                    same = same + 1 if h == last_h else 0
                    if same >= 2:
                        break
                    last_h = h

            # Fallback / cross-check from what's rendered on screen
            dom = await page.evaluate(DOM_SCRAPE_JS, self.terms)
            for item in dom:
                key = "dom:" + item["name"].lower()
                if not any(p["name"].lower() == item["name"].lower() for p in products.values()):
                    products[key] = {"id": key, **item}
                else:
                    for p in products.values():
                        if p["name"].lower() == item["name"].lower():
                            if p["in_stock"] is None:
                                p["in_stock"] = item["in_stock"]
                            if not p.get("url") and item.get("url"):
                                p["url"] = item["url"]
                            if not p.get("image") and item.get("image"):
                                p["image"] = item["image"]
            # Specific products you care about: open each product page directly
            for url in self.cfg.get("watch_urls") or []:
                await page.goto(url, wait_until="domcontentloaded", timeout=45000)
                await page.wait_for_timeout(3000)
                info = await page.evaluate(PRODUCT_PAGE_JS)
                if not info["name"]:
                    slug = re.search(r"/prn/([^/]+)/", url)
                    info["name"] = slug.group(1).replace("-", " ").title() if slug else url
                key = "url:" + url
                products[key] = {"id": key, "watched": True, "url": url, **info}
                body = (await page.inner_text("body"))[:2000].lower()
                if "access denied" in body or "you have been blocked" in body:
                    raise RuntimeError("Blinkit blocked this request (access denied page).")

            text = (await page.inner_text("body"))[:2000].lower()
            if "access denied" in text or "you have been blocked" in text:
                raise RuntimeError("Blinkit blocked this request (access denied page). "
                                   "Slow down polling, or run with --show once to pass the check.")
            closed_phrases = (
                "not serviceable",
                "currently unavailable in your area",
                "store is closed",
                "store closed",
                "temporarily closed",
                "opens at",
                "delivery unavailable",
                "currently not delivering",
            )
            if any(phrase in text for phrase in closed_phrases):
                log.warning("store looks closed/partial: matched store-closed banner on page")
                log.warning("[%s] Blinkit says this location may not be serviceable right now", addr["name"])
        finally:
            if self.dump:
                DUMP_DIR.mkdir(exist_ok=True)
                stamp = time.strftime("%Y%m%d-%H%M%S")
                safe = re.sub(r"\W+", "_", addr["name"])
                (DUMP_DIR / f"{stamp}_{safe}.json").write_text(json.dumps(raw, indent=1)[:20_000_000])
                await page.screenshot(path=str(DUMP_DIR / f"{stamp}_{safe}.png"), full_page=True)
            await ctx.close()
        return products


# --------------------------------------------------------------------------
# Alerts
# --------------------------------------------------------------------------
def send_alerts(cfg, title, lines, call=True, respect_schedule=True, photo_url=None):
    if respect_schedule and not alerts_allowed():
        log.info("Alert suppressed by alerts_config.json: %s", title)
        return False
    a = cfg.get("alerts", {})
    body = title + "\n" + "\n".join(lines)
    ok_any = False

    tg = a.get("telegram", {})
    if tg.get("enabled"):
        token = tg["bot_token"]
        chat_id = tg["chat_id"]
        sent_photo = False
        if photo_url:
            photo_api = f"https://api.telegram.org/bot{token}/sendPhoto"
            photo_data = {"chat_id": chat_id, "photo": photo_url, "caption": body[:1024]}
            try:
                r = requests.post(photo_api, data=photo_data, timeout=(10, 60))
                r.raise_for_status()
                ok_any = True
                sent_photo = True
                log.info("Telegram photo alert sent")
            except Exception as e:
                log.warning("Telegram sendPhoto failed (%s), falling back to text", e)
        if not sent_photo:
            url = f"https://api.telegram.org/bot{token}/sendMessage"
            data = {"chat_id": chat_id, "text": body, "disable_web_page_preview": "true"}
            for attempt in (1, 2, 3):
                try:
                    r = requests.post(url, data=data, timeout=(10, 60))
                    r.raise_for_status()
                    ok_any = True
                    log.info("Telegram alert sent")
                    break
                except requests.exceptions.ReadTimeout:
                    ok_any = True
                    log.warning("Telegram was slow to reply; message most likely delivered")
                    break
                except Exception as e:
                    log.error("Telegram failed (try %d/3): %s", attempt, e)
                    time.sleep(5)

    tw = a.get("twilio", {})
    if tw.get("enabled"):
        auth = (tw["account_sid"], tw["auth_token"])
        base = f"https://api.twilio.com/2010-04-01/Accounts/{tw['account_sid']}"
        if tw.get("whatsapp"):
            try:
                r = requests.post(f"{base}/Messages.json", auth=auth, timeout=15, data={
                    "From": tw["whatsapp_from"],
                    "To": "whatsapp:" + tw["your_number"],
                    "Body": body[:1500],
                })
                r.raise_for_status()
                ok_any = True
                log.info("Twilio WhatsApp sent")
            except Exception as e:
                log.error("Twilio WhatsApp failed: %s %s", e, getattr(e, "response", None) and e.response.text)
        if tw.get("call") and call:
            try:
                say = title.replace("&", "and")
                twiml = (f'<Response><Say voice="alice" language="en-IN">{say}. '
                         f'Open Blinkit now.</Say><Pause length="1"/>'
                         f'<Say voice="alice" language="en-IN">{say}. Open Blinkit now.</Say></Response>')
                r = requests.post(f"{base}/Calls.json", auth=auth, timeout=15, data={
                    "From": tw["call_from"], "To": tw["your_number"], "Twiml": twiml,
                })
                r.raise_for_status()
                ok_any = True
                log.info("Twilio call placed")
            except Exception as e:
                log.error("Twilio call failed: %s %s", e, getattr(e, "response", None) and e.response.text)

    cmb = a.get("callmebot", {})
    if cmb.get("enabled"):
        try:
            r = requests.get("https://api.callmebot.com/whatsapp.php", timeout=20, params={
                "phone": cmb["phone"], "text": body[:1000], "apikey": cmb["apikey"],
            })
            r.raise_for_status()
            ok_any = True
            log.info("CallMeBot WhatsApp sent")
        except Exception as e:
            log.error("CallMeBot failed: %s", e)

    if not ok_any:
        log.warning("No alert channel succeeded (are any enabled in config.yaml?)")
    return ok_any


# --------------------------------------------------------------------------
# Main loop
# --------------------------------------------------------------------------
def fmt(p):
    s = {True: "IN STOCK", False: "out of stock", None: "stock unknown"}[p["in_stock"]]
    return f"{p['name']}  {p.get('price', '')}  [{s}]"


def clean_products(cfg, prods):
    prods = {p["name"].strip().lower(): p for p in prods.values()
             if not p["name"].strip().lower().startswith(
                 ("showing results", "results for", "search results"))}
    only = [w.lower() for w in cfg.get("only_if_name_has") or []]
    if only:
        prods = {k: p for k, p in prods.items()
                 if p.get("watched") or any(w in k.replace("-", " ") for w in only)}
    return prods


def decide_alerts(cfg, state, name, prods, in_stock_now, now):
    """Return [(product, reason)] worth alerting about, and update the memory for this address."""
    gone = float(cfg.get("gone_minutes", 180)) * 60
    warmup = float(cfg.get("warmup_minutes", 10)) * 60
    min_oos = float(cfg.get("min_out_of_stock_minutes", 15)) * 60
    dip_ratio = float(cfg.get("store_dip_ratio", 0.6))
    s = state.get(name)
    if not isinstance(s, dict) or "cars" not in s:
        s = state[name] = {"cars": {}}
    cars = s["cars"]
    last = s.get("last_check")
    if last is None or now - last > 20 * 60:
        s["warm_until"] = now + warmup
        log.info("[%s] learning what's normally in stock for %d min, no alerts until then",
                 name, warmup // 60)
    warming = now < s.get("warm_until", 0)
    s["last_check"] = now

    # --- store-wide dip detection ---
    n_in = len(in_stock_now)
    hours = {int(h): n for h, n in (s.get("hourly") or {}).items() if now - int(h) * 3600 < 86400}
    baseline = max(hours.values(), default=0)
    dipping = baseline >= 5 and n_in < dip_ratio * baseline
    if dipping:
        if not s.get("in_dip"):
            s["in_dip"] = True
            s["pre_dip"] = s.get("last_in_stock", [])
            log.warning("[%s] store looks closed/partial: %d in stock vs usual %d - "
                        "won't treat its return as a restock", name, n_in, baseline)
    else:
        hb = int(now // 3600)
        hours[hb] = max(hours.get(hb, 0), n_in)
        if s.get("in_dip"):
            s["in_dip"] = False
            s["dip_ended"] = now
            log.info("[%s] store back to normal (%d in stock)", name, n_in)
        s["last_in_stock"] = sorted(in_stock_now.keys())
    s["hourly"] = {str(h): n for h, n in hours.items()}
    s.pop("recent", None)
    pre_dip = set(s.get("pre_dip", [])) if (s.get("in_dip") or
                                             now - s.get("dip_ended", 0) < 1800) else set()
    if not pre_dip:
        s.pop("pre_dip", None)

    mass_return = sum(1 for k in in_stock_now
                      if cars.get(k) and not (cars[k].get("oos_at") and cars[k]["oos_at"] > cars[k].get("in_stock_at", 0))
                      and cars[k].get("in_stock_at") and now - cars[k]["in_stock_at"] > gone) >= 5
    if mass_return:
        log.info("[%s] many cars reappeared at once - store/page restored, not alerting those", name)

    out = []
    for k, p in prods.items():
        rec = cars.get(k)
        nm = p["name"]
        if k in in_stock_now:
            why, note = None, ""
            was_oos = rec and rec.get("oos_at") and rec["oos_at"] > rec.get("in_stock_at", 0)
            if rec is None:
                why, note = "new arrival", "STOCK-NEW"
            elif was_oos:
                mins = (now - rec["oos_at"]) / 60
                note = f"STOCK-BACK after {mins:.0f} min out of stock"
                if now - rec["oos_at"] >= min_oos:
                    why = "back in stock"
                else:
                    note += f" -> no alert (shorter than {min_oos / 60:.0f} min, treated as a flicker)"
            elif rec.get("in_stock_at") and now - rec["in_stock_at"] > 120:
                mins = (now - rec["in_stock_at"]) / 60
                note = f"STOCK-BACK after missing from the page for {mins:.0f} min"
                if now - rec["in_stock_at"] > gone and not mass_return:
                    why = "back in stock"
                elif mass_return:
                    note += " -> no alert (many cars reappeared at once: store/page restored)"
                else:
                    note += f" -> no alert (missing less than {gone / 60:.0f} min, treated as a page glitch)"
            if why == "back in stock" and k in pre_dip:
                why, note = None, note + " -> no alert (store reopening after a closure)"
            if why and warming:
                why, note = None, note + " -> no alert (still learning after start)"
            if why == "back in stock" and dipping:
                why, note = None, note + " -> no alert (store looks closed right now)"
            if why:
                out.append((p, why))
                note += " -> ALERT SENT"
            if note:
                log.info("[%s] %s: %s", name, note, nm)
            first = rec.get("first_seen", now) if rec else now
            cars[k] = {"name": nm, "in_stock_at": now, "oos_at": None, "first_seen": first}
        elif p["in_stock"] is False:
            rec = cars.setdefault(k, {"name": nm, "in_stock_at": 0, "oos_at": None,
                                      "first_seen": now})
            if not rec.get("oos_at") or rec.get("in_stock_at", 0) > rec["oos_at"]:
                rec["oos_at"] = now
                if rec.get("in_stock_at"):
                    log.info("[%s] STOCK-OUT (was in stock, now out of stock / coming soon): %s",
                             name, nm)
    return out


def _record_scan(cfg, state, name, prods, in_stock_now, send=True):
    """Persist snapshot/links/state and dispatch alerts for new or restocked cars."""
    if not prods:
        log.warning("[%s] got 0 results, ignoring this check", name)
        return []
    save_snapshot(name, prods)
    _save_blinkit_links(prods)
    push_snapshot(name, prods)
    new = decide_alerts(cfg, state, name, prods, in_stock_now, time.time())
    if new and send:
        lines = [f"- {p['name']} {p.get('price', '')} ({why})"
                 + (f"\n  {p['url']}" if p.get("url") else "")
                 for p, why in new][:15]
        title = f"Hot Wheels in stock on Blinkit at {name}! {len(new)} new"
        photo_url = next((p.get("image") for p, _ in new if p.get("image")), None)
        log.info("ALERT: %s\n%s", title, "\n".join(lines))
        send_alerts(cfg, title, lines + [BLINKIT + "/s/?q=hot%20wheels"], photo_url=photo_url)
    save_state(state)
    return new


async def watch_address(cfg, checker, state, addr, once, interval, jitter, start_delay):
    """Check one address forever (or once). Each address runs in parallel with the others."""
    name = addr["name"]
    failures = 0
    if not once and start_delay:
        await asyncio.sleep(start_delay)
    while True:
        t0 = time.time()
        try:
            prods = clean_products(cfg, await checker.check_address(addr))
            failures = 0
        except Exception as e:
            failures += 1
            log.error("[%s] check failed: %s", name, e)
            if failures == 10:
                send_alerts(cfg, f"Hot Wheels monitor: 10 checks in a row failed at {name}",
                            ["Blinkit may be blocking the monitor. Check the logs."], call=False)
            if once:
                return
            await asyncio.sleep(interval + random.uniform(0, jitter))
            continue

        in_stock_now = {k: p for k, p in prods.items()
                        if p["in_stock"] is True or (p["in_stock"] is None and not p.get("watched"))}
        log.info("[%s] %d Hot Wheels listed, %d in stock (%.1fs)",
                 name, len(prods), len(in_stock_now), time.time() - t0)
        if once:
            print("\n".join([f"== {name} =="] + [f"   {fmt(p)}" for p in
                             sorted(prods.values(), key=lambda x: x["name"])]))

        _record_scan(cfg, state, name, prods, in_stock_now, send=not once)
        if once:
            return
        await asyncio.sleep(max(0, interval - (time.time() - t0)) + random.uniform(0, jitter))


async def scan_address_once(cfg, addr, headless=True, dump=False):
    """Run one Blinkit scan for a single address and return normalized products."""
    checker = Checker(cfg, headless=headless, dump=dump)
    await checker.start()
    state = load_state()
    name = addr["name"]
    t0 = time.time()
    try:
        prods = clean_products(cfg, await checker.check_address(addr))
    finally:
        await checker.stop()

    in_stock_now = {k: p for k, p in prods.items()
                    if p["in_stock"] is True or (p["in_stock"] is None and not p.get("watched"))}
    log.info("[%s] %d Hot Wheels listed, %d in stock (%.1fs)",
             name, len(prods), len(in_stock_now), time.time() - t0)
    _record_scan(cfg, state, name, prods, in_stock_now, send=True)
    return prods


async def run(cfg, once=False, headless=True, dump=False):
    checker = Checker(cfg, headless=headless, dump=dump)
    await checker.start()
    state = load_state()
    interval = max(30, int(cfg.get("poll_interval_seconds", 45)))
    jitter = int(cfg.get("jitter_seconds", 10))
    addrs = cfg["addresses"]
    try:
        await asyncio.gather(*[
            watch_address(cfg, checker, state, a, once, interval, jitter, i * interval / len(addrs))
            for i, a in enumerate(addrs)])
    finally:
        await checker.stop()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--dump", action="store_true")
    ap.add_argument("--show", action="store_true", help="show the browser window")
    ap.add_argument("--test-alert", action="store_true")
    args = ap.parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(message)s",
        datefmt="%H:%M:%S",
        handlers=[
            logging.StreamHandler(),
            RotatingFileHandler(HERE / "monitor.log", maxBytes=2_000_000, backupCount=2, encoding="utf-8"),
        ],
    )
    cfg = load_config(require_addresses=not args.test_alert)
    if args.test_alert:
        send_alerts(cfg, "Test alert from your Hot Wheels monitor", ["If you got this, alerts work."],
                    respect_schedule=False)
        return
    asyncio.run(run(cfg, once=args.once, headless=not args.show, dump=args.dump))


if __name__ == "__main__":
    main()
