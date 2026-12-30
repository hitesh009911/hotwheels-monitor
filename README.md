# Hot Wheels Monitor

A local-first stock tracker and React dashboard for Hot Wheels collectors in India. One command starts **everything at once** — the Blinkit browser monitor, the multi-store collector scanner, the JSON API, and the React dashboard — at **http://127.0.0.1:8080**.

> Run it on your own home internet connection in India. Blinkit and several quick-commerce sites block cloud/datacenter servers.

## What It Tracks (11 Live Stores)

- **Quick Commerce (2):** Blinkit *(per saved `lat, lon` address via Playwright)*, BigBasket (`bbnow`, *default hub catalog*)
- **Collector & Diecast (7):** Mini Bees & Wheels, Toy Collectors India, FunCorp, The Peppy Store, Snooplay, KarzandDolls, Top Toys India
- **Retail (2):** FirstCry, Hamleys

Features:
- Save multiple Blinkit delivery addresses right inside the UI (`lat, lon` or full Google Maps URL).
- Auto-refreshes **Blinkit every 60s** and **all 10 online stores every 5 min**.
- Shows product thumbnails, prices, stock status, price-tier spread (`≤ ₹200` / `201–599` / `600+`), search, platform/status filters, sorting, and pagination (`20` per page).
- Sends optional **Telegram photo alerts** (and supports Twilio / CallMeBot WhatsApp) with a 10-minute startup warmup and quiet hours.

---

## Prerequisites

- **Python 3.10+** (`Add Python to PATH` checked on Windows)
- **Node.js 18+** (with `npm`)

---

## Quick Start (One Command)

Both launchers automatically create `config.yaml` (if missing), set up `venv`, install Python packages + Playwright Chromium, install `frontend/node_modules`, build the React UI, and start **monitor + API + dashboard together** at **http://127.0.0.1:8080**.

### Windows (PowerShell)
```powershell
git clone https://github.com/hitesh009911/hotwheels-monitor.git
cd hotwheels-monitor
.\start.ps1
```

### macOS / Linux
```bash
git clone https://github.com/hitesh009911/hotwheels-monitor.git
cd hotwheels-monitor
chmod +x run.sh
./run.sh
```

> On Linux servers/Raspberry Pi without a desktop environment, install Chromium system libraries once:
> `./venv/bin/python -m playwright install --with-deps chromium`

After startup, open **http://127.0.0.1:8080** in your browser. Press `Ctrl+C` in the terminal to stop everything.

---

## Add Your Delivery Address (Blinkit)

1. Open Google Maps and search your house or area.
   - **Desktop:** Right-click directly on your building → click the **first line** (`12.28858, 76.64815`) to copy.
   - **Mobile:** Press and hold on your building → copy the coordinates from the search bar.
2. In the dashboard, click **Add address**, enter a label (e.g. `Home` or `Office`), paste `lat, lon` (or a full Google Maps URL containing `@lat,lon`), and click **Save and scan**.

You can save multiple addresses (`Home`, `Office`, a friend's area) — each pin scans its own Blinkit dark store.

---

## Set Up Telegram Alerts (Free, ~2 Minutes)

1. Open **Telegram** and search for **`@BotFather`** *(verified blue checkmark)*.
2. Tap **Start** and send `/newbot`.
3. Choose a display name (e.g. `Hot Wheels Alert`) and a username ending in `bot` (e.g. `my_hw_alert_bot`).
4. Copy the **HTTP API token** BotFather sends you (looks like `7123456789:AAH...`).
5. Tap the `t.me/...` link BotFather gives you and press **Start** in your new bot's chat. *(Required — Telegram blocks bots from messaging you until you start the chat first.)*
6. Get your **`chat_id`**:
   - **Private alerts (just you):** search **`@userinfobot`** → tap **Start** → copy the numeric **`Id:`**.
   - **Friends group:** create a Telegram group, add your bot + friends, send `hi`, open `https://api.telegram.org/bot<YOUR_TOKEN>/getUpdates` in a browser, and copy the negative `"chat":{"id":-100...}` number.
7. Edit **`config.yaml`** *(gitignored — never commit your token)*:
   ```yaml
   alerts:
     telegram:
       enabled: true
       bot_token: "7123456789:AAHxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"
       chat_id: "987654321"
   ```
8. Verify delivery in PowerShell (or `./venv/bin/python` on macOS/Linux):
   ```powershell
   .\venv\Scripts\python.exe -X utf8 monitor.py --test-alert
   ```
   *(If you get `Test alert from your Hot Wheels monitor` in Telegram, alerts are ready. `--test-alert` bypasses quiet hours and works even when `addresses: []`.)*
9. Restart `.\start.ps1` (or `./run.sh`). Use **Alert settings** in the dashboard sidebar to toggle alerts on/off or set overnight quiet hours (e.g. `23:00` → `07:00`).

---

## Optional Settings & Env Vars

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `PORT` | `8080` | Port for the local dashboard & API |
| `HOST` | `127.0.0.1` | Bind address (`127.0.0.1` keeps it local to your PC) |
| `AUTO_SCAN` | `1` | Set to `0` to disable automatic background scanning |
| `STORES_AUTO_INTERVAL` | `300` | Seconds between online store scans (`min 60`) |
| `ALLOWED_ORIGINS` | localhost origins | Comma-separated CORS allowlist |

In `config.yaml`:
- `poll_interval_seconds` (default `60`, minimum `30`) — interval between Blinkit background scans.
- `only_if_name_has` — optional keyword filter (e.g. `["porsche", "ferrari", "skyline"]`).
- `watch_urls` — optional Blinkit product URLs pinned for direct tracking.

---

## Run Tests

```powershell
.\venv\Scripts\python.exe -X utf8 tests\test_backend.py
```

---

## Project Layout

- `web_dashboard.py` — local API server, static React host, single-worker Blinkit scan queue, and auto-scan scheduler
- `monitor.py` — Blinkit Playwright scraper, restock noise filters, and Telegram/WhatsApp alerts (`sendPhoto` with text fallback)
- `stores.py` — fast HTTP adapters for the 10 online/bbnow stores
- `frontend/` — Vite + React dashboard (`dist/` is built and served directly on `:8080`)
- `start.ps1` / `run.sh` — one-command setup and launch scripts
- `tests/test_backend.py` — unit checks for parsers, CRUD, CORS, alerts, and store normalizers
- `config.example.yaml` — template copied to `config.yaml` on first run

---

## Troubleshooting

- **First run takes a minute:** Downloading Chromium via Playwright and installing `frontend/node_modules` happens once.
- **No Telegram messages after startup:** Wait past the **10-minute initial learning window** — the monitor intentionally stays quiet for inventory that was already in stock when it started.
- **Blinkit returns `access denied`:** Slow down `poll_interval_seconds` and make sure you are not on a VPN or cloud server.
- **Stale UI after `git pull`:** `start.ps1` / `run.sh` auto-rebuild `frontend/dist` when files in `frontend/src` change; if needed, run `npm --prefix frontend run build`.
- **BigBasket (`bbnow`) location:** Without a BigBasket account cookie, `bbnow.bigbasket.com` reflects its default hub catalog — confirm availability at checkout after clicking through.
- **Security:** `config.yaml`, `addresses.json`, `snapshots.json`, `store_snapshots.json`, `state.json`, `links.json`, `alerts_config.json`, and `monitor.log` are all gitignored so personal coordinates and tokens never get committed.
