import hmac
import json
import os
import re
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
LOG_FILE = HERE / "monitor.log"
SNAPSHOT_FILE = HERE / "stock_snapshot.txt"
CONFIG_FILE = HERE / "config.yaml"
LINKS_FILE = HERE / "links.json"
ALERTS_CFG_PATH = HERE / "alerts_config.json"
PORT = int(os.environ.get("PORT", "8080"))


def load_cfg():
    env_yaml = os.environ.get("CONFIG_YAML")
    if env_yaml:
        return yaml.safe_load(env_yaml) or {}
    if CONFIG_FILE.exists():
        return yaml.safe_load(CONFIG_FILE.read_text(encoding="utf-8")) or {}
    return {}


def is_authorized(headers):
    """Require X-API-Key when API_KEY env var is set."""
    expected = os.environ.get("API_KEY") or ""
    if not expected:
        return True
    provided = headers.get("X-API-Key") or ""
    return hmac.compare_digest(provided, expected)


def allowed_origin(origin):
    raw = (os.environ.get("ALLOWED_ORIGINS") or "*").strip()
    if raw == "*":
        return "*"
    allowed = [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]
    if origin and origin.rstrip("/") in allowed:
        return origin
    return allowed[0] if allowed else ""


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
            "location": current_loc,
            "name": name,
            "price": price,
            "status": status,
        })
    return cars


def save_ingested_snapshot(payload):
    """Persist a snapshot pushed by a remote monitor.py instance."""
    location = str(payload.get("location") or "").strip()
    cars = payload.get("cars")
    if not location or not isinstance(cars, list):
        raise ValueError("payload requires non-empty 'location' and list 'cars'")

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

    new_lines = [f"== {location} =="]
    in_stock = 0
    for c in cars:
        name = str(c.get("name") or "").strip()
        if not name:
            continue
        status = str(c.get("status") or "UNKNOWN").upper()
        if status == "IN STOCK":
            in_stock += 1
        digits = re.sub(r"[^\d]", "", str(c.get("price") or "")) or "0"
        new_lines.append(f"   {name}  {digits}  [{status}]")
    sections[location] = new_lines

    tmp = SNAPSHOT_FILE.with_suffix(".tmp")
    tmp.write_text("\n".join("\n".join(v) for v in sections.values()) + "\n", encoding="utf-8")
    tmp.replace(SNAPSHOT_FILE)

    links = payload.get("links")
    if isinstance(links, dict) and links:
        existing = {}
        if LINKS_FILE.exists():
            try:
                existing = json.loads(LINKS_FILE.read_text(encoding="utf-8"))
            except Exception:
                existing = {}
        existing.update({str(k): str(v) for k, v in links.items() if k and v})
        LINKS_FILE.write_text(json.dumps(existing, indent=2), encoding="utf-8")

    ts = datetime.now().strftime("%H:%M:%S")
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(f"{ts} [{location}] {len(new_lines) - 1} Hot Wheels listed, {in_stock} in stock (ingested)\n")
    return {"location": location, "listed": len(new_lines) - 1, "in_stock": in_stock}


