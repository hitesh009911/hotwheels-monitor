import asyncio
import hmac
import json
import mimetypes
import os
import queue
import re
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import yaml

import stores

HERE = Path(__file__).resolve().parent
LOG_FILE = HERE / "monitor.log"
SNAPSHOT_FILE = HERE / "stock_snapshot.txt"
SNAPSHOTS_JSON = HERE / "snapshots.json"
STORE_SNAPSHOTS_FILE = HERE / "store_snapshots.json"
ADDRESSES_FILE = HERE / "addresses.json"
CONFIG_FILE = HERE / "config.yaml"
LINKS_FILE = HERE / "links.json"
ALERTS_CFG_PATH = HERE / "alerts_config.json"
FRONTEND_DIST = HERE / "frontend" / "dist"
PORT = int(os.environ.get("PORT", "8080"))
SCAN_COOLDOWN_SECONDS = 30
STORES_AUTO_INTERVAL = int(os.environ.get("STORES_AUTO_INTERVAL", "300"))
AUTO_SCAN_ENABLED = os.environ.get("AUTO_SCAN", "1") != "0"

_STATE_LOCK = threading.Lock()
_STORE_SCAN_LOCK = threading.Lock()
_MONITOR_STATE_LOCK = threading.Lock()


def _atomic_write_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _slugify(text):
    slug = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return slug or "location"


def load_cfg():
    env_yaml = os.environ.get("CONFIG_YAML")
    if env_yaml:
        return yaml.safe_load(env_yaml) or {}
    if CONFIG_FILE.exists():
        return yaml.safe_load(CONFIG_FILE.read_text(encoding="utf-8")) or {}
    return {}


def parse_coordinates(raw):
    """Parse 'lat, lon' or a full Google Maps URL into validated coordinates."""
    s = str(raw or "").strip()
    if not s:
        raise ValueError("Enter latitude and longitude copied from Google Maps (e.g. 12.28858, 76.64815).")

    if re.search(r"(maps\.app\.goo\.gl|goo\.gl/maps)", s, re.I):
        raise ValueError("Short Google Maps links are not supported offline from Google Maps. Copy the numeric lat, lon pair instead.")

    lat = lon = None
    # Google Maps URL patterns: @lat,lon or ?q=lat,lon / ?ll=lat,lon / !3dlat!4dlon
    m = re.search(r"@(-?\d+\.\d+),(-?\d+\.\d+)", s)
    if not m:
        m = re.search(r"!3d(-?\d+\.\d+)!4d(-?\d+\.\d+)", s)
    if not m and ("http://" in s or "https://" in s):
        qs = parse_qs(urlparse(s).query)
        for key in ("q", "ll", "query", "center"):
            vals = qs.get(key) or []
            if vals:
                mq = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*[,\s]\s*(-?\d+(?:\.\d+)?)\s*$", vals[0])
                if mq:
                    m = mq
                    break
    if not m:
        m = re.match(r"^\s*(-?\d+(?:\.\d+)?)\s*[,\s]+\s*(-?\d+(?:\.\d+)?)\s*$", s)

    if not m:
        raise ValueError("Could not parse coordinates. Paste 'lat, lon' (e.g. 12.28858, 76.64815) or a full Google Maps URL containing @lat,lon.")

    lat, lon = float(m.group(1)), float(m.group(2))
    if not (-90 <= lat <= 90) or not (-180 <= lon <= 180):
        raise ValueError("Coordinates are out of range. Latitude must be -90..90 and longitude -180..180.")
    if lat == 0 and lon == 0:
        raise ValueError("Placeholder coordinates (0, 0) are not valid.")

    warning = ""
    if not (6 <= lat <= 38 and 68 <= lon <= 98):
        warning = "These coordinates look outside India. Check if latitude and longitude were swapped."
    return {"lat": round(lat, 6), "lon": round(lon, 6), "warning": warning}


