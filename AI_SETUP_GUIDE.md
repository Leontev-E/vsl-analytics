[English](AI_SETUP_GUIDE.md) | [Русский](AI_SETUP_GUIDE.ru.md)

# Complete Integration & AI Setup Guide for VSL Funnel Analytics

This guide is written both as an engineering manual and as a ready-to-use runbook for AI coding agents (Claude Code, Codex CLI, Gemini, Antigravity, Cursor, ChatGPT). It covers deploying **VSL Funnel Analytics** on any VPS and integrating it with **Keitaro, Binom, RedTrack, Voluum, BeMob, or any custom tracker**, on both **PHP** and **static/CDN** landing pages.

---

## 1. Copy-Paste Master Prompt for Any AI Agent

Open a fresh clone of the repository and give this prompt to your AI assistant:

```text
Deploy and integrate VSL Funnel Analytics (https://github.com/Leontev-E/vsl-analytics) into my infrastructure.

My setup:
- Server SSH/OS: <e.g., Ubuntu 24.04 VPS>
- Public analytics HTTPS origin: <https://vsl.example.com>
- Landing page hosting: <PHP local offers on Keitaro OR Nginx/Cloudflare static HTML OR WordPress/Webflow>
- Tracker: <Keitaro OR Binom OR RedTrack OR Voluum OR BeMob OR Custom>
- Timezone: <e.g., Europe/Moscow (МСК) or UTC>
- Video player type: <Bunny Stream iframe / Bunny HLS / hls.js / native HTML5 video / vTurb / PlayerJS>

Tasks:
1. Read `README.md`, `AI_SETUP_GUIDE.md`, `.env.example`, `docker-compose.yml`, `deploy/config.example.json`, and `deploy/nginx.conf.example`.
2. Run `python3 tools/init_config.py` outside any public webroot (e.g. `/opt/vsl-analytics/config/`) to generate `config.json` and `client.json` with strong random secrets (`chmod 600`), never committing secrets to git.
3. Configure `timezone`, `timezone_label`, `tracker_name`, `postback_secret`, and (if landings live on external domains) `cors_origins` + `public_token_origins` + `auto_register: true`.
4. Start the collector on `127.0.0.1:18876` via Docker Compose (`docker compose up -d --build`) or systemd (`deploy/vsl-analytics.service`), and set up Nginx/Apache TLS proxy from `deploy/` blocking dotfiles and backup/sqlite extensions (`403`/`404`).
5. Connect my tracker:
   - For Keitaro API sync: configure `tools/catalog_sync.py` (`deploy/vsl-catalog.service`) and add `<?php @include "/opt/vsl-analytics/include.php"; ?>` to landing pages.
   - For Binom/RedTrack/Voluum/BeMob/Custom: configure S2S Postbacks to `/_vsl/api/postback` and add `include.php` or `<script defer src="https://vsl.example.com/_vsl/embed.js" ...>` inside `<head>`.
   - If I need full API click counts from a non-Keitaro tracker, implement `backend/trackers/custom_tracker.py` matching `backend/trackers/base.py` and test it with mocked fixtures.
6. Run post-deploy checks:
   - `PYTHONPATH=backend:tools python3 -m unittest discover -s tests -p "test_*.py"`
   - `node --test tests/*.test.cjs`
   - `curl -sS https://vsl.example.com/_vsl/health` -> `{"ok":true}`
   - `curl -I https://vsl.example.com/.env` and `/config.json` -> `403` or `404`
   - Open a landing page with `?subid=testclick123`, verify `/_vsl/events` returns `200`, fire a test S2S postback to `/_vsl/api/postback`, and verify the session & conversion appear in `/_vsl/dashboard`.
```

---

## 2. Server Deployment (Docker or Systemd)

### Prerequisites

- Linux VPS (Ubuntu 22.04/24.04, Debian 12, or CentOS/AlmaLinux 9) with Docker + Compose v2 OR Python 3.9+.
- Domain/subdomain with HTTPS TLS certificate (Let's Encrypt / Cloudflare).
- Never store `config.json`, `client.json`, `.env`, or `events.sqlite3` inside `/var/www/html` or any public webroot.

### Docker Compose Installation

```bash
sudo mkdir -p /opt/vsl-analytics && sudo chown "$USER":"$USER" /opt/vsl-analytics
git clone https://github.com/Leontev-E/vsl-analytics.git /opt/vsl-analytics
cd /opt/vsl-analytics

python3 tools/init_config.py \
  --config config/config.json \
  --client config/client.json \
  --postback-secret auto \
  --auto-register \
  --timezone Europe/Moscow \
  --tracker-name "Binom"

cp .env.example .env
mkdir -p data && chmod 700 data
docker compose up -d --build
curl -sS http://127.0.0.1:18876/health
```

### Reverse Proxy (Nginx / Apache)

Copy [deploy/nginx.conf.example](deploy/nginx.conf.example) into your HTTPS `server {}` block (or adapt [deploy/apache.conf.example](deploy/apache.conf.example)). The proxy:
1. Routes `/_vsl/` to `http://127.0.0.1:18876/`.
2. Clears `X-Real-IP` and `X-Forwarded-For` so visitor IPs never reach the collector.
3. Blocks `/.env`, `/.git`, `*.bak`, `*.sql`, `*.sqlite3` with `404`/`403`.

---

## 3. Integrating Landings (`include.php` vs `embed.js`)

### Option A: PHP Landings (`include.php`)

Best for Keitaro local offers and PHP servers. Zero extra HTTP roundtrip before sending the early page beacon.

1. Make sure `/etc/vsl-analytics/client.json` (or your path in `VSL_CONFIG`) is readable by the PHP user (`chmod 640` or `setfacl -m u:www-data:r--`).
2. Optionally set `"public_origin": "https://vsl.example.com"` and `"click_id_macro": "{subid}"` in `client.json`.
3. Add on line 1 of `index.php`:
   ```php
   <?php @include "/opt/vsl-analytics/include.php"; ?>
   ```

`include.php` injects:
- An inline `<head>` early beacon (`seq=1`, `type="page"`) that reads `{subid}` (or falls back to URL query parameters `subid`, `clickid`, `click_id`, `cid`).
- Deferred scripts `bunny-bridge.js`, `client-core.js`, `client.js` at the end of `</head>`.

### Option B: Universal 1-Tag JS (`embed.js`) for Static / CDN / WordPress / Webflow

Best when landing pages are static HTML, hosted on Cloudflare Pages / S3 / separate domains, or you don't run PHP.

1. In `config/config.json`, allow your landing domains:
   ```json
   {
     "auto_register": true,
     "cors_origins": ["https://offer-lp1.com", "https://offer-lp2.com"],
     "public_token_origins": ["https://offer-lp1.com", "https://offer-lp2.com"]
   }
   ```
   *(If you host hundreds of rotating landing domains behind Cloudflare/custom domains, you can set `"*"` inside `cors_origins` and `public_token_origins`, though listing exact domains is recommended when feasible.)*
2. Add inside `<head>` of your landing page:
   ```html
   <script defer src="https://vsl.example.com/_vsl/embed.js"
           data-offer="de-glucocare-vsl"
           data-clickid-param="clickid"></script>
   ```
   Optional attributes:
   - `data-clickid="{clickid}"` if your tracker expands macros directly inside HTML.
   - `data-selector="#my-video"` (defaults to `auto-bunny`, which automatically finds `<video>` and Bunny iframes).
   - `data-form-selector="form.order-form"` (defaults to `form`).
   - `data-activation-selector=".unmute-btn"` (optional overlay click selector).

---

## 4. Integrating Trackers

### A. Universal S2S Postbacks (Binom, RedTrack, Voluum, BeMob, Custom)

No tracker API key or root daemon is required!

1. Pass your tracker's click ID to the landing URL (e.g. `https://lp.example.com/?clickid={clickid}` or via Keitaro `{subid}` macro).
2. Configure your tracker's S2S postback URL (or affiliate network postback forwarding) to fire:
   ```text
   https://vsl.example.com/_vsl/api/postback?secret=YOUR_POSTBACK_SECRET&clickid={clickid}&offer=de-glucocare-vsl&status={status}&payout={payout}&cost={cost}
   ```
   Or send a JSON `POST` to `/_vsl/api/postback`:
   ```json
   {
     "secret": "YOUR_POSTBACK_SECRET",
     "clickid": "clk_981723a",
     "offer": "de-glucocare-vsl",
     "status": "sale",
     "payout": 34.0,
     "cost": 0.52
   }
   ```
3. **Parameter mapping**:
   - `clickid` / `subid` / `sub_id` / `click_id` / `cid`: `[A-Za-z0-9._-]{4,64}`
   - `offer` / `offer_id` / `campaign`: exact offer key (e.g. `de-glucocare-vsl`) OR numeric `offer_id` (e.g. `101`).
   - `status`:
     - Lead / Hold: `lead`, `pending`, `hold`, `new`, `reg`, `registration`, `l`
     - Approved / Sale: `sale`, `approved`, `approve`, `confirm`, `confirmed`, `buy`, `deposit`, `s`
     - Rejected: `reject`, `rejected`, `decline`, `declined`, `trash`, `cancel`, `cancelled`, `r`
   - Duplicate postbacks for the same `(offer, click_id)` automatically upgrade status (`sale > lead > rejected`) and update payout/cost.

### B. Keitaro Admin API v1 (Full Clicks + Catalog Auto-Discovery)

When running on the Keitaro host (or with API access + shared lander directory):

1. Create `/etc/vsl-analytics/tracker-api.json` (`chmod 600`):
   ```json
   {"url": "https://your-keitaro.example", "key": "YOUR_KEITARO_ADMIN_API_KEY"}
   ```
2. Run `tools/catalog_sync.py` (see [deploy/vsl-catalog.service](deploy/vsl-catalog.service)):
   ```bash
   python3 tools/catalog_sync.py \
     --credentials /etc/vsl-analytics/tracker-api.json \
     --root /var/www/keitaro/lander \
     --config /etc/vsl-analytics/config.json \
     --projection /etc/vsl-analytics/client.json \
     --registry /etc/vsl-analytics/registry.json \
     --ledger /etc/vsl-analytics/catalog-ledger.json \
     --socket /etc/vsl-analytics/catalog.sock \
     --tracker keitaro \
     --timezone Europe/Moscow
   ```
3. Set `"catalog_socket": "/etc/vsl-analytics/catalog.sock"` in `config.json`.
   Now every offer gets live **Tracker Clicks**, **Unique Clicks**, **Revenue/Cost/Profit**, and **Leads by Watch Depth** directly from Keitaro Admin API.

### C. Writing a Custom Python Tracker Adapter

To pull click totals and conversion logs from Binom, RedTrack, Voluum, or your own BI API, subclass `TrackerAdapter` from [backend/trackers/base.py](backend/trackers/base.py) (see [backend/trackers/custom_example.py](backend/trackers/custom_example.py)):

```python
from trackers.base import TrackerAdapter

class MyTrackerAdapter(TrackerAdapter):
    name = 'Binom'
    def fetch_offers(self, creds): ...
    def fetch_traffic(self, creds, offer_id, start, end): ...
    def fetch_catalog_traffic(self, creds, offer_ids, start, end): ...
    def fetch_conversions(self, creds, offer_id, start, end, limit): ...
```

Start the catalog daemon with `--tracker trackers.my_tracker:MyTrackerAdapter`.

---

## 5. VSL Player Compatibility

The collector uses `selector: "auto-bunny"` + `discovery: true` + `nativeMedia: true` by default, which works out of the box with:
1. **Bunny Stream embeds** (`https://iframe.mediadelivery.net/embed/...` or `player.mediadelivery.net/...`): tracked passively via `web/bunny-bridge.js` over `postMessage`.
2. **Bunny CDN / Direct HLS** (`https://vz-*.b-cdn.net/.../playlist.m3u8` or local `.m3u8` with `hls.js`): tracked via MSE `<video>` DOM events without patching `window.Hls`.
3. **Native HTML5 `<video>` / MP4**: tracked directly via `play`, `pause`, `timeupdate`, `seeking`, `seeked`, `volumechange`, `ended`, `durationchange`.
4. **Custom muted-autoplay + unmute-overlay VSL players** (e.g. vTurb clones): `client.js` tracks `muted` state and sends `preview: true` until the first unmuted frame.
5. **Multi-player pages**: only player `0` (or the lowest actually started player) contributes to retention & depth so auxiliary teasers never corrupt the primary VSL timeline.

---

## Author & Support

- **Live Demo**: [leontev-e.github.io/vsl-analytics](https://leontev-e.github.io/vsl-analytics/)
- **Telegram Channel**: [t.me/boostclicks](https://t.me/boostclicks)
- **Website**: [boostclicks.tech](https://boostclicks.tech/)
