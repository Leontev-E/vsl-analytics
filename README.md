[English](README.md) | [Русский](README.ru.md)

# VSL Funnel Analytics

[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![React 19 + HeroUI](https://img.shields.io/badge/UI-React%2019%20%2B%20HeroUI%20v3-006FEE?logo=react&logoColor=white)](app/)
[![Docker](https://img.shields.io/badge/Deploy-Docker%20%7C%20Systemd-2496ED?logo=docker&logoColor=white)](#-quick-start)
[![CI](https://github.com/Leontev-E/vsl-analytics/actions/workflows/ci.yml/badge.svg)](https://github.com/Leontev-E/vsl-analytics/actions/workflows/ci.yml)
[![Live Demo](https://img.shields.io/badge/Live%20Demo-GitHub%20Pages-16a34a?logo=githubpages&logoColor=white)](https://leontev-e.github.io/vsl-analytics/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**VSL Funnel Analytics** is a self-hosted, privacy-minimal, tracker-agnostic analytics collector and dashboard built specifically for **Video Sales Letter (VSL)** funnels. It tracks second-by-second video retention, drop-off hotspots, muted autoplay previews, returning resume sessions, order form visibility, and joins watch depth directly with **confirmed tracker conversions (Leads & Approvals)**.

> **Interactive Live Demo (GitHub Pages):** **[Open Live Dashboard](https://leontev-e.github.io/vsl-analytics/)** - explore 6 synthetic offers (`DE GlucoCare Plus`, `PL FlexoVita Pro`, `FR CardioBalance`, etc.), hover the second-by-second retention curve, switch date presets (`Today`, `Yesterday`, `7 days`, `30 days`), and inspect conversion rate by watch depth.

> **Deploying with an AI coding assistant?** Hand [AI_SETUP_GUIDE.md](AI_SETUP_GUIDE.md) ([Russian](AI_SETUP_GUIDE.ru.md)) to Claude, Codex, Gemini, ChatGPT, or Cursor. It includes a copy-paste Master Prompt and integration recipes for **Keitaro, Binom, RedTrack, Voluum, BeMob, and custom trackers**.

---

## Screenshots

| Offers Catalog (`#/`) | Retention Curve & Funnel (`#/offers/...`) |
| :---: | :---: |
| ![Catalog Desktop](docs/screenshots/catalog-desktop.png) | ![Offer Retention](docs/screenshots/offer-retention-desktop.png) |

| Leads by Watch Depth (`#/offers/...`) | Offer KPI Overview (`#/offers/...`) |
| :---: | :---: |
| ![Offer Analytics](docs/screenshots/offer-analytics-desktop.png) | ![Offer Overview](docs/screenshots/offer-overview-desktop.png) |

<details>
<summary>Mobile Views & Login Screen</summary>

| Mobile Catalog (390px) | Mobile Offer Detail (390px) | Login Screen |
| :---: | :---: | :---: |
| ![Mobile Catalog](docs/screenshots/mobile-catalog.png) | ![Mobile Detail](docs/screenshots/mobile-detail.png) | ![Login](docs/screenshots/login.png) |

</details>

---

## Why VSL Analytics?

Standard trackers only see **Click -> Lead**. On a 15-25 minute VSL landing page, you cannot tell whether traffic dropped because the page loaded slowly, the hook failed at `02:15`, muted autoplay masked real views, or the order form opened too late.

- **Early Head Beacon**: Sends `seq=1` `page` open inside `<head>` before heavy CSS/JS/video loads, catching 1-3 second mobile in-app browser bounces.
- **No 15-Minute Drop-Off**: Periodic 5-second batches use regular `fetch()` with full response-body reads (avoiding Chromium's 64 KB `keepalive` flight budget limit that silently aborts long VSL sessions around minute 15) plus `sendBeacon` fallback on unload.
- **Muted Autoplay Separation**: Auto-playing muted teasers are tracked as `preview` and excluded from Plays, Retention, Depth, and Completions until the viewer unmutes (if unmuted seamlessly without restart, the muted lead-in joins watched time).
- **Continuation Detection**: Returning visitors resuming mid-video (`> max(10s, 1%)`) count toward plays, watch time, and completions, without distorting the start of the retention curve.
- **True Completion Rule**: Counts a completion only when playback reaches the final 5% (`>= 95%`) AND total unique watched intervals cover `>= 70%` (seeking straight to the end does not inflate completions).
- **Form Visibility & Leads by Watch Depth**: `IntersectionObserver` tracks when the order form covers `>= 50%` of its box or viewport, and joins click IDs (`{subid}`, `clickid`, `cid`) with tracker leads/sales across watch-depth buckets (`0-10%` ... `90-100%`).
- **Zero-PII Storage**: Strip visitor IPs at the proxy; SQLite WAL (`events.sqlite3`) stores only deduplication bitmaps, merged playback intervals, daily rollups, and click-ID depth summaries (30-day automatic retention).

---

## Architecture

```mermaid
flowchart LR
    LP["VSL Landing Page<br/>(include.php or embed.js)"] -->|"Early beacon + 5s batches<br/>HMAC-SHA256 Token"| COL["Collector & UI<br/>(backend/server.py :18876)"]
    COL -->|"WAL Bitmaps & Intervals"| DB[("SQLite<br/>events.sqlite3")]
    TRK["Any Tracker<br/>(Keitaro / Binom / RedTrack / Voluum / BeMob)"] -->|"S2S Postback<br/>/_vsl/api/postback"| COL
    SYNC["Optional Catalog Daemon<br/>(tools/catalog_sync.py)"] -->|"TrackerAdapter<br/>Admin API"| TRK
    SYNC -->|"Private Unix Socket"| COL
    UI["React 19 + HeroUI Dashboard<br/>(/_vsl/dashboard)"] --> COL
```

---

## Quick Start

### Option 1: Docker Compose (Universal S2S Mode)

Works with **any tracker** (Binom, RedTrack, Voluum, BeMob, Keitaro, or custom) and **any hosting** (PHP or static HTML/CDN via `embed.js`):

```bash
git clone https://github.com/Leontev-E/vsl-analytics.git
cd vsl-analytics

# 1. Generate secrets, dashboard password, and initial config/ + .env
python3 tools/init_config.py --config config/config.json --client config/client.json \
  --postback-secret auto --auto-register
cp .env.example .env

# 2. Start behind 127.0.0.1:18876
mkdir -p data && docker compose up -d --build
curl -sS http://127.0.0.1:18876/health
```

Put Nginx or Apache with HTTPS in front of `127.0.0.1:18876` using [deploy/nginx.conf.example](deploy/nginx.conf.example) or [deploy/apache.conf.example](deploy/apache.conf.example), then open `https://your-domain.example/_vsl/login`.

### Option 2: Local Python 3.9+ (Instant Preview with Demo Data)

```bash
python3 tools/demo_server.py --port 18876 --password demo
# Open http://127.0.0.1:18876/_vsl/login (password: demo)
```

---

## Tracker & Player Integrations

### Connecting Trackers

| Tracker | Click ID Macro | Conversion Sync | Landing Integration |
| :--- | :--- | :--- | :--- |
| **Keitaro** | `{subid}` | Native `KeitaroAdapter` (`tools/catalog_sync.py`) OR S2S Postback | `include.php` or `embed.js` |
| **Binom** | `{clickid}` | S2S Postback (`/_vsl/api/postback`) or custom `TrackerAdapter` | `include.php` or `embed.js` |
| **RedTrack** | `{clickid}` | S2S Postback (`/_vsl/api/postback`) | `include.php` or `embed.js` |
| **Voluum** | `{clickid}` | S2S Postback (`/_vsl/api/postback`) | `include.php` or `embed.js` |
| **BeMob** | `{clickId}` | S2S Postback (`/_vsl/api/postback`) | `include.php` or `embed.js` |
| **Custom / BI** | Any URL param (`subid`, `clickid`, `cid`) | S2S Postback OR [backend/trackers/base.py](backend/trackers/base.py) | `include.php` or `embed.js` |

<details>
<summary>1-Tag Integration on Static HTML / CDN / Webflow / WordPress (embed.js)</summary>

Enable `public_token_origins` and `cors_origins` in `config/config.json`:

```json
{
  "auto_register": true,
  "cors_origins": ["https://landing.example.com"],
  "public_token_origins": ["https://landing.example.com"]
}
```

Add one tag inside `<head>` of your landing page:

```html
<script defer src="https://analytics.example.com/_vsl/embed.js"
        data-offer="de-glucocare-vsl"
        data-clickid-param="subid"></script>
```

</details>

<details>
<summary>1-Line PHP Integration (Keitaro Local Landers / PHP Hosting)</summary>

Add on line 1 of your landing `index.php` (never modifies player code or form handlers):

```php
<?php @include "/opt/vsl-analytics/include.php"; ?>
```

</details>

<details>
<summary>Universal S2S Postback Format (Any Tracker)</summary>

Configure your tracker or affiliate network to fire a `GET` or `POST` S2S postback to:

```text
https://analytics.example.com/_vsl/api/postback?secret=YOUR_SECRET&subid={subid}&offer=de-glucocare-vsl&status={status}&payout={payout}
```

Supported statuses: `lead` / `pending` / `hold` -> Lead, `sale` / `approved` / `confirmed` -> Sale (Approve), `reject` / `rejected` / `declined` -> Rejected.

</details>

### Supported Video Players

- **Bunny Stream (`iframe.mediadelivery.net` / `player.mediadelivery.net`)**: Passive `postMessage` bridge (`web/bunny-bridge.js`)
- **Bunny HLS / Direct `.m3u8` / `hls.js`**: Automatic MSE & `<video>` observation (`web/client.js`)
- **Native HTML5 `<video>` & Custom VSL Clones (vTurb, custom overlays)**: Automatic visibility, mute/unmute, and play/seek tracking
- **PlayerJS**: Passive event & getter attachment without overwriting landing handlers

Full setup details and AI prompts are in [AI_SETUP_GUIDE.md](AI_SETUP_GUIDE.md).

---

## Testing & Verification

```bash
# 1. Python backend, store, catalog, and S2S postback tests
PYTHONPATH=backend:tools python3 -m unittest discover -s tests -p "test_*.py" -v

# 2. Browser client & Bunny bridge tests (Node 20+)
node --test tests/*.test.cjs

# 3. Frontend unit tests & production + demo builds
cd app && npm test && npm run build && npm run build:demo
```

---

## Documentation Index

- **English**: [README.md](README.md) | [AI_SETUP_GUIDE.md](AI_SETUP_GUIDE.md) | [METRICS.md](docs/METRICS.md) | [ARCHITECTURE.md](docs/ARCHITECTURE.md)
- **Russian**: [README.ru.md](README.ru.md) | [AI_SETUP_GUIDE.ru.md](AI_SETUP_GUIDE.ru.md)
- **Governance**: [SECURITY.md](SECURITY.md) | [CONTRIBUTING.md](CONTRIBUTING.md) | [LICENSE](LICENSE)

---

## Author & Links

- **Live Demo**: [leontev-e.github.io/vsl-analytics](https://leontev-e.github.io/vsl-analytics/)
- **Telegram Channel**: [t.me/boostclicks](https://t.me/boostclicks)
- **Website**: [boostclicks.tech](https://boostclicks.tech/)
