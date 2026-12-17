# System Architecture

## Components

1. **Browser Instrumentation (`web/bunny-bridge.js`, `web/client-core.js`, `web/client.js`, `web/embed.js`, `include.php`)**:
   - Early inline `<head>` beacon reports page opens (`seq=1`) before CSS/JS loads, catching mobile bounces in 1-3 seconds.
   - Isolated read-only observers support Bunny Stream iframes (`postMessage` via `bunny-bridge.js`), Bunny/direct HLS (`hls.js`), native `<video>`, PlayerJS, and vTurb clones without touching player globals or form submission handlers.
   - Periodic `fetch` batches every 5 seconds with response-body reading (avoiding Chromium's 64 KB `keepalive` flight budget limit that silently cuts off long VSL sessions around minute 15) and `navigator.sendBeacon` fallback on network errors or `pagehide`.
2. **Collector & Dashboard Backend (`backend/server.py`, `backend/analytics_store.py`)**:
   - Zero-dependency Python 3.9+ standard library HTTP server (`ThreadingHTTPServer` with bounded worker semaphore).
   - Stores compact session bitmaps + merged playback intervals in SQLite WAL (`events.sqlite3`) with automatic 30-day retention rollups (`vsl_daily`, `vsl_session`, `vsl_postbacks`) and zero PII.
   - HMAC-SHA256 signed session tokens (`7200s`), `scrypt` password hashing, CSRF tokens, per-response CSP style nonces, and `10 attempts / 15 min` login rate limiting.
3. **Tracker Integration Layer (`backend/trackers/`, `tools/catalog_sync.py`, `/api/postback`)**:
   - **Mode A (Universal S2S Postbacks + Auto-Register)**: Works out of the box with Binom, RedTrack, Voluum, BeMob, or custom trackers via `GET`/`POST /_vsl/api/postback`.
   - **Mode B (Tracker API Sync Daemon)**: `tools/catalog_sync.py` runs `TrackerAdapter` (`KeitaroAdapter` or custom `module:Class`) and serves cached traffic & conversion reports over a private Unix socket (`backend/catalog_broker.py`).
4. **Frontend SPA (`app/` -> `web/app/` and `app/dist-demo/`)**:
   - React 19 + HeroUI v3 + Tailwind CSS v4 + custom SVG charts with keyboard/pointer inspector.
   - Supports live production mode (`/_vsl/dashboard`) and standalone static demo mode (`VITE_DEMO_MODE=1`).
