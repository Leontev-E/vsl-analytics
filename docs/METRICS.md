# VSL Analytics Metrics Reference

This document defines every metric, chart, and calculation rule used by the collector (`backend/analytics_store.py`) and dashboard (`app/src/`).

## 1. Funnel & Engagement Metrics

| Metric | Definition |
| :--- | :--- |
| **Tracker Clicks** | Clicks reported by the connected tracker (Admin API or S2S postbacks). |
| **Opens** | Sessions where the early `<head>` beacon or `page` event fired (deduplicated per `sid` via a 4096-bit sequence bitmap). |
| **Video Plays** | Sessions where actual audible playback started (`time` or `play` without `muted=true` preview state). |
| **Muted Autoplay Previews** | Sessions where the player auto-started muted (`preview: true`). Excluded from Plays, Retention, Depth, and Completions until the viewer unmutes. If unmuted within 1s without restart, the muted lead-in joins watched time. |
| **Continued Sessions** | Returning visitors whose playback started after `max(10s, 1% of duration)` (e.g. "Continue watching?" resume modal). Counted in Plays, Watch Time, and Completions (without the 70% threshold), but excluded from Retention and Median Depth so returning viewers do not inflate the middle of the curve. |
| **Completions** | Viewers who reached the final 5% (`>= 95%`) by playback AND actually watched at least 70% of the total duration (seeking straight to the end does not count). |
| **Form Views** | Sessions where the order form occupied >= 50% of its own area or >= 50% of the viewport (`IntersectionObserver`). |
| **Form Submits** | Order form submit events observed in the browser. Confirmed leads and approvals always come from the tracker. |

## 2. Retention, Depth & Exit Histograms

- **1% Bins**: Video duration is quantized into 100 bins (`0..1%`, `1..2%`, ..., `99..100%`).
- **Retention Curve**: Percentage of non-continued playback sessions with known duration that actually played each 1% bin (intervals are merged as unions, so rewatching or seeking never exceeds 100%).
- **Drop-off Detection**: Largest single-step percentage-point decline between consecutive 1% bins on the retention curve.
- **Depth Histogram**: Distribution of maximum/total watched percentage across sessions.
- **Exits Histogram**: Distribution of the last observed playback position for exited sessions (explicit `leave`, `ended`, expired token, or 90s inactivity).
- **Video Clock (`m:ss`)**: Percent positions convert to timestamps using the dominant played video duration across sessions (when >= 50% of sessions agree on the duration).

## 3. Leads by Watch Depth (Click ID Attribution)

- When a landing page passes a tracker click ID (`{subid}`, `clickid`, `click_id`, `cid`) in the `page` beacon, `vsl_session` stores `(offer, started, click_id, played, depth, completed, form)` without any PII.
- Conversions from the tracker API or S2S postbacks (`/api/postback`) are joined by `click_id` and grouped into watch-depth buckets (`Not played`, `0-10%`, `10-25%`, `25-50%`, `50-75%`, `75-90%`, `90-100%`) plus 4 summary cohorts (`Completed`, `Not completed`, `Saw form`, `Did not see form`).
