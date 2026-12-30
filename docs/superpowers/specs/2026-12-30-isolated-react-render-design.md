# Design: Isolated React Frontend (Vercel) + Python Scraper/API (Render)

**Date:** 2026-12-30  
**Branch:** `v1` (`D:\hotwheels-monitor`)  
**Status:** Draft — awaiting approval

## Intent & Why
Move the Hot Wheels Blinkit dashboard UI out of the embedded HTML string in `web_dashboard.py` into a standalone React app so the frontend and backend can be hosted independently on **Vercel** (frontend) and **Render** (backend) for personal use and a small group of friends.

## Goals, Non-Goals, Anti-Goals
- **Goals:**
  - Isolate the UI in `frontend/` (Vite + React) pointing at `VITE_API_URL`.
  - Keep the Python backend slim (stdlib `http.server`) with CORS, Render `PORT`, and a `GET /health` endpoint.
  - Fix the two existing backend gaps: `monitor.py` auto-writes `stock_snapshot.txt` (with plain numeric prices) and honors `alerts_config.json` (enabled toggle + sleep schedule).
  - Support `CONFIG_YAML` env var (for Render secrets without committing `config.yaml`) and `POST /api/snapshot` (so `monitor.py` can run on a home PC and push snapshots if Blinkit blocks Render's IP).
  - Work in two phases, starting with **Phase 1: scraping + API backend**, then **Phase 2: React frontend**.
- **Non-goals:**
  - Database (flat JSON/text files on disk or a Render persistent disk are enough).
  - Full user accounts/auth system.
  - Auto-cart or auto-checkout.
- **Anti-goals:**
  - Committing `config.yaml`, tokens, or coordinates.
  - Leaving write endpoints (`POST /api/alerts_config`, `POST /api/snapshot`) open to the public internet when `API_KEY` is configured.
  - Adding FastAPI/Docker bloat when stdlib `http.server` handles the 4 endpoints cleanly.

## Constraints
- Blinkit generally blocks cloud/datacenter IPs, so Render scraping must be tested first and must have the home-PC push fallback (`INGEST_URL` + `API_KEY`) ready with no code rewrite.
- Render free-tier web services sleep when idle (~15 min) and have an ephemeral filesystem (files reset on redeploy/restart); `GET /health` supports keep-alive pings if needed.
- `poll_interval_seconds` stays ≥ 30s (default 45s) to avoid IP blocks.

## Approaches Considered
1. **Option 1 (Picked) — Slim stdlib Python API + `monitor.py` on Render, Vite + React in `frontend/` on Vercel, plus `POST /api/snapshot` fallback.**  
   Zero new Python frameworks or database. Gives the isolated Vercel + Render architecture and a 1-env-var fallback to home scraping if Blinkit blocks Render.
2. **Option 2 — FastAPI + Docker rewrite on Render + React on Vercel.**  
   More boilerplate and dependencies than 4 tiny endpoints need; no built-in push fallback.
3. **Option 3 — Single Render deploy (no Vercel).**  
   Simpler hosting, but doesn't match the requested isolated Vercel + Render setup.

## Design (My Calls Marked)
- **Layout:** Keep `monitor.py` and `web_dashboard.py` at repo root *(my call: minimal diff, keeps existing commands working)*; add `frontend/` in Phase 2.
- **Phase 1 — Scraping & API:**
  - `monitor.py`:
    - Load config from `CONFIG_YAML` env var if set, else `config.yaml`.
    - Allow running with all alert channels disabled (already patched on `v1`).
    - Auto-write `stock_snapshot.txt` after each scan (UTF-8, numeric prices so `web_dashboard.py` formats `₹` cleanly on all OSes, including prices ≥ ₹1,000).
    - Read `alerts_config.json` before calling `send_alerts` (respect `enabled` and `schedule_enabled` quiet hours, handling overnight windows like `23:00`–`07:00`).
    - If `INGEST_URL` is set, POST the latest snapshot + metadata to `<INGEST_URL>/api/snapshot` with `X-API-Key: <API_KEY>` (best-effort, logs warning on failure instead of crashing the loop).
    - Add a small assert-based self-check test file (`tests/test_backend.py`) covering quiet-hours check, snapshot formatting/parsing, and `API_KEY` guard.
  - `web_dashboard.py`:
    - JSON-only API server binding `0.0.0.0` on `PORT` env var (default `8080`).
    - Endpoints: `GET /health`, `GET /api/status`, `GET /api/alerts_config`, `POST /api/alerts_config`, `POST /api/snapshot`, `GET /banner.jpg`.
    - CORS via `ALLOWED_ORIGINS` env var (comma-separated, default `*` for local dev).
    - Write endpoints (`POST /api/alerts_config`, `POST /api/snapshot`) require `X-API-Key` matching `API_KEY` env var when `API_KEY` is set *(my call: friends are view-only by default when you set `API_KEY`)*.
    - Keep `links.json` written from `monitor.py` (`_save_blinkit_links`) so direct Blinkit links work in the API response.
    - Add `.gitignore` covering `venv/`, `config.yaml`, `state.json`, `monitor.log`, `stock_snapshot.txt`, `links.json`, `alerts_config.json`, `dumps/`, `__pycache__/`, `frontend/node_modules/`, `frontend/dist/`.
- **Phase 2 — React Frontend (`frontend/`):**
  - Vite + React reading `VITE_API_URL` (falls back to `http://localhost:8080` in dev), with locations overview, live filterable stock table, recently added feed, watchlist, and alert-config controls (prompting for `API_KEY` if required).
  - Deploy config (`vercel.json` if needed, `render.yaml` / `Dockerfile` only as needed).

## Left to the Builder
- Exact wording of log messages and Render start command (`python monitor.py & python web_dashboard.py` vs separate services).
- Phase 2 React styling and component breakdown (can apply `/unslop` if desired).