def parse_state():
    cfg = load_cfg()

    addresses = []
    for a in cfg.get("addresses", []):
        addresses.append({"name": a.get("name", "Unknown"), "listed": None, "in_stock": None, "last_seen": "", "store_state": "OFFLINE"})

    poll_interval = cfg.get("poll_interval_seconds", 45)
    watch_urls = cfg.get("watch_urls") or []
    watchlist = []
    for u in watch_urls:
        slug = u.split("/prn/")[1].split("/prid/")[0].replace("-", " ").title() if "/prn/" in u else u
        key = slug.lower().replace("hot wheels ", "").replace(" die cast car", "").replace(" 1 unit", "").replace(" 1 pc", "").strip()
        watchlist.append({"name": slug, "key": key, "url": u})

    log_lines = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines() if LOG_FILE.exists() else []
    snap_lines = SNAPSHOT_FILE.read_text(encoding="utf-8", errors="replace").splitlines() if SNAPSHOT_FILE.exists() else []

    snapshot_updated = ""
    if SNAPSHOT_FILE.exists():
        snapshot_updated = datetime.fromtimestamp(SNAPSHOT_FILE.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")

    cars = parse_snapshot(snap_lines)
    known = {a["name"].lower() for a in addresses}
    for c in cars:
        if c["location"].lower() not in known:
            known.add(c["location"].lower())
            addresses.append({"name": c["location"], "listed": None, "in_stock": None, "last_seen": "", "store_state": "OFFLINE"})

    addresses.sort(key=lambda a: 0 if a["name"].lower() == "home" else 1)
    status_order = {"IN STOCK": 0, "OUT OF STOCK": 1, "UNKNOWN": 2}
    cars.sort(key=lambda c: (0 if c["location"].lower() == "home" else 1, status_order.get(c["status"], 3), c["location"], c["name"]))

    for a in addresses:
        loc_cars = [c for c in cars if c["location"].lower() == a["name"].lower()]
        if loc_cars:
            a["listed"] = len(loc_cars)
            a["in_stock"] = sum(1 for c in loc_cars if c["status"] == "IN STOCK")

    for a in addresses:
        key = a["name"].lower()
        tag = f"[{key}]"
        loc_lines = [l.lower() for l in reversed(log_lines) if tag in l.lower()]
        if not loc_lines:
            a["store_state"] = "OPEN" if (a.get("listed") and a["listed"] > 0) else "OFFLINE"
            continue
        latest = loc_lines[0]
        if "browser has been closed" in latest or "target page, context or browser" in latest or "check failed" in latest:
            a["store_state"] = "OFFLINE"
            continue
        status_decided = None
        for l in loc_lines[:15]:
            if ("store looks closed/partial" in l) or ("not serviceable" in l) or ("currently unavailable in your area" in l) or ("0 hot wheels listed" in l) or ("0 listed" in l):
                status_decided = "CLOSED"
                break
            if ("store back to normal" in l) or re.search(r"\d+.*listed,\s*\d+\s+in stock", l):
                status_decided = "OPEN"
                break
        if status_decided:
            a["store_state"] = status_decided
        elif a.get("listed") and a["listed"] > 0:
            a["store_state"] = "OPEN"
        else:
            a["store_state"] = "OFFLINE"

    recently_added = []
    seen_recent = set()
    recent_pat = re.compile(r"(\d{2}:\d{2}:\d{2})\s+\[([^\]]+)\]\s+(STOCK-NEW|NEW|STOCK-BACK|ADDED).*?:\s*(.+)$", re.I)
    for line in reversed(log_lines):
        m = recent_pat.search(line.strip())
        if not m:
            continue
        ts, loc, kind, name = m.group(1), m.group(2).strip(), m.group(3).upper(), m.group(4).strip()
        key = (loc.lower(), name.lower())
        if key in seen_recent:
            continue
        seen_recent.add(key)
        recently_added.append({"time": ts, "location": loc, "type": kind, "name": name})
        if len(recently_added) >= 200:
            break

    _hw_pat = re.compile(r"(\d{2}:\d{2}:\d{2})\s+\[([^\]]+)\]\s+(\d+)\s+Hot Wheels listed,\s*(\d+)\s+in stock", re.I)
    _seen_counts = set()
    for _line in reversed(log_lines):
        _m = _hw_pat.search(_line)
        if not _m:
            continue
        _ts, _loc, _listed, _instock = _m.group(1), _m.group(2).strip().lower(), int(_m.group(3)), int(_m.group(4))
        if _loc in _seen_counts:
            continue
        _seen_counts.add(_loc)
        for _a in addresses:
            if _a["name"].strip().lower() == _loc:
                _a["listed"] = _listed
                _a["in_stock"] = _instock
                _a["last_seen"] = _ts
                if _a.get("store_state") == "OFFLINE":
                    _a["store_state"] = "OPEN"

    alerts = [
        l for l in log_lines
        if re.search(r"alert|restock|new arrival|back in stock|telegram|blocked|error|failed", l, re.I)
    ][-5000:][::-1]

    report_status = "Refreshed (LIVE)" if (log_lines or snap_lines) else "Closed / Idle"

    links_map = {}
    if LINKS_FILE.exists():
        try:
            links_map = json.loads(LINKS_FILE.read_text(encoding="utf-8"))
        except Exception:
            links_map = {}

    return {
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "snapshot_updated": snapshot_updated,
        "report_status": report_status,
        "poll_interval": poll_interval,
        "addresses": addresses,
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
    ALERTS_CFG_PATH.write_text(json.dumps(cur, indent=2), encoding="utf-8")
    return cur


class Handler(BaseHTTPRequestHandler):
    def _send_cors(self):
        origin = allowed_origin(self.headers.get("Origin"))
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, X-API-Key")

    def _send_json(self, status, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self._send_cors()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_OPTIONS(self):
        self.send_response(204)
        self._send_cors()
        self.end_headers()

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/health":
            self._send_json(200, {"ok": True})
            return
        if path == "/api/alerts_config":
            self._send_json(200, load_alerts_cfg())
            return
        if path in ("/banner.jpg", "/hotwheels.jpg"):
            img = HERE / "banner.jpg"
            if not img.exists():
                img = HERE / "hotwheels.jpg"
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
        if path == "/":
            self._send_json(200, {
                "ok": True,
                "service": "hotwheels-monitor-api",
                "endpoints": ["/health", "/api/status", "/api/alerts_config", "/api/snapshot", "/banner.jpg"],
            })
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        if path not in ("/api/alerts_config", "/api/snapshot"):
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
        if path == "/api/alerts_config":
            self._send_json(200, save_alerts_cfg(payload))
            return
        try:
            result = save_ingested_snapshot(payload)
        except ValueError as e:
            self._send_json(400, {"error": str(e)})
            return
        self._send_json(200, result)

    def log_message(self, format, *args):
        return


if __name__ == "__main__":
    print(f"API running on http://0.0.0.0:{PORT}")
    HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
