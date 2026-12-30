# Blinkit Hot Wheels Monitor & Live Dashboard

A self-hosted stock monitor and local web dashboard built for genuine Hot Wheels collectors in India. It watches Blinkit dark stores across your chosen delivery addresses, logs new arrivals and restocks, displays everything in a clean browser dashboard, and sends instant **Telegram notifications** when a die-cast car drops or returns to stock.

> **Run this on a home internet connection in India** (Mac mini, laptop, desktop PC, or Raspberry Pi). Cloud servers, VPS providers, and VPNs are generally blocked by Blinkit.  
> For personal collector use only. Keep `poll_interval_seconds` at **45 seconds or higher** so you don't hammer Blinkit's servers or get your home IP temporarily restricted.

---

## Key Features

* **Multi-location tracking:** Monitor multiple Blinkit delivery coordinates simultaneously (about once a minute, 24/7).
* **Live local web dashboard (`web_dashboard.py`):** View all monitored locations in one grid, see `LIVE` refresh status, filter available stock by location/price/status, browse direct Blinkit search links, and check the **Recently Added Hot Wheels** log.
* **Smart restock filtering:** Reduces noise by ignoring initial startup inventory, brief cart-hold flickers, store close/reopen cycles, and sudden mass glitches.
* **Instant Telegram alerts:** Sends formatted messages with car names, prices, and direct links, with support for quiet hours so you aren't spammed overnight.
* **Optional watchlist URLs:** Pin specific Blinkit product pages to track alongside general Hot Wheels search results.

---

## Configuration Checklist (`config.yaml`)

All personal settings live inside `config.yaml`. Copy the template and replace every placeholder marked `# <-- CHANGE`:

| Setting | Location in `config.yaml` | How to Get It |
| :--- | :--- | :--- |
| **Delivery location(s)** | `addresses:` → `name`, `lat`, `lon` | Open Google Maps → right-click your area/building → click the coordinates at the top to copy `lat, lon` (on mobile: long-press the pin). |
| **Telegram Bot Token** | `alerts:` → `telegram:` → `bot_token` | Created via **@BotFather** on Telegram (see Step 3 below). |
| **Telegram Chat ID** | `alerts:` → `telegram:` → `chat_id` | Retrieved via **@userinfobot** on Telegram (see Step 3 below). |
| **Specific cars (optional)** | `watch_urls:` | Open the Hot Wheels listing on `blinkit.com` and copy the full URL from your address bar. |
| **Polling interval (optional)** | `poll_interval_seconds` | Defaults to `45` seconds. Avoid setting this below `30`. |

> **Security Note:** Never share, screenshot, or commit your live `config.yaml` to GitHub—it contains your delivery coordinates and private Telegram bot token.

---

## Setup Guide

### Step 1: Clone the repository & install dependencies