def load_addresses():
    with _STATE_LOCK:
        if ADDRESSES_FILE.exists():
            try:
                data = json.loads(ADDRESSES_FILE.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    return data
            except Exception:
                return []

        # One-time seed from config.yaml so existing local setups appear immediately
        cfg = load_cfg()
        seeded = []
        used = set()
        for a in cfg.get("addresses") or []:
            try:
                lat = float(a.get("lat"))
                lon = float(a.get("lon") or a.get("lng"))
            except (TypeError, ValueError):
                continue
            if lat == 0 or lon == 0:
                continue
            name = str(a.get("name") or "Saved Location").strip()
            base = _slugify(name)
            aid = base
            n = 2
            while aid in used:
                aid = f"{base}-{n}"
                n += 1
            used.add(aid)
            seeded.append({
                "id": aid,
                "name": name,
                "lat": round(lat, 6),
                "lon": round(lon, 6),
                "platforms": ["blinkit"],
                "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "last_scanned_at": "",
                "scan_state": "idle",
                "last_error": "",
            })
        if seeded:
            _atomic_write_json(ADDRESSES_FILE, seeded)
        return seeded


def save_addresses(items):
    with _STATE_LOCK:
        _atomic_write_json(ADDRESSES_FILE, items)


def load_snapshots():
    with _STATE_LOCK:
        if not SNAPSHOTS_JSON.exists():
            return {}
        try:
            data = json.loads(SNAPSHOTS_JSON.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}


def save_snapshot_entry(address_id, entry):
    with _STATE_LOCK:
        cur = {}
        if SNAPSHOTS_JSON.exists():
            try:
                cur = json.loads(SNAPSHOTS_JSON.read_text(encoding="utf-8"))
            except Exception:
                cur = {}
        cur[address_id] = entry
        _atomic_write_json(SNAPSHOTS_JSON, cur)


def delete_snapshot_entry(address_id):
    with _STATE_LOCK:
        if not SNAPSHOTS_JSON.exists():
            return
        try:
            cur = json.loads(SNAPSHOTS_JSON.read_text(encoding="utf-8"))
        except Exception:
            return
        if address_id in cur:
            cur.pop(address_id, None)
            _atomic_write_json(SNAPSHOTS_JSON, cur)


def update_address_status(address_id, **fields):
    with _STATE_LOCK:
        if not ADDRESSES_FILE.exists():
            return
        try:
            items = json.loads(ADDRESSES_FILE.read_text(encoding="utf-8"))
        except Exception:
            return
        changed = False
        for item in items:
            if item.get("id") == address_id:
                item.update(fields)
                changed = True
                break
        if changed:
            _atomic_write_json(ADDRESSES_FILE, items)


def add_address(name, coords_raw):
    clean_name = str(name or "").strip()
    if not clean_name:
        raise ValueError("Enter a label for this address (e.g. Home or Office).")
    parsed = parse_coordinates(coords_raw)

    items = load_addresses()
    used = {a["id"] for a in items}
    base = _slugify(clean_name)
    aid = base
    n = 2
    while aid in used:
        aid = f"{base}-{n}"
        n += 1

    entry = {
        "id": aid,
        "name": clean_name,
        "lat": parsed["lat"],
        "lon": parsed["lon"],
        "platforms": ["blinkit"],
        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "last_scanned_at": "",
        "scan_state": "idle",
        "last_error": "",
    }
    items.append(entry)
    save_addresses(items)
    return entry, parsed["warning"]


def _remove_legacy_snapshot_section(name):
    """Remove a deleted location's section from legacy stock_snapshot.txt."""
    if not name or not SNAPSHOT_FILE.exists():
        return
    target = name.strip().lower()
    sections = []
    cur_name = None
    cur_lines = []
    for line in SNAPSHOT_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if s.startswith("==") and s.endswith("=="):
            if cur_name is not None and cur_name.lower() != target:
                sections.append("\n".join(cur_lines))
            cur_name = s.strip("= ").strip()
            cur_lines = [line]
        elif cur_name is not None:
            cur_lines.append(line)
    if cur_name is not None and cur_name.lower() != target:
        sections.append("\n".join(cur_lines))
    tmp = SNAPSHOT_FILE.with_suffix(".tmp")
    tmp.write_text(("\n".join(sections) + "\n") if sections else "", encoding="utf-8")
    tmp.replace(SNAPSHOT_FILE)


def delete_address(address_id):
    items = load_addresses()
    removed = next((a for a in items if a.get("id") == address_id), None)
    if not removed:
        return False
    remaining = [a for a in items if a.get("id") != address_id]
    save_addresses(remaining)
    delete_snapshot_entry(address_id)
    _remove_legacy_snapshot_section(removed.get("name"))
    return True


def load_store_snapshots():
    with _STATE_LOCK:
        if not STORE_SNAPSHOTS_FILE.exists():
            return {}
        try:
            data = json.loads(STORE_SNAPSHOTS_FILE.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}


def save_store_results(results):
    with _STATE_LOCK:
        cur = {}
        if STORE_SNAPSHOTS_FILE.exists():
            try:
                cur = json.loads(STORE_SNAPSHOTS_FILE.read_text(encoding="utf-8"))
            except Exception:
                cur = {}
        for res in results:
            cur[res["id"]] = res
        _atomic_write_json(STORE_SNAPSHOTS_FILE, cur)
    return cur


def run_store_scan_and_alert(store_ids=None):
    """Scan online stores, persist snapshots/links, log drops, and send alerts."""
    if not _STORE_SCAN_LOCK.acquire(blocking=False):
        return None
    try:
        results = stores.scan_collector_stores(store_ids)
        save_store_results(results)
        new_links = {c["name"]: c["url"] for r in results for c in r.get("cars", []) if c.get("url")}
        _merge_links(new_links)
        alerts_sent = 0
        cfg = load_cfg()
        alerts_on = any((cfg.get("alerts") or {}).get(ch, {}).get("enabled") for ch in ("telegram", "twilio", "callmebot"))
        if alerts_on:
            import monitor
            with _MONITOR_STATE_LOCK:
                state = monitor.load_state()
                now_ts = time.time()
                ts = datetime.now().strftime("%H:%M:%S")
                for r in results:
                    if not r.get("ok") or not r.get("cars"):
                        continue
                    prods = {
                        c["name"].strip().lower(): {
                            "name": c["name"],
                            "price": c.get("price") or "",
                            "in_stock": True if c.get("status") == "IN STOCK" else (False if c.get("status") == "OUT OF STOCK" else None),
                            "url": c.get("url") or "",
                            "image": c.get("image") or "",
                        }
                        for c in r["cars"]
                    }
                    in_stock_now = {k: p for k, p in prods.items() if p["in_stock"] is True}
                    new = monitor.decide_alerts(cfg, state, f"store:{r['id']}", prods, in_stock_now, now_ts)
                    if new:
                        for p, why in new:
                            kind = "STOCK-NEW" if why == "new arrival" else "STOCK-BACK"
                            _append_log(f"{ts} [{r['name']}] {kind}: {p['name']}")
                        lines = [
                            f"- {p['name']} {p.get('price', '')} ({why})"
                            + (f"\n  {p['url']}" if p.get("url") else "")
                            for p, why in new
                        ][:15]
                        title = f"Hot Wheels in stock on {r['name']}! {len(new)} new"
                        photo_url = next((p.get("image") for p, _ in new if p.get("image")), None)
                        if monitor.send_alerts(cfg, title, lines, call=False, photo_url=photo_url):
                            alerts_sent += 1
                monitor.save_state(state)
        return {
            "stores": [{k: v for k, v in r.items() if k != "cars"} for r in results],
            "total_cars": sum(r.get("listed", 0) for r in results),
            "total_in_stock": sum(r.get("in_stock", 0) for r in results),
            "alerts_sent": alerts_sent,
        }
    finally:
        _STORE_SCAN_LOCK.release()


def start_auto_scheduler():
    """Background loop that keeps Blinkit addresses and online stores refreshed."""
    if not AUTO_SCAN_ENABLED:
        return

    def _loop():
        next_blinkit = 5.0
        next_stores = 15.0
        while True:
            now = time.time()
            cfg = load_cfg()
            blinkit_interval = max(60, int(cfg.get("poll_interval_seconds", 60)))
            if now >= next_blinkit:
                ids = [a["id"] for a in load_addresses()]
                if ids:
                    SCAN_WORKER.enqueue(ids, bypass_cooldown=False)
                next_blinkit = now + blinkit_interval
            if now >= next_stores:
                try:
                    run_store_scan_and_alert()
                except Exception as e:
                    _append_log(f"{datetime.now().strftime('%H:%M:%S')} [stores] auto-scan failed: {e}")
                next_stores = now + max(60, STORES_AUTO_INTERVAL)
            time.sleep(5)

    threading.Thread(target=_loop, name="auto-scan-scheduler", daemon=True).start()


def _merge_links(new_links):
    if not new_links:
        return
    with _STATE_LOCK:
        existing = {}
        if LINKS_FILE.exists():
            try:
                existing = json.loads(LINKS_FILE.read_text(encoding="utf-8"))
            except Exception:
                existing = {}
        existing.update({str(k): str(v) for k, v in new_links.items() if k and v})
        _atomic_write_json(LINKS_FILE, existing)


def _append_log(line):
    with _STATE_LOCK:
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(line.rstrip() + "\n")


class ScanWorker:
    """Single background thread running Playwright scans sequentially."""

    def __init__(self):
        self._q = queue.Queue()
        self._pending = set()
        self._last_run = {}
        self._current = None
        self._lock = threading.Lock()
        self._started = False

    def start(self):
        with self._lock:
            if self._started:
                return
            self._started = True
            t = threading.Thread(target=self._loop, name="blinkit-scan-worker", daemon=True)
            t.start()

    def enqueue(self, address_ids, bypass_cooldown=False):
        self.start()
        now = time.time()
        queued = []
        skipped_cooldown = []
        with self._lock:
            for aid in address_ids:
                if aid == self._current or aid in self._pending:
                    continue
                last = self._last_run.get(aid, 0)
                if not bypass_cooldown and (now - last) < SCAN_COOLDOWN_SECONDS:
                    skipped_cooldown.append(aid)
                    continue
                self._pending.add(aid)
                self._q.put(aid)
                queued.append(aid)
                update_address_status(aid, scan_state="queued", last_error="")
        return queued, skipped_cooldown

    def current_id(self):
        with self._lock:
            return self._current

    def _build_scan_cfg(self):
        cfg = load_cfg()
        return {
            "search_queries": cfg.get("search_queries") or ["hot wheels"],
            "must_contain": cfg.get("must_contain") or ["hot wheels", "hotwheels"],
            "only_if_name_has": cfg.get("only_if_name_has") or [],
            "watch_urls": cfg.get("watch_urls") or [],
            "alerts": cfg.get("alerts") or {"telegram": {"enabled": False}},
            "poll_interval_seconds": cfg.get("poll_interval_seconds", 45),
            "jitter_seconds": cfg.get("jitter_seconds", 10),
            "gone_minutes": cfg.get("gone_minutes", 180),
            "warmup_minutes": cfg.get("warmup_minutes", 10),
            "min_out_of_stock_minutes": cfg.get("min_out_of_stock_minutes", 15),
            "store_dip_ratio": cfg.get("store_dip_ratio", 0.6),
            "addresses": [{"name": a["name"], "lat": a["lat"], "lon": a["lon"]} for a in load_addresses()],
        }

    def _loop(self):
        import logging
        from logging.handlers import RotatingFileHandler
        import monitor

        if not monitor.log.handlers:
            h = RotatingFileHandler(LOG_FILE, maxBytes=2_000_000, backupCount=2, encoding="utf-8")
            h.setFormatter(logging.Formatter("%(asctime)s %(message)s", datefmt="%H:%M:%S"))
            monitor.log.addHandler(h)
            monitor.log.setLevel(logging.INFO)

        while True:
            aid = self._q.get()
            with self._lock:
                self._pending.discard(aid)
                self._current = aid

            addr = next((a for a in load_addresses() if a.get("id") == aid), None)
            if not addr:
                with self._lock:
                    self._current = None
                continue

            update_address_status(aid, scan_state="scanning", last_error="")
            ts = datetime.now().strftime("%H:%M:%S")
            now_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            try:
                cfg = self._build_scan_cfg()
                with _MONITOR_STATE_LOCK:
                    prods = asyncio.run(monitor.scan_address_once(cfg, addr, headless=True))
                cars = []
                new_links = {}
                in_stock = 0
                for p in sorted(prods.values(), key=lambda x: x["name"]):
                    st = {True: "IN STOCK", False: "OUT OF STOCK", None: "UNKNOWN"}[p["in_stock"]]
                    if st == "IN STOCK":
                        in_stock += 1
                    digits = re.sub(r"[^\d]", "", str(p.get("price") or ""))
                    price = f"₹{digits}" if digits and digits != "0" else "—"
                    url = p.get("url") or ""
                    if url:
                        new_links[p["name"]] = url
                    cars.append({
                        "platform": "blinkit",
                        "id": str(p.get("id") or ""),
                        "name": p["name"],
                        "price": price,
                        "status": st,
                        "url": url,
                        "image": p.get("image") or "",
                    })

                _merge_links(new_links)
                store_state = "OPEN" if cars else "CLOSED"
                save_snapshot_entry(aid, {
                    "location": addr["name"],
                    "updated_at": now_iso,
                    "store_state": store_state,
                    "cars": cars,
                })
                _append_log(f"{ts} [{addr['name']}] {len(cars)} Hot Wheels listed, {in_stock} in stock (local scan)")
                update_address_status(aid, scan_state="idle", last_scanned_at=now_iso, last_error="")
            except Exception as e:
                err_msg = str(e)
                _append_log(f"{ts} [{addr['name']}] check failed: {err_msg}")
                update_address_status(aid, scan_state="error", last_error=err_msg)
            finally:
                with self._lock:
                    self._last_run[aid] = time.time()
                    self._current = None


SCAN_WORKER = ScanWorker()


def is_authorized(headers):
    """Require X-API-Key when API_KEY env var is set."""
    expected = os.environ.get("API_KEY") or ""
    if not expected:
        return True
    provided = headers.get("X-API-Key") or ""
    return hmac.compare_digest(provided, expected)


DEFAULT_LOCAL_ORIGINS = "http://127.0.0.1:8080,http://localhost:8080,http://localhost:5173"


def allowed_origin(origin):
    raw = (os.environ.get("ALLOWED_ORIGINS") or DEFAULT_LOCAL_ORIGINS).strip()
    if raw == "*":
        return "*"
    allowed = [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]
    if origin and origin.rstrip("/") in allowed:
        return origin
    return ""


def parse_snapshot(lines):
    cars = []
    current_loc = None
    for line in lines:
        s = line.strip()
        if not s:
            continue
        if s.startswith("==") and s.endswith("=="):
            current_loc = s.strip("= ").strip()
            continue
        if not current_loc or "[" not in s or "]" not in s:
            continue
        left, rest = s.rsplit("[", 1)
        status_raw = rest.split("]", 1)[0].strip().upper()
        if status_raw == "IN STOCK":
            status = "IN STOCK"
        elif "OUT" in status_raw:
            status = "OUT OF STOCK"
        elif "UNKNOWN" in status_raw:
            status = "UNKNOWN"
        else:
            continue
        parts = left.strip().rsplit(None, 1)
        name = left.strip()
        price = "—"
        if len(parts) == 2 and re.match(r"^₹?[\d,]+$", parts[1]):
            name = parts[0].strip()
            raw_p = parts[1].replace("₹", "").replace(",", "")
            price = f"₹{raw_p}" if raw_p and raw_p != "0" else "—"
        if name.lower() in ("oops!", ""):
            continue
        cars.append({
            "platform": "blinkit",
            "location": current_loc,
            "name": name,
            "price": price,
            "status": status,
            "url": "",
        })
    return cars


def save_ingested_snapshot(payload):
    """Persist a snapshot pushed via POST /api/snapshot."""
    location = str(payload.get("location") or "").strip()
    cars = payload.get("cars")
    if not location or not isinstance(cars, list):
        raise ValueError("payload requires non-empty 'location' and list 'cars'")

    aid = _slugify(location)
    normalized = []
    in_stock = 0
    for c in cars:
        name = str(c.get("name") or "").strip()
        if not name:
            continue
        status = str(c.get("status") or "UNKNOWN").upper()
        if status == "IN STOCK":
            in_stock += 1
        digits = re.sub(r"[^\d]", "", str(c.get("price") or ""))
        price = f"₹{digits}" if digits and digits != "0" else "—"
        normalized.append({
            "platform": str(c.get("platform") or "blinkit"),
            "id": str(c.get("id") or ""),
            "name": name,
            "price": price,
            "status": status,
            "url": str(c.get("url") or ""),
        })

    now_iso = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    save_snapshot_entry(aid, {
        "location": location,
        "updated_at": now_iso,
        "store_state": "OPEN" if normalized else "CLOSED",
        "cars": normalized,
    })
    _merge_links(payload.get("links") or {})
    ts = datetime.now().strftime("%H:%M:%S")
    _append_log(f"{ts} [{location}] {len(normalized)} Hot Wheels listed, {in_stock} in stock (ingested)")
    return {"location": location, "listed": len(normalized), "in_stock": in_stock}


def parse_state():
    cfg = load_cfg()
    saved_addresses = load_addresses()
    snapshots = load_snapshots()

    links_map = {}
    if LINKS_FILE.exists():
        try:
            links_map = json.loads(LINKS_FILE.read_text(encoding="utf-8"))
        except Exception:
            links_map = {}

    log_lines = (
        LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()[-500:]
        if LOG_FILE.exists() else []
    )
    legacy_cars = []
    if SNAPSHOT_FILE.exists():
        legacy_cars = parse_snapshot(SNAPSHOT_FILE.read_text(encoding="utf-8", errors="replace").splitlines())

    addresses = []
    cars = []
    latest_snapshot_at = ""
    covered_names = set()

    for a in saved_addresses:
        aid = a["id"]
        name = a["name"]
        snap = snapshots.get(aid)
        if snap and isinstance(snap.get("cars"), list):
            loc_cars = []
            for c in snap["cars"]:
                url = c.get("url") or links_map.get(c.get("name", ""), "")
                loc_cars.append({
                    "platform": c.get("platform") or "blinkit",
                    "location": name,
                    "location_id": aid,
                    "name": c["name"],
                    "price": c.get("price") or "—",
                    "status": c.get("status") or "UNKNOWN",
                    "url": url,
                    "image": c.get("image") or "",
                })
            updated = snap.get("updated_at") or a.get("last_scanned_at") or ""
            store_state = snap.get("store_state") or ("OPEN" if loc_cars else "CLOSED")
            covered_names.add(name.lower())
        else:
            loc_cars = [
                {**c, "location": name, "location_id": aid, "url": links_map.get(c["name"], "")}
                for c in legacy_cars if c["location"].lower() == name.lower()
            ]
            updated = a.get("last_scanned_at") or ""
            store_state = "OPEN" if loc_cars else "OFFLINE"
            if loc_cars:
                covered_names.add(name.lower())

        if updated and updated > latest_snapshot_at:
            latest_snapshot_at = updated

        listed = len(loc_cars) if (snap or loc_cars) else None
        in_stock = sum(1 for c in loc_cars if c["status"] == "IN STOCK") if (snap or loc_cars) else None
        cars.extend(loc_cars)

        addresses.append({
            "id": aid,
            "name": name,
            "lat": a["lat"],
            "lon": a["lon"],
            "platforms": a.get("platforms") or ["blinkit"],
            "listed": listed,
            "in_stock": in_stock,
            "last_seen": updated[11:19] if len(updated) >= 19 else updated,
            "last_scanned_at": updated,
            "scan_state": a.get("scan_state") or "idle",
            "last_error": a.get("last_error") or "",
            "store_state": store_state,
        })

    # Surface any extra locations pushed via legacy stock_snapshot.txt only when still saved
    saved_names = {a["name"].lower() for a in saved_addresses}
    allowed_recent_names = saved_names | {s["name"].lower() for s in stores.COLLECTOR_STORES}
    for c in legacy_cars:
        if c["location"].lower() not in covered_names and c["location"].lower() in saved_names:
            c["url"] = links_map.get(c["name"], "")
            cars.append(c)

    # Merge nationwide collector store snapshots
    store_snaps = load_store_snapshots()
    online_stores = []
    for sdef in stores.COLLECTOR_STORES:
        sid = sdef["id"]
        snap = store_snaps.get(sid) or {}
        store_cars = snap.get("cars") if isinstance(snap.get("cars"), list) else []
        for c in store_cars:
            cars.append({
                "platform": sid,
                "platform_name": sdef["name"],
                "category": sdef["category"],
                "location": c.get("location") or "Pan-India",
                "location_id": sid,
                "name": c["name"],
                "price": c.get("price") or "—",
                "status": c.get("status") or "UNKNOWN",
                "url": c.get("url") or "",
                "image": c.get("image") or "",
            })
        updated = snap.get("updated_at") or ""
        if updated and updated > latest_snapshot_at:
            latest_snapshot_at = updated
        online_stores.append({
            "id": sid,
            "name": sdef["name"],
            "category": sdef["category"],
            "listed": len(store_cars) if snap else None,
            "in_stock": sum(1 for c in store_cars if c.get("status") == "IN STOCK") if snap else None,
            "last_scanned_at": updated,
            "last_seen": updated[11:19] if len(updated) >= 19 else updated,
            "ok": bool(snap.get("ok", True)) if snap else None,
            "last_error": snap.get("error") or "",
        })

    if not latest_snapshot_at and SNAPSHOT_FILE.exists():
        latest_snapshot_at = datetime.fromtimestamp(SNAPSHOT_FILE.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")

    status_order = {"IN STOCK": 0, "OUT OF STOCK": 1, "UNKNOWN": 2}
    cars.sort(key=lambda c: (status_order.get(c["status"], 3), c["location"], c["name"]))

    recently_added = []
    seen_recent = set()
    recent_pat = re.compile(r"(\d{2}:\d{2}:\d{2})\s+\[([^\]]+)\]\s+(STOCK-NEW|NEW|STOCK-BACK|ADDED).*?:\s*(.+)$", re.I)
    for line in reversed(log_lines):
        m = recent_pat.search(line.strip())
        if not m:
            continue
        ts, loc, kind, name = m.group(1), m.group(2).strip(), m.group(3).upper(), m.group(4).strip()
        if loc.lower() not in allowed_recent_names:
            continue
        key = (loc.lower(), name.lower())
        if key in seen_recent:
            continue
        seen_recent.add(key)
        recently_added.append({"time": ts, "location": loc, "type": kind, "name": name})
        if len(recently_added) >= 200:
            break

    watchlist = []
    for u in cfg.get("watch_urls") or []:
        slug = u.split("/prn/")[1].split("/prid/")[0].replace("-", " ").title() if "/prn/" in u else u
        key = slug.lower().replace("hot wheels ", "").replace(" die cast car", "").replace(" 1 unit", "").replace(" 1 pc", "").strip()
        watchlist.append({"name": slug, "key": key, "url": u})

    alerts = [
        l for l in log_lines
        if re.search(r"alert|restock|new arrival|back in stock|telegram|blocked|error|failed", l, re.I)
    ][-50:][::-1]

    scanning_id = SCAN_WORKER.current_id()
    report_status = "Scanning..." if scanning_id else ("Refreshed (LIVE)" if (cars or log_lines) else "Closed / Idle")

    return {
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "snapshot_updated": latest_snapshot_at,
        "report_status": report_status,
        "scanning_id": scanning_id,
        "poll_interval": cfg.get("poll_interval_seconds", 45),
        "addresses": addresses,
        "stores": online_stores,
        "links": links_map,
        "watchlist": watchlist,
        "recently_added": recently_added,
        "cars": cars,
        "alerts": alerts,
    }


def load_alerts_cfg():
    default = {"enabled": True, "schedule_enabled": False, "sleep_from": "23:00", "sleep_to": "07:00"}
    if not ALERTS_CFG_PATH.exists():
        return default
    try:
        data = json.loads(ALERTS_CFG_PATH.read_text(encoding="utf-8"))
        default.update(data)
        return default
    except Exception:
        return default


def save_alerts_cfg(payload):
    cur = load_alerts_cfg()
    cur["enabled"] = bool(payload.get("enabled", cur["enabled"]))
    cur["schedule_enabled"] = bool(payload.get("schedule_enabled", cur["schedule_enabled"]))
    cur["sleep_from"] = str(payload.get("sleep_from", cur["sleep_from"]))[:5]
    cur["sleep_to"] = str(payload.get("sleep_to", cur["sleep_to"]))[:5]
    _atomic_write_json(ALERTS_CFG_PATH, cur)
    return cur


class Handler(BaseHTTPRequestHandler):
    def _send_cors(self):
        origin = allowed_origin(self.headers.get("Origin"))
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-API-Key")

    def _send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b"{}"
        return json.loads(raw.decode("utf-8"))

    def _serve_static(self, path):
        if not FRONTEND_DIST.exists():
            return False
        root = FRONTEND_DIST.resolve()
        rel = "index.html" if path == "/" else path.lstrip("/")
        target = (root / rel).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            return False
        mime, _ = mimetypes.guess_type(str(target))
        data = target.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mime or "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)
        return True

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors()
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/health":
            self._send_json(200, {"ok": True})
            return
        if path == "/api/addresses":
            self._send_json(200, {"addresses": load_addresses()})
            return
        if path == "/api/alerts_config":
            self._send_json(200, load_alerts_cfg())
            return
        if path in ("/banner.jpg", "/hotwheels.jpg"):
            img = FRONTEND_DIST / "banner.jpg"
            if not img.exists():
                img = HERE / "frontend" / "public" / "banner.jpg"
            if img.exists():
                data = img.read_bytes()
                self.send_response(200)
                self._send_cors()
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            else:
                self._send_json(404, {"error": "not found"})
            return
        if path == "/api/status":
            self._send_json(200, parse_state())
            return
        if self._serve_static(path):
            return
        if path == "/":
            self._send_json(200, {
                "ok": True,
                "service": "hotwheels-monitor-api",
                "endpoints": ["/health", "/api/status", "/api/addresses", "/api/scan", "/api/scan-stores", "/api/alerts_config", "/api/snapshot", "/banner.jpg"],
            })
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path not in ("/api/addresses", "/api/scan", "/api/scan-stores", "/api/alerts_config", "/api/snapshot"):
            self._send_json(404, {"error": "not found"})
            return
        if not is_authorized(self.headers):
            self._send_json(401, {"error": "unauthorized"})
            return
        try:
            payload = self._read_json()
        except Exception:
            self._send_json(400, {"error": "invalid json"})
            return

        if path == "/api/scan-stores":
            store_ids = payload.get("store_ids") if isinstance(payload.get("store_ids"), list) else None
            out = run_store_scan_and_alert(store_ids)
            if out is None:
                self._send_json(409, {"error": "Online store scan already in progress"})
                return
            self._send_json(200, out)
            return

        if path == "/api/addresses":
            try:
                entry, warning = add_address(payload.get("name"), payload.get("coords"))
            except ValueError as e:
                self._send_json(400, {"error": str(e)})
                return
            scan_now = bool(payload.get("scan_now", True))
            queued = []
            if scan_now:
                queued, _ = SCAN_WORKER.enqueue([entry["id"]], bypass_cooldown=True)
            self._send_json(201, {"address": entry, "warning": warning, "queued": queued})
            return

        if path == "/api/scan":
            aid = str(payload.get("address_id") or "").strip()
            all_ids = [a["id"] for a in load_addresses()]
            if aid:
                if aid not in all_ids:
                    self._send_json(404, {"error": f"address '{aid}' not found"})
                    return
                targets = [aid]
            else:
                targets = all_ids
            queued, skipped = SCAN_WORKER.enqueue(targets, bypass_cooldown=False)
            self._send_json(202, {"queued": queued, "skipped_cooldown": skipped})
            return

        if path == "/api/alerts_config":
            self._send_json(200, save_alerts_cfg(payload))
            return

        try:
            result = save_ingested_snapshot(payload)
        except ValueError as e:
            self._send_json(400, {"error": str(e)})
            return
        self._send_json(200, result)

    def do_DELETE(self):
        path = self.path.split("?", 1)[0]
        if not path.startswith("/api/addresses/"):
            self._send_json(404, {"error": "not found"})
            return
        if not is_authorized(self.headers):
            self._send_json(401, {"error": "unauthorized"})
            return
        aid = unquote(path[len("/api/addresses/"):]).strip("/")
        if not aid or not delete_address(aid):
            self._send_json(404, {"error": "address not found"})
            return
        self._send_json(200, {"deleted": aid})

    def log_message(self, format, *args):
        return


if __name__ == "__main__":
    host = os.environ.get("HOST", "127.0.0.1")
    start_auto_scheduler()
    print(f"Hot Wheels Monitor running at http://{host}:{PORT} (auto-scan={'on' if AUTO_SCAN_ENABLED else 'off'})")
    ThreadingHTTPServer((host, PORT), Handler).serve_forever()