#### macOS / Linux (Ubuntu or Raspberry Pi OS)
```bash
git clone [https://github.com/Simablionet/blinkit-hw-monitor.git](https://github.com/Simablionet/blinkit-hw-monitor.git)
cd blinkit-hw-monitor

# (Linux/Ubuntu only, if python3-venv isn't installed yet)
# sudo apt install -y python3-venv

python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium

On Linux servers/Raspberry Pi without a desktop environment, run python -m playwright install --with-deps chromium to install headless browser system libraries as well.)

Windows (PowerShell)
Install Python 3.10+ from python.org (make sure "Add Python to PATH" is checked during installation), then run:

git clone [https://github.com/Simablionet/blinkit-hw-monitor.git](https://github.com/Simablionet/blinkit-hw-monitor.git)
cd blinkit-hw-monitor
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install chromium


Step 2: Create your config.yaml
Copy the example config and edit it with your locations and Telegram details:


# macOS / Linux
cp config.example.yaml config.yaml
nano config.yaml

# Windows (PowerShell)
copy config.example.yaml config.yaml
notepad config.yaml


Fill in every line marked # <-- CHANGE. Make sure to preserve YAML indentation using spaces, not tabs.

Step 3: Set up Telegram alerts (free, ~5 minutes)
Install Telegram on your phone and create an account if you don't have one.

Search for @BotFather (verified blue tick) → tap Start → send /newbot.

Follow the prompts to pick a display name and a username ending in bot. BotFather will return an HTTP API token (for example, 7123456789:AAH...). Paste that into bot_token inside config.yaml.

Tap the t.me/... link BotFather gives you to open your new bot chat, then press Start. (Telegram requires this before your bot is allowed to message you.)

Search for @userinfobot → tap Start. Copy the numeric ID shown next to Id: and paste it into chat_id inside config.yaml.

Optional tip: Inside your bot's Telegram chat, tap the bot name → Notifications and assign a distinct custom alert tone so restock pings stand out.

Step 4: Verify everything works
With your virtual environment active, run a quick alert test and a single stock scan:


# Verify Telegram delivery
python monitor.py --test-alert

# Run one scan across all configured locations
python monitor.py --once

If --test-alert delivers a message to your Telegram and --once prints Hot Wheels listings marked [IN STOCK] or [out of stock], your setup is ready.

Step 5: Run the monitor & live web dashboard
Quick start (macOS / Linux)

chmod +x run.sh
./run.sh

Or start the two components manually in separate Terminal tabs (with venv activated):

# Tab 1: Background stock monitor
python monitor.py

# Tab 2: Local web dashboard
python web_dashboard.py

Once web_dashboard.py is running, open http://localhost:8080 in your browser to view:

Location grid: Live counts and last-checked timestamps for every configured area.

Available Hot Wheels Stock: Filterable table by car name, location, price, and stock status with direct Blinkit search links.

Recently Added Hot Wheels: Live log of newly discovered and restocked cars across all locations.

Keep it running 24/7 on Linux (systemd service)
Replace YOURUSER with your actual Linux username (check with whoami) in all three places below:

sudo tee /etc/systemd/system/blinkit-hw-monitor.service > /dev/null <<'EOF'
[Unit]
Description=Blinkit Hot Wheels Monitor
After=network-online.target
Wants=network-online.target

[Service]
User=YOURUSER
WorkingDirectory=/home/YOURUSER/blinkit-hw-monitor
ExecStart=/home/YOURUSER/blinkit-hw-monitor/venv/bin/python monitor.py
Restart=always
RestartSec=30

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now blinkit-hw-monitor
systemctl status blinkit-hw-monitor


(Press q to exit the status view. On Windows, leave the PowerShell window open and disable sleep mode in Settings → System → Power.)

Everyday Commands (Linux Service)

systemctl is-active blinkit-hw-monitor                              # Check if running ("active")
journalctl -u blinkit-hw-monitor -f                                 # Stream live logs (Ctrl+C stops viewing only)
journalctl -u blinkit-hw-monitor -n 30 --no-pager                   # Show the last 30 log lines
journalctl -u blinkit-hw-monitor --since today | grep ALERT         # Show alerts sent today
journalctl -u blinkit-hw-monitor --since today -o cat | grep -E "STOCK-|store "  # View stock change decisions
sudo systemctl restart blinkit-hw-monitor                           # Restart after editing config.yaml
sudo systemctl stop blinkit-hw-monitor                              # Stop the monitor


ptional shell shortcuts
Paste once to add short commands (hwlog, hwstatus, etc.) to ~/.bashrc:

cat >> ~/.bashrc <<'EOF'
alias hwlog='journalctl -u blinkit-hw-monitor -f'
alias hwlast='journalctl -u blinkit-hw-monitor -n 30 --no-pager'
alias hwalerts='journalctl -u blinkit-hw-monitor --since today --no-pager | grep ALERT'
alias hwchanges='journalctl -u blinkit-hw-monitor --since today -o cat | grep -E "STOCK-|store "'
alias hwstatus='systemctl is-active blinkit-hw-monitor'
alias hwrestart='sudo systemctl restart blinkit-hw-monitor'
EOF
source ~/.bashrc



How the Stock Detection Logic Works
Every ~45–55 seconds, monitor.py checks each configured address in parallel:

Launches a headless Chromium browser pinned to that address's lat / lon.

Searches Blinkit for "hot wheels" and scrolls until the full listing set loads.

Filters results to keep die-cast cars and checks any extra pages listed under watch_urls.

Compares current availability against local memory (state.json) and triggers a Telegram alert only when a car:

Is a new arrival never seen at that address before,

Comes back in stock after being unavailable (Out of stock / Coming soon) for 15+ minutes, or

Reappears after being missing from the store listing for 3+ hours.

Built-in noise filters
The monitor intentionally stays quiet for:

Inventory already in stock when the script first starts (initial ~10-minute learning window).

Last-unit cart flickers that bounce in and out of stock within a few minutes.

Dark stores closing at night and reopening the next morning (it tracks each store's typical catalog size over 24 hours).

Sudden mass reappearances caused by page glitches or store resets.

Every decision is written to the log (for example: STOCK-BACK after 6 min out of stock -> no alert). If 10 consecutive checks fail (such as a temporary block or connection drop), it sends a Telegram warning.



